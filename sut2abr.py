#!/usr/bin/env python3
# Converts Clip Studio Paint brushes to Photoshop brushes

USAGE = """
sut2abr：把 Clip Studio Paint 笔刷（.sut）转换为 Photoshop 笔刷（.abr）

用法:
  python sut2abr.py <file.sut|dir> ...                 拖放模式：每个 .sut 生成同名 .abr，文件夹合成一个 .abr
  python sut2abr.py inspect  <file.sut>                 打印表结构和 Variant 参数
  python sut2abr.py extract  <file.sut|dir> <out_dir>   提取笔尖 PNG 和参数 JSON
  python sut2abr.py convert  <file.sut|dir> <out.abr> [--tex-variants] [--thumb]   转换为 Photoshop ABR (v6.2)

依赖: Python 3.7+, Pillow, numpy
"""
import io, json, math, os, sqlite3, struct, sys, tarfile, uuid
from pathlib import Path
from tempfile import NamedTemporaryFile
import numpy as np
from PIL import Image
import c2f

MAX_RLE_ROW = 0xffff
__version__ = "0.1.0"

def open_sut(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)

def sut_tables(path):
    con = open_sut(path)
    try:
        tabs = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        info = {}
        for t in tabs:
            quoted = t.replace('"', '""')
            cols = [c[1] for c in con.execute(f'PRAGMA table_info("{quoted}")')]
            n = con.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0]
            info[t] = {"rows": n, "columns": cols}
        return info
    finally:
        con.close()

def _jsonable(v):
    if isinstance(v, (bytes, bytearray)):
        return {"blob_bytes": len(v), "head": v[:16].hex()}
    return v

def archive_member(blob, matches):
    try:
        with tarfile.open(fileobj=io.BytesIO(blob)) as archive:
            for member in archive:
                if member.isfile() and matches(member.name):
                    with archive.extractfile(member) as stream:
                        return stream.read()
    except (tarfile.TarError, EOFError, OSError):
        pass
    return None

def png_from_blob(blob):
    thumbnail = archive_member(blob, lambda name: name.endswith("thumbnail.png"))
    if thumbnail:
        return thumbnail
    start = blob.rfind(b"\x89PNG\r\n\x1a\n")
    end = blob.rfind(b"IEND")
    if start < 0 or end < start:
        return None
    return bytes(blob[start:end + 8])

def blob_paths(blob):
    if not blob:
        return []
    import re
    found = []
    for off in (0, 1):
        txt = bytes(blob[off:]).decode("utf-16-le", errors="ignore")
        found += [p for p in re.findall(r"\.:[^\x00-\x1f]*?\.layer", txt) if p not in found]
    return found

PRESSURE, TILT, VELOCITY, RANDOM = 16, 32, 64, 128

