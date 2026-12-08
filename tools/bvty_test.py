#!/usr/bin/env python3
"""
生成一个测试 ABR：若干支扁圆笔，角度控制 bVTy 依次取值，用来在 Photoshop 里确认每个值对应的选项。

用法: python tools/bvty_test.py <out.abr> [起始值 结束值]（默认 1 7）
实测（PS 2027）：5 = 初始方向，6 = 方向，8 = 旋转，7 和 9–15 = 关（无效值）。
在 PS「画笔设置 → 形状动态 → 角度抖动 → 控制」里看每支笔显示的是哪一项。
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import sut2abr

if len(sys.argv) < 2:
    print(__doc__); sys.exit()
brushes = []
lo, hi = (int(sys.argv[2]), int(sys.argv[3])) if len(sys.argv) > 3 else (1, 7)
for n in range(lo, hi + 1):
    p = sut2abr.map_params({"BrushSize": 40.0, "BrushThickness": 25, "BrushInterval": 10})
    p["angle_control"] = n
    brushes.append((f"角度控制 bVTy={n}", None, p))
sut2abr.write_abr(brushes, sys.argv[1])
print("写入", sys.argv[1])
