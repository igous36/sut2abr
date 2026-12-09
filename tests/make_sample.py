#!/usr/bin/env python3
"""生成一支合成的 .sut 测试笔刷（笔尖、纸张纹理、双重笔尖都放在 C2F 容器里），用于冒烟测试。

用法: python tests/make_sample.py <out.sut>
"""
import io, os, random, sqlite3, struct, sys, tarfile, tempfile, zlib
import numpy as np
from PIL import Image, ImageDraw

def rs(s):
    return struct.pack(">I", len(s)) + s.encode("utf-16-be")

BEGIN, END = rs("BlockDataBeginChunk")[4:], rs("BlockDataEndChunk")[4:]

def attribute(w, h):
    return (struct.pack(">4I", 16, 0, 0, 0) + rs("Parameter") + struct.pack(">4I", w, h, (w + 255) // 256, (h + 255) // 256)
            + struct.pack(">16I", 0, 1, 1, *[0] * 13) + rs("InitColor") + struct.pack(">2I", 0, 0))

def blocks(a):
    h, w = a.shape
    out = b""
    for i in range((h + 255) // 256):
        for j in range((w + 255) // 256):
            t = np.zeros((256, 256), np.uint8)
            sub = a[i * 256:(i + 1) * 256, j * 256:(j + 1) * 256]
            t[:sub.shape[0], :sub.shape[1]] = sub
            z = zlib.compress(t.tobytes())
            blk = struct.pack(">I", 19) + BEGIN + struct.pack(">7I", 0, 0, 0, 0, 1, len(z) + 4, 0) + z + struct.pack(">I", 17) + END
            out += struct.pack(">I", len(blk) + 4) + blk
    return out

def layer(a, page=1024):
    """灰度图 → C2F 容器：SQLite 数据库，前 5120 字节当作加密块，其余为明文页。"""
    fd, fn = tempfile.mkstemp(suffix=".sqlite"); os.close(fd); os.remove(fn)
    c = sqlite3.connect(fn)
    c.execute(f"PRAGMA page_size={page}")
    c.execute("CREATE TABLE Filler(x BLOB)")
    for _ in range(60):
        c.execute("INSERT INTO Filler VALUES(?)", (os.urandom(300),))
    c.execute("CREATE TABLE Offscreen(_PW_ID INTEGER PRIMARY KEY, Attribute BLOB, BlockData BLOB)")
    h, w = a.shape
    c.execute("INSERT INTO Offscreen VALUES(1,?,?)", (attribute(w, h), blocks(np.zeros_like(a))))
    c.execute("INSERT INTO Offscreen VALUES(2,?,?)", (attribute(w, h), blocks(a)))
    c.commit(); c.close()
    db = open(fn, "rb").read(); os.remove(fn)
    chunk = lambda flag, d: struct.pack("<I", len(flag + d)) + b"dATA" + flag + d + b"\0" * 4
    out = b"\x89C2F\r\n\x1a\n" + struct.pack("<I", 0) + b"HEAD" + bytes.fromhex("281b6691")
    out += chunk(b"\x01\x00", bytes(random.randrange(256) for _ in range(5120)) + b"\0" * 8)
    rest = db[5120:]
    for k in range(0, len(rest), page * 4):
        out += chunk(b"\0\0", rest[k:k + page * 4])
    return out + struct.pack("<I", 0) + b"TAIL" + bytes.fromhex("e959a24a")

def material(a, page):
    th = io.BytesIO(); Image.fromarray(255 - a).resize((64, 64)).save(th, "PNG")
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for name, data in (("data/material_0.layer", layer(a, page)), ("thumbnail/thumbnail.png", th.getvalue())):
            ti = tarfile.TarInfo(name); ti.size = len(data); tf.addfile(ti, io.BytesIO(data))
    return b.getvalue()

def ref(path):
    return struct.pack(">4i", 8, 1, 288, 132) + path.encode("utf-16-le") + b"\0\0"

def effector(flags, minimum):
    return struct.pack(">12i", 48, 240, flags, minimum, 100, 0, 0, 0, 44, 0, 500, 0)

def main(out):
    tip = Image.new("L", (600, 300)); ImageDraw.Draw(tip).ellipse((10, 10, 590, 290), fill=220)
    tex = np.asarray(Image.effect_noise((128, 128), 60))
    dual = Image.new("L", (40, 40)); ImageDraw.Draw(dual).rectangle((5, 5, 35, 35), fill=255)
    paths = {"tip": ".:1:1:tip:data:material_0.layer", "tex": ".:1:1:tex:data:material_0.layer", "dual": ".:1:1:dual:data:material_0.layer"}
    if os.path.exists(out):
        os.remove(out)
    c = sqlite3.connect(out)
    c.execute("CREATE TABLE Node(NodeName TEXT, NodeVariantID INT)")
    c.execute("INSERT INTO Node VALUES('测试笔刷', 1)")
    c.execute("CREATE TABLE Variant(_PW_ID INTEGER PRIMARY KEY, VariantID INT, BrushSize REAL, BrushInterval REAL, "
              "BrushUsePatternImage INT, BrushPatternImageArray BLOB, TextureImage BLOB, TextureDensity INT, "
              "BrushSizeEffector BLOB, BrushRotationEffector INT, UseDualBrush INT, DualUsePatternImage INT, "
              "DualPatternImageArray BLOB, DualSize REAL, DualBrushCompositeMode INT)")
    c.execute("INSERT INTO Variant VALUES(1,1,50.0,10.0,1,?,?,80,?,67,1,1,?,20.0,8)",
              (ref(paths["tip"]), ref(paths["tex"]), effector(16 + 128, 30), ref(paths["dual"])))
    c.execute("CREATE TABLE MaterialFile(_PW_ID INTEGER PRIMARY KEY, OriginalPath TEXT, FileData BLOB)")
    for key, img, page in (("tip", np.asarray(tip), 1024), ("tex", tex, 4096), ("dual", np.asarray(dual), 1024)):
        c.execute("INSERT INTO MaterialFile(OriginalPath, FileData) VALUES(?,?)", (paths[key], material(img, page)))
    c.commit(); c.close()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(1)
    main(sys.argv[1])
