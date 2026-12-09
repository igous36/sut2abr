#!/usr/bin/env python3
"""
SUT → ABR 原型转换器（研究用）

用法:
  python sut2abr.py <file.sut|dir> ...                 拖放模式：每个 .sut 生成同名 .abr，文件夹合成一个 .abr
  python sut2abr.py inspect  <file.sut>                 打印表结构和 Variant 参数
  python sut2abr.py extract  <file.sut|dir> <out_dir>   提取笔尖 PNG 和参数 JSON
  python sut2abr.py convert  <file.sut|dir> <out.abr> [--tex-variants] [--thumb]   转换为 Photoshop ABR (v6.2)

笔尖和纹理默认从 C2F 容器里取原图（c2f.py），取不到时退回约 300px 的缩略图；--thumb 强制用缩略图。

依赖: Python 3.7+, Pillow, numpy
"""
import json, os, sqlite3, struct, sys, uuid, io
import numpy as np
from PIL import Image
import c2f

FULL_RES = True
__version__ = "0.1.0"

# ---------------------------------------------------------------- .sut 读取

def sut_tables(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tabs = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        info = {}
        for t in tabs:
            cols = [c[1] for c in con.execute(f'PRAGMA table_info("{t}")')]
            n = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
            info[t] = {"rows": n, "columns": cols}
        return info
    finally:
        con.close()

def _jsonable(v):
    if isinstance(v, (bytes, bytearray)):
        return {"blob_bytes": len(v), "head": v[:16].hex()}
    return v

def png_from_blob(blob):
    """MaterialFile.FileData 是 tar 包（catalog.zip / info.zip / data/*.layer /
    thumbnail/thumbnail.png / icedata/layerData.xml）。原始笔尖在 .layer（C2F 格式，未解码），
    这里取 thumbnail/thumbnail.png（约 300px）作为笔尖。"""
    import tarfile
    try:
        with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
            for m in tf.getmembers():
                if m.name.endswith("thumbnail.png"):
                    return tf.extractfile(m).read()
    except tarfile.TarError:
        pass
    start = blob.rfind(b"\x89PNG\r\n\x1a\n")
    end = blob.rfind(b"IEND")
    if start < 0 or end < start:
        return None
    return bytes(blob[start:end + 8])

def blob_paths(blob):
    """从 BrushPatternImageArray / TextureImage 里取出 UTF-16LE 的素材路径。"""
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
    """*Effector BLOB：大端 int32 数组。[1]=界面上可勾选的输入，[2]=已勾选的输入
    （16 笔压、32 倾斜、64 速度、128 随机），[3]=笔压最小值%，[6]=随机最小值%。
    依据 22 个样本 + CSP 自带 854 个工具的统计（见 docs/FORMAT.md）。"""
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < 16:
        return {"flags": 0, "min": 0, "rand_min": 100}
    a = struct.unpack(">%di" % (len(blob) // 4), bytes(blob[:len(blob) // 4 * 4]))
    return {"flags": a[2], "min": a[3], "rand_min": a[6] if len(a) > 6 else 100}

# PS 角度控制 bVTy，PS 2027 实测：0 关 1 渐隐 2 钢笔压力 3 钢笔斜度 4 光笔轮 5 初始方向 6 方向 8 旋转，
# 7、9–15 无效（显示为关）。Krita 映射表写的 5 旋转 / 6 初始方向 / 7 方向 不对。
PS_TILT, PS_ROTATION, PS_DIRECTION = 3, 8, 6

def angle_control(rot):
    """CSP「方向」的控制源是单选：16 压感笔方向、32 笔轴旋转、64 线的方向（128 随机单独勾选，低 2 位不影响）。"""
    if rot & 64:
        return PS_DIRECTION
    if rot & 32:
        return PS_ROTATION
    if rot & 16:
        return PS_TILT
    return 0

def control(eff):
    """PS 每项只能选一种控制：笔压优先，其次倾斜（钢笔斜度）。速度在 PS 里没有对应，丢弃。"""
    if eff["flags"] & PRESSURE:
        return 2
    if eff["flags"] & TILT:
        return 3
    return 0

def jitter(eff):
    """CSP 随机：在 最小值..100% 之间随机 → PS 抖动 = 100 − 最小值。"""
    if not eff["flags"] & RANDOM:
        return 0.0
    return float(100 - max(0, min(100, eff["rand_min"])))

def read_sut(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        cur = con.execute("SELECT * FROM Variant ORDER BY _PW_ID")
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        node = con.execute("SELECT NodeName, NodeVariantID FROM Node").fetchone()
        name, vid = (node[0], node[1]) if node else (None, None)
        row = next((r for r in rows if vid is not None and r[cols.index("VariantID")] == vid), rows[0] if rows else None)
        variant = {c: v for c, v in zip(cols, row or []) if v is not None}
        materials = {}
        try:
            for opath, blob in con.execute("SELECT OriginalPath, FileData FROM MaterialFile"):
                materials[opath] = blob
        except sqlite3.OperationalError:
            pass  # 没有 MaterialFile 表 = 圆形笔尖等纯参数笔刷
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
    """CSP 笔尖是黑色图案（可带透明度）；ABR 采样数据 255 = 完全着色。"""
    im = Image.open(io.BytesIO(png_bytes))
    rgba = np.asarray(im.convert("RGBA"), dtype=np.float32)
    lum = rgba[..., 0] * 0.299 + rgba[..., 1] * 0.587 + rgba[..., 2] * 0.114
    alpha = rgba[..., 3] / 255.0
    mask = (255.0 - lum) * alpha
    return np.clip(mask + 0.5, 0, 255).astype(np.uint8)

def layer_from_blob(blob):
    import tarfile
    try:
        with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
            for m in tf.getmembers():
                if m.name.startswith("data/") and m.name.endswith(".layer"):
                    return tf.extractfile(m).read()
    except tarfile.TarError:
        pass
    return None

def material_mask(blob):
    """素材 → 墨量图（uint8，255 = 完全着色）和来源。先取 C2F 原图，失败再用缩略图。"""
    if FULL_RES:
        try:
            layer = layer_from_blob(blob)
            m = c2f.full_res_mask(layer) if layer else None
            if m is not None:
                return m, "原图"
        except Exception as e:              # 原图解析失败不影响转换
            print(f"  原图解析失败，改用缩略图: {e!r}")
    png = png_from_blob(blob)
    return (tip_to_mask(png), "缩略图") if png else (None, None)

def crop_mask(mask):
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return mask
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]

# ---------------------------------------------------------------- 参数映射

# CSP 双重笔刷「应用方法」→ PS 双重画笔模式。CSP 的枚举就是下拉菜单顺序（从 0 起），
# 已用 T4/T6 魔法（8 颜色减淡）和 W18 抽纹（11 实色混合）核对。
# PS 只有 正片叠底/变暗/叠加/颜色减淡/颜色加深/线性加深/实色混合/线性高度 八种，
# 其余模式取最接近的一种（标 ≈）。
DUAL_BLEND = {
    0: "Mltp",          # 正常 ≈ 正片叠底
    1: "Mltp",          # 正片叠底
    2: "CDdg",          # 线性减淡（发光）≈ 颜色减淡
    3: "linearBurn",    # 减去 ≈ 线性加深
    4: "Drkn",          # 变暗
    5: "Ovrl",          # 变亮 ≈ 叠加
    6: "CDdg",          # 滤色 ≈ 颜色减淡
    7: "Ovrl",          # 叠加
    8: "CDdg",          # 颜色减淡
    9: "CBrn",          # 颜色加深
    10: "linearBurn",   # 线性加深
    11: "hardMix",      # 实色混合
    12: "linearHeight", # 线性高度
}

def map_params(v, tip_w=0, tip_h=0):
    """CSP Variant → PS 画笔参数。依据 2026-12-08 三个真实 .sut 校准。"""
    spray = v.get("BrushUseSpray", 0) > 0
    size_eff = effector(v.get("BrushSizeEffector"))
    op_eff = effector(v.get("BrushOpacityEffector"))
    flow_eff = effector(v.get("BrushFlowEffector"))
    size = v.get("BrushSize", max(tip_w, tip_h) or 10)          # 喷枪模式下 BrushSize 是粒子大小
    spray_size = v.get("BrushSpraySize", size)                     # 喷洒范围
    rot_eff = v.get("BrushRotationEffectorInSpray" if spray else "BrushRotationEffector", 0) or 0
    p = {
        "diameter": float(max(1, min(5000, round(size, 1)))),
        "hardness": float(v.get("BrushHardness", 100)),
        "angle": round(float(((v.get("BrushRotationInSpray" if spray else "BrushRotation", 0) + 180) % 360) - 180), 2),
        "roundness": float(v.get("BrushThickness", 100)),
        "spacing": float(max(1, min(1000, round(v.get("BrushInterval", 25))))),
        "flipX": bool(v.get("BrushPatternReverseHorizontal", 0)), "flipY": bool(v.get("BrushPatternReverseVertical", 0)),
        "size_control": control(size_eff), "size_jitter": jitter(size_eff),
        "min_diameter": float(size_eff["min"]) if size_eff["flags"] & PRESSURE else 0.0,
        "opacity_control": control(op_eff), "opacity_jitter": jitter(op_eff),
        "flow_control": control(flow_eff), "flow_jitter": jitter(flow_eff),
        "angle_jitter": float(v.get("BrushRotationRandomInSpray" if spray else "BrushRotationRandomScale", 0))
                        if rot_eff & 128 else 0.0,
        "scatter": spray,
        "scatter_pct": float(min(1000, round(spray_size / max(size, 0.1) * 100))) if spray else 0.0,
        "count": int(max(1, min(16, v.get("BrushSprayDensity", 1)))) if spray else 1,
        "color_dynamics": bool(v.get("BrushChangePatternColor", 0)),
        "hue_jitter": float(v.get("BrushHueChange", 0) / 3.6),
        "sat_jitter": float(v.get("BrushSaturationChange", 0)),
        "bri_jitter": float(v.get("BrushValueChange", 0)),
        "angle_control": angle_control(rot_eff),
        # 纸张纹理（CSP 纹理 → PS 纹理）
        "texture": bool(v.get("TextureImage")),
        "tex_each_tip": bool(v.get("TextureForPlot", 0)),
        "tex_depth": float(max(0, min(100, v.get("TextureDensity", 100)))),
        "tex_scale": float(max(1, min(1000, v.get("TextureScale2", 100)))),
        "tex_invert": bool(v.get("TextureReverseDensity", 0)),
        "tex_brightness": int(max(-150, min(150, v.get("TextureBrightness", 0)))),
        "tex_contrast": int(max(-50, min(100, v.get("TextureContrast", 0)))),
    }
    if v.get("UseDualBrush", 0):
        d_spray = v.get("DualUseSpray", 0) > 0
        d_size = v.get("DualSize", size) or size
        p["dual"] = {
            "diameter": float(max(1, min(5000, round(d_size, 1)))),
            "hardness": float(v.get("DualHardness", 100)),
            "angle": round(float(((v.get("DualRotation", 0) + 180) % 360) - 180), 2),
            "roundness": float(v.get("DualThickness", 100)),
            "spacing": float(max(1, min(1000, round(v.get("DualInterval", 25))))),
            "flip": bool(v.get("DualPatternReverseHorizontal", 0) or v.get("DualPatternReverseVertical", 0)),
            "blend": DUAL_BLEND.get(v.get("DualBrushCompositeMode"), "Mltp"),
            "scatter": d_spray,
            "scatter_pct": float(min(1000, round(v.get("DualSpraySize", d_size) / max(d_size, 0.1) * 100))) if d_spray else 0.0,
            "count": int(max(1, min(16, v.get("DualSprayDensity", 1)))) if d_spray else 1,
        }
    if v.get("BrushRibbon", 0):
        # 带状：ABR 无对应功能。近似为笔尖长边沿笔画方向、首尾相接盖章
        p["angle_control"] = PS_DIRECTION
        p["angle"] = round(((p["angle"] + 90 + 180) % 360) - 180, 2)
        p["angle_jitter"] = 0.0
        p["spacing"] = 95.0
        p["ribbon"] = True
    return p

# ---------------------------------------------------------------- ABR 写入

def packbits_row(row):
    out = bytearray(); i = 0; n = len(row)
    while i < n:
        j = i
        while j + 1 < n and row[j + 1] == row[i] and j - i < 127:
            j += 1
        if j > i:                                   # 重复段
            out.append((257 - (j - i + 1)) & 0xFF); out.append(row[i]); i = j + 1
        else:                                       # 字面段
            j = i
            while j < n and j - i < 128 and not (j + 2 < n and row[j] == row[j + 1] == row[j + 2]):
                j += 1
            out.append(j - i - 1); out += bytes(row[i:j]); i = j
    return bytes(out)

def encode_rle(mask):
    rows = [packbits_row(r.tobytes()) for r in mask]
    return struct.pack(f">{len(rows)}H", *[len(r) for r in rows]) + b"".join(rows)

def sample_block(brush_id, mask):
    """完全照 Photoshop 6.2 的 VMAL 布局：56 通道，只写第 55 号（Krita 读取时硬编码跳 264 字节）。"""
    h, w = mask.shape
    top, left, bottom, right = 0, 0, h, w
    data = encode_rle(mask)
    raw = mask.tobytes()
    comp = 1
    if len(data) >= len(raw):
        data, comp = raw, 0
    img = struct.pack(">IIIIHB", top, left, bottom, right, 8, comp) + data
    chan = struct.pack(">II", 1, 4 + len(img)) + struct.pack(">I", 8) + img
    channels = b"".join(struct.pack(">I", 0) for _ in range(55)) + chan + struct.pack(">II", 0, 0)
    body_after_len = struct.pack(">IIII", top, left, bottom, right) + struct.pack(">I", 56) + channels
    vmal = struct.pack(">II", 3, len(body_after_len)) + body_after_len
    bid = brush_id.encode("ascii")
    assert len(bid) == 36
    sample = bytes([len(bid)]) + bid + struct.pack(">HH", 1, 0) + vmal
    return struct.pack(">I", len(sample)) + sample + b"\0" * (-len(sample) % 4)

# 描述符编码
def k(key):                      # 4 字符键用 charID（长度 0），否则 stringID
    b = key.encode("ascii")
    return struct.pack(">I", 0) + b if len(b) == 4 else struct.pack(">I", len(b)) + b
def ustr(s):
    s = s + "\0"
    return struct.pack(">I", len(s)) + s.encode("utf-16-be")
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
        ("flipX", B(False)), ("flipY", B(False)), ("sampledData", T(sample_id))])

def dual_desc(p):
    """双重画笔（照 PS 自带 Legacy Brushes.abr 的结构）。"""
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
    if sample_id is None:      # 无图像笔尖 → PS 计算型圆笔刷
        tip = O("computedBrush", [
            ("Dmtr", U("#Pxl", p["diameter"])), ("Hrdn", U("#Prc", p["hardness"])), ("Angl", U("#Ang", p["angle"])),
            ("Rndn", U("#Prc", p["roundness"])), ("Spcn", U("#Prc", p["spacing"])), ("Intr", B(True)),
            ("flipX", B(False)), ("flipY", B(False))])
    else:
      tip = O("sampledBrush", [
        ("Dmtr", U("#Pxl", p["diameter"])), ("Angl", U("#Ang", p["angle"])), ("Rndn", U("#Prc", p["roundness"])),
        ("Nm  ", T(name)), ("Spcn", U("#Prc", p["spacing"])), ("Intr", B(True)),
        ("flipX", B(p["flipX"])), ("flipY", B(p["flipY"])), ("sampledData", T(sample_id))])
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
    pat = p.get("_pattern")          # (name, id)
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
    """patt 段中的一个图案：灰度（mode 1），VMAL 24 通道，只写 ch0（照 PS 自带 Legacy Brushes.abr）。"""
    h, w = gray.shape
    data = encode_rle(gray); comp = 1
    if len(data) >= gray.size:
        data, comp = gray.tobytes(), 0
    img = struct.pack(">IIIIHB", 0, 0, h, w, 8, comp) + data
    ch0 = struct.pack(">II", 1, 4 + len(img)) + struct.pack(">I", 8) + img
    chans = ch0 + b"".join(struct.pack(">I", 0) for _ in range(25))
    after = struct.pack(">IIII", 0, 0, h, w) + struct.pack(">I", 24) + chans
    vmal = struct.pack(">II", 3, len(after)) + after
    bid = pid.encode("ascii"); assert len(bid) == 36
    body = struct.pack(">IIHH", 1, 1, h, w) + ustr(name) + bytes([len(bid)]) + bid + vmal
    return struct.pack(">I", len(body)) + body + b"\0" * (-len(body) % 4)

# CSP 纸张纹理：深色处着色。PS 纹理（正片叠底）：白色处着色。所以写入的图案 = 墨量图（material_mask）。

def section(sub, body):
    return b"8BIM" + sub + struct.pack(">I", len(body)) + body + b"\0" * (-len(body) % 4)

def write_abr(brushes, out_path):
    """brushes: [(name, mask uint8 HxW, params)]；params["_texture"]（墨量图）存在时写入图案"""
    samples, presets, patts, seen = b"", [], b"", {}
    for name, mask, p in brushes:
        tex = p.pop("_texture", None)
        if tex is not None and p.get("texture"):
            key = hash(tex.tobytes()) ^ hash(tex.shape)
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
    data = struct.pack(">HH", 6, 2) + section(b"samp", samples) + section(b"patt", patts) + section(b"desc", desc)
    with open(out_path, "wb") as f:
        f.write(data)

def build_brushes(files):
    """读取若干 .sut，返回 [(名称, 笔尖遮罩, 参数)]。"""
    brushes = []
    for f in files:
        s = read_sut(f)
        dual_mask, dsrc = material_mask(s["dual_tips"][0]) if s["dual_tips"] else (None, None)
        dual_mask = crop_mask(dual_mask) if dual_mask is not None else None
        tex, tsrc = material_mask(s["texture_blob"]) if s["texture_blob"] is not None else (None, None)
        extra = "".join(f"，{n}{src} {m.shape[1]}x{m.shape[0]}" for n, m, src in
                        (("双重笔尖", dual_mask, dsrc), ("纹理", tex, tsrc)) if m is not None)
        if not s["tips"]:
            p = map_params(s["variant"]); p["_texture"] = tex; p["_dual_mask"] = dual_mask
            brushes.append((s["name"], None, p))
            print(f"{os.path.basename(f)}: 无图像笔尖，转为圆形笔刷{extra}"); continue
        for i, blob in enumerate(s["tip_blobs"]):
            mask, src = material_mask(blob)
            mask = crop_mask(mask)
            p = map_params(s["variant"], mask.shape[1], mask.shape[0]); p["_texture"] = tex; p["_dual_mask"] = dual_mask
            nm = s["name"] if len(s["tips"]) == 1 else f"{s['name']} {i + 1}"
            brushes.append((nm, mask, p))
            print(f"{os.path.basename(f)}: {nm}，笔尖{src} {mask.shape[1]}x{mask.shape[0]}{extra}")
    return brushes

# ---------------------------------------------------------------- 拖放模式

def unique_path(path):
    """不覆盖已有文件：重名时加 (2)、(3)…"""
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{root} ({n}){ext}"; n += 1
    return path

def drop(paths):
    """把 .sut 文件或文件夹拖到 exe 上：每个 .sut 生成同名 .abr；文件夹合成一个「文件夹名.abr」，都放在原文件旁边。"""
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
    print(f"共生成 {ok} 个 ABR" + (f"，{fail} 个失败" if fail else "") + "。在 Photoshop「画笔」面板菜单里选「导入画笔」即可载入。")

# ---------------------------------------------------------------- CLI

def sut_files(arg):
    if os.path.isdir(arg):
        return sorted(os.path.join(arg, f) for f in os.listdir(arg) if f.lower().endswith(".sut"))
    return [arg]

COMMANDS = ("inspect", "extract", "convert")

def main():
    for stream in (sys.stdout, sys.stderr):          # 输出到管道时统一用 UTF-8，避免中文编码错误
        if stream and hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="replace")
    frozen = getattr(sys, "frozen", False)          # PyInstaller 打包的 exe
    if len(sys.argv) > 1 and sys.argv[1] not in COMMANDS and all(os.path.exists(a) for a in sys.argv[1:]):
        drop(sys.argv[1:])
        if frozen:
            input("\n按回车键退出")
        return
    if len(sys.argv) < 3:
        if frozen:
            print(f"sut2abr v{__version__}  SUT 转 ABR\n\n把 .sut 文件或装有 .sut 的文件夹拖到 sut2abr.exe 图标上即可转换，"
                  "生成的 .abr 放在原文件旁边。\n")
            input("按回车键退出")
        else:
            print(__doc__)
        return
    cmd = sys.argv[1]
    if cmd == "inspect":
        path = sys.argv[2]
        print(json.dumps(sut_tables(path), ensure_ascii=False, indent=1))
        s = read_sut(path)
        print("name:", s["name"], "tips:", len(s["tips"]), "dual tips:", len(s["dual_tips"]), "texture:", bool(s["texture_png"]))
        print("mapped:", json.dumps(map_params(s["variant"]), ensure_ascii=False))
        print(json.dumps({k: _jsonable(v) for k, v in s["variant"].items()}, ensure_ascii=False, indent=1))
    elif cmd == "extract":
        out = sys.argv[3]; os.makedirs(out, exist_ok=True)
        for f in sut_files(sys.argv[2]):
            s = read_sut(f); base = os.path.splitext(os.path.basename(f))[0]
            for i, png in enumerate(s["tips"]):
                open(os.path.join(out, f"{base}_{i:02d}.png"), "wb").write(png)
                m, src = material_mask(s["tip_blobs"][i])
                if src == "原图":                          # 原图墨量存成白底黑图，方便查看
                    Image.fromarray(255 - m).save(os.path.join(out, f"{base}_{i:02d}_full_{m.shape[1]}x{m.shape[0]}.png"))
            if s["texture_png"]:
                open(os.path.join(out, f"{base}_texture.png"), "wb").write(s["texture_png"])
            json.dump({"name": s["name"], "variant": {k: _jsonable(v) for k, v in s["variant"].items()}},
                      open(os.path.join(out, f"{base}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(f"{f}: {len(s['tips'])} 个笔尖")
    elif cmd == "convert":
        global FULL_RES
        variants = "--tex-variants" in sys.argv          # 带纹理的笔额外输出一支纹理反相版，用于确认明暗方向
        if "--thumb" in sys.argv:
            FULL_RES = False
        sys.argv = [a for a in sys.argv if a not in ("--tex-variants", "--thumb")]
        brushes = build_brushes(sut_files(sys.argv[2]))
        if variants:
            extra = []
            for nm, mask, p in brushes:
                if p.get("texture") and p.get("_texture") is not None:
                    q = dict(p); q["tex_invert"] = not p["tex_invert"]
                    extra.append((nm + " 纹理反相", mask, q))
            brushes += extra
        write_abr(brushes, sys.argv[3])
        print(f"写入 {sys.argv[3]}: {len(brushes)} 个画笔")
    else:
        print(__doc__)

if __name__ == "__main__":
    main()
