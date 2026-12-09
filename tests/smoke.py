#!/usr/bin/env python3
"""冒烟测试：生成合成笔刷，用 <命令> 转换，检查 ABR 能解析、原图笔尖/纹理/双重笔尖都写入。

用法: python tests/smoke.py [命令 ...]      默认用 python sut2abr.py
"""
import os, shutil, subprocess, sys, tempfile
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import make_sample

cmd = [os.path.abspath(sys.argv[1])] + sys.argv[2:] if len(sys.argv) > 1 else [sys.executable, os.path.join(here, "..", "sut2abr.py")]
d = tempfile.mkdtemp()
sut = os.path.join(d, "测试笔刷.sut")
make_sample.main(sut)
r = subprocess.run(cmd + [sut], input=b"\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
out = r.stdout.decode("utf-8", "replace")
print(out)
abr = os.path.join(d, "测试笔刷.abr")
assert r.returncode == 0, "退出码 %d" % r.returncode
assert os.path.exists(abr), "没有生成 .abr"
data = open(abr, "rb").read()
assert data[:4] == b"\0\x06\0\x02", data[:4]
for key in (b"samp", b"patt", b"desc", b"dualBrush", b"useTexture"):
    assert key in data, key
assert "原图 581x281" in out, "笔尖没有用原图"
assert "纹理原图 128x128" in out and "双重笔尖原图" in out
v = subprocess.run([sys.executable, os.path.join(here, "..", "tools", "abrverify.py"), abr], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
print(v.stdout.decode("utf-8", "replace"))
assert v.returncode == 0 and b"not found in patt: 0" in v.stdout
shutil.rmtree(d)
print("OK")
