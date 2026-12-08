# sut2abr

[![license](https://img.shields.io/badge/license-GPL--3.0-green)](LICENSE)
[![python](https://img.shields.io/badge/python-3.7%2B-blue)](requirements.txt)
[![release](https://img.shields.io/badge/release-v0.1.0-orange)](../../releases)
[![platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)](#用法)

**SUT 转 ABR：把 Clip Studio Paint 笔刷（.sut）转换为 Photoshop 笔刷（.abr）。**
**Convert Clip Studio Paint brushes (.sut) to Photoshop brushes (.abr).**

本地运行，不上传任何文件。生成的 ABR 为 v6.2 格式，Photoshop、Krita、GIMP 均可读取。

> 状态：原型。已用 22 支真实 CSP 笔刷测试，Photoshop 2027 可正常导入。

## 下载即用（Windows）

在 [Releases](../../releases) 下载 `sut2abr.exe`，不需要安装 Python。

把 .sut 文件（可一次多选）或装有 .sut 的文件夹**拖到 `sut2abr.exe` 图标上**即可：

- 每个 .sut 生成一个同名 .abr；拖入文件夹时，文件夹里的全部笔刷合成一个「文件夹名.abr」。
- .abr 放在原文件旁边，重名时自动加 (2)、(3)，不会覆盖已有文件；原 .sut 不会被改动。
- 在 Photoshop「画笔」面板菜单里选「导入画笔」载入。

自行打包：`scripts\build_exe.bat`（PyInstaller，输出 `dist\sut2abr.exe`）。

## 用法（命令行）

```
pip install -r requirements.txt          # Pillow、numpy；Python 3.7+

python sut2abr.py <file.sut | 文件夹> ...                  # 拖放模式，同上
python sut2abr.py convert  <file.sut | 文件夹> <out.abr>   # 转换
python sut2abr.py extract  <file.sut | 文件夹> <out_dir>   # 导出笔尖、纸张纹理 PNG 和参数 JSON
python sut2abr.py inspect  <file.sut>                      # 查看表结构、原始参数和映射结果
```

`convert` 额外参数 `--tex-variants`：带纸张纹理的笔刷会再输出一支「纹理反相」版本，用于对照纹理的明暗方向。默认方向已在 Photoshop 2027 中验证（网点笔刷）。

## 转换内容

| CSP | Photoshop | 说明 |
| --- | --- | --- |
| 笔尖图像 | 采样笔尖 | 从 C2F 容器取原图；取不到时用素材包内的缩略图（最长边约 300px） |
| 无图像的圆形笔 | 计算型圆笔刷 | 直径、硬度、间距 |
| 多笔尖 | 多支画笔 | PS 一个预设只能有一个笔尖，拆分为「名称 1/2/3」 |
| 笔刷尺寸、间隔、角度、厚度 | 直径、间距、角度、圆度 | |
| 尺寸 / 不透明度 / 流量的笔压 | 形状动态、传递（钢笔压力） | 含尺寸最小值；压感曲线形状不保留 |
| 随机旋转 | 角度抖动 | |
| 喷枪 | 散布 + 数量 | 近似 |
| 笔尖颜色变化 | 颜色动态 | 近似 |
| 纸张纹理 | 纹理（图案写入 ABR） | 深度、缩放、每笔尖应用、反转、亮度、对比度 |
| 双重笔刷 | 双重画笔 | 笔尖、尺寸、间距、散布、数量、翻转、应用方法（PS 只有 8 种，其余取最接近的） |
| 带状（Ribbon） | 角度「方向」+ 首尾相接间距 | 近似；ABR 没有沿路径拉伸的功能，转弯处会有接缝 |

不转换：混色、水彩边缘、颜色延伸、入笔/出笔、手抖修正、不透明度数值与合成模式（属于 PS 工具预设）。

## 已知限制

- 笔尖分辨率：原图从 C2F 容器的明文页中解析（容器开头 5120 字节加密，跳过不影响取图）。个别素材取不到原图时退回 300px 缩略图，命令行会标明来源。`--thumb` 可强制使用缩略图。详见 [docs/FORMAT.md](docs/FORMAT.md)。
- 双重画笔没有角度抖动，CSP 双重笔尖的随机旋转无法保留。

## 文件

- `sut2abr.py`：读取、参数映射、ABR 写入
- `c2f.py`：解析 C2F 容器，取出全分辨率笔尖和纹理
- `tools/abrprobe.py`：打印任意 ABR 的区块、图案和描述符，用于对照 Photoshop 原生文件
- `tools/abrprobe2.py`：列出 ABR 中全部图案、带纹理预设和角度控制，并核对纹理引用
- `tools/abrverify.py`：校验 sut2abr 生成的 ABR（图案可解码、纹理 ID 均能对应）
- `tools/scan_sut.py`：批量扫描 .sut 的特征，输出 JSON
- `tools/c2f_probe.py`：查看素材包中 .layer（C2F 容器）的分块结构
- `tools/c2f_extract.py`：列出 C2F 里的页和表，并把所有图像存成 PNG（调试用）
- `docs/FORMAT.md`：.sut 与 ABR 的格式笔记

仓库不包含任何 .sut / .abr 笔刷文件，笔刷版权归原作者所有。

## 致谢

.sut 解析思路参考 [chsh2/import_paint_brush](https://github.com/chsh2/import_paint_brush)（GPL-3.0）与 [Loperamide/CSPExtract](https://github.com/Loperamide/CSPExtract)；ABR 结构参考 [jlai/brush-viewer](https://github.com/jlai/brush-viewer) 与 Krita 的 ABR 读取代码。

请仅转换你有权使用的笔刷。转换付费笔刷仅供个人自用。

## 许可

GPL-3.0
