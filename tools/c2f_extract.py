#!/usr/bin/env python3
"""
从 .sut 素材的 C2F 容器（data/*.layer）里直接解析明文 SQLite 页，提取全分辨率笔尖。

用法:
  python c2f_extract.py <file.sut> <out_dir> [--page-base N] [--verbose]

思路：C2F = "\\x89C2F\\r\\n\\x1a\\n" + HEAD + 多个 dATA 块 + TAIL。第一块加密（推断为 SQLite 第 1 页），
其余为明文 4096 字节页。这里跳过加密块，自己解析 b-tree 页：
  1. 在明文页里找 sqlite_master 记录（type/name/tbl_name/rootpage/sql）
  2. 从各表 rootpage 遍历出所有行（含溢出页）
  3. Offscreen.Attribute 给出宽高和 256x256 分块网格，BlockData 是分块流（同 .clip 格式，zlib 压缩）
  4. 拼出图像存 PNG
"""
import io, os, re, sqlite3, struct, sys, tarfile, zlib

PAGE = 4096

# ------------------------------------------------------------------ C2F 容器

def c2f_chunks(data):
    """返回 [(offset, flag, payload)]。长度为小端 u32。"""
    assert data[:8] == b"\x89C2F\r\n\x1a\n", data[:8]
    p = 8
    out = []
    while p + 8 <= len(data):
        ln = struct.unpack("<I", data[p:p + 4])[0]
        tag = data[p + 4:p + 8]
        if tag == b"HEAD":
            p += 12
            continue
        if tag == b"TAIL":
            break
        if tag != b"dATA":
            raise ValueError(f"unknown tag {tag!r} at {p}")
        payload = data[p + 8:p + 8 + ln]
        out.append((p, payload[:2], payload[2:]))
        p += 8 + ln + 4                      # 末尾 4 字节（推断为 CRC）
    return out

# ------------------------------------------------------------------ SQLite 页解析

def varint(b, p):
    v = 0
    for i in range(9):
        c = b[p + i]
        if i == 8:
            return (v << 8) | c, p + 9
        v = (v << 7) | (c & 0x7F)
        if c < 0x80:
            return v, p + i + 1
    raise ValueError

class Pages:
    def __init__(self, blob, base):
        self.blob, self.base = blob, base
        self.count = len(blob) // PAGE
    def get(self, n):
        i = n - self.base
        if i < 0 or i >= self.count:
            return None
        return self.blob[i * PAGE:(i + 1) * PAGE]

