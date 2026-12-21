<div align="center">

<img src="docs/logo.svg" alt="sut2abr" width="128" height="128" />

# sut2abr（CSP 笔刷 SUT 转 ABR）

**免费开源的 sut 转 abr 工具，把 Clip Studio Paint（CSP / 优动漫）笔刷（.sut）转换为 Photoshop（PS）笔刷（.abr）。**<br/>
Free open-source sut to abr converter · Windows 拖拽批量转换 / macOS & Linux CLI

[![release](https://img.shields.io/github/v/release/igous36/sut2abr?label=release&style=flat-square&color=blue)](../../releases)
[![python](https://img.shields.io/badge/Python-3.7%2B-brightgreen?style=flat-square)](requirements.txt)
[![platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-008080?style=flat-square)](#如何使用)
[![license](https://img.shields.io/badge/License-GPL--3.0-green?style=flat-square)](LICENSE)

</div>

## 如何使用

在 [Releases](../../releases) 下载对应平台的文件。

| 平台 | 文件 |
| --- | --- |
| Windows | `sut2abr.exe` |
| macOS（Apple 芯片） | `sut2abr-macos-arm64.tar.gz` |
| macOS（Intel） | `sut2abr-macos-x64.tar.gz` |
| Linux | `sut2abr-linux-x64.tar.gz` |

**Windows**：把 .sut 文件或装有 .sut 的文件夹**拖放到 `sut2abr.exe` 图标上**即可。

**macOS / Linux**：解压后在终端运行：

```
./sut2abr 笔刷.sut          # 也可以传多个文件或文件夹
```

macOS 首次运行会被系统拦截，需要先执行一次 `xattr -d com.apple.quarantine sut2abr`。

- 每个 .sut 会生成一个同名 .abr；传入文件夹时，文件夹里的全部笔刷会合并为一个「文件夹名.abr」。
- 在 Photoshop「画笔」面板菜单里选「导入画笔」载入。

自行打包：`scripts\build_exe.bat`（Windows），或参考 `.github/workflows/build.yml`。

## 用法（命令行）

```
pip install -r requirements.txt          # Pillow、numpy；Python 3.7+

python sut2abr.py <file.sut | 文件夹> ...                  # 拖放模式，同上
python sut2abr.py convert  <file.sut | 文件夹> <out.abr>   # 转换
python sut2abr.py extract  <file.sut | 文件夹> <out_dir>   # 导出笔尖、纸张纹理 PNG 和参数 JSON
python sut2abr.py inspect  <file.sut>                      # 查看表结构、原始参数和映射结果
```

`convert` 额外参数 `--tex-variants`：带纸张纹理的笔刷会再输出一支「纹理反相」的版本，用于对照纹理的明暗方向。

## 转换内容

| CSP | Photoshop | 说明 |
| --- | --- | --- |
| 笔尖图像 | 采样笔尖 | 采样原图 |
| 无图像的圆形笔 | 计算型圆笔刷 | 直径、硬度、间距 |
| 多笔尖 | 多支画笔 | PS 只能容纳单支笔尖，当笔刷为多笔尖时会拆分成多只笔刷 |
| 笔刷尺寸、间隔、角度、厚度 | 直径、间距、角度、圆度 | |
| 尺寸 / 不透明度 / 流量的笔压 | 形状动态、传递（钢笔压力） | 含尺寸最小值 |
| 随机旋转 | 角度抖动 | |
| 喷枪 | 散布 + 数量 | 近似 |
| 笔尖颜色变化 | 颜色动态 | 近似 |
| 纸张纹理 | 纹理（图案写入 ABR） | 深度、缩放、每笔尖应用、反转、亮度、对比度 |
| 双重笔刷 | 双重画笔 | 笔尖、尺寸、间距、散布、数量、翻转、应用方法（CSP 含 PS 不支持的方法，即取近似） |
| 带状（Ribbon） | 角度（方向）+ 首尾相接间距 | 近似 |

不进行转换的内容：混色、水彩边缘、颜色延伸、入笔/出笔、手抖修正、不透明度数值与合成模式。

## 已知限制

- 笔尖图原图需要从 C2F 容器的明文页中解析，个别素材提取不到原图时会退而使用 300px 缩略图，此时命令行会标明来源。`--thumb` 可强制使用缩略图。详见 [docs/FORMAT.md](docs/FORMAT.md)。
- 双重画笔没有角度抖动，CSP 双重笔尖的随机旋转无法保留。

## 文件

- `sut2abr.py`：读取、参数映射、ABR 写入
- `c2f.py`：解析 C2F 容器，取出全分辨率笔尖和纹理
- `scripts/build_exe.bat`：打包 Windows exe
- `docs/FORMAT.md`：.sut 与 .abr 的格式笔记

仓库不包含任何 .sut / .abr 笔刷文件，笔刷版权归原作者所有。

## 致谢

诚挚感谢以下开发者及其项目。

.sut 解析思路参考 [chsh2/import_paint_brush](https://github.com/chsh2/import_paint_brush)（GPL-3.0）与 [Loperamide/CSPExtract](https://github.com/Loperamide/CSPExtract)；ABR 结构参考 [jlai/brush-viewer](https://github.com/jlai/brush-viewer) 与 Krita 的 ABR 读取代码。

请仅转换你有权使用的笔刷。转换付费笔刷仅供个人自用。

## 许可证

本项目基于 **GNU General Public License v3.0** 发布，详见 [LICENSE](LICENSE)。