def effector(blob):
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < 16:
        return {"flags": 0, "min": 0, "rand_min": 100}
    a = struct.unpack(">%di" % (len(blob) // 4), bytes(blob[:len(blob) // 4 * 4]))
    return {"flags": a[2], "min": a[3], "rand_min": a[6] if len(a) > 6 else 100}

PS_TILT, PS_ROTATION, PS_DIRECTION = 3, 8, 6

def angle_control(rot):
    if rot & 64:
        return PS_DIRECTION
    if rot & 32:
        return PS_ROTATION
    if rot & 16:
        return PS_TILT
    return 0

def control(eff):
    if eff["flags"] & PRESSURE:
        return 2
    if eff["flags"] & TILT:
        return 3
    return 0

def jitter(eff):
    if not eff["flags"] & RANDOM:
        return 0.0
    return float(100 - max(0, min(100, eff["rand_min"])))

def read_sut(path):
    con = open_sut(path)
    try:
        cur = con.execute("SELECT * FROM Variant ORDER BY _PW_ID")
        cols = [d[0] for d in cur.description]
        first = cur.fetchone()
        if first is None:
            raise ValueError(f"{path}: Variant 表为空")
        node = con.execute("SELECT NodeName, NodeVariantID FROM Node").fetchone()
        name, vid = (node[0], node[1]) if node else (None, None)
        row = first
        if vid is not None and "VariantID" in cols:
            index = cols.index("VariantID")
            if first[index] != vid:
                row = next((r for r in cur if r[index] == vid), first)
        variant = {c: v for c, v in zip(cols, row) if v is not None}
        materials = {}
        try:
            for opath, blob in con.execute("SELECT OriginalPath, FileData FROM MaterialFile"):
                if blob:
                    materials[opath] = blob
        except sqlite3.OperationalError as error:
            if "no such table" not in str(error):
                raise
        def mats(col):
            return [materials[p] for p in blob_paths(variant.get(col)) if p in materials]
        tip_blobs = mats("BrushPatternImageArray") if variant.get("BrushUsePatternImage") else []
        dual_blobs = mats("DualPatternImageArray") if variant.get("UseDualBrush") and variant.get("DualUsePatternImage") else []
        tex_blobs = mats("TextureImage")
        tips = [png_from_blob(b) for b in tip_blobs]
        return {"name": name or os.path.splitext(os.path.basename(path))[0],
                "variant": variant,
                "tips": [t for t in tips if t], "tip_blobs": [b for b, t in zip(tip_blobs, tips) if t],
                "dual_tips": dual_blobs,
                "texture_png": png_from_blob(tex_blobs[0]) if tex_blobs else None,
                "texture_blob": tex_blobs[0] if tex_blobs else None}
    finally:
        con.close()

def tip_to_mask(png_bytes):
    with Image.open(io.BytesIO(png_bytes)) as image:
        return c2f.ink(image.convert("RGBA"))

def layer_from_blob(blob):
    return archive_member(blob, lambda name: name.startswith("data/") and name.endswith(".layer"))

def material_mask(blob, full_res=True):
    if full_res:
        try:
            layer = layer_from_blob(blob)
            m = c2f.full_res_mask(layer) if layer else None
            if m is not None:
                return m, "原图"
        except Exception as e:
            print(f"  原图解析失败，改为使用缩略图: {e!r}")
    png = png_from_blob(blob)
    return (tip_to_mask(png), "缩略图") if png else (None, None)

def crop_mask(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return mask
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]

DUAL_BLEND = {
    0: "Mltp",
    1: "Mltp",
    2: "CDdg",
    3: "linearBurn",
    4: "Drkn",
    5: "Ovrl",
    6: "CDdg",
    7: "Ovrl",
    8: "CDdg",
    9: "CBrn",
    10: "linearBurn",
    11: "hardMix",
    12: "linearHeight",
}

MAX_DIAMETER = 5000
MAX_SCATTER = 1000
MAX_SPRAY_COUNT = 16

def tip_geometry(variant, prefix, size):
    spray = variant.get(prefix + "UseSpray", 0) > 0
    radius = variant.get(prefix + "SpraySize", size)
    rotation = "RotationInSpray" if prefix == "Brush" and spray else "Rotation"
    angle = variant.get(prefix + rotation, 0)
    return {
        "diameter": float(max(1, min(MAX_DIAMETER, round(size, 1)))),
        "hardness": float(variant.get(prefix + "Hardness", 100)),
        "angle": round(float(((angle + 180) % 360) - 180), 2),
        "roundness": float(variant.get(prefix + "Thickness", 100)),
        "spacing": float(max(1, min(1000, round(variant.get(prefix + "Interval", 25))))),
        "scatter": spray,
        "scatter_pct": float(min(MAX_SCATTER, max(0, round(radius / max(size, 0.1) * 100)))) if spray else 0.0,
        "count": int(max(1, min(MAX_SPRAY_COUNT, variant.get(prefix + "SprayDensity", 1)))) if spray else 1,
    }

def map_params(v, tip_w=0, tip_h=0):
    for key, value in v.items():
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError(f"笔刷参数 {key} 不是有限数值")
    size_eff = effector(v.get("BrushSizeEffector"))
    op_eff = effector(v.get("BrushOpacityEffector"))
    flow_eff = effector(v.get("BrushFlowEffector"))
    size = v.get("BrushSize", max(tip_w, tip_h) or 10)
    geometry = tip_geometry(v, "Brush", size)
    spray = geometry["scatter"]
    rot_eff = v.get("BrushRotationEffectorInSpray" if spray else "BrushRotationEffector", 0) or 0
    p = {
        **geometry,
        "flipX": bool(v.get("BrushPatternReverseHorizontal", 0)), "flipY": bool(v.get("BrushPatternReverseVertical", 0)),
        "size_control": control(size_eff), "size_jitter": jitter(size_eff),
        "min_diameter": float(size_eff["min"]) if size_eff["flags"] & PRESSURE else 0.0,
        "opacity_control": control(op_eff), "opacity_jitter": jitter(op_eff),
        "flow_control": control(flow_eff), "flow_jitter": jitter(flow_eff),
        "angle_jitter": float(v.get("BrushRotationRandomInSpray" if spray else "BrushRotationRandomScale", 0))
                        if rot_eff & RANDOM else 0.0,
        "color_dynamics": bool(v.get("BrushChangePatternColor", 0)),
        "hue_jitter": float(v.get("BrushHueChange", 0) / 3.6),
        "sat_jitter": float(v.get("BrushSaturationChange", 0)),
        "bri_jitter": float(v.get("BrushValueChange", 0)),
        "angle_control": angle_control(rot_eff),
        "texture": bool(v.get("TextureImage")),
        "tex_each_tip": bool(v.get("TextureForPlot", 0)),
        "tex_depth": float(max(0, min(100, v.get("TextureDensity", 100)))),
        "tex_scale": float(max(1, min(1000, v.get("TextureScale2", 100)))),
        "tex_invert": bool(v.get("TextureReverseDensity", 0)),
        "tex_brightness": int(max(-150, min(150, v.get("TextureBrightness", 0)))),
        "tex_contrast": int(max(-50, min(100, v.get("TextureContrast", 0)))),
    }
    if v.get("UseDualBrush", 0):
        p["dual"] = {
            **tip_geometry(v, "Dual", v.get("DualSize") or size),
            "flip": bool(v.get("DualPatternReverseHorizontal", 0) or v.get("DualPatternReverseVertical", 0)),
            "blend": DUAL_BLEND.get(v.get("DualBrushCompositeMode"), "Mltp"),
        }
    if v.get("BrushRibbon", 0):
        p["angle_control"] = PS_DIRECTION
        p["angle"] = round(((p["angle"] + 90 + 180) % 360) - 180, 2)
        p["angle_jitter"] = 0.0
        p["spacing"] = 95.0
        p["ribbon"] = True
    return p

def packbits_row(row):
    out = bytearray(); i = 0; n = len(row)
    while i < n:
        j = i
        while j + 1 < n and row[j + 1] == row[i] and j - i < 127:
            j += 1
        if j > i:
            out.append((257 - (j - i + 1)) & 0xFF); out.append(row[i]); i = j + 1
        else:
            j = i
            while j < n and j - i < 128 and not (j + 2 < n and row[j] == row[j + 1] == row[j + 2]):
                j += 1
            out.append(j - i - 1); out += bytes(row[i:j]); i = j
    return bytes(out)

def encode_pixels(mask):
    # ABR stores RLE row lengths in 16 bits. Fall back to raw pixels if a row overflows or compression costs more.
    lengths = bytearray()
    packed = bytearray()
    for row in mask:
        encoded = packbits_row(row.tobytes())
        if len(encoded) > MAX_RLE_ROW or len(packed) + len(encoded) + 2 * len(mask) >= mask.nbytes:
            return mask.tobytes(), 0
        lengths.extend(struct.pack(">H", len(encoded)))
        packed.extend(encoded)
    return bytes(lengths + packed), 1

def sample_block(brush_id, mask):
    h, w = mask.shape
    top, left, bottom, right = 0, 0, h, w
    data, comp = encode_pixels(mask)
    img = struct.pack(">IIIIHB", top, left, bottom, right, 8, comp) + data
    chan = struct.pack(">II", 1, 4 + len(img)) + struct.pack(">I", 8) + img
    channels = b"".join(struct.pack(">I", 0) for _ in range(55)) + chan + struct.pack(">II", 0, 0)
    body_after_len = struct.pack(">IIII", top, left, bottom, right) + struct.pack(">I", 56) + channels
    vmal = struct.pack(">II", 3, len(body_after_len)) + body_after_len
    bid = brush_id.encode("ascii")
    if len(bid) != 36:
        raise ValueError("无效的笔尖 ID")
    sample = bytes([len(bid)]) + bid + struct.pack(">HH", 1, 0) + vmal
    return struct.pack(">I", len(sample)) + sample + b"\0" * (-len(sample) % 4)

def k(key):
    b = key.encode("ascii")
    return struct.pack(">I", 0) + b if len(b) == 4 else struct.pack(">I", len(b)) + b
def ustr(s):
    encoded = (s + "\0").encode("utf-16-be")
    return struct.pack(">I", len(encoded) // 2) + encoded
def T(s): return b"TEXT" + ustr(s)
def U(unit, v): return b"UntF" + unit.encode() + struct.pack(">d", v)
def B(v): return b"bool" + bytes([1 if v else 0])
def L(v): return b"long" + struct.pack(">i", v)
def O(cls, items): return b"Objc" + ustr("") + k(cls) + struct.pack(">I", len(items)) + b"".join(k(a) + b for a, b in items)
def VL(vals): return b"VlLs" + struct.pack(">I", len(vals)) + b"".join(vals)
def D(v): return b"doub" + struct.pack(">d", v)
def E(t, v): return b"enum" + k(t) + k(v)
def brVr(control=0, jitter=0.0, minimum=0.0):
    return O("brVr", [("bVTy", L(control)), ("fStp", L(25)), ("jitter", U("#Prc", jitter)), ("Mnm ", U("#Prc", minimum))])

def tip_desc(name, sample_id, d):
    if sample_id is None:
        return O("computedBrush", [
            ("Dmtr", U("#Pxl", d["diameter"])), ("Hrdn", U("#Prc", d["hardness"])), ("Angl", U("#Ang", d["angle"])),
            ("Rndn", U("#Prc", d["roundness"])), ("Spcn", U("#Prc", d["spacing"])), ("Intr", B(True)),
            ("flipX", B(False)), ("flipY", B(False))])
    return O("sampledBrush", [
        ("Dmtr", U("#Pxl", d["diameter"])), ("Angl", U("#Ang", d["angle"])), ("Rndn", U("#Prc", d["roundness"])),
        ("Nm  ", T(name)), ("Spcn", U("#Prc", d["spacing"])), ("Intr", B(True)),
        ("flipX", B(d.get("flipX", False))), ("flipY", B(d.get("flipY", False))), ("sampledData", T(sample_id))])

def dual_desc(p):
    d = p.get("dual")
    if not d:
        return O("dualBrush", [("useDualBrush", B(False))])
    return O("dualBrush", [
        ("useDualBrush", B(True)), ("Flip", B(d["flip"])),
        ("Brsh", tip_desc("Dual Tip", p.get("_dual_sample"), d)),
        ("BlnM", E("BlnM", d["blend"])),
        ("useScatter", B(d["scatter"])), ("Spcn", U("#Prc", d["scatter_pct"] if d["scatter"] else 100.0)),
        ("Cnt ", D(float(d["count"]))), ("bothAxes", B(d["scatter"])),
        ("countDynamics", brVr()), ("scatterDynamics", brVr()),
    ])

def preset_desc(name, sample_id, p):
    tip = tip_desc(name, sample_id, p)
    items = [
        ("Nm  ", T(name)), ("Brsh", tip),
        ("useTipDynamics", B(p["size_control"] or p["size_jitter"] > 0 or p["angle_jitter"] > 0 or p["angle_control"])),
        ("flipX", B(False)), ("flipY", B(False)),
        ("minimumDiameter", U("#Prc", p["min_diameter"])), ("minimumRoundness", U("#Prc", 25.0)),
        ("tiltScale", U("#Prc", 200.0)),
        ("szVr", brVr(p["size_control"], p["size_jitter"])),
        ("angleDynamics", brVr(p["angle_control"], p["angle_jitter"])),
        ("roundnessDynamics", brVr()),
        ("useScatter", B(p["scatter"])),
    ]
    if p["scatter"]:
        items += [("Spcn", U("#Prc", 100.0)), ("Cnt ", D(float(p["count"]))), ("bothAxes", B(True)),
                  ("countDynamics", brVr()), ("scatterDynamics", brVr(0, p["scatter_pct"]))]
    items += [
        ("dualBrush", dual_desc(p)),
        ("brushGroup", O("brushGroup", [("useBrushGroup", B(False))])),
    ]
    pat = p.get("_pattern")
    if pat:
        items += [
            ("useTexture", B(True)), ("TxtC", B(p["tex_each_tip"])), ("interpretation", B(True)),
            ("textureBlendMode", E("BlnM", "Mltp")),
            ("textureDepth", U("#Prc", p["tex_depth"])), ("minimumDepth", U("#Prc", 0.0)),
            ("textureDepthDynamics", brVr()),
            ("Txtr", O("Ptrn", [("Nm  ", T(pat[0])), ("Idnt", T(pat[1]))])),
            ("textureScale", U("#Prc", p["tex_scale"])), ("InvT", B(p["tex_invert"])),
            ("textureBrightness", L(p["tex_brightness"])), ("textureContrast", L(p["tex_contrast"])),
        ]
    else:
        items += [("useTexture", B(False))]
    items += [
        ("usePaintDynamics", B(p["opacity_control"] > 0 or p["flow_control"] > 0 or p["opacity_jitter"] > 0 or p["flow_jitter"] > 0)),
        ("prVr", brVr(p["flow_control"], p["flow_jitter"])), ("opVr", brVr(p["opacity_control"], p["opacity_jitter"])),
        ("useColorDynamics", B(p["color_dynamics"])),
    ]
    if p["color_dynamics"]:
        items += [("clVr", brVr()), ("H   ", U("#Prc", p["hue_jitter"])), ("Strt", U("#Prc", p["sat_jitter"])),
                  ("Brgh", U("#Prc", p["bri_jitter"])), ("purity", U("#Prc", 0.0))]
    items += [("Wtdg", B(False)), ("Nose", B(False)), ("Rpt ", B(False))]
    return O("brushPreset", items)

def pattern_block(pid, name, gray):
    h, w = gray.shape
    if max(h, w) > 0xffff:
        raise ValueError("ABR 纹理宽高不能超过 65535")
    data, comp = encode_pixels(gray)
    img = struct.pack(">IIIIHB", 0, 0, h, w, 8, comp) + data
    ch0 = struct.pack(">II", 1, 4 + len(img)) + struct.pack(">I", 8) + img
    chans = ch0 + b"".join(struct.pack(">I", 0) for _ in range(25))
    after = struct.pack(">IIII", 0, 0, h, w) + struct.pack(">I", 24) + chans
    vmal = struct.pack(">II", 3, len(after)) + after
    bid = pid.encode("ascii")
    if len(bid) != 36:
        raise ValueError("无效的纹理 ID")
    body = struct.pack(">IIHH", 1, 1, h, w) + ustr(name) + bytes([len(bid)]) + bid + vmal
    return struct.pack(">I", len(body)) + body + b"\0" * (-len(body) % 4)

def section(sub, body):
    return b"8BIM" + sub + struct.pack(">I", len(body)) + body + b"\0" * (-len(body) % 4)

def write_abr(brushes, out_path):
    if not brushes:
        raise ValueError("没有可转换的画笔")
    samples, presets, patts, seen = bytearray(), [], bytearray(), {}
    for name, mask, params in brushes:
        p = params.copy()
        tex = p.pop("_texture", None)
        if tex is not None and p.get("texture"):
            key = (tex.shape, tex.tobytes())
            if key not in seen:
                pid = str(uuid.uuid4()); pname = f"{name} 纹理"
                patts += pattern_block(pid, pname, tex)
                seen[key] = (pname, pid)
            p["_pattern"] = seen[key]
        dmask = p.pop("_dual_mask", None)
        if dmask is not None and p.get("dual"):
            p["_dual_sample"] = str(uuid.uuid4())
            samples += sample_block(p["_dual_sample"], dmask)
        sid = None
        if mask is not None:
            sid = str(uuid.uuid4())
            samples += sample_block(sid, mask)
        presets.append(preset_desc(name, sid, p))
    desc = struct.pack(">I", 16) + ustr("") + k("null") + struct.pack(">I", 1) + k("Brsh") + VL(presets)
    # Replace on the same filesystem so an interrupted write leaves the old brush pack intact.
    output = NamedTemporaryFile(dir=Path(out_path).parent, delete=False)
    temporary = output.name
    try:
        with output:
            output.write(struct.pack(">HH", 6, 2))
            for tag, body in ((b"samp", samples), (b"patt", patts), (b"desc", desc)):
                output.write(section(tag, body))
        os.replace(temporary, out_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def build_brushes(files, full_res=True):
    brushes = []
    for f in files:
        s = read_sut(f)
        dual_mask, dsrc = material_mask(s["dual_tips"][0], full_res) if s["dual_tips"] else (None, None)
        dual_mask = crop_mask(dual_mask) if dual_mask is not None else None
        tex, tsrc = material_mask(s["texture_blob"], full_res) if s["texture_blob"] is not None else (None, None)
        extra = "".join(f"，{n}{src} {m.shape[1]}x{m.shape[0]}" for n, m, src in
                        (("双重笔尖", dual_mask, dsrc), ("纹理", tex, tsrc)) if m is not None)
        if not s["tips"]:
            p = map_params(s["variant"]); p["_texture"] = tex; p["_dual_mask"] = dual_mask
            brushes.append((s["name"], None, p))
            print(f"{os.path.basename(f)}: 无图像笔尖，转换为圆形笔刷{extra}"); continue
        for i, blob in enumerate(s["tip_blobs"]):
            mask, src = material_mask(blob, full_res)
            mask = crop_mask(mask)
            p = map_params(s["variant"], mask.shape[1], mask.shape[0]); p["_texture"] = tex; p["_dual_mask"] = dual_mask
            nm = s["name"] if len(s["tips"]) == 1 else f"{s['name']} {i + 1}"
            brushes.append((nm, mask, p))
            print(f"{os.path.basename(f)}: {nm}，笔尖{src} {mask.shape[1]}x{mask.shape[0]}{extra}")
    return brushes

def unique_path(path):
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{root} ({n}){ext}"; n += 1
    return path

def drop(paths):
    print(f"sut2abr v{__version__}  SUT 转 ABR\n")
    ok = fail = 0
    for path in paths:
        path = os.path.abspath(path)
        try:
            if os.path.isdir(path):
                files = sut_files(path)
                if not files:
                    print(f"跳过：{path} 里没有 .sut 文件\n"); continue
                out = os.path.join(os.path.dirname(path), os.path.basename(path.rstrip("\\/")) + ".abr")
            elif path.lower().endswith(".sut"):
                files, out = [path], os.path.splitext(path)[0] + ".abr"
            else:
                print(f"跳过：{os.path.basename(path)} 不是 .sut 文件\n"); continue
            brushes = build_brushes(files)
            out = unique_path(out)
            write_abr(brushes, out)
            print(f"完成：{out}（{len(brushes)} 个画笔）\n")
            ok += 1
        except Exception as e:
            print(f"失败：{path}\n  {e!r}\n")
            fail += 1
    print(f"共生成 {ok} 个 ABR" + (f"，{fail} 个失败" if fail else "") + "。")
    return fail

def sut_files(arg):
    if os.path.isdir(arg):
        return sorted(os.path.join(arg, f) for f in os.listdir(arg) if f.lower().endswith(".sut") and os.path.isfile(os.path.join(arg, f)))
    return [arg]

COMMANDS = ("inspect", "extract", "convert")

def extract_files(source, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for f in sut_files(source):
        s = read_sut(f); base = os.path.splitext(os.path.basename(f))[0]
        for i, png in enumerate(s["tips"]):
            (out / f"{base}_{i:02d}.png").write_bytes(png)
            m, src = material_mask(s["tip_blobs"][i])
            if src == "原图":
                Image.fromarray(255 - m).save(os.path.join(out, f"{base}_{i:02d}_full_{m.shape[1]}x{m.shape[0]}.png"))
        if s["texture_png"]:
            (out / f"{base}_texture.png").write_bytes(s["texture_png"])
        with (out / f"{base}.json").open("w", encoding="utf-8") as metadata:
            json.dump({"name": s["name"], "variant": {k: _jsonable(v) for k, v in s["variant"].items()}},
                  metadata, ensure_ascii=False, indent=1)
        print(f"{f}: {len(s['tips'])} 个笔尖")

def main():
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    frozen = getattr(sys, "frozen", False)
    if len(sys.argv) > 1 and sys.argv[1] not in COMMANDS and all(os.path.exists(a) for a in sys.argv[1:]):
        failures = drop(sys.argv[1:])
        if frozen:
            input("\n按回车键退出")
        if failures:
            raise SystemExit(1)
        return
    if len(sys.argv) < 3:
        if frozen:
            print(f"sut2abr v{__version__}  SUT 转 ABR\n\n把 .sut 文件或装有 .sut 的文件夹拖到 sut2abr.exe 图标上即可转换。")
            input("按回车键退出")
        elif len(sys.argv) == 1:
            print(USAGE)
        else:
            raise SystemExit(USAGE)
        return
    cmd = sys.argv[1]
    flags = {"--tex-variants", "--thumb"}.intersection(sys.argv[2:]) if cmd == "convert" else set()
    args = [arg for arg in sys.argv[2:] if arg not in flags]
    if cmd not in COMMANDS or len(args) != (1 if cmd == "inspect" else 2):
        raise SystemExit(USAGE)
    if cmd == "inspect":
        path = sys.argv[2]
        print(json.dumps(sut_tables(path), ensure_ascii=False, indent=1))
        s = read_sut(path)
        print("name:", s["name"], "tips:", len(s["tips"]), "dual tips:", len(s["dual_tips"]), "texture:", bool(s["texture_png"]))
        print("mapped:", json.dumps(map_params(s["variant"]), ensure_ascii=False))
        print(json.dumps({k: _jsonable(v) for k, v in s["variant"].items()}, ensure_ascii=False, indent=1))
    elif cmd == "extract":
        extract_files(*args)
    elif cmd == "convert":
        files = sut_files(args[0])
        if any(Path(f).resolve() == Path(args[1]).resolve() for f in files):
            raise ValueError("输出路径不能与输入文件相同")
        brushes = build_brushes(files, full_res="--thumb" not in flags)
        if "--tex-variants" in flags:
            extra = []
            for nm, mask, p in brushes:
                if p.get("texture") and p.get("_texture") is not None:
                    q = dict(p); q["tex_invert"] = not p["tex_invert"]
                    extra.append((nm + " 纹理反相", mask, q))
            brushes += extra
        write_abr(brushes, args[1])
        print(f"写入 {args[1]}: {len(brushes)} 个画笔")

if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error, struct.error) as error:
        raise SystemExit(f"失败：{error}")
