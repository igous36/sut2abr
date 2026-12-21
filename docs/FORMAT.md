# 格式笔记

整数均为大端，另有说明的除外。

## .sut

SQLite 数据库，共四张表：

| 表 | 内容 |
| --- | --- |
| Manager | 文件版本 |
| Node | `NodeName` 笔刷名；`NodeVariantID` 指向当前参数行 |
| Variant | 参数行（`VariantID` = `Node.NodeVariantID`），列名即参数名 |
| MaterialFile | `OriginalPath`、`FileData`；纯参数笔刷没有这张表 |

### 素材

`FileData` 为 tar 包，关键文件如下：

```
data/material_0.layer      原图（C2F 容器）
thumbnail/thumbnail.png    缩略图，最长边约 300px
```

素材路径存在 Variant 的 BLOB 里：16 字节头 + UTF-16LE 路径，与 `MaterialFile.OriginalPath` 对应。

| 列 | 内容 |
| --- | --- |
| `BrushPatternImageArray` | 笔尖（可多个） |
| `TextureImage` | 纸张纹理 |
| `DualPatternImageArray` | 双重笔尖（`UseDualBrush`、`DualUsePatternImage` 都为 1 时） |

### C2F 容器（.layer）

```
"\x89C2F\r\n\x1a\n"
00000000 "HEAD" 281b6691
[u32 LE 长度] "dATA" [u16 标志 + 数据] [4 字节]    重复
00000000 "TAIL" e959a24a
```

- 标志 `01 00` 的块加密，对应数据库前 5120 字节；其余块是明文 SQLite 页，从偏移 5120 开始。
- 页大小 P 不固定（1024、4096 …）：明文前补 `5120 % P` 字节对齐，首页页号 `5120 // P + 1`。
- 表定义可能在加密区，所以不依赖表定义：扫描叶子页，找同时含 Attribute 和 BlockData 的行（Offscreen）。
- Attribute：`"Parameter"` 后依次是宽、高、分块列数、分块行数、16 个 packing 值。packing[1..2] = (1, 4) 为 RGBA，否则为灰度。
- BlockData：`BlockDataBeginChunk` 分块流，每块 256×256，zlib 压缩。RGBA 块为 alpha 平面 + BGRX。
- 一个文件有多张图（空白图、mipmap、原图），取有内容的最大一张。
- 墨量：灰度图的值即墨量；RGBA 为 alpha × (1 − 亮度)。

### Effector

`*Effector` 列是 int32 数组：

| 下标 | 含义 |
| --- | --- |
| [0] | 头部字节数（48 / 44 / 40） |
| [1] | 可勾选的输入 |
| [2] | 已勾选的输入：16 笔压、32 倾斜、64 速度、128 随机 |
| [3] [4] [5] [6] | 笔压 / 倾斜 / 速度 / 随机 的最小值（%） |
| [8] [9] [11] | 笔压 / 倾斜 / 速度 曲线的字节数 |
| [10] | 倾斜最大值（%） |

曲线依次接在头部后面：12 字节头、点数、16，然后是 (x, y) double 点对。

### 方向

`BrushRotationEffector`（喷枪 `…InSpray`，双重 `DualRotationEffector`）是整数：16 压感笔方向、32 笔轴旋转、64 线的方向（三选一），128 随机（幅度 `BrushRotationRandomScale`）。低位 1、2 无关；喷枪粒子方向的 256、512 未确认。

### 其他列

- 喷枪：`BrushUseSpray`；`BrushSize` 为粒子大小，`BrushSpraySize` 为喷洒范围，`BrushSprayDensity` 为密度
- 带状：`BrushRibbon`
- 纹理：`TextureDensity`、`TextureScale2`、`TextureForPlot`、`TextureReverseDensity`、`TextureBrightness`、`TextureContrast`
- 颜色变化：`BrushChangePatternColor`、`BrushHueChange`、`BrushSaturationChange`、`BrushValueChange`
- 双重笔刷：`DualSize`、`DualHardness`、`DualRotation`、`DualThickness`、`DualInterval`、`DualUseSpray`、`DualSpraySize`、`DualSprayDensity`、`DualBrushCompositeMode`

`DualBrushCompositeMode` 是 CSP「应用方法」菜单的序号：0 正常、1 正片叠底、2 线性减淡（发光）、3 减去、4 变暗、5 变亮、6 滤色、7 叠加、8 颜色减淡、9 颜色加深、10 线性加深、11 实色混合、12 线性高度。

## ABR v6.2

文件头 `00 06 00 02`，后接三个区块：`"8BIM"` + 4 字节子标签 + u32 长度，按 4 字节对齐。

### samp：笔尖

```
u32 长度
u8 36 + 36 字符 UUID
u16 1, u16 0
VMAL: u32 3, u32 长度, rect(t,l,b,r), u32 56
  58 个通道项，只写第 55 号：
  u32 1, u32 长度, u32 8, rect, u16 8, u8 压缩(0 原始 / 1 PackBits), 数据
```

像素 255 = 完全着色。UUID 必须 36 字符、通道数必须 56，否则 Krita 会读取位置错误。

### patt：图案

```
u32 长度
u32 1, u32 模式(1 灰度), u16 h, u16 w
Unicode 名称, u8 36 + UUID
VMAL: u32 3, u32 长度, rect, u32 24, 26 个通道项，灰度只写 ch0
```

### desc：画笔预设

动作描述符（版本 16），根下 `Brsh` 列表，每项一个 `brushPreset`。

- 笔尖：`sampledBrush`（`sampledData` = samp 的 UUID）或 `computedBrush`。
- 动态 `brVr`：`bVTy`、`fStp`、`jitter`、`Mnm `。
- `bVTy`：0 关、1 渐隐、2 钢笔压力、3 钢笔斜度、4 光笔轮、5 初始方向、6 方向、8 旋转（7 无效）。
- 纹理：`Txtr` 为 `Ptrn`（`Nm `、`Idnt` = patt 的 UUID）。图案写 CSP 纹理的墨量，`InvT` = `TextureReverseDensity`。
- 双重画笔 `dualBrush`：`useDualBrush`、`Flip`、`Brsh`、`BlnM`、`useScatter`、`Spcn`、`Cnt `、`bothAxes`、`countDynamics`、`scatterDynamics`。
- `BlnM` 只有 8 种：`Mltp`、`Drkn`、`Ovrl`、`CDdg`、`CBrn`、`linearBurn`、`hardMix`、`linearHeight`。
- `Cnt ` 为 double。

## 映射取舍

- PS 每项只能选择一种控制：笔压优先，其次倾斜；速度丢弃。
- CSP 随机 → PS 抖动 = 100 − 随机最小值。
- 方向：压感笔方向 → 钢笔斜度，笔轴旋转 → 旋转，线的方向 → 方向。
- 带状：近似为「方向」+ 笔尖转 90° + 间距 95%。
- 多笔尖拆成多支画笔。
- 双重笔刷模式中 PS 没有的则取近似：正常 → 正片叠底，发光、滤色 → 颜色减淡，减去 → 线性加深，变亮 → 叠加。
