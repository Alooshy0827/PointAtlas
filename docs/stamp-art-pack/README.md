# 指间万象 · 36 枚印章美术包

- 生成日期：2026-12-13
- 内容：动物、植物、太空、建筑、自然、生活 6 个主题 × 6 枚，共 36 枚
- 成品：`assets/stamps/<id>.png`，256×256、P 模式 12 色、无 alpha、纸底 `#FCF8EE`
- 总览：`contact-sheet.png`（6×6，按主题分行）
- 记录：`reports/generation-records.json`、`reports/生成记录.md`
- 验证：`reports/validation-report.json`
- 2026-12-14 更新：其中 18 枚已替换为写实照片印章，见第 8 节

## 1. 与花时记同一套风格化管线

花时记 72 张花图（24 张花信 + 48 张专注花）的公开艺术包在制作前已核对，未改动原包。其 `stylize7.ps1` 的核心步骤已逐行移植为 Python：

1. 按主体中心方形裁切；
2. 缩到 96×96，再回扩到 256×256（BICUBIC）；
3. 转 HSL，按 0.38 / 0.56 / 0.75 阈值压成四级明暗，并叠加径向压暗；
4. 最亮级与纸色 `#FCF8EE` 按 45:55 混合；
5. 叠加 45° / 6px 斜线网屏；
6. 输出 12 色 P 模式 PNG。

关键差异只有一处：花时记原管线是「暗背景→纸、亮主体→墨」的反相印法，因此明亮背景的物件照先做抠图、置纯黑底并做主体亮度归一化（γ 0.45–1.8），再进入同一管线；黑底最终映射为纸色。

复刻校验：在花时记 `hx01` / `hx12` 两张原图上，索引一致率 95.3% / 94.1%，12 项调色板全部吻合，网屏 FFT 为 45.0° / 6.03px。

## 2. 主题配色

每个主题只启用一条主题 HSL ramp，低彩度像素仍走中性四色；背景 ramp 保留在 12 色表中不使用，避免背景色相污染主体。

| 主题 | hue | sat | 说明 |
| --- | --- | --- | --- |
| 动物 animal | 30 ± 15 | 0.45 | 琥珀、赭石 |
| 植物 plant | 85 ± 15 | 0.40 | 黄绿、叶绿 |
| 太空 space | 220 ± 15 | 0.35 | 灰蓝、靛青 |
| 建筑 build | 18 ± 15 | 0.42 | 砖红、熟褐 |
| 自然 nature | 190 ± 15 | 0.38 | 青蓝、水色 |
| 生活 life | 350 ± 15 | 0.50 | 胭脂、莓红 |

太空五条（北斗七星、日食、月相、流星、银河）全部浅底处理，纸色占比 0.76–0.96。

## 3. 生成方式与来源

| 方式 | 数量 | 说明 |
| --- | --- | --- |
| AI 生成 | 13 | Pollinations image API；11 枚 `turbo` 批量生成，2 枚（蜜蜂、沙漏）为试产阶段 `sana` 生成。提示词均为通用物件描述，不含项目私有内容。 |
| NASA 公有领域照片 | 2 | 月相（NASA SVS / Ernie Wright）、日食（NASA / Aubrey Gemignani，NHQ201708210100）。 |
| 程序化绘制 | 21 | PIL 绘制，纯黑底源图；无外部素材。 |

逐枚的作者、许可、许可链接、原图链接、修改说明与源文件 SHA-256 见 `reports/生成记录.md` 和 `reports/generation-records.json`。

NASA 素材按 [NASA Images and Media Usage Guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/) 使用；NASA 不背书本衍生作品。AI 生成图不涉及第三方图库作者；商用条款以生成服务方条款为准。

## 4. 验证结论

`reports/validation-report.json` 对 36 个文件逐项检查，结果：

- `expected = 36`，`found = 36`，`all_ok = true`，`failures = []`；
- 尺寸 256×256、P 模式、无 alpha、调色板 12 色；
- 纸色 `#FCF8EE` 精确存在于每个调色板；
- 纸色占比 0.5401–0.9673；
- 45.0° / 6.03px 期望频点能量比 9.9–215.7（阈值 ≥ 8）；
- 每个文件主题四级或中性四级齐全，实际使用索引 ≥ 5。

说明：对星点、雪花等稀疏图形，整幅 FFT 的最大峰可能落在图形排布频率上，因此验证以 45°/6px 期望频点的局部能量比为准；该比值在全部 36 枚上均显著高于阈值。

## 5. 文件清单

