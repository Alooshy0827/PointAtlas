# 指间万象 · PointAtlas

**知乎黑客松 S3 · 湾区共创季｜赛道 2「AI × 陪伴与交互」（决赛晋级作品）**

![指间万象 · PointAtlas 封面](docs/competition/assets/project_cover_16x9.png)

> 面向 **7–11 岁有好奇心的探索者**（平视、自然、不低幼、不堆砌晦涩参数）：
> 拍下眼前的一件实物，或上传一张好奇的照片，只需要伸手点一点看不懂的地方——哪怕叫不出名字——身旁的 **3D 刘看山** 就会跑过去看清那一处，点亮暖金浮起轮廓，先从**知乎社区**找到写过它的真实答主与原文，用孩子听得懂的口吻讲一段真实经历或有趣原理，并把多视角圆桌、冷知识猜猜看、印章星球与「去知乎发问」反哺闭环融为一体。

[项目简介](docs/项目简介.md) · [前端功能与交互接口清单](docs/前端功能与交互接口清单.md) · [产品说明计划书（PDF）](docs/competition/指间万象-产品说明计划书.pdf) · [产品介绍（Markdown）](docs/competition/产品介绍.md) · [本届官方指南](https://hackathon-s3.event.zhihu.com/)

---

## 核心体验与决赛版能力

### 1. 界面与交互体验
- **双入口融合架构（Vue 3 新主页 `/home/` + 独立探索页 `/`）**：
  - `/home/`（[pointatlas-home/](pointatlas-home/) → [frontend/home/](frontend/home/)）：蓝色暖绒感 + 液态玻璃材质统一视觉，同文档内嵌探索舞台、顶部「我的收藏」（印章库 + 主题星球）、看山头顶动态消息栈与「今天有什么」今日灵感卡片窗。
  - `/`（[frontend/explore.html](frontend/explore.html)）：保留轻量独立探索页与知乎 OAuth 根路径回调（`/?authorization_code=...`），与 `/home/` 共享同一套 `localStorage` 与后端会话接口。
- **Apple 风格暖金流光主体浮起**：浏览器端内置轻量级 Apache-2.0 ONNX 分割模型（`u2netp.onnx`，4.4 MB WASM 整图缓存，无需重复上传），点选物体时主体自动抠图浮起、背景微暗并流淌暖金光晕，无需手动开启开关。
- **3D / 线稿双态刘看山**：支持待命呼吸、跑向落点、跳回头像框讲述、设置面板坐姿等完整状态机；浏览器缺少 WebGL 时自动无感降级为手绘线稿。
- **整图好奇雷达（找宝藏点）**：一键扫描整张照片，自动标出多个值得探索的好奇光点（48px 触控友好热区），配合流光扫描动画引导孩子逐个点开。
- **实景拍摄 vs 照片上传差异化引导**：实时摄像头冻结帧模式鼓励近距离安全观察；相册上传照片模式严格拦截「闻一闻 / 摸一摸 / 拿起来」等脱离实物的现实动作提示，仅引导观察画面细节与联想原理。

### 2. 知乎深度联动与社区反哺
- **检索证据链与原文角标**：SSE 实时呈现「看图 → 认出 → 检索 ①/② → 找到原文 → 读原文」每一步真实进度（缓存命中如实标明「命中记忆」），讲稿正文每句挂可点击角标，一键展开并高亮知乎原文依据。
- **知乎多答主视角圆桌**：一次检索最多呈现 **3 位真实知乎答主**的不同视角（亲历故事 / 行家拆解 / 冷知识），后台预热讲稿、一键秒切。
- **知乎同款提问 & 冷知识猜猜看**：自动提取真实知乎高相关问题标题，并基于当前知乎原文实时生成 3 选 1 互动小挑战。
- **家长确认制「去知乎发问」反哺闭环**：无论知乎已命中还是暂未收录，均可一键生成好奇提问草稿并下载带框选的配图，由家长确认后前往知乎发布，绝不自动公开发帖，守护孩子隐私。
- **可选知乎黑客松 OAuth 2.0 登录**：完全不强制登录即可匿名完整体验；服务端配置 OAuth 凭证后，自动展示登录入口，支持查看知乎账号昵称/收藏并记录黑客松社区互动。
- **印章星球收藏系统**：每次成功发现自动收录本机图鉴印章，由服务端 `GET /api/explore/planets` 与 `POST /api/explore/topic/classify` 结合规则与知乎检索归入 **动物 / 植物 / 太空 / 建筑 / 自然 / 生活 / 迷雾** 主题星球。

### 3. 最大化知乎召回 + 严格门控第三方模型兜底（零冷场拒答）
- **第一层 · 穷尽知乎真实联系**：
  - 先大后小层级识图 + 局部细节一键下钻；
  - 检索与匹配支持「标题精确命中 + 正文代词指代句」二次利用、自然中文科普句式覆盖、复合零件自动退阶（如 `航天服颈环 → 航天服`、`留声机喇叭 → 留声机`）及父物体知乎补救检索（如 `刻度弧 → 六分仪`）；
  - 严格域隔离防护（杜绝老式打字机旋钮串调音台、松果鳞片串鱼鳞、水果苹果串 iPhone 等跨领域串台），同步拦截导购、菜谱、伪科学、隐私与不适合儿童内容。
- **第二层 · 严格门控第三方模型兜底**：
  - **仅在全部知乎检索（含退阶与父物体补救）仍无任何可用关联内容时**，才触发第三方 LLM 兜底（知乎已命中、知乎服务故障 `SearchUnavailable` 或隐私/安全拦截时**绝不触发**）；
  - 卡片诚实标注「**看山小百科 · 第三方 AI 补充**」，`sources=[]` 绝不伪造知乎作者或链接，同时高亮保留「**还没人写过？去知乎发问**」反哺入口；追问「谁写的？」坦诚说明来源，继续追问原理时仍**优先重新检索知乎**。
  - 默认复用已配置的百炼 Qwen 文本通道，也支持通过 `POINTATLAS_FALLBACK_LLM_*` 独立接入任意 HTTPS OpenAI 兼容第三方模型（如 DeepSeek / GLM / 豆包等）。
- **知乎 CLI → 开放平台 HTTP API 双通道高可用**：优先使用 `zhihu-cli`，当 CLI 不可用或凭证失效时自动熔断并无缝切换知乎开放平台 HTTP API，支持多 Access Secret 优先级轮换与自动静默修复 CLI 凭证。

### 4. 定制语音、语音追问与本地手记
- **分段并行定制语音 + 语音追问**：支持阿里云百炼复刻刘看山音色（`qwen-audio-3.1-tts-flash`），长讲稿按句分段并行合成并预取下一段，首声延迟降低约 43%、句间保持约 300ms 自然停顿；内置 16kHz 单声道 WAV 录音与百炼 `qwen3-asr-flash` 语音转写，支持语音说「再试一次」自动重跑。
- **跨图养成记忆 & 本地 PNG 发现手记**：在浏览器本地记录科普/故事偏好与跨图探索记忆（可一键清空），支持本地 Canvas 导出带编号图钉、讲述摘要与知乎署名的 PNG 手记。

---

## 快速启动与部署自检

**本机探索网页默认监听 `http://127.0.0.1:18765/`：**
- 新版融合主页：`http://127.0.0.1:18765/home/`
- 独立探索页 & OAuth 根回调：`http://127.0.0.1:18765/`

### 1. 环境准备

使用 Python 3.12+ 创建虚拟环境并安装探索网页依赖：

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-explore.txt
```

**从旧命名升级的设备**需要在首次启动前迁移一次。新安装可跳过。先停止本地控制台和投影进程，把系统环境、服务配置和启动脚本中的旧配置前缀改为 `POINTATLAS_`，保留原值。项目根目录的 `.env` 交给下方工具处理。运行时输入旧版 `.env.example` 中 `_GUIDE_V2` 前面的实际前缀。

```sh
read -r OLD_PREFIX
python tools/migrate_namespace.py --from-prefix "$OLD_PREFIX"
python tools/migrate_namespace.py --from-prefix "$OLD_PREFIX" --apply
```

Windows PowerShell 下第一行改用 `$OLD_PREFIX = Read-Host '原配置前缀'`。先预览，再运行带 `--apply` 的命令。工具在改写配置前会备份到本机的 `.env.pre-pointatlas`，并将默认书籍索引复制到 `pointatlas.sqlite3`。自定义数据库路径保持不变。若新旧配置冲突或目标已有不同内容，先核对数据再运行。旧库保留供回退，确认检索正常后可将它归档。不要提交本机配置或数据。

迁移生成的数据文件 `.video-seed-v1` 只用于复现历史画风提示词的种子。迁机时一同复制数据目录。要保留临时音频，可在两条命令中都加上 `--cache-dir` 和原临时目录路径。普通书籍、缓存、手记及已导出的视频无需转换。

如需二次开发 Vue 3 新主页（仓库已包含构建好的 `frontend/home/`，仅运行服务端无需 Node 构建）：

```sh
cd pointatlas-home && npm install && npm run build
rm -rf ../frontend/home && cp -R dist ../frontend/home
```

在**服务端运行账户**安装并完成官方知乎 CLI 认证（`zhihu-cli`）。仅首次安装且没有 `.env` 时复制模板。**切勿提交真实密钥。**

```sh
test -e .env || cp .env.example .env
```

常用环境变量（均写在本地 `.env` 中，仅服务端读取，绝不暴露给浏览器）：

| 变量 | 说明 | 默认值 |
|---|---|---|
| `POINTATLAS_EXPLORE_HOST` / `PORT` | 探索网页监听地址与端口 | `127.0.0.1` / `18765` |
| `POINTATLAS_VISION_PROVIDER` | 点选识图：`local` / `qwen` / `deepseek` | `local` |
| `POINTATLAS_QWEN_VISION_MODEL` | 百炼视觉模型（`qwen` 模式） | `qwen3-vl-plus` |
| `POINTATLAS_FOLLOWUP_PROVIDER` | 多轮追问与陪伴引导：`zhida` / `qwen` | `zhida` |
| `POINTATLAS_QWEN_TEXT_MODEL` | 百炼文本模型（`qwen` 追问 / 猜猜看 / 默认兜底） | `qwen-plus` |
| `POINTATLAS_FALLBACK_LLM_ENABLED` | 知乎完全无关联时是否启用第三方模型兜底 | `true` |
| `POINTATLAS_FALLBACK_LLM_BASE_URL` / `MODEL` / `API_KEY` | 可选：独立 OpenAI 兼容第三方模型网关（需 HTTPS，留空则复用 Qwen 文本通道） | 空 |
| `POINTATLAS_REMOTE_TTS` | 设为 `1` 开启定制语音朗读 | `0` |
| `POINTATLAS_TTS_PROVIDER` | `bailian`（百炼复刻音色）或 `loopback` | `bailian` |
| `POINTATLAS_BAILIAN_TTS_API_KEY` / `VOICE` / `WORKSPACE` | 阿里云百炼 API Key、绑定 `qwen-audio-3.1-tts-flash` 的音色 ID 与可选工作区 | 空 |
| `POINTATLAS_BAILIAN_ASR_MODEL` | 语音追问转写模型 | `qwen3-asr-flash` |
| `POINTATLAS_ZHIHU_CLI` / `TIMEOUT` | 知乎 CLI 绝对路径与搜索超时秒数 | 自动查找 / `10` |
| `POINTATLAS_ZHIHU_ACCESS_SECRET` / `SECRETS` | 可选：知乎开放平台 HTTP API 降级与多凭证轮换（逗号或空白分隔） | 空 |
| `ZHIHU_OAUTH_APP_ID` / `APP_KEY` / `REDIRECT_URI` | 可选：知乎黑客松 OAuth 2.0 登录配置（留空自动隐藏入口） | 空 |

### 2. 启动与一键自检

```sh
# 启动服务（同时提供 / 与 /home/）
.venv/bin/python run_explore.py

# 部署前自检（加 --json 输出机器可读报告）
PYTHONPATH=. .venv/bin/python tools/check_deploy.py

# 运行核心后端回归测试（15 个模块，266 项）
PYTHONPATH=.:tests .venv/bin/python -m unittest \
  tests.test_point_vision tests.test_object_detail tests.test_source_match \
  tests.test_explanation tests.test_explore_web tests.test_finals_features \
  tests.test_zhida_narrator tests.test_guide_dialogue tests.test_single_point_name \
  tests.test_explore_session tests.test_explore_timing tests.test_vision_optimization \
  tests.test_zhihu_oauth tests.test_planets_and_fallback tests.test_fallback_algorithm

# 运行前端交互单测（61 项）
node --test tests/frontend/*.test.cjs
```

> 通过受信反向代理提供 HTTPS 时，可设置 `POINTATLAS_PROXY_HEADERS=true` 或在启动命令后加 `--proxy-headers`。macOS 使用本机 Vision 框架；Windows/Linux 服务端如需自动读印刷文字可部署 RapidOCR。

---

## 工程入口

| 位置 | 用途 |
|---|---|
| `backend/` | FastAPI 探索服务、层级视觉识别、知乎检索与多级匹配、直答 / Qwen / 第三方兜底讲述、CLI→HTTP API 容错与凭证轮换、印章星球分类、知乎 OAuth 2.0、分段并行 TTS/ASR 与记忆模块 |
| `frontend/` | 独立探索网页（`explore.html` / `explore.css` / `explore.js`）、暖金主体浮起动效（`object-highlight.mjs` / `marquee-worker.js` + `u2netp.onnx`）、3D/线稿刘看山与已构建的新主页产物 `frontend/home/` |
| `pointatlas-home/` | Vue 3 + Vite 融合新主页源码（顶栏收藏、印章库、星球库、消息栈、卡片窗与内嵌探索舞台） |
| `app/` | Windows 桌面摄像头、指尖检测、平面标定、投影窗口与音频播放 |
| `tests/`、`tools/` | 前后端自动化回归测试（后端 266 项 + 前端 61 项）、部署自检（`check_deploy.py`）与实景评测脚本 |
| `assets/`、`third_party/` | 官方刘看山原图素材、固定提示音与第三方组件及随附许可 |
| `docs/` | 项目简介、前端功能与交互接口清单、参赛产品说明计划书、评测报告与验收记录 |

---

## 隐私、安全与合规设计

- **严格零密钥泄漏**：所有视觉、语音、知乎 CLI / HTTP API、OAuth 及第三方兜底凭证仅留在服务端环境变量（`.env`），前端永不接触密钥，日志与接口诊断只暴露掩码。
- **儿童隐私与内容安全**：上传图片（JPEG / PNG / WebP，≤ 8 MB、≤ 1600 万像素）自动清除 EXIF 元数据；所有识别名称、追问、知乎原文与第三方补充讲稿均经过儿童适龄与隐私过滤；第三方兜底严禁伪造知乎署名或链接；外部网关严格校验 HTTPS 并拦截私网/回环/云元数据地址。
- **不强制登录、不自动发帖**：匿名即可完整体验全部探索功能；「去知乎发问」由家长确认后自行发布，不代发公开内容。

---

## 来源与素材许可

- 公开演示采用团队有权展示的图片和实物，并标明实际采用的知乎作者及原文出处。本届赛事规则以知乎官网为准。
- 刘看山原图存放在 `assets/kanshan`，源自官方三视图素材包。[赛事官方三视图包](https://hackathon-s3.event.zhihu.com/assets/kanshan-three-views.zip)
- 浏览器端主体分割使用开源轻量模型 `u2netp.onnx`（Apache-2.0 许可），运行于本地 ONNX Runtime Web WASM。
- 示范车票为团队原创图形（无乘客信息）；小猫（`chelsea`）与咖啡杯（`coffee`）来自 scikit-image CC0 公开样本，宇航员（`astronaut`）为 NASA 公域照片。[scikit-image 样本许可说明](https://scikit-image.org/docs/stable/api/skimage.data.html)

### 本机视觉模型说明（`local` 模式）

macOS 上可双击本目录的「启动探索网页.command」启动服务，随后访问 `http://127.0.0.1:18765/home/` 或 `http://127.0.0.1:18765/`。

本机默认视觉模式使用 Qwen3-VL-4B-Instruct（官方固定版本 `1cd86afb9a95c410a6038ab3b40d8b578c892266`），下载后核对 SHA-256 放入对应目录即可离线识图（也可配置 `POINTATLAS_VISION_PROVIDER=qwen` 或 `deepseek` 使用云端识图）：

| 官方文件 | 本地位置 | SHA-256 |
|---|---|---|
| [Qwen3VL-4B-Instruct-Q4_K_M.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/Qwen3VL-4B-Instruct-Q4_K_M.gguf) | `models/qwen3-vl-4b/language.gguf` | `66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a` |
| [mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf) | `models/qwen3-vl-4b/vision.gguf` | `30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d` |

更多评测与验收记录：[查看陌生绘本逐点复验](docs/competition/陌生绘本单名称复验.html) · [首轮识别对比](docs/competition/点选识别对比.html) · [真实照片全链路评测报告](docs/competition/真实照片全链路评测报告.md) · [验收记录](docs/competition/验收记录.md)
