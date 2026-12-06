# 指间万象 · PointAtlas

**知乎黑客松 S3 · 湾区共创季｜赛道 2「AI × 陪伴与交互」**

孩子拍下眼前的一件实物，或上传一张好奇的照片，只需要伸手点一点看不懂的地方——哪怕叫不出名字——身旁的刘看山就会跑过去看清那一处，从知乎找到写过它的真实作者，用孩子听得懂、不幼稚的口吻讲一段真实经历或有趣原理，并把作者署名与知乎原文清清楚楚留在手记里。

[阅读产品说明计划书（PDF）](docs/competition/指间万象-产品说明计划书.pdf) · [阅读产品介绍（Markdown）](docs/competition/产品介绍.md) · [开发任务书（PDF）](docs/指间万象-Codex开发任务书.pdf) · [本届官方指南](https://hackathon-s3.event.zhihu.com/)

## 核心体验与最新能力

- **全屏画布 + 手绘纸感灵动岛**：摄像头实时画面或照片铺满背景，交互控件收拢到底部暖纸墨线灵动岛；采用「语音大麦克风主入口 + 右侧键盘切换（方案 A）」，去重顶栏标题并统一为「实黑交互 / 淡灰阅读」两档边线与 `14px / 999px` 两档圆角。
- **3D / 线稿双态刘看山**：支持 WebGL 时展示可交互 3D 刘看山，降级环境无缝回退手绘线稿三姿态；点选时跑向落点打量，讲完后回到岛边，引导卡内嵌真实线稿看山头像发起好奇追问。
- **先大后小 · 逐层聚焦点选**：首次点击优先识别整体物品（如「屋脊兽」「老式打字机」「日晷」）并用通俗语言介绍，同时提供局部细节一键下钻胶囊（如「看看上面的『卷草纹饰』」）；内置开放词表安全过滤，兼顾泛化识别与儿童隐私/品牌安全。
- **实景拍摄 vs 照片上传差异化引导**：实时摄像头冻结帧模式鼓励动手近距离观察，相册上传照片模式自动屏蔽“凑近闻一闻/摸一摸”等脱离实物的动作引导。
- **知乎直答首讲 + Qwen 混合多轮追问（全程强溯源）**：首次发现调用知乎搜索 + 官方知乎直答 `zhida-fast-1p5` 基于真实原文生成讲稿，保留作者署名、原文链接与片段核对；多轮追问可开启 `POINTATLAS_FOLLOWUP_PROVIDER=qwen`，结合知乎原文、历史对话与上一句看山提问自然续聊，支持语音说「再试一次」自动重跑失败检索。
- **分段并行定制语音 + 语音追问**：支持阿里云百炼复刻刘看山音色（`qwen-audio-3.1-tts-flash`），长讲稿自动按句分段并行合成并预取下一段，首声延迟降低约 43%、句间保持约 300ms 自然停顿；内置 16kHz WAV 录音与百炼 `qwen3-asr-flash` 语音转写。
- **跨图养成记忆 & 本地 PNG 发现手记**：记录孩子的科普/故事偏好与跨图探索足迹（保存在浏览器本地，可一键清空）；点击底部保存按钮即可在浏览器本地用 Canvas 合成带编号图钉、讲述摘录与知乎作者署名的 PNG 发现手记。

## 快速启动与部署自检

**本机探索网页默认监听 `http://127.0.0.1:18765/`。** 首页直接进入实时镜头或相册/拖拽选图（不依赖预置示范图），所有识物、检索与讲述均按实际落点实时完成。

### 1. 环境准备

使用 Python 3.12+ 创建虚拟环境并安装探索网页依赖：

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-explore.txt
```

在**服务端运行账户**安装并完成官方知乎 CLI 认证（`zhihu-cli`）。复制 `.env.example` 为本地 `.env`（已列入 `.gitignore`，切勿提交真实密钥），按需配置视觉、追问与定制语音项：

```sh
cp .env.example .env
```

常用环境变量（均写在本地 `.env` 中）：

| 变量 | 说明 | 默认值 |
|---|---|---|
| `POINTATLAS_EXPLORE_HOST` / `PORT` | 探索网页监听地址与端口 | `127.0.0.1` / `18765` |
| `POINTATLAS_VISION_PROVIDER` | 点选识图：`local` / `qwen` / `deepseek` | `local` |
| `POINTATLAS_QWEN_VISION_MODEL` | 百炼视觉模型（`qwen` 模式） | `qwen3-vl-plus` |
| `POINTATLAS_FOLLOWUP_PROVIDER` | 多轮追问：`zhida` / `qwen` | `zhida` |
| `POINTATLAS_QWEN_TEXT_MODEL` | 百炼文本模型（`qwen` 追问与开场引导） | `qwen-plus` |
| `POINTATLAS_REMOTE_TTS` | 设为 `1` 开启定制语音朗读 | `0` |
| `POINTATLAS_TTS_PROVIDER` | `bailian`（百炼复刻音色）或 `loopback` | `bailian` |
| `POINTATLAS_BAILIAN_TTS_API_KEY` | 阿里云百炼 API Key（服务端私有，禁止入库） | 空 |
| `POINTATLAS_BAILIAN_TTS_VOICE` | 绑定 `qwen-audio-3.1-tts-flash` 的音色 ID | 空 |
| `POINTATLAS_BAILIAN_ASR_MODEL` | 语音追问转写模型 | `qwen3-asr-flash` |
| `POINTATLAS_ZHIHU_CLI` / `TIMEOUT` | 知乎 CLI 绝对路径与搜索超时秒数 | 自动查找 / `10` |

### 2. 启动与一键自检

```sh
# 启动独立探索网页
.venv/bin/python run_explore.py

# 部署前自检（加 --json 输出机器可读报告）
PYTHONPATH=. .venv/bin/python tools/check_deploy.py

# 运行前后端回归测试
PYTHONPATH=tests .venv/bin/python -m unittest discover -s tests -p "test_*.py"
node --test tests/frontend/*.test.cjs
```

> 通过受信反向代理提供 HTTPS 时，可设置 `POINTATLAS_PROXY_HEADERS=true` 或在启动命令后加 `--proxy-headers`。macOS 使用本机 Vision 框架；Windows/Linux 服务端如需自动读印刷文字可部署 RapidOCR。

### 3. 探索链路与安全设计

- **流式进度与自动降级**：点选时优先调用 `POST /api/explore/point/stream` 通过 SSE 实时反馈「识别细节 → 检索知乎 → 生成讲述」进度，不支持流式时自动回退 `POST /api/explore/point`。
- **出处透明可核对**：正文中隐藏冗长播报前缀以与语音逐字同步，下方圆角知乎便签卡片完整保留作者署名、原文标题、检索词、依据片段与知乎原站 HTTPS 链接；直答暂不可用或未通过事实核验时明确降级并提示。
- **隐私与儿童安全**：每标签页独立短期会话，上传图片（JPEG / PNG / WebP，≤ 8 MB、≤ 1600 万像素）自动清除 EXIF 元数据；对提问、原文与讲稿均执行儿童适龄与隐私过滤；所有 API Key 与知乎凭证仅保留在服务端。

[阅读产品说明计划书（PDF）](docs/competition/指间万象-产品说明计划书.pdf) · [查看陌生绘本逐点复验（网页）](docs/competition/陌生绘本单名称复验.html) · [查看首轮识别对比](docs/competition/点选识别对比.html) · [运行记录与验收范围](docs/competition/验收记录.md)

## 工程入口

| 位置 | 用途 |
|---|---|
| `backend/` | FastAPI 探索服务、层级视觉识别、知乎检索匹配、直答/Qwen 讲述、分段并行 TTS、ASR 与记忆模块 |
| `frontend/` | 手绘纸感探索网页（`explore.html` / `explore.css` / `explore.js`）、3D/线稿刘看山素材与字体许可 |
| `app/` | Windows 桌面摄像头、指尖检测、平面标定、投影窗口与音频播放 |
| `tests/`、`tools/` | 前后端自动化回归测试、部署自检（`check_deploy.py`）与实景评测脚本 |
| `assets/`、`third_party/` | 官方刘看山原图素材、固定提示音与第三方组件及随附许可 |
| `docs/` | 参赛产品说明计划书、开发任务书、评测报告与验收记录 |

## 本地运行基线

在 Windows 的本副本目录内准备 Python 3.12 环境、requirements.txt 中的依赖和运行所需模型。模型权重与本机认证信息不随源码分发。双击启动器时使用本目录的 .venv。按本机情况从 .env.example 配置模型与设备，确认摄像头编号和投影屏编号，再启动本地后端和投影端。示例用 1 作为设备编号。

```powershell
.\.venv\Scripts\python.exe run_web.py
# 在第二个终端、从同一目录执行
.\.venv\Scripts\python.exe -m app.main --display 1 --camera 1 --backend http --debug
```

本地控制台默认监听 127.0.0.1:8000。基线 Windows 启动器会按命令行查找同名旧进程，实机验证时应使用独立设备或确认其他副本未运行。将本项目的数据、模型配置与测试输出放在本目录内。本届探索网页通过 run_explore.py 独立启动。

## 来源与素材

本项目继承团队 2026-11-18 的阅读交互源码。数值回归、旧水印识别样本及以 PAPERPAL_ 开头的兼容配置键属于技术基线；本届赛事规则以知乎官网为准。旧赛事规则、答辩材料、培训与专用绘本素材没有作为本届材料复制。「小纸」是基线已有的 AI 生成、人工修整角色。公开演示采用团队有权展示的图片和实物，并标明实际采用的知乎作者及帖子。

本届网页与探索投影的刘看山原图存放在 `assets/kanshan`。网页使用从正面图与绿幕图裁切的透明素材，左向纯侧面的 `kanshan-profile.png` 也裁切自这套官方三视图。[赛事官方三视图包](https://hackathon-s3.event.zhihu.com/assets/kanshan-three-views.zip)

示范车票为团队原创图形，票上没有乘客信息。另三张照片来自 scikit-image 标准公开样本。小猫（`chelsea`，Stefan van der Walt 摄）和咖啡杯（`coffee`，Rachel Michetti 摄）由摄影者以 CC0 发布，宇航员（`astronaut`）为 NASA 公域照片。[scikit-image 样本来源与许可说明](https://scikit-image.org/docs/stable/api/skimage.data.html)

### 本机照片点选与重启

macOS 上可双击本目录的「启动探索网页.command」，保留终端窗口，然后在浏览器访问 http://127.0.0.1:18765/ 。更新过网页后先刷新已有标签页。

本机网页默认使用 Qwen3-VL-4B-Instruct。孩子点一下图片，系统优先读取所指的清晰文字或人脸部位。需要模型识别时，会取一张最长边 420 像素的整图缩略图，以及一张 448 × 448 像素、标出落点的局部图，请模型给出一个孩子能指出的名称。需要判断“是谁的鼻子”时，另用本机画面补充所属对象。网页启动时会启动专用视觉进程，正常停止服务时释放模型。

比赛网页演示公开绘本时，可在服务端设置 `POINTATLAS_VISION_PROVIDER=deepseek`，并由运行环境提供 `POINTATLAS_DEEPSEEK_API_KEY`。重启服务后，上传入口会说明 DeepSeek 将接收上述两张图片。需要模型点名时调用 `deepseek-flash`，服务出错或超时且本机模型可用时，改由本机识别。模型明确答“看不清”时，网页让孩子改指或补名称。默认的 `local` 模式只在本机看图。

Qwen3 模型采用官方固定版本 `1cd86afb9a95c410a6038ab3b40d8b578c892266`。下载后先核对 SHA-256，再使用下表中的本地文件名。[官方权重目录](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/tree/1cd86afb9a95c410a6038ab3b40d8b578c892266)

| 官方文件 | 本地位置 | SHA-256 |
|---|---|---|
| [Qwen3VL-4B-Instruct-Q4_K_M.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/Qwen3VL-4B-Instruct-Q4_K_M.gguf) | `models/qwen3-vl-4b/language.gguf` | `66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a` |
| [mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf) | `models/qwen3-vl-4b/vision.gguf` | `30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d` |

两个 4B 文件均到齐且大小正确时，网页会在下次启动时选用它们。仍使用 3B 的机器可以沿用 `models/point-vision/language.gguf` 和 `models/point-vision/vision.gguf`。两套模型共用 `models/point-vision/llama-b12602` 下的平台运行程序。本机为 Apple Silicon，其他机器请选相应平台的发行包。加载日志在 `data/cache/point-vision.log`。[3B 固定版本](https://huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF/tree/5037fcf163dd95d1e41d1974465f0898ed108ca2) · [llama.cpp b12602](https://github.com/ggml-org/llama.cpp/releases/tag/b12602)

[照片点选实测与遗留问题](docs/competition/照片点选审查.md)