def cell_payload(pages, page, p, total):
    """按 SQLite 规则取出 payload（含溢出页）。"""
    U = PAGE
    X = U - 35
    if total <= X:
        return page[p:p + total], True
    M = ((U - 12) * 32 // 255) - 23
    K = M + ((total - M) % (U - 4))
    local = K if K <= X else M
    data = bytearray(page[p:p + local])
    nxt = struct.unpack(">I", page[p + local:p + local + 4])[0]
    ok = True
    while len(data) < total and nxt:
        op = pages.get(nxt)
        if op is None:
            ok = False
            break
        nxt = struct.unpack(">I", op[:4])[0]
        data += op[4:4 + min(U - 4, total - len(data))]
    return bytes(data), ok and len(data) == total

def decode_record(payload):
    hlen, p = varint(payload, 0)
    types = []
    while p < hlen:
        t, p = varint(payload, p)
        types.append(t)
    vals, q = [], hlen
    for t in types:
        if t == 0: vals.append(None)
        elif 1 <= t <= 6:
            n = [0, 1, 2, 3, 4, 6, 8][t]
            vals.append(int.from_bytes(payload[q:q + n], "big", signed=True)); q += n
        elif t == 7: vals.append(struct.unpack(">d", payload[q:q + 8])[0]); q += 8
        elif t == 8: vals.append(0)
        elif t == 9: vals.append(1)
        elif t >= 12 and t % 2 == 0:
            n = (t - 12) // 2; vals.append(bytes(payload[q:q + n])); q += n
        elif t >= 13:
            n = (t - 13) // 2; vals.append(payload[q:q + n].decode("utf-8", "replace")); q += n
        else:
            vals.append(None)
    return vals

def walk_table(pages, root, seen=None):
    """遍历表 b-tree，产出 (rowid, values, complete)。"""
    seen = seen if seen is not None else set()
    if root in seen:
        return
    seen.add(root)
    page = pages.get(root)
    if page is None:
        return
    off = 100 if root == 1 else 0
    kind = page[off]
    ncell = struct.unpack(">H", page[off + 3:off + 5])[0]
    hdr = 12 if kind in (2, 5) else 8
    ptrs = [struct.unpack(">H", page[off + hdr + 2 * i:off + hdr + 2 * i + 2])[0] for i in range(ncell)]
    if kind == 0x0D:
        for cp in ptrs:
            total, p = varint(page, cp)
            rowid, p = varint(page, p)
            payload, ok = cell_payload(pages, page, p, total)
            try:
                yield rowid, decode_record(payload), ok
            except Exception:
                yield rowid, None, False
    elif kind == 0x05:
        for cp in ptrs:
            child = struct.unpack(">I", page[cp:cp + 4])[0]
            yield from walk_table(pages, child, seen)
        right = struct.unpack(">I", page[off + 8:off + 12])[0]
        yield from walk_table(pages, right, seen)

def find_schema(pages):
    """扫描所有表叶页，找 sqlite_master 记录（第 1 页加密，只能靠特征识别）。"""
    schema = {}
    for i in range(pages.count):
        n = pages.base + i
        page = pages.get(n)
        if page[0] != 0x0D:
            continue
        for rowid, vals, ok in walk_table(pages, n, set()):
            if vals and len(vals) == 5 and vals[0] in ("table", "index") and isinstance(vals[3], int):
                if vals[0] == "table":
                    schema[vals[1]] = (vals[3], vals[4])
    return schema

def columns_of(sql):
    body = sql[sql.index("(") + 1:sql.rindex(")")]
    return [c.strip().split()[0].strip('"') for c in body.split(",") if c.strip()]

# ------------------------------------------------------------------ CSP 分块图像（同 .clip 的 Offscreen）

def be(b, i): return int.from_bytes(b[i:i + 4], "big")

def parse_attribute(a):
    f = io.BytesIO(a)
    rd = lambda: int.from_bytes(f.read(4), "big")
    def rs():
        n = rd(); return f.read(2 * n).decode("utf-16-be")
    hs, info, extra, _ = rd(), rd(), rd(), rd()
    assert rs() == "Parameter"
    w, h, gw, gh = rd(), rd(), rd(), rd()
    packing = [rd() for _ in range(16)]
    rs(); rd(); white = rd()
    return w, h, gw, gh, packing, white

BEGIN = "BlockDataBeginChunk".encode("utf-16-be")
END = "BlockDataEndChunk".encode("utf-16-be")
STATUS = "BlockStatus".encode("utf-16-be")
CHECK = "BlockCheckSum".encode("utf-16-be")

def parse_blocks(d):
    ii, blocks = 0, []
    while ii < len(d):
        if d[ii:ii + 4 + len(STATUS)] == b"\0\0\0\x0b" + STATUS:
            cnt = be(d, ii + 30)
            ii += cnt * 4 + 12 + len(STATUS) + 4
        elif d[ii:ii + 4 + len(CHECK)] == b"\0\0\0\x0d" + CHECK:
            ii += 4 + len(CHECK) + 12 + len(blocks) * 4
        elif d[ii + 8:ii + 8 + len(BEGIN)] == BEGIN:
            size = be(d, ii)
            blk = d[ii + 8 + len(BEGIN):ii + size - (4 + len(END))]
            blocks.append(bytes(blk[28:]) if be(blk, 16) else None)
            ii += size
        else:
            raise ValueError(f"unknown block at {ii}: {bytes(d[ii:ii+40])!r}")
    return blocks

def decode_image(attr, blockdata):
    from PIL import Image
    w, h, gw, gh, packing, white = parse_attribute(attr)
    blocks = parse_blocks(blockdata)
    rgba = (packing[1], packing[2]) == (1, 4)
    img = Image.new("RGBA" if rgba else "L", (w, h), (255, 255, 255, 255) if (rgba and white) else (0, 0, 0, 0) if rgba else (255 if white else 0))
    k = 256 * 256
    for i in range(gh):
        for j in range(gw):
            b = blocks[i * gw + j] if i * gw + j < len(blocks) else None
            if not b:
                continue
            px = zlib.decompress(b)
            if rgba:
                a = Image.frombuffer("L", (256, 256), px[:k], "raw")
                bgrx = Image.frombuffer("RGBA", (256, 256), px[k:5 * k], "raw")
                bb, gg, rr, _ = bgrx.split()
                tile = Image.merge("RGBA", (rr, gg, bb, a))
            else:
                tile = Image.frombuffer("L", (256, 256), px[:k], "raw")
            img.paste(tile, (256 * j, 256 * i))
    return img, (w, h, gw, gh, packing[:4], white, len(blocks))

# ------------------------------------------------------------------ 主流程

def layers_in_sut(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT OriginalPath, FileData FROM MaterialFile").fetchall()
    except sqlite3.OperationalError:
        rows = []
    con.close()
    for opath, blob in rows:
        with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
            for m in tf.getmembers():
                if m.name.startswith("data/") and m.name.endswith(".layer"):
                    yield opath, m.name, tf.extractfile(m).read()

def summarize(v):
    if isinstance(v, bytes):
        return f"<blob {len(v)} {v[:24].hex()}>"
    if isinstance(v, str) and len(v) > 80:
        return v[:80] + "…"
    return v

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    verbose = "--verbose" in sys.argv
    base = 2
    if "--page-base" in sys.argv:
        base = int(sys.argv[sys.argv.index("--page-base") + 1]); args.remove(str(base))
    src, out = args[0], args[1]
    os.makedirs(out, exist_ok=True)
    stem = os.path.splitext(os.path.basename(src))[0]
    for mi, (opath, member, data) in enumerate(layers_in_sut(src)):
        print(f"== {member}  ({len(data)} bytes)  {opath}")
        chunks = c2f_chunks(data)
        for off, flag, pl in chunks:
            print(f"   chunk @{off} flag {flag.hex()} payload {len(pl)}")
        plain = b"".join(pl for _, flag, pl in chunks if flag == b"\0\0")
        pages = Pages(plain, base)
        print(f"   plain pages: {pages.count} (numbered from {base}), page types:",
              " ".join(f"{pages.base+i}:{pages.get(pages.base+i)[0]:02x}" for i in range(pages.count)))
        schema = find_schema(pages)
        print("   tables:", {k: v[0] for k, v in schema.items()})
        tables = {}
        for name, (root, sql) in schema.items():
            cols = columns_of(sql) if sql else []
            rows = list(walk_table(pages, root))
            tables[name] = (cols, rows)
            if verbose or name in ("Canvas", "Layer", "Offscreen", "Mipmap", "MipmapInfo", "CanvasPreview"):
                print(f"   [{name}] root {root}, {len(rows)} rows, cols {cols}")
                for rowid, vals, ok in rows[:6]:
                    vals = list(vals or [])
                    if vals and vals[0] is None: vals[0] = rowid      # INTEGER PRIMARY KEY 存在 rowid 里
                    pairs = list(zip(cols, vals))
                    print(f"     row {rowid} complete={ok}: " + ", ".join(f"{c}={summarize(v)}" for c, v in pairs))
        if "Offscreen" in tables:
            cols, rows = tables["Offscreen"]
            ci = {c: i for i, c in enumerate(cols)}
            for rowid, vals, ok in rows:
                if not vals:
                    continue
                vals = list(vals)
                if vals[0] is None: vals[0] = rowid
                rec = dict(zip(cols, vals))
                attr, bd = rec.get("Attribute"), rec.get("BlockData")
                if not isinstance(attr, bytes) or not isinstance(bd, bytes):
                    print(f"   Offscreen {rowid}: Attribute/BlockData not inline blobs: {summarize(attr)} {summarize(bd)}")
                    continue
                try:
                    img, info = decode_image(attr, bd)
                    fn = os.path.join(out, f"{stem}_m{mi}_offscreen{rowid}_{img.width}x{img.height}.png")
                    img.save(fn)
                    print(f"   Offscreen {rowid}: {info} -> {fn}")
                except Exception as e:
                    print(f"   Offscreen {rowid}: decode failed: {e!r}; BlockData head {bd[:80].hex()}")
        if "CanvasPreview" in tables:
            cols, rows = tables["CanvasPreview"]
            for rowid, vals, ok in rows:
                for v in vals or []:
                    if isinstance(v, bytes) and v[:4] == b"\x89PNG":
                        fn = os.path.join(out, f"{stem}_m{mi}_preview{rowid}.png")
                        open(fn, "wb").write(v); print(f"   CanvasPreview {rowid} -> {fn}")

if __name__ == "__main__":
    main()
