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
- `Variant.DualPatternImageArray`：双重笔刷的笔尖（`UseDualBrush` 与 `DualUsePatternImage` 都为 1 时有效）

这些 BLOB 以 4 个大端 int32 开头（如 `[8, 1, 288, 132]`），后接 UTF-16LE 路径，如 `.:59:36:c32767fd54-...:data:material_0.layer`，与 `MaterialFile.OriginalPath` 对应。

### C2F 容器（.layer）

```
89 43 32 46 0d 0a 1a 0a      "\x89C2F\r\n\x1a\n"
00 00 00 00 "HEAD" 281b6691
重复：[u32 LE 长度] "dATA" [负载] [4 字节，推断为 CRC]
00 00 00 00 "TAIL" e959a24a
```

- 第一个 dATA 块（标志 `01 00`）加密，对应数据库最前面 5120 字节。
- 后续块（标志 `00 00`）是明文 SQLite 页，从数据库偏移 5120 开始。页大小因文件而异（样本中见过 1024 和 4096）：
  明文前补 `5120 % P` 字节即可按页对齐，第一页页号为 `5120 // P + 1`。`c2f.py` 对每种页大小数一数像 b-tree 页的数量，按可信度依次尝试。
- 表与 .clip 相同：Canvas、Layer、Offscreen、Mipmap、MipmapInfo、CanvasPreview。表定义（sqlite_master）可能整页落在加密区，
  因此 `c2f.py` 不依赖表定义，逐个扫描叶子页里的记录，找同时带 Attribute 和 BlockData 的行。
- Offscreen.Attribute：大端 int，"Parameter" 头后依次是 宽、高、分块列数、分块行数、16 个 packing 值；BlockData 是
  `BlockDataBeginChunk` 分块流，每块 256×256，zlib 压缩。packing (1,4) 为 RGBA（先 alpha 平面，后 BGRX），否则为单通道灰度。
- 一个文件里有多张图：空白图、mipmap 缩小图和原图（`Layer.ResizableOriginalMipmap` 指向的那张）。取有内容的最大一张即原图。
- 墨量：灰度图数值越大越浓，直接作为掩码；RGBA 图墨量 = alpha × (1 − 亮度)。

实测（2026-12-08，6 个样本 11 个笔尖全部取出）：TREE moss 原图 1696×3199（缩略图 159×300），油彩 1000×1000，
铅笔 原画 367×368；小笔尖（W39 网点 5×5、ぐりぐり系列）与缩略图同尺寸。与缩略图缩放后对比，相关系数 0.94–1.00。

### Effector（压感等控制）

`*Effector` 列是大端 int32 数组。依据 22 个样本 + CSP 自带 854 个工具设置的统计，并对照 CSP「控制源设置」弹窗确认。

| 下标 | 含义 |
| --- | --- |
| [0] | 头部字节数：48 / 44 / 40（旧版本少末尾字段） |
| [1] | 界面上可勾选的输入（常见 240 = 16+32+64+128；混色类 496 多一个 256，从未被勾选） |
| [2] | 已勾选的输入：16 笔压、32 倾斜、64 速度、128 随机（与弹窗从上到下的顺序一致） |
| [3] | 笔压最小值（%） |
| [4] | 倾斜最小值（%） |
| [5] | 速度最小值（%） |
| [6] | 随机最小值（%）；色相/饱和度/明度默认 128 且 [6] = -100 |
| [8] [9] [11] | 笔压 / 倾斜 / 速度曲线的字节数（44 = 默认两点直线） |
| [10] | 倾斜最大值（%，可超过 100） |

曲线按 笔压 → 倾斜 → 速度 的顺序接在头部后面，每条为 12 字节头、点数、16，再接 (x, y) double 点对。

转换：PS 每项只能选一种控制，笔压优先，其次倾斜（钢笔斜度）；随机 → 抖动 = 100 − 随机最小值；速度无对应，丢弃。

### 旋转（方向）

`BrushRotationEffector`（喷枪用 `BrushRotationEffectorInSpray`，双重笔刷 `DualRotationEffector`）是整数，对应 CSP「方向 控制源设置」：
上面四选一（无 / 压感笔方向 / 笔轴旋转 / 线的方向），下面单独的「随机」勾选框。

- 16 压感笔方向 → PS 钢笔斜度；32 笔轴旋转 → PS 旋转（bVTy 8）；64 线的方向 → PS 方向（bVTy 6）；128 随机 → 角度抖动（`BrushRotationRandomScale`）。
- 低位 1、2 不影响选项（图形工具多为 1，普通笔刷多为 3）。
- 喷枪粒子方向还出现过 256、512，选项更多，尚未确认。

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
- `bVTy`：0 关，1 渐隐，2 钢笔压力，3 钢笔斜度，4 光笔轮，5 初始方向，6 方向，8 旋转；7、9–15 无效（PS 2027 显示为「关」）。已用 tools/bvty_test.py 在 PS 2027 实测。Krita 映射表里的「5 旋转、7 方向」不对。数位板不支持某种输入时，PS 会在该控制前显示 ⚠。
- 纹理：`useTexture`、`TxtC`（每笔尖）、`interpretation`、`textureBlendMode`、`textureDepth`、`minimumDepth`、`textureDepthDynamics`、`Txtr`（`Ptrn`：`Nm `、`Idnt` = patt 的 UUID）、`textureScale`、`InvT`、`textureBrightness`、`textureContrast`
- 纹理明暗：CSP 纸张纹理深色处着色，PS 纹理（正片叠底）白色处着色。写入图案时取 (255 − 亮度) × alpha，`InvT` 直接对应 `TextureReverseDensity`。已在 PS 2027 用网点笔刷验证。
- `Cnt ` 为 double 类型

### dualBrush：双重画笔

`dualBrush` 为 Objc，10 个键：`useDualBrush`、`Flip`、`Brsh`（sampledBrush 或 computedBrush）、`BlnM`（enum BlnM）、
`useScatter`、`Spcn`、`Cnt`（doub）、`bothAxes`、`countDynamics`、`scatterDynamics`。

CSP 映射：DualSize → 直径，DualHardness → 硬度，DualRotation → 角度，DualThickness → 圆度，DualInterval → 间距，
DualUseSpray / DualSpraySize / DualSprayDensity → 散布 / 散布比例 / 数量。双重笔尖没有角度抖动，`DualRotationEffector` 的随机旋转无法保留。

`DualBrushCompositeMode` 就是 CSP「应用方法」下拉菜单的顺序（从 0 起）。已用 T4/T6 魔法（8）和 W18 抽纹（11）核对。
PS 双重画笔只有 8 种模式，其余取最接近的：

| 值 | CSP | PS |
| --- | --- | --- |
| 0 | 正常 | 正片叠底 ≈ |
| 1 | 正片叠底 | 正片叠底 `Mltp` |
| 2 | 线性减淡（发光） | 颜色减淡 ≈ |
| 3 | 减去 | 线性加深 ≈ |
| 4 | 变暗 | 变暗 `Drkn` |
| 5 | 变亮 | 叠加 ≈ |
| 6 | 滤色 | 颜色减淡 ≈ |
| 7 | 叠加 | 叠加 `Ovrl` |
| 8 | 颜色减淡 | 颜色减淡 `CDdg` |
| 9 | 颜色加深 | 颜色加深 `CBrn` |
| 10 | 线性加深 | 线性加深 `linearBurn` |
| 11 | 实色混合 | 实色混合 `hardMix` |
| 12 | 线性高度 | 线性高度 `linearHeight` |
