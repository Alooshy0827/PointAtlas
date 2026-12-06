# 指间万象 · PointAtlas

**知乎黑客松 S3 · 湾区共创季｜赛道 2「AI × 陪伴与交互」**

孩子拍下一件东西，或带来一张图片，在「我的发现手记」里点出好奇的地方。即使叫不出它的名字，也能让刘看山从知乎找一位写过它的作者，听一段经历或一条解释。讲述旁列出作者和原文标题，可以展开核对原句，也可以接着问。

[阅读开发任务书（PDF）](docs/指间万象-Codex开发任务书.pdf) · [交给 Codex 的源稿（Markdown）](docs/指间万象-Codex开发任务书.md) · [本届官方指南](https://hackathon-s3.event.zhihu.com/)

## 打开我的发现手记

**本机网页默认在 http://127.0.0.1:18765/ 。** 点一下原创车票上的“北京站”，刘看山就会查找相关知乎原文。车票、小猫、咖啡杯、宇航员共 4 张内置示范图，可一键切换。它们和自己上传或拍摄的照片一样，都按实际落点识别细节并检索知乎，无预置答案。

图上的编号图钉按发现顺序排列，点图钉可以回访。同一细节的追问和回答会列在讲述下方。点“保存手记”，浏览器会在本地用 Canvas 把图片、编号图钉、讲述摘录和知乎作者署名绘成一张 PNG 发现手记卡片。

在本副本根目录启动。此开发机已配好项目专用解释器。

```sh
.venv/bin/python run_explore.py
```

在环境变量或本目录的 `.env` 中，用 `POINTATLAS_EXPLORE_HOST` 和 `POINTATLAS_EXPLORE_PORT` 设置监听地址和端口（默认 `127.0.0.1` 和 `18765`）。通过受信反向代理提供 HTTPS 时，可设置 `POINTATLAS_PROXY_HEADERS=true`，或在启动命令后加 `--proxy-headers` 以接受代理转发头。

部署前在本目录运行自检。命令末尾加 `--json` 可输出机器可读的报告。

```sh
PYTHONPATH=. .venv/bin/python tools/check_deploy.py
```

其他机器用 Python 3.12+ 创建虚拟环境，安装 `requirements-explore.txt`。在**服务端的运行账户**安装并认证官方知乎 CLI。若 CLI 不在默认位置，可在本目录的 .env 里设置 `POINTATLAS_ZHIHU_CLI` 为程序的绝对路径，`POINTATLAS_ZHIHU_TIMEOUT` 为搜索超时秒数。macOS 使用本机 Vision 和 Xcode Command Line Tools。Windows/Linux 服务端想自动读印刷文字还需部署 RapidOCR 和旧工程的 OCR 依赖；无文字细节可选用已配置的本地 Ollama 视觉模型。只安装网页依赖时，各平台的自动识物覆盖会有差异。

探索页使用独立会话。点选时，网页优先调用 `POST /api/explore/point/stream`，通过 SSE 实时显示识图、检索知乎和找到出处的进展，再呈现讲述。浏览器不支持流式读取、接口返回 404 或 405，或成功响应未提供可读的 SSE 流时，网页会自动回退到 `POST /api/explore/point`。认错时可以改名称并重新检索。落点不清楚时，可以填名称或指向别处。匹配依据来自知乎搜索返回的正文片段，页面同时保留标题、作者和原文链接。

讲述使用官方知乎直答模型 `zhida-fast-1p5`。直答收到所选原文片段、细节名称和追问所需的文字上下文。桌面入口默认在本机识图。比赛网页可以单独开启 DeepSeek 识图，上传入口会提前说明图片的去向。两种模式都用知乎搜索返回的作者和出处。刘看山以第三人称讲述作者亲历，科普中会交代具体设计属于哪件作品。展开“查看知乎出处”可核对作者、原文链接、依据片段和讲述方式。直答暂不可用或输出未通过检查时，会标明采用原文摘述。找不到足以支撑问题的资料时，会提示换个问法或细节。

同一会话里再次点到同一张图的相同物品和部位，会复用已成功生成的首讲。问“刚才是谁说的”会显示出处。继续追问时优先依据当前片段，需要新材料时再搜索。搜索与直答使用服务端 CLI 的相应额度，凭证保存在运行账户的本地配置。页面会区分看不清、找不到合适出处和服务暂不可用。点“朗读”后，默认使用浏览器可用的中文声音。网页支持 JPEG、PNG、WebP，最大 8 MB，最多 1600 万像素。

### 网页定制语音

在运行 `run_explore.py` 的服务器环境或本机 `.env` 中开启 `POINTATLAS_REMOTE_TTS=1`。选择 `POINTATLAS_TTS_PROVIDER=bailian` 时，设置北京地域的 `POINTATLAS_BAILIAN_TTS_API_KEY`，并将刘看山复刻音色的 ID 填入 `POINTATLAS_BAILIAN_TTS_VOICE`。音色须绑定 `qwen-audio-3.1-tts-flash`。可选的 `POINTATLAS_BAILIAN_TTS_WORKSPACE` 用于业务空间专属域名，留空使用北京 DashScope 共享域名。重启后，网页后端将已完成的讲解文字发给百炼，返回 WAV 给浏览器。百炼调用失败时，网页尝试切回浏览器朗读。[百炼语音合成 HTTP API](https://help.aliyun.com/zh/model-studio/qwen-audio-tts-http-api)

选择 `POINTATLAS_TTS_PROVIDER=loopback` 时，探索网页通过 `127.0.0.1:17860` 连接本机或经转发接入的语音服务。将 `POINTATLAS_REMOTE_TTS` 改回 `0` 并重启即可继续使用默认浏览器朗读。

[阅读当前产品说明（PDF）](docs/competition/指间万象-产品说明计划书.pdf) · [查看陌生绘本逐点复验（网页）](docs/competition/陌生绘本单名称复验.html) · [查看首轮识别对比](docs/competition/点选识别对比.html) · [运行记录与验收范围](docs/competition/验收记录.md)

## 工程入口

| 位置 | 用途 |
|---|---|
| app/ | Windows 摄像头与指尖检测、平面标定、投影窗口、音频播放 |
| backend/ | FastAPI、图文理解、局部视觉、语音及现有阅读服务 |
| frontend/ | 新探索网页、刘看山素材与旧阅读控制台 |
| tests/、tools/ | 基线回归、模拟与设备诊断。个别阅读测试夹具只供开发回归 |
| assets/、third_party/ | 固定提示音、音效资源与第三方组件，保留随附许可 |
| docs/ | 本届任务书、项目范围以及网页与实物验收说明 |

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
