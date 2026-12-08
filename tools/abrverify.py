"""Verify an ABR written by sut2abr: sections, patt patterns (decoded pixels), and that every
texture reference (Txtr/Idnt) resolves to a pattern. Usage: python tools/abrverify.py <file.abr>"""
import sys, struct, re, os
if len(sys.argv) < 2:
    print(__doc__); sys.exit(1)
sys.argv = [sys.argv[0], sys.argv[1], "0"]
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "abrprobe2.py"), encoding="utf-8").read()
# reuse the descriptor parser from abrprobe2 up to (not including) its report part
head = src[:src.index("import re, collections")]
exec(compile(head.replace("print(", "(lambda *a, **k: None)("), "abrprobe2_head", "exec"))
texts = []
for i in range(cnt):
    out = []; val('', out); texts.append('\n'.join(out))
print("file", sys.argv[1], "size", len(b), "version", struct.unpack('>HH', b[:4]))
print("sections", {k.decode(): v[1] for k, v in secs.items()}, "presets", cnt, "desc parsed to", p - secs[b'desc'][0], "of", secs[b'desc'][1])
# patt walk + decode ch0 pixels
pats = {}
s0, ln = secs[b'patt']; q = s0
while q + 4 <= s0 + ln:
    plen = struct.unpack('>I', b[q:q+4])[0]
    if plen == 0: break
    r = q + 4
    ver, mode, h, w = struct.unpack('>IIHH', b[r:r+12]); r += 12
    n = struct.unpack('>I', b[r:r+4])[0]; name = b[r+4:r+4+2*n].decode('utf-16-be').rstrip('\x00'); r += 4 + 2*n
    idl = b[r]; pid = b[r+1:r+1+idl].decode('latin1'); r += 1 + idl
    vver, vlen = struct.unpack('>II', b[r:r+8]); nch = struct.unpack('>I', b[r+24:r+28])[0]
    c = r + 28
    written, clen = struct.unpack('>II', b[c:c+8])
    comp = b[c+30]; data = b[c+31:c+8+clen]
    if comp == 0:
        px = data
    else:
        rl = struct.unpack('>%dH' % h, data[:2*h]); d = data[2*h:]; px = bytearray(); o2 = 0
        for L_ in rl:
            row = d[o2:o2+L_]; o2 += L_; i = 0
            while i < len(row):
                c0 = row[i]
                if c0 < 128: px += row[i+1:i+2+c0]; i += 2 + c0
                elif c0 > 128: px += bytes([row[i+1]]) * (257 - c0); i += 2
                else: i += 1
    # check end of VMAL
    c2 = c + 8 + clen; rest = [struct.unpack('>I', b[c2+4*j:c2+4*j+4])[0] for j in range(25)]
    ok_end = (c2 + 100 - q == 4 + plen) and not any(rest)
    pats[pid] = name
    print("pattern %r id=%s mode=%d %dx%d VMAL ver=%d nch=%d ch0 comp=%d pixels=%d (expect %d) min=%d max=%d mean=%.1f layout_ok=%s" % (
        name, pid, mode, w, h, vver, nch, comp, len(px), w*h, min(px), max(px), sum(px)/len(px), ok_end))
    q += 4 + plen + (-plen % 4)
# samp count
s0, ln = secs[b'samp']; q = s0; ns = 0
while q + 4 <= s0 + ln:
    sl = struct.unpack('>I', b[q:q+4])[0]
    if sl == 0: break
    ns += 1; q += 4 + sl + (-sl % 4)
print("samples", ns)
ids_bad = 0
for t in texts:
    nm = re.search(r"c:Nm  :\n\s+TEXT '([^']*)", t).group(1)
    tex = re.search(r"c:Idnt:\n\s+TEXT '([^'\\]*)", t)
    ad = re.search(r"s:angleDynamics:\n\s+Objc class=c:brVr n=\d+\n\s+c:bVTy:\n\s+long (-?\d+)\n\s+c:fStp:\n\s+long \d+\n\s+s:jitter:\n\s+UntF #Prc (\S+)", t)
    sp = re.search(r"c:Brsh:\n\s+Objc class=(\S+) n=\d+(?:\n.*?)*?c:Spcn:\n\s+UntF #Prc (\S+)", t)
    ang = re.search(r"c:Angl:\n\s+UntF #Ang (\S+)", t)
    useT = re.search(r"s:useTexture:\n\s+bool (\d)", t).group(1)
    inv = re.search(r"c:InvT:\n\s+bool (\d)", t)
    line = "  %-28s tip=%s Spcn=%s Angl=%s angleDyn bVTy=%s jitter=%s useTexture=%s" % (nm.rstrip('\\x00'), sp.group(1), sp.group(2), ang.group(1), ad.group(1), ad.group(2), useT)
    if tex:
        ok = tex.group(1) in pats; ids_bad += (not ok)
        line += " Txtr=%s match=%s InvT=%s" % (tex.group(1)[:8], ok, inv.group(1))
        for kname in ("TxtC", "s:textureDepth", "s:textureScale", "s:textureBlendMode"):
            m = re.search(r"%s:\n\s+(.+)" % re.escape(kname if ":" in kname else "c:" + kname), t)
            line += " %s=%s" % (kname.split(":")[-1], m.group(1).strip() if m else "?")
    print(line)
print("Txtr ids not found in patt:", ids_bad)
