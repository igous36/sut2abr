#!/usr/bin/env python3
"""
调试用：列出 .sut 里每个 C2F 容器的块、页、表，并把所有分块图像存成 PNG。

用法:
  python c2f_extract.py <file.sut> <out_dir> [--page-size N] [--verbose]
"""
import io, os, sqlite3, sys, tarfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from c2f import *   # noqa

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
    if len([a for a in sys.argv[1:] if not a.startswith("--")]) < 2 or "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__); return
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    verbose = "--verbose" in sys.argv
    force = None
    if "--page-size" in sys.argv:
        force = int(sys.argv[sys.argv.index("--page-size") + 1]); args.remove(str(force))
    src, out = args[0], args[1]
    os.makedirs(out, exist_ok=True)
    stem = os.path.splitext(os.path.basename(src))[0]
    for mi, (opath, member, data) in enumerate(layers_in_sut(src)):
        print(f"== {member}  ({len(data)} bytes)  {opath}")
        chunks = c2f_chunks(data)
        for off, flag, pl in chunks:
            print(f"   chunk @{off} flag {flag.hex()} payload {len(pl)}")
        layouts = page_layouts(chunks)
        print("   page-size scores:", [(p.size, s) for s, p in layouts])
        pages = next(p for s, p in layouts if force in (None, p.size))
        print(f"   page size {pages.size}, plain pages: {pages.count} (numbered from {pages.base}), page types:",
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
        m = full_res_mask(data)
        if m is not None:
            from PIL import Image
            fn = os.path.join(out, f"{stem}_m{mi}_mask_{m.shape[1]}x{m.shape[0]}.png")
            Image.fromarray(255 - m).save(fn)
            print(f"   full-res mask (schema-free scan) {m.shape[1]}x{m.shape[0]} -> {fn}")
        else:
            print("   full-res mask: not found")

if __name__ == "__main__":
    main()
