<div align="center">

<img src="docs/logo.svg" alt="sut2abr" width="128" height="128" />

# sut2abr（CSP 笔刷 SUT 转 ABR）

**免费开源的 sut 转 abr 工具，把 Clip Studio Paint（CSP / 优动漫）笔刷（`.sut` / `.sutg` 笔刷组）转换为 Photoshop（PS）笔刷（`.abr`）。**<br/>
Free open-source sut / sutg to abr converter · Windows 拖拽批量转换 / macOS & Linux CLI

[![release](https://img.shields.io/github/v/release/igous36/sut2abr?label=release&style=flat-square&color=blue)](../../releases)
[![downloads](https://img.shields.io/github/downloads/igous36/sut2abr/total?label=downloads&style=flat-square&color=informational)](../../releases)
[![python](https://img.shields.io/badge/Python-3.7%2B-brightgreen?style=flat-square)](requirements.txt)
[![platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-008080?style=flat-square)](#如何使用)
[![license](https://img.shields.io/badge/License-GPL--3.0-green?style=flat-square)](LICENSE)

[快速使用](#如何使用) · [转换原理](#转换原理) · [转换对照](#转换内容) · [命令行用法](#用法命令行) · [常见问题](#常见问题)

<br/>

<img src="docs/demo-sutg.webp" alt="拖放 .sutg 笔刷组转换为 .abr 演示" width="760" />

<sub>演示：将 `.sutg` 笔刷组拖放到 `sut2abr.exe` 图标上，一键转换为包含全部笔刷的 `.abr` 文件</sub>

</div>

## 如何使用

在 [Releases](../../releases) 下载对应平台的文件：

| 平台 | 文件 |
| --- | --- |
| Windows | `sut2abr.exe` |
| macOS（Apple 芯片） | `sut2abr-macos-arm64.tar.gz` |
| macOS（Intel） | `sut2abr-macos-x64.tar.gz` |
| Linux | `sut2abr-linux-x64.tar.gz` |

**Windows**：把 `.sut` / `.sutg` 文件或装有笔刷的文件夹**直接拖放到 `sut2abr.exe` 图标上**即可。

**macOS / Linux**：解压后在终端运行：

```bash
./sut2abr 笔刷.sut          # 也支持 .sutg 笔刷组、多个文件或文件夹
```

> [!TIP]
> - 传入单个 `.sut` 会生成同名 `.abr`；传入 **`.sutg` 笔刷组**会按 CSP 面板顺序将整组笔刷打包为一个同名 `.abr`；传入**文件夹**时，文件夹里的全部 `.sut` / `.sutg` 会自动合并为一个 `文件夹名.abr`。
> - 转换完成后，在 Photoshop「画笔」面板右上角菜单选择 **导入画笔…** 即可载入。

> [!NOTE]
> **macOS 首次运行提示**：如遇系统安全拦截，请先在终端执行一次：
> ```bash
> xattr -d com.apple.quarantine sut2abr
> ```

## 转换原理

```mermaid
flowchart LR
    A["CSP 笔刷 (.sut / .sutg)<br/>SQLite 数据库 + C2F 容器"] --> B["提取笔尖与纸张纹理<br/>全分辨率原图 / 备用缩略图"]
    B --> C["参数映射<br/>尺寸 · 笔压 · 散布 · 双重画笔"]
    C --> D["Photoshop 笔刷 (.abr)<br/>采样笔尖 + 图案纹理写入"]
```

## 转换内容

| CSP | Photoshop | 说明 |
| --- | --- | --- |
| 笔尖图像 | 采样笔尖 | 采样原图 / 缩略图|
| 无图像的圆形笔 | 计算型圆笔刷 | 直径、硬度、间距 |
| 多笔尖 | 多支画笔 | PS 只能容纳单支笔尖，当笔刷为多笔尖时会拆分成多支笔刷 |
| 笔刷尺寸、间隔、角度、厚度 | 直径、间距、角度、圆度 | |
| 尺寸 / 不透明度 / 流量的笔压 | 形状动态、传递（钢笔压力） | 含尺寸最小值 |
| 随机旋转 | 角度抖动 | |
| 喷枪 | 散布 + 数量 | 近似 |
| 笔尖颜色变化 | 颜色动态 | 近似 |
| 纸张纹理 | 纹理（图案写入 ABR） | 深度、缩放、每笔尖应用、反转、亮度、对比度 |
| 双重笔刷 | 双重画笔 | 笔尖、尺寸、间距、散布、数量、翻转、应用方法（CSP 含 PS 不支持的方法，即取近似） |
| 带状（Ribbon） | 角度（方向）+ 首尾相接间距 | 近似 |

> [!WARNING]
> 不进行转换的内容：混色、水彩边缘、颜色延伸、入笔/出笔、手抖修正、不透明度数值与合成模式。

## 用法（命令行）

<details>
<summary>点击展开 Python 源码运行与完整 CLI 参数</summary>

```bash
pip install -r requirements.txt          # Pillow、numpy；Python 3.7+

python sut2abr.py <file.sut|file.sutg|dir> ...                 # 拖放模式，同上
python sut2abr.py convert  <file.sut|file.sutg|dir> <out.abr>  # 转换
python sut2abr.py extract  <file.sut|file.sutg|dir> <out_dir>  # 导出笔尖、纸张纹理 PNG 和参数 JSON
python sut2abr.py inspect  <file.sut|file.sutg>                # 查看表结构、原始参数和映射结果
```

- `convert` 额外参数 `--tex-variants`：带纸张纹理的笔刷会再输出一支「纹理反相」的版本，用于对照纹理的明暗方向。
- `--thumb`：强制使用 300px 缩略图。
- 自行打包：`scripts\build_exe.bat`（Windows），或参考 `.github/workflows/build.yml`。

</details>

## 常见问题

<details>
<summary>为什么个别笔刷转换后笔尖清晰度变低了？</summary>

笔尖图原图需要从 C2F 容器的明文页中解析，个别加密或特殊结构的素材提取不到原图时会退而使用 300px 缩略图（命令行输出会标明来源）。详见 [docs/FORMAT.md](docs/FORMAT.md)。

</details>

<details>
<summary>双重画笔的随机旋转为什么没有保留？</summary>

Photoshop 的双重画笔模块本身不提供角度抖动参数，因此 CSP 双重笔尖的随机旋转无法直接映射。

</details>

<details>
<summary>项目文件结构</summary>

- `sut2abr.py`：读取、参数映射、ABR 写入
- `c2f.py`：解析 C2F 容器，取出全分辨率笔尖和纹理
- `scripts/build_exe.bat`：打包 Windows exe
- `docs/FORMAT.md`：`.sut` 与 `.abr` 的格式笔记

</details>

## 致谢与声明

诚挚感谢以下开发者及其项目：

`.sut` 解析思路参考 [chsh2/import_paint_brush](https://github.com/chsh2/import_paint_brush)（GPL-3.0）与 [Loperamide/CSPExtract](https://github.com/Loperamide/CSPExtract)；ABR 结构参考 [jlai/brush-viewer](https://github.com/jlai/brush-viewer) 与 Krita 的 ABR 读取代码。

> [!IMPORTANT]
> 仓库不包含任何 `.sut` / `.abr` 笔刷文件，笔刷版权归原作者所有。请仅转换你有权使用的笔刷，转换付费笔刷仅供个人自用。

## 许可证

本项目基于 **GNU General Public License v3.0** 发布，详见 [LICENSE](LICENSE)。