```txt
stamp-art-pack/
├── README.md
├── contact-sheet.png
├── assets/stamps/           36 枚成品 PNG
├── reports/
│   ├── generation-records.json
│   ├── 生成记录.md
│   └── validation-report.json
├── pipeline/                可复现管线脚本与计划
└── sources/                 实际使用的源图与元数据
    ├── raw/                 AI 原始输出、NASA 原图
    ├── crops/               方裁/处理后的输入板
    ├── drawn/               21 张程序化绘制源图
    └── meta.json
```

`pipeline/` 内主要脚本：

| 文件 | 用途 |
| --- | --- |
| `stylize7.py` | 花时记 stylize7 的 Python 移植（四级、纸色混合、斜线网屏） |
| `make_stamps.py` | 源图 → 抠图/归一化/置黑底 → stylize7 → 成品 |
| `select_sources.py` | 选定源图并写入 plan/meta |
| `draw_icons.py` | 21 个程序化图标（19 枚用于最终 36 枚，另有银杏、荷叶两枚备选未采用） |
| `make_big_dipper.py` / `make_meteor.py` | 北斗、流星源图 |
| `batch_fetch.py` / `fetch_source.py` / `reroll_batch.py` | AI 源图抓取与重试 |
| `validate_stamps.py` / `validate_all.py` | 单枚与全量验证 |
| `make_contact_sheet.py` / `make_records.py` / `make_source_sheet.py` | 总览图、记录、源图 QC 图 |
| `plan.json` / `rerolls.json` | 36 条任务配置与重试配置 |
| `build_pack.py` | 组装本包与 zip |

## 6. 复现

依赖：Python 3.12、Pillow、NumPy、rembg（`isnet-general-use`）、onnxruntime。

```bash
python3 pipeline/draw_icons.py
python3 pipeline/make_big_dipper.py
python3 pipeline/make_meteor.py
python3 pipeline/make_stamps.py
python3 pipeline/validate_all.py
python3 pipeline/make_contact_sheet.py
python3 pipeline/make_records.py
python3 pipeline/build_pack.py
```

重新抓取 AI 源图需要可访问 Pollinations；服务限流时 `reroll_batch.py` 会按配置重试。已提供的 `sources/` 足以在离线状态下重跑 `make_stamps.py` 得到同一批成品（rembg 模型需在本机可用）。

## 7. 已知限制

- 36 枚为统一风格化小图，不追求写实细节；个别 AI 源图（如琥珀）未呈现提示词中的昆虫内含物，但轮廓与主题可辨。
- 程序化绘制图标为几何化表意，复杂结构（斗拱、屋脊兽）做了概括处理。
- 网屏线纹在纯色实心区靠色阶交替形成，属于该管线本身的印刷质感；不是渐变，也没有照片细节残留。
- 未使用文字、边框、投影或渐变；题注与 id 仅存在于 `contact-sheet.png` 与记录中，不进入单枚 PNG。

## 8. 写实照片印章（2026-12-14 替换 18 枚）

以下 18 枚已从原管线成品替换为「写实照片 + 印章化处理」：北斗七星、土星、银河、彩虹、钟乳石、火山、年轮、松果、鲸、蝉蜕、日晷、赵州桥、榫卯、马头墙、指南针、邮票、温度计、算盘。其余 18 枚仍是原管线成品。

- 成品仍在 `pointatlas-home/src/assets/stamps/<id>.png`，256×256、P 模式、**8 色**（七级主题色阶 + 纸色）、无 alpha、纸底 `#FCF8EE`；尺寸与纸底与原成品一致，只是调色板由 12 色减为 8 色。
- 主题色阶取自被替换的原印章调色板，因此与同主题的其余印章同色系。
- 处理方式与原管线的差别：不做 96×96 降采样，全分辨率保留细节；色阶由 4 级增为 7 级；斜线网屏只作用于中间调，纸白底保持干净。
- 管线：`pipeline/make_photo_stamps.py`，配置 `pipeline/photo-jobs.json`、`pipeline/theme-colors.json`。源图在 `sources/photo/`（按 `space/`、`commons/`、`commons2/` 分层，34MB），在 `pipeline/` 下执行 `python make_photo_stamps.py` 即可离线复现；已核对产出与交付的 18 枚字节级一致。
- 逐枚的作者、许可、来源页、裁切框、修改说明与源文件 SHA-256：`reports/写实照片印章-来源与许可.md`、`.json`。其中 10 枚为 CC BY-SA，衍生作品须相同方式共享。
- 被替换的原 18 枚备份在 `previous-stamps/`。
- 已知限制：彩虹为单色弧线、火山为锥体加地面、北斗为 7 个星点，单色下辨识度弱于同批其他印章。

