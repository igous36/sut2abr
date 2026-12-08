# 用法: python tools/abrprobe.py <file.abr> [n]
# 打印 ABR 的区块、patt 第一个图案的头部、描述符头，以及前 n 个带纹理预设的原始键值（调试/对照用）
import sys, struct
def HX(x): return ' '.join('%02x' % c for c in x)   # Python 3.7 兼容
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
shown = 0
for i in range(cnt):
    out = []; val('', out)
    txt = '\n'.join(out)
    if 'useTexture:\n  bool 1' in txt.replace('\n   ', '\n  ') or ('s:useTexture:' in txt and txt.split('s:useTexture:')[1].split('\n')[1].strip() == 'bool 1'):
        print(f'--- textured preset #{i}'); print(txt); shown += 1
        if shown >= int(sys.argv[2] if len(sys.argv) > 2 else 1): break
if not shown: print('no textured preset')
