"""
C2F 容器（.sut 素材里的 data/*.layer）解析：跳过加密头，直接读明文 SQLite 页，解出全分辨率图像。

实测（用户样本，2026-12-08）：
- C2F = "\\x89C2F\\r\\n\\x1a\\n" + HEAD + 多个 dATA 块 + TAIL；块长为小端 u32，块尾 4 字节（推断为 CRC）。
- 第一块（flag 01 00）加密，对应数据库前 5120 字节；其余块（flag 00 00）是明文，从数据库偏移 5120 起。
- 页大小因文件而异（见过 1024 和 4096）。明文前补 5120 % P 字节即可按页对齐，起始页号 = 5120 // P + 1。
- 图像在某个表（Offscreen）的一行里：Attribute（"Parameter" 头，宽高和 256x256 分块网格）+ BlockData
  （同 .clip 的分块流，zlib）。表定义可能落在加密区，所以这里不依赖 schema，逐页扫描找这种行。
- 同一个文件里有多张图（mipmap、空白预览）；取有内容的最大一张就是原图。
"""
import io, os, re, sqlite3, struct, sys, tarfile, zlib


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
    def __init__(self, blob, base, size):
        self.blob, self.base, self.size = blob, base, size
        self.count = len(blob) // size
    def get(self, n):
        i = n - self.base
        if i < 0 or i >= self.count:
            return None
        return self.blob[i * self.size:(i + 1) * self.size]

def cell_payload(pages, page, p, total):
    """按 SQLite 规则取出 payload（含溢出页）。"""
    U = pages.size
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


# ------------------------------------------------------------------ 页大小检测 + 不依赖 schema 的图像扫描

ENC_BYTES = 5120
PAGE_SIZES = (1024, 2048, 4096, 8192)

def _page_ok(page, size):
    kind = page[0]
    if kind not in (0x02, 0x05, 0x0A, 0x0D):
        return False
    ncell = struct.unpack(">H", page[3:5])[0]
    start = struct.unpack(">H", page[5:7])[0] or 65536
    hdr = 12 if kind in (2, 5) else 8
    if hdr + 2 * ncell > size or start > size or (ncell and start < hdr + 2 * ncell):
        return False
    for i in range(ncell):
        cp = struct.unpack(">H", page[hdr + 2 * i:hdr + 2 * i + 2])[0]
        if cp < start or cp >= size:
            return False
    return True

def page_layouts(chunks):
    """按可信度从高到低给出 [(score, Pages)]：每种页大小补齐后数像 b-tree 页的数量。"""
    plain = b"".join(pl for _, flag, pl in chunks if flag == b"\0\0")
    out = []
    for size in PAGE_SIZES:
        pad = ENC_BYTES % size
        pages = Pages(b"\0" * pad + plain, ENC_BYTES // size + 1, size)
        score = sum(_page_ok(pages.get(pages.base + i), size) for i in range(1, pages.count))
        out.append((score, size, pages))
    out.sort(key=lambda t: (-t[0], -t[1]))
    return [(s, p) for s, _, p in out]

def _leaf_records(pages):
    for i in range(pages.count):
        page = pages.get(pages.base + i)
        if page[0] != 0x0D or not _page_ok(page, pages.size):
            continue
        ncell = struct.unpack(">H", page[3:5])[0]
        for c in range(ncell):
            try:
                cp = struct.unpack(">H", page[8 + 2 * c:10 + 2 * c])[0]
                total, p = varint(page, cp)
                rowid, p = varint(page, p)
                payload, ok = cell_payload(pages, page, p, total)
                if ok:
                    yield rowid, decode_record(payload)
            except Exception:
                continue

def _is_attribute(b):
    try:
        parse_attribute(b)
        return True
    except Exception:
        return False

def images_in_layer(data):
    """解出 .layer 里的所有分块图像，返回 [PIL.Image]（不含解码失败的）。"""
    chunks = c2f_chunks(data)
    for score, pages in page_layouts(chunks):
        imgs = []
        for rowid, vals in _leaf_records(pages):
            blobs = [v for v in vals if isinstance(v, bytes)]
            attr = next((b for b in blobs if _is_attribute(b)), None)
            bd = next((b for b in blobs if BEGIN in b[:64]), None)
            if attr is None or bd is None:
                continue
            try:
                imgs.append(decode_image(attr, bd)[0])
            except Exception:
                continue
        if imgs:
            return imgs
    return []

def ink(img):
    """图像 → 墨量（0..255，越大越浓）。L：值即墨量；RGBA：alpha × (1 − 亮度)。"""
    import numpy as np
    if img.mode == "L":
        return np.asarray(img, dtype=np.uint8)
    a = np.asarray(img.convert("RGBA"), dtype=np.float32)
    lum = a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114
    return np.clip((255.0 - lum) * a[..., 3] / 255.0 + 0.5, 0, 255).astype(np.uint8)

def full_res_mask(data):
    """从 .layer 取原图墨量；有内容的图里取面积最大的。取不到返回 None。"""
    best = None
    for img in images_in_layer(data):
        m = ink(img)
        if m.max() == 0:
            continue
        if best is None or m.size > best.size:
            best = m
    return best
