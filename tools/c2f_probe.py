import sqlite3, sys, tarfile, io, struct, zlib, math, collections

def entropy(b):
    if not b: return 0.0
    c = collections.Counter(b); n = len(b)
    return -sum(v / n * math.log2(v / n) for v in c.values())

def tryz(b):
    res = []
    for wb in (15, -15, 31):
        try:
            d = zlib.decompressobj(wb).decompress(b)
            res.append("wbits=%d -> %d bytes head=%s" % (wb, len(d), d[:16].hex()))
        except Exception as e:
            res.append("wbits=%d fail(%s)" % (wb, str(e)[:40]))
    return res

con = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True)
for op, blob in con.execute("SELECT OriginalPath, FileData FROM MaterialFile"):
    if "material_0.layer" not in op: continue
    tf = tarfile.open(fileobj=io.BytesIO(blob))
    for m in tf.getmembers():
        if not m.name.endswith((".layer", ".zip")): continue
        d = tf.extractfile(m).read()
        print("==", m.name, len(d), "bytes; sig=%s" % d[:8].hex(), "entropy(all)=%.3f" % entropy(d))
        pos = 8
        print("  bytes 8..48:", d[8:48].hex())
        # Layout guess A: [u32 ?][tag4][u32 len?]... walk: at pos expect 4 bytes then tag
        n = 0
        p = 12  # 'HEAD' at 12
        while p + 8 <= len(d) and n < 20:
            tag = d[p:p + 4]
            ln_be = struct.unpack(">I", d[p + 4:p + 8])[0]
            ln_le = struct.unpack("<I", d[p + 4:p + 8])[0]
            print("  @%d tag=%r lenBE=%d lenLE=%d" % (p, tag, ln_be, ln_le))
            ln = ln_le if p + 8 + ln_le <= len(d) and tag.isalpha() else (ln_be if p + 8 + ln_be <= len(d) else None)
            if ln is None or not tag.isalpha():
                print("   stop: not a plausible tag/len"); break
            payload = d[p + 8:p + 8 + ln]
            print("   payload %d bytes entropy=%.3f head=%s" % (len(payload), entropy(payload), payload[:24].hex()))
            for off in (0, 2, 4):
                print("   zlib off+%d:" % off, tryz(payload[off:]))
            p += 8 + ln; n += 1
        if m.name.endswith(".layer"):
            # brute: try zlib at every offset in the first 4 KB
            hits = []
            for off in range(0, min(4096, len(d))):
                if d[off] in (0x78,) or True:
                    try:
                        out = zlib.decompressobj(-15).decompress(d[off:off + 65536])
                        if len(out) > 64: hits.append((off, len(out)))
                    except Exception:
                        pass
            print("  raw-deflate hits in first 4KB (off, outlen>64):", hits[:20])
