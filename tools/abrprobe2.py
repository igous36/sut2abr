# usage: python tools/abrprobe2.py <file.abr>  -> sections, patt pattern list, textured computed/sampled preset dumps,
#        angle-control (bVTy) statistics, and Txtr id -> pattern resolution. Used as reference reader for Photoshop's own ABRs.
import sys, struct
def HX(x): return ' '.join('%02x' % c for c in x)  # py3.7: bytes.hex(sep) unsupported
b = open(sys.argv[1], 'rb').read()
print('version', struct.unpack('>HH', b[:4]))
secs = {}
o = 4
while o + 12 <= len(b):
    tag, sub, ln = struct.unpack('>4s4sI', b[o:o+12]); print(' section', sub, ln); secs[sub] = (o+12, ln); o += 12 + ln + (-ln % 4)
if b'patt' in secs and secs[b'patt'][1] > 0:
    s, ln = secs[b'patt']
    print('patt first 160 bytes:', HX(b[s:s+160]))
    plen = struct.unpack('>I', b[s:s+4])[0]; p = s+4
    ver, mode, h, w = struct.unpack('>IIHH', b[p:p+12]); p += 12
    n = struct.unpack('>I', b[p:p+4])[0]; name = b[p+4:p+4+2*n].decode('utf-16-be'); p += 4+2*n
    idl = b[p]; pid = b[p+1:p+1+idl]; p += 1+idl
    print('pattern0 len', plen, 'ver', ver, 'mode', mode, 'h', h, 'w', w, 'name', repr(name), 'id', pid)
    print('after id 80 bytes:', HX(b[p:p+80]))
if b'desc' not in secs: sys.exit()
s, ln = secs[b'desc']; p = s
def u4():
    global p; v = struct.unpack('>I', b[p:p+4])[0]; p += 4; return v
def key():
    global p; n = u4()
    if n == 0: k = b[p:p+4].decode('latin1'); p += 4; return "c:"+k
    k = b[p:p+n].decode('latin1'); p += n; return "s:"+k
def ustr():
    global p; n = u4(); x = b[p:p+2*n].decode('utf-16-be', 'replace'); p += 2*n; return x
def val(ind, out):
    global p
    t = b[p:p+4].decode('latin1'); p += 4
    if t == 'Objc':
        nm = ustr(); cls = key(); n = u4(); out.append(f"{ind}Objc class={cls} n={n}")
        for _ in range(n):
            k = key(); out.append(f"{ind} {k}:"); val(ind+'  ', out)
    elif t == 'VlLs':
        n = u4(); out.append(f"{ind}VlLs n={n}")
        for _ in range(n): val(ind+'  ', out)
    elif t == 'TEXT': out.append(f"{ind}TEXT {ustr()!r}")
    elif t == 'UntF': u = b[p:p+4].decode(); v = struct.unpack('>d', b[p+4:p+12])[0]; p += 12; out.append(f"{ind}UntF {u} {v}")
    elif t == 'bool': out.append(f"{ind}bool {b[p]}"); p += 1
    elif t == 'long': out.append(f"{ind}long {struct.unpack('>i', b[p:p+4])[0]}"); p += 4
    elif t == 'doub': out.append(f"{ind}doub {struct.unpack('>d', b[p:p+8])[0]}"); p += 8
    elif t == 'enum': a = key(); c = key(); out.append(f"{ind}enum {a} {c}")
    elif t == 'tdta': n = u4(); out.append(f"{ind}tdta {n} bytes"); p += n
    else: raise Exception('type '+t+' at '+hex(p))
print('desc header', HX(b[p:p+18]))
ver = u4(); ustr(); key(); n = u4(); k = key(); assert b[p:p+4] == b'VlLs'; p += 4; cnt = u4()
print('presets', cnt)
import re, collections
texts = []
for i in range(cnt):
    out = []; val('', out); texts.append('\n'.join(out))
def tipcls(t): return re.search(r'c:Brsh:\n\s+Objc class=(\S+)', t).group(1)
tex = [(i, t) for i, t in enumerate(texts) if re.search(r's:useTexture:\n\s+bool 1', t)]
print('textured presets:', len(tex), 'by tip class:', collections.Counter(tipcls(t) for _, t in tex))
for want in ('s:computedBrush', 's:sampledBrush'):
    for i, t in tex:
        if tipcls(t) == want:
            print('--- textured preset #%d (%s)' % (i, want)); print(t); break
ad = collections.Counter()
for i, t in enumerate(texts):
    m = re.search(r's:angleDynamics:\n\s+Objc class=c:brVr n=\d+\n\s+c:bVTy:\n\s+long (-?\d+)', t)
    if m: ad[int(m.group(1))] += 1
print('angleDynamics bVTy counts:', dict(ad))
for code in sorted(ad):
    if code:
        i, t = next((i, t) for i, t in enumerate(texts) if re.search(r's:angleDynamics:\n\s+Objc class=c:brVr n=\d+\n\s+c:bVTy:\n\s+long %d\n' % code, t))
        nm = re.search(r"c:Nm  :\n\s+TEXT '([^']*)", t).group(1)
        blk = t[t.index('s:angleDynamics:'):].split('\n')[:10]
        print('  bVTy=%d example #%d %r:' % (code, i, nm)); print('   ' + '\n   '.join(blk))
ids = collections.Counter(re.findall(r"c:Txtr:\n\s+Objc class=c:Ptrn n=2\n\s+c:Nm  :\n\s+TEXT '[^']*'\n\s+c:Idnt:\n\s+TEXT '([^'\\]*)", '\n'.join(texts)))
s0, ln = secs[b'patt']; q = s0; pats = []
while q + 4 <= s0 + ln:
    plen = struct.unpack('>I', b[q:q+4])[0]
    if plen == 0: break
    r = q + 4
    ver, mode, h, w = struct.unpack('>IIHH', b[r:r+12]); r += 12
    n = struct.unpack('>I', b[r:r+4])[0]; name = b[r+4:r+4+2*n].decode('utf-16-be').rstrip('\x00'); r += 4 + 2*n
    idl = b[r]; pid = b[r+1:r+1+idl].decode('latin1'); r += 1 + idl
    pal = ''
    if mode == 2: pal = ' +palette768'; r += 768
    vm = struct.unpack('>II', b[r:r+8]); rect = struct.unpack('>IIII', b[r+8:r+24]); nch = struct.unpack('>I', b[r+24:r+28])[0]
    pats.append(pid)
    print('pattern @%d len=%d ver=%d mode=%d h=%d w=%d name=%r id=%s%s | VMAL ver=%d len=%d rect=%s channels=%d | used by %d presets' % (q - s0, plen, ver, mode, h, w, name, pid, pal, vm[0], vm[1], rect, nch, ids.get(pid, 0)))
    q += 4 + plen + (-plen % 4)
print('patterns:', len(pats), ' Txtr ids referenced:', len(ids), ' unresolved:', [k for k in ids if k not in pats])