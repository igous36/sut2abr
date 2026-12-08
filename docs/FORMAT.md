# 格式笔记

依据 2026-12 对 22 支真实 CSP 笔刷（Manager.Version 146）和 Photoshop 2027 自带 ABR 的逆向分析。标注「推断」的条目尚未完全确认。

## .sut

.sut 是 SQLite 数据库，共四张表：

| 表 | 用途 |
| --- | --- |
| Manager | 文件版本（Version=146）、根节点 UUID |
| Node | `NodeName` 笔刷名；`NodeVariantID` 指向当前参数行 |
| Variant | 两行：当前参数行（`VariantID` = `Node.NodeVariantID`）和初始值行（几乎全为 NULL）。200 多列，列名即参数名 |
| MaterialFile | 素材：`OriginalPath`、`FileData`。纯参数笔刷没有这张表 |

### 素材（MaterialFile.FileData）

`FileData` 是 ustar tar 包：

```
catalog.zip
info.zip
data/material_0.layer      原始图像（C2F 容器）
thumbnail/thumbnail.png    缩略图，最长边约 300px，黑色图案 + 透明度
icedata/layerData.xml      systemtag：BrushPattern（笔尖）或 PaperTexture（纸张纹理）
```

同一个 .sut 里可能同时有笔尖和纸张纹理，需按路径区分：

- `Variant.BrushPatternImageArray`：笔尖路径列表（多笔尖时有多个）
- `Variant.TextureImage`：纸张纹理路径
- `Variant.DualPatternImageArray`：双重笔刷的笔尖

这些 BLOB 以 4 个大端 int32 开头（如 `[8, 1, 288, 132]`），后接 UTF-16LE 路径，如 `.:59:36:c32767fd54-...:data:material_0.layer`，与 `MaterialFile.OriginalPath` 对应。

### C2F 容器（.layer）

```
89 43 32 46 0d 0a 1a 0a      "\x89C2F\r\n\x1a\n"
00 00 00 00 "HEAD" 281b6691
重复：[u32 LE 长度] "dATA" [负载] [4 字节，推断为 CRC]
00 00 00 00 "TAIL" e959a24a
```

- 第一个 dATA 块（标志 `01 00`）为加密或混淆数据，推断是 SQLite 第 1 页。
- 后续块（标志 `00 00`）是明文 SQLite 页（每页 4096 字节；样本中 139266 = 2 + 34 × 4096），可见 Canvas、Layer、Offscreen、Mipmap、CanvasPreview 等表。
- 全分辨率笔尖有望通过直接解析这些明文页取得，尚未实现。

### Effector（压感等控制）

`*Effector` 列是大端 int32 数组，48 字节；带压感曲线时为 92 字节，后接曲线点。

| 下标 | 含义 |
| --- | --- |
| [2] | 标志位：16 = 笔压；128 = 随机；64 = 速度或倾斜（推断） |
| [3] | 最小值（%） |

- 常见组合：144 = 笔压 + 随机；208 = 笔压 + 随机 + 64。32 在样本中从未出现。
- 色相/饱和度/明度变化的 Effector 默认就是 128，[6] = -100（范围下限）。
- 92 字节版本在 [12] 之后附带曲线：`12, 2, 16, …, 1.0, 1.0`（double，两点直线）。

### 旋转

`BrushRotationEffector`：3 为默认；+128 = 随机（此时 `BrushRotationRandomScale` 才生效）；+64 = 跟随线条方向（推断）。喷枪模式使用 `*InSpray` 系列列（`BrushRotationEffectorInSpray` 默认 1，129 = 随机）。

### 其他映射用到的列

- 多笔尖顺序：`BrushPatternOrderType` / `OrderType2`（3 = 随机）
- 带状：`BrushRibbon=1`，通常伴随 `BrushVerticalThicknes=1`
- 纸张纹理：`TextureDensity`（深度）、`TextureScale2`（缩放 %）、`TextureForPlot`（每笔尖应用）、`TextureReverseDensity`（反转）、`TextureBrightness`、`TextureContrast`
- 颜色变化：`BrushChangePatternColor` + `BrushHueChange` / `BrushSaturationChange` / `BrushValueChange`
- 尺寸单位：`BrushSizeUnit`（样本中均为 0 = 像素）

### 喷枪

`BrushUseSpray=1` 时，`BrushSize` 是粒子大小，`BrushSpraySize` 是喷洒范围。

## ABR

写入 v6.2（`00 06 00 02`）。Photoshop 2027 自身保存为 v10.2（多一个 `phry` 画笔组段），但仍可读取 v6.2。

文件由三个 `8BIM` 区块组成：4 字节标签 + 4 字节子标签 + u32 长度，每块按 4 字节对齐。

### samp：笔尖采样

```
u32 长度
u8 36 + 36 字符 UUID           Krita 按固定偏移读取，必须是 36 字符
u16 1, u16 0
VMAL: u32 3, u32 长度, rect(t,l,b,r), u32 56
  56+2 个通道项，只有第 55 号写入：
  u32 1, u32 长度, u32 8, rect, u16 8, u8 压缩(0 原始/1 PackBits), 数据
```

像素值 255 = 完全着色。必须是 56 个通道，Krita 读取时固定跳过 264 字节。

### patt：纹理图案

```
u32 长度
u32 1, u32 mode(1 灰度/3 RGB/2 索引色，索引色在 UUID 后多 768 字节调色板), u16 h, u16 w
Unicode 名称, u8 36 + UUID
VMAL: u32 3, u32 长度, rect, u32 24, 26 个通道项，灰度只写 ch0
```

与 .pat 文件中的单个图案相同，只是多了开头的长度和结尾的对齐。.pat 文件头为 `"8BPT"`、u16 1、u32 图案数。

### desc：画笔预设

动作描述符（版本 16），根下 `Brsh` 列表，每项为 `brushPreset` 对象。关键点：

- 笔尖：`sampledBrush`（`sampledData` = samp 的 UUID）或 `computedBrush`
- 动态项 `brVr`：`bVTy` 控制、`fStp`、`jitter`、`Mnm `
- `bVTy`：0 关，1 渐隐，2 钢笔压力，3 钢笔斜度，5 初始方向，6 方向（依据 PS 自带笔刷名称推断）
- 纹理：`useTexture`、`TxtC`（每笔尖）、`interpretation`、`textureBlendMode`、`textureDepth`、`minimumDepth`、`textureDepthDynamics`、`Txtr`（`Ptrn`：`Nm `、`Idnt` = patt 的 UUID）、`textureScale`、`InvT`、`textureBrightness`、`textureContrast`
- 纹理明暗：CSP 纸张纹理深色处着色，PS 纹理（正片叠底）白色处着色。写入图案时取 (255 − 亮度) × alpha，`InvT` 直接对应 `TextureReverseDensity`。已在 PS 2027 用网点笔刷验证。
- `Cnt ` 为 double 类型
