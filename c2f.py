# C2F container parser for .sut layers

import io, struct, zlib


def c2f_chunks(data):
    if data[:8] != b"\x89C2F\r\n\x1a\n":
        raise ValueError("无效的 C2F 文件头")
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
        p += 8 + ln + 4
    return out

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
    U = pages.size
    X = U - 35
    if total <= X:
        return page[p:p + total], p + total <= len(page)
    M = ((U - 12) * 32 // 255) - 23
    K = M + ((total - M) % (U - 4))
    local = K if K <= X else M
    data = bytearray(page[p:p + local])
    nxt = struct.unpack(">I", page[p + local:p + local + 4])[0]
    seen = set()
    while len(data) < total and nxt:
        if nxt in seen:
            return bytes(data), False
        seen.add(nxt)
        op = pages.get(nxt)
        if op is None:
            break
        nxt = struct.unpack(">I", op[:4])[0]
        data += op[4:4 + min(U - 4, total - len(data))]
    return bytes(data), len(data) == total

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

def be(b, i): return int.from_bytes(b[i:i + 4], "big")

def parse_attribute(a):
    f = io.BytesIO(a)
    def rd():
        return struct.unpack(">I", f.read(4))[0]
    def rs():
        n = rd(); return f.read(2 * n).decode("utf-16-be")
    f.seek(16)
    if rs() != "Parameter":
        raise ValueError("缺少图层参数")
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
            # The size includes both markers. A zero length would stall the cursor.
            if size < 8 + len(BEGIN) + 20 + 4 + len(END) or ii + size > len(d):
                raise ValueError(f"invalid block size {size} at {ii}")
            blk = d[ii + 8 + len(BEGIN):ii + size - (4 + len(END))]
            blocks.append(bytes(blk[28:]) if be(blk, 16) else None)
            ii += size
        else:
            raise ValueError(f"unknown block at {ii}: {bytes(d[ii:ii+40])!r}")
    return blocks

TILE = 256
TILE_PIXELS = TILE * TILE

def decode_tile(compressed, rgba):
    from PIL import Image
    # A tile needs one alpha plane and an optional BGRX plane.
    required = TILE_PIXELS * (5 if rgba else 1)
    pixels = zlib.decompressobj().decompress(compressed, required)
    if len(pixels) != required:
        raise ValueError("图块数据不完整")
    alpha = Image.frombytes("L", (TILE, TILE), pixels[:TILE_PIXELS])
    if not rgba:
        return alpha
    blue, green, red, _ = Image.frombytes("RGBA", (TILE, TILE), pixels[TILE_PIXELS:]).split()
    return Image.merge("RGBA", (red, green, blue, alpha))

def decode_image(attr, blockdata):
    from PIL import Image
    w, h, gw, gh, packing, white = parse_attribute(attr)
    if min(w, h, gw, gh) <= 0 or (Image.MAX_IMAGE_PIXELS and w * h > Image.MAX_IMAGE_PIXELS):
        raise ValueError("图层尺寸无效或过大")
    blocks = parse_blocks(blockdata)
    rgba = (packing[1], packing[2]) == (1, 4)
    background = 255 if white else 0
    img = Image.new("RGBA" if rgba else "L", (w, h), (background,) * 4 if rgba else background)
    for index, block in enumerate(blocks):
        row, col = divmod(index, gw)
        if row >= gh or row * TILE >= h:
            break
        if block and col * TILE < w:
            img.paste(decode_tile(block, rgba), (col * TILE, row * TILE))
    return img, (w, h, gw, gh, packing[:4], white, len(blocks))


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
    import numpy as np
    if img.mode == "L":
        return np.asarray(img, dtype=np.uint8)
    a = np.asarray(img.convert("RGBA"), dtype=np.float32)
    lum = a[..., 0] * 0.299 + a[..., 1] * 0.587 + a[..., 2] * 0.114
    return np.clip((255.0 - lum) * a[..., 3] / 255.0 + 0.5, 0, 255).astype(np.uint8)

def full_res_mask(data):
    best = None
    for img in images_in_layer(data):
        m = ink(img)
        if m.max() == 0:
            continue
        if best is None or m.size > best.size:
            best = m
    return best
