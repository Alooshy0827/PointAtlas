# 绘本点选的配对实验

四本未在指间万象历次点选评测中使用过的绘本，每本取三幅插画，每幅选两个不同目标。看图者在模型运行前记录点击点、目标边框和可接受名称。标注由两位助手分别目视制作，未通过真人儿童现场测试。标注坐标均相对于原图，边框顺序为左、上、右、下。冻结目录保存输入图片的摘要，模型只接收图片像素和统一提示词。

## 比较方式

每个请求带同一张未标记的整图和一张 448 × 448 的局部图。自动取图沿用上线版本的 `_views`，以原图短边的 40% 为边长取方形。人工圈准条件按已标注的目标边界裁剪，每边保留该边长度 5% 的上下文，维持纵横比并以中灰色补边。两种输入都在原点击点绘制同款绿色准星。两种裁图会改变可见上下文和目标占画面的比例，这里测量的是它们合在一起的影响。

先让本地 Qwen3-VL-4B-Instruct 看完全部两种输入。若人工圈准后仍有错误，再让支持图像输入的对照模型看完两组，保留成功和失败的全部点位。两个模型收到逐字相同的任务、逐字节相同的两张 JPEG，顺序按点交替，各次推理无会话历史。推理温度为零。不同服务采用各自支持的 JSON 结构化输出方式。另用原网页直接识别入口重测相同落点，以观察系统选词和提前结束对结果的实际影响。

## 评分和判断

主分读取模型的 `part`，在其为空或只说“中心”“表面”等方位时取 `object`。去除空白、统一全角和半角、修剪末尾标点，再与预先允许的名称完全匹配。辅助分查看两字段中任意一个是否写到了目标，用来观察部分对象识别正确但说出的部位层级有别的情况。请求出错应重试，缺少响应不能计作普通错题。

语义复核把同一落点的相同主标签合并，打乱后交给两位独立的助手判断。它们只看到目标、核对图、预登记名称和一个主标签。层级正确的自然中文同义表达允许通过，错部位、仅说出所属主体、空答则不通过。两位都接受才记为语义命中，初始分歧另行记录。它不替代严格分。

对每个落点记录四个结果，同时统计正确数和配对变化（修正、退步）。判断优先级时分别计算同模型换裁图、同裁图换模型的收益，再观察逐书差异及人工圈准后仍反复认错的目标。24 个有意选择的落点来自 12 幅插画，不能按 24 名独立用户解释；人工边框也不是自动定位方案已经能达到的效果。

## 复验

源图和版本记录在 `a.json` 与 `b.json`。将对应文件置入 `data/cache/book-grounding/`，从 PointAtlas 根目录执行以下命令。若需复验，向每条命令传入相同的新 `--runs` 目录以保留旧结果。云端比较仅读取本次实验凭证，交互输入时关闭回显。

```sh
.venv/bin/python tools/benchmark_book_grounding.py freeze
.venv/bin/python tools/benchmark_book_grounding.py 4b
.venv/bin/python tools/benchmark_book_grounding.py deepseek
.venv/bin/python tools/benchmark_book_grounding.py web4b
.venv/bin/python tools/benchmark_book_grounding.py single-protocol
.venv/bin/python tools/benchmark_book_grounding.py 4b-one
.venv/bin/python tools/benchmark_book_grounding.py deepseek-one
.venv/bin/python tools/report_book_grounding.py --runs data/reports/book-grounding-2026-11-22 --output docs/competition/绘本圈选对照.html
```

后面三个采样步骤是首轮结束后增加的实验。其提示词在任何单名称预测前另存到 `single-protocol.json`。保持截图、点击及运行设置相同，将任务改为“给孩子一个名称”，输出字段改为 `label`。这一步同时改变了提问和输出结构，测得的是这两项一起改变的效果。

已有完整的 `deepseek-one.json` 时，可用同一批真实云回答复验网页的名称处理。回放工具逐点校验提示词、整图和裁图的字节，只重用存档的自动裁图回答。本机网页判断、场景识别和所属对象推断按需现场运行。报告分别保留原回答、显示名称、两次判分和原因对照。回放不需要云端凭证，计时只涵盖本机处理。下例使用独立目录中的第二批绘本，并把新结果写入指定文件。

```sh
.venv/bin/python tools/replay_book_grounding.py --runs data/reports/book-grounding-v2-2026-11-22 --output /tmp/book-grounding-replay.json
```
