# 指间万象 · PointAtlas

**知乎黑客松 S3 · 湾区共创季｜赛道 2「AI × 陪伴与交互」（决赛晋级作品）**

![指间万象 · PointAtlas 封面](docs/competition/assets/project_cover_16x9.png)

> 面向有 **6–12 岁孩子的亲子家庭**，重点打磨 7–11 岁孩子的交互体验。
> 点一下照片里好奇的细节，刘看山会走到你指的位置。找到匹配的知乎原文时，可以听讲解、看答主和原文片段。识图不可用时可以手动填名。检索未完成、没有合适的原文、第三方 AI 补充会分别标明。

[项目简介](docs/项目简介.md) · [前端功能与交互接口清单](docs/前端功能与交互接口清单.md) · [产品说明计划书（PDF）](docs/competition/指间万象-产品说明计划书.pdf) · [产品介绍（Markdown）](docs/competition/产品介绍.md) · [本届官方指南](https://hackathon-s3.event.zhihu.com/)

---

## 核心体验与决赛版能力

### 1. 界面与交互体验
- **双入口融合架构（Vue 3 新主页 `/home/` + 独立探索页 `/`）**：
  - `/home/` 进入全屏取景。儿童每次开相机前先看安全提醒并确认，拒绝权限或没有相机时展示示例图。可直接打开 `/home/?view=sample` 或从家长设置进入演示首页。
  - 识图或检索不可用时，选「体验完整示例」。也能从家长设置或 `/home/?view=offline` 打开。在原探索页点屋脊兽，追问“它有什么用？”，再点「看依据」、猜猜看和示例手记。示例需要本地探索服务和有效会话。服务端核对示例图后，按点位和问题匹配项目留存的两份知乎资料，无需在线识图或实时检索。资料未附原帖地址，保留作者、标题和摘录。示例不计入个人手记和进度。
  - 打开 `/home/?page=journal` 可看手记、邮票与发现星图。空手记支持只读示例。星图点主题展开答主和发现。打开 `/home/?page=map` 可看寻宝路线，灵感卡只提供线索。
  - `/`（[frontend/explore.html](frontend/explore.html)）：保留轻量独立探索页与知乎 OAuth 根路径回调（`/?authorization_code=...`），与 `/home/` 共享同一套 `localStorage` 与后端会话接口。
- **暖金流光主体浮起**。安装[可选抠图资源](#浏览器抠图资源可选)后，首次点选照片或扫描时，浏览器按需加载模型，在本地分割主体并显示暖金光晕。缺少资源或超时时仍可点选探索。
- **3D / 线稿双态刘看山**：支持待命呼吸、跑向落点、跳回头像框讲述、设置面板坐姿等完整状态机；浏览器缺少 WebGL 时自动无感降级为手绘线稿。
- **整图好奇雷达（找宝藏点）**：一键扫描整张照片，自动标出多个值得探索的好奇光点（48px 触控友好热区），配合流光扫描动画引导孩子逐个点开。
- **实景拍摄 vs 照片上传差异化引导**：实时摄像头冻结帧模式鼓励近距离安全观察；相册上传照片模式严格拦截「闻一闻 / 摸一摸 / 拿起来」等脱离实物的现实动作提示，仅引导观察画面细节与联想原理。

### 2. 知乎深度联动与社区反哺
- **检索进度与原文角标**　检索时可以查看过程。角标帮助定位对应的知乎出处，部分关联由文本相似度计算，阅读时请对照原文片段。
- **知乎多答主视角圆桌**：一次检索最多呈现 **3 位真实知乎答主**的不同视角（亲历故事 / 行家拆解 / 冷知识），后台预热讲稿、一键秒切。
- **知乎同款提问 & 冷知识猜猜看**：自动提取真实知乎高相关问题标题，并基于当前知乎原文实时生成 3 选 1 互动小挑战。
- **家长确认制「去知乎发问」反哺闭环**：无论知乎已命中还是暂未收录，均可一键生成好奇提问草稿并下载带框选的配图，由家长确认后前往知乎发布，绝不自动公开发帖，守护孩子隐私。
- **可选知乎黑客松 OAuth 2.0 登录**：完全不强制登录即可匿名完整体验；服务端配置 OAuth 凭证后，自动展示登录入口，支持查看知乎账号昵称/收藏并记录黑客松社区互动。
- **印章星球收藏系统**：每次成功发现自动收录本机图鉴印章，由服务端 `GET /api/explore/planets` 与 `POST /api/explore/topic/classify` 结合规则与知乎检索归入 **动物 / 植物 / 太空 / 建筑 / 自然 / 生活 / 迷雾** 主题星球。

### 3. 知乎检索与第三方模型补充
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
- **同图追问**支持询问颜色、形状、数量和附近物品。只有识别为画面问题时才再次向当前视觉服务发送缩小的整图、点选局部和本轮问题。云端请求失败时可尝试已就绪的本机视觉服务。人物身份和门牌等隐私请求会在本地拦截。纯看图回答单独标明「AI 看图观察」，保留图鉴中已有的原文记录。混合回答仅为有依据的讲解部分标注出处。
- **上下文**保留同一张照片最近 16 轮，从当前物品中选取最近 8 轮及至多 2 条较早的相关记录，提示上下文最多 1200 字。点击停止后仍可追问，过期恢复时未发送的问题回到输入框，等用户确认后发送。
- 同一进程内同时出现的相同公开检索词共用一次上游请求。追问优先复用能回答问题的已有证据。配置的讲解服务超时后可转用知乎直答，原文直接回答问题且审核通过时可展示带出处的摘录。猜猜看在生成服务缺失或连接失败时可从合适的原文句子出填空题。
- **分段并行定制语音 + 语音追问**：支持阿里云百炼复刻刘看山音色（`qwen-audio-3.1-tts-flash`），长讲稿按句分段并行合成并预取下一段，首声延迟降低约 43%、句间保持约 300ms 自然停顿；内置 16kHz 单声道 WAV 录音与百炼 `qwen3-asr-flash` 语音转写，支持语音说「再试一次」自动重跑。
- **刷新后接着聊**。普通照片、相机定格画面和独立探索页的灵感问答，在同一标签页刷新后可恢复最近 16 轮已完成的问答。可以继续问“它为什么会这样”，也可以点图换个细节。刷新时不自动打开摄像头、不重播语音、不重复点亮图鉴，也不会重发尚未完成的问题。屋檐离线示例仍不记入个人探索。
- **跨图养成记忆 & 本地 PNG 发现手记**：在浏览器本地记录科普/故事偏好与跨图探索记忆（可一键清空），支持本地 Canvas 导出带编号图钉、讲述摘要与知乎署名的 PNG 手记。

---

## 快速启动与部署自检

**本机探索网页默认监听 `http://127.0.0.1:18765/`：**
- 新版融合主页：`http://127.0.0.1:18765/home/`
- 独立探索页 & OAuth 根回调：`http://127.0.0.1:18765/`

### 1. 环境准备

探索网页使用 Python 3.12+。以下命令从项目根目录执行，Windows 下请将 `.venv/bin/python` 替换为 `.venv\Scripts\python.exe`。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-explore.txt
```

如果镜像提示找不到固定版本，请核对 Python 版本和镜像同步状态，可切换到已同步的可信包源。离线部署时，先在相同操作系统、CPU 架构和 Python 版本的联网设备制作安装包，再将整个目录复制到目标机。示例使用项目外的相邻目录。

```sh
.venv/bin/python -m pip wheel -r requirements-explore.txt --wheel-dir ../pointatlas-wheels
# 在目标机创建虚拟环境后运行
.venv/bin/python -m pip install --no-index --find-links ../pointatlas-wheels -r requirements-explore.txt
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
(cd pointatlas-home && npm ci && npm run build:home)
```

需要检索真实原文时，在**服务端运行账户**安装并认证官方知乎 CLI（`zhihu-cli`），或配置知乎开放平台 HTTP 凭证。仅首次安装且没有 `.env` 时复制模板。**切勿提交真实密钥。**

```sh
test -e .env || cp .env.example .env
```

常用环境变量（均写在本地 `.env` 中，仅服务端读取，绝不暴露给浏览器）：

| 变量 | 说明 | 默认值 |
|---|---|---|
| `POINTATLAS_EXPLORE_HOST` / `PORT` | 探索网页监听地址与端口 | `127.0.0.1` / `18765` |
| `POINTATLAS_VISION_PROVIDER` | 点选识图：`local` / `qwen` / `deepseek` | `local` |
| `POINTATLAS_QWEN_VISION_API_KEY` | Qwen 视觉凭证，未设置时尝试 `POINTATLAS_BAILIAN_TTS_API_KEY` 或 `DASHSCOPE_API_KEY` | 空 |
| `POINTATLAS_QWEN_VISION_MODEL` | 百炼视觉模型（`qwen` 模式） | `qwen3-vl-plus` |
| `POINTATLAS_DEEPSEEK_API_KEY` | DeepSeek 视觉凭证，未设置时读取 `DEEPSEEK_API_KEY` | 空 |
| `POINTATLAS_DEEPSEEK_VISION_MODEL` | DeepSeek 视觉模型，未设置时读取 `DEEPSEEK_VLM_MODEL` | `deepseek-flash` |
| `POINTATLAS_FOLLOWUP_PROVIDER` | 多轮追问与陪伴引导：`zhida` / `qwen` | `zhida` |
| `POINTATLAS_QWEN_TEXT_MODEL` | 百炼文本模型（`qwen` 追问 / 猜猜看 / 默认兜底） | `qwen-plus` |
| `POINTATLAS_FALLBACK_LLM_ENABLED` | 知乎完全无关联时是否启用第三方模型兜底 | `true` |
| `POINTATLAS_FALLBACK_LLM_BASE_URL` / `MODEL` / `API_KEY` | 可选：独立 OpenAI 兼容第三方模型网关（需 HTTPS，留空则复用 Qwen 文本通道） | 空 |
| `POINTATLAS_REMOTE_TTS` | 设为 `1` 开启定制语音朗读 | `0` |
| `POINTATLAS_TTS_PROVIDER` | `bailian`（百炼复刻音色）或 `loopback` | `loopback` |
| `POINTATLAS_BAILIAN_TTS_API_KEY` / `VOICE` / `WORKSPACE` | 阿里云百炼 API Key、绑定 `qwen-audio-3.1-tts-flash` 的音色 ID 与可选工作区 | 空 |
| `POINTATLAS_TTS_CONCURRENCY` | 每进程语音合成并发数，1 至 16 | `4` |
| `POINTATLAS_ASR_CONCURRENCY` | 每进程语音识别并发数，1 至 16 | `4` |
| `POINTATLAS_BAILIAN_ASR_MODEL` | 语音追问转写模型 | `qwen3-asr-flash` |
| `POINTATLAS_ZHIHU_CLI` / `TIMEOUT` | 知乎 CLI 绝对路径与搜索超时秒数 | 自动查找 / `10` |
| `POINTATLAS_ZHIHU_ACCESS_SECRET` / `SECRETS` | 可选：知乎开放平台 HTTP API 降级与多凭证轮换（逗号或空白分隔） | 空 |
| `ZHIHU_OAUTH_APP_ID` / `APP_KEY` / `REDIRECT_URI` | 可选：知乎黑客松 OAuth 2.0 登录配置（留空自动隐藏入口） | 空 |

#### 浏览器抠图资源（可选）

源码不含抠图模型及 WASM 运行库。在部署机器上运行以下命令，共下载约 25.4 MiB。脚本逐个校验文件大小和 SHA-256，跳过已验证文件。已有文件不匹配时会停下，请先核对来源并备份。装好后重新启动探索服务。

```sh
.venv/bin/python tools/install_marquee.py
.venv/bin/python tools/install_marquee.py --check
```

离线安装可从已验证的同版环境复制 `frontend/assets/models/u2netp/` 和 `frontend/assets/vendor/marquee/` 到对应位置，只运行第二条命令。独立页 `/?marquee=1` 显示耗时调试信息，`/?marquee=0` 可关闭效果。抠图和[本机点选识图](#本机视觉模型说明local-模式)是两项独立功能。

### 2. 启动与一键自检

```sh
# 快速检查，无需预先启动网页服务。去掉 --json 可阅读文字报告
.venv/bin/python tools/check_deploy.py --json

# 可选。验证本机模型时，单独启动推理进程，用项目自带咖啡样图实测
POINTATLAS_VISION_PROVIDER=local .venv/bin/python tools/check_deploy.py --deep --json

# 启动服务（同时提供 / 与 /home/）
.venv/bin/python run_explore.py
```

自检覆盖依赖、静态资源、识图、知乎 CLI、抠图、语音与登录配置，并在进程内请求两个页面、主页入口脚本与样式、健康接口、白名单资源和新会话。未安装本机模型、未设置知乎检索或缺少抠图资源会报 `warn`，退出码仍为 0。页面无法访问、明确配置的识图凭证缺失或模型安装不完整等错误会报 `fail`，退出码为 1。

`--deep` 在本机识图模式下需要可用的模型和独立进程所需的内存，结束时关闭此次启动的进程。云端识图仅检查配置，不发送图片。CLI 版本检测不能验证登录和检索额度。服务运行后可访问 `GET /api/explore/health` 查看当前识图和检索通道状态。

进入首页时会自动检查识图和知乎搜索状态。儿童模式遇到功能故障时弹出「请家长来帮忙」，家长仍须长按 3 秒并解题才能切换模式。家长模式会说明原因，并提供「查看示例图」和「重新检查」。自检只读取本地状态，不上传照片或发起知乎搜索，无法验证远端连通性、授权有效期和剩余额度。CLI 状态最多缓存 30 秒。

独立入口与 `uvicorn backend.explore_web:app --env-file .env --workers 1` 共用本机模型生命周期。会话保存在单个进程里，重启会清空当前会话。已就绪的本机模型意外退出后，服务会在约 15 秒内尝试恢复，之后至少间隔 5 分钟再尝试。首次启动失败时请查看自检结果和模型日志。

#### 同一 WiFi 下的多人体验

网页和接口按同源部署。每个 `/home/` 标签页内，主页和探索页共用一个按需创建的临时会话。回访时先读取本机记忆，首次需要鉴权时再向服务端同步。灵感、星球和藏宝图的公开数据在标签页内缓存 90 秒，登录状态和健康检查仍实时读取。主动刷新藏宝图仍需鉴权。其他标签页和独立入口 `/` 各自管理会话。

离开页面时释放会话。刷新后 60 秒内在同一标签页再次操作，可凭一次性随机标识沿用之前的限流计数。若上次创建请求的响应和离开通知都丢失，再次操作时也能提前释放旧名额。服务端重新签发凭证，创建请求仍计入 IP 额度。会话凭证只保留在内存中，刷新不会自动重传照片或继续旧任务。浏览器禁止存储时，刷新后重新请求数据并按需开启会话。

已完成对话的接续窗口为 5 分钟。离开页面时，前端将当前问答、点位和去除元数据的缩略预览写入当前标签页的 `sessionStorage`。仅刷新时读取，读取后立即移除，连续空刷新不会续期。刷新后首次主动操作走原有的会话创建和记忆同步流程，无需额外请求恢复接口、重新传图或重做首轮识别。回答随附可保存的记忆，省去单独读取记忆的请求。新印章若待分类，恢复对话时先用本地规则，打开手记或藏宝图等页面时再补齐服务端分类。

服务端只在页面确认已收到成功回答时短时保留接续信息，含原点位、已过滤的工作记忆、上轮答案、出处及去除元数据的 JPEG。当前标签页用一次性页面标识和回答标识接续。关闭标签页也会触发离开通知，服务端暂存到期后清理。接续数据只驻留内存，不占活动会话或推理队列，最多 96 份，暂存的 JPEG 合计上限 64 MiB。容量不足时优先淘汰旧记录。超时、服务重启或存储受限时可能需要重新点图，接续失败会保留刚输入的问题供确认。清空记忆会同时清除本页的待接续记录。长期养成偏好、跨图摘要和寻宝进度仍采用浏览器原有的 `localStorage` 规则。

单进程最多保留 96 个会话。新版页面创建后一直未发起有效鉴权操作的会话 30 秒过期，已使用的会话及旧客户端仍按闲置 20 分钟过期。服务端每 10 秒清理一次，创建会话时也会清理。

以下限额按滚动 60 秒计算。同一网络出口的设备共享 IP 额度。更换会话不会重置 IP 额度。反向代理部署时请配置受信代理地址，以便服务识别真实来源。

| 请求 | 每个有效会话 | 每个 IP |
| --- | ---: | ---: |
| 创建会话、读取灵感、读取藏宝图 | — | 每项 120 次 |
| 点选与流式点选合计 | 60 次 | 240 次 |
| 上传、语音识别、雷达、问答、视角切换、分类、自定义宝藏、手记延伸阅读 | 每项 60 次 | 每项 240 次 |
| 朗读 | 180 次 | 720 次 |

受保护的接口仍需会话，无效凭证单独按 IP 计数。藏宝图普通读取公开，强制刷新需要当前会话，5 分钟内复用刚生成的结果。超额返回 `429` 与 `Retry-After`（秒）。停止任务、释放会话不消耗这些额度。

`run_explore.py` 允许 384 个并发连接或请求任务，为集中入场时的静态资源留出空间。每个进程同时处理最多 24 个点选，另有 24 个排队名额，最多等待 4 秒。照片和语音上传合计最多同时处理 24 个，语音识别和合成默认各保留 4 个上游并发名额。并发设置无效时回到默认值，修改配置后重启服务生效。识别最多等待 12 秒，合成最多排队 64 项、等待 20 秒。每人首段语音优先，续段等待 5 秒后按到达顺序优先于新请求。现场的真实响应时间还取决于模型速度、服务商额度和网络状况。

页面与 API 响应使用 `Cache-Control: no-store`，上述三种公开数据由前端在标签页的 `sessionStorage` 中短时保留。带构建哈希的主页资源可长期缓存，其余静态资源通过 ETag 复核。两个页面共用按字符拆分的 WOFF2 字体，保留原 TTF 与授权文件。如需更新常用字集，在安装了 `fonttools[woff]` 的开发环境运行 `python tools/build_web_fonts.py` 即可。

### 3. 演示前检查与降级预案

- 演示真实答主和原文前，先用部署设备点选咖啡样图，确认返回名称、作者与出处。准备同版本且已授权的备用服务或备用网络。儿童可直接探索灵感卡，跳转知乎原文需要家长模式。
- 无视觉模型时，点选后使用「填写名称」输入「咖啡杯」，或直接从灵感卡探索。这两条路径仍需知乎检索通道才能展示真实原文。
- 无知乎凭证或服务中断时，可演示拍照、选点和填写名称。页面会提示检索不可用。若需展示完整效果，可事先用获准公开的样图录制一次成功探索，保留来源并标注为录屏。

### 4. 验证探索网页

后端用例使用探索网页依赖，前端用例需要 Node.js。用命令输出核对当前测试数。桌面与投影端的全量测试另需 `requirements.txt`、对应模型、语音素材及设备支持。

```sh
# 运行核心后端与部署自检回归
PYTHONPATH=.:tests .venv/bin/python -m unittest \
  tests.test_point_vision tests.test_object_detail tests.test_source_match \
  tests.test_explanation tests.test_explore_web tests.test_finals_features \
  tests.test_zhida_narrator tests.test_guide_dialogue tests.test_single_point_name \
  tests.test_explore_session tests.test_explore_timing tests.test_vision_optimization \
  tests.test_zhihu_oauth tests.test_planets_and_fallback tests.test_fallback_algorithm \
  tests.test_check_deploy tests.test_explore_reliability tests.test_treasure_map \
  tests.test_shared_wifi tests.test_point_queue tests.test_source_context_mismatch tests.test_topic_explain tests.test_zhihu_cli_auth tests.test_explore_example tests.test_explore_health \
  tests.test_photo_followup tests.test_companion_context tests.test_dialogue_resilience tests.test_voice_venue tests.test_page_session tests.test_dialogue_reload

# 运行前端交互单测
node --test tests/frontend/*.test.cjs
```

> 通过受信反向代理提供 HTTPS 时，可设置 `POINTATLAS_PROXY_HEADERS=true` 或在启动命令后加 `--proxy-headers`。macOS 使用本机 Vision 框架；Windows/Linux 服务端如需自动读印刷文字可部署 RapidOCR。

---

## 工程入口

| 位置 | 用途 |
|---|---|
| `backend/` | FastAPI 探索服务、层级视觉识别、知乎检索与多级匹配、直答 / Qwen / 第三方兜底讲述、CLI→HTTP API 容错与凭证轮换、印章星球分类、知乎 OAuth 2.0、分段并行 TTS/ASR 与记忆模块 |
| `frontend/` | 独立探索网页（`explore.html` / `explore.css` / `explore.js`）、暖金主体浮起动效（`object-highlight.mjs` / `marquee-worker.js` + 另行安装的 `u2netp.onnx`）、3D/线稿刘看山与已构建的新主页产物 `frontend/home/` |
| `pointatlas-home/` | Vue 3 + Vite 融合新主页源码（顶栏收藏、印章库、星球库、消息栈、卡片窗与内嵌探索舞台） |
| `app/` | Windows 桌面摄像头、指尖检测、平面标定、投影窗口与音频播放 |
| `tests/`、`tools/` | 前后端自动化回归测试、部署自检（`check_deploy.py`）与实景评测脚本 |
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
- 可选抠图使用 [rembg 发布的 u2netp.onnx](https://github.com/danielgatis/rembg/releases/tag/v0.0.0) 和 [ONNX Runtime Web](https://www.npmjs.com/package/onnxruntime-web/v/1.22.0-dev.20250409-89f8206ba4)。来源、固定版本与校验值见 [安装脚本](tools/install_marquee.py)。再分发时请分别核对权重和运行库的许可及声明要求。
- 示范车票为团队原创图形（无乘客信息）；小猫（`chelsea`）与咖啡杯（`coffee`）来自 scikit-image CC0 公开样本，宇航员（`astronaut`）为 NASA 公域照片。[scikit-image 样本许可说明](https://scikit-image.org/docs/stable/api/skimage.data.html)

### 本机视觉模型说明（`local` 模式）

macOS 上可双击本目录的「启动探索网页.command」启动服务，随后访问 `http://127.0.0.1:18765/home/` 或 `http://127.0.0.1:18765/`。

本机识图需要两份 Qwen3-VL-4B-Instruct 权重和与操作系统、CPU 架构匹配的 `llama-server`。将服务程序及其依赖库放入 `models/qwen3-vl-4b/llama-b12602/` 或 `models/point-vision/llama-b12602/`，Windows 下文件名为 `llama-server.exe`，其他平台需要执行权限。下载下表权重并核对 SHA-256，放到指定位置后使用 `--deep` 验证。本机识图可离线运行，知乎检索仍需网络。也可配置 `POINTATLAS_VISION_PROVIDER=qwen` 或 `deepseek` 和对应凭证使用云端识图。

| 官方文件 | 本地位置 | SHA-256 |
|---|---|---|
| [Qwen3VL-4B-Instruct-Q4_K_M.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/Qwen3VL-4B-Instruct-Q4_K_M.gguf) | `models/qwen3-vl-4b/language.gguf` | `66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a` |
| [mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf) | `models/qwen3-vl-4b/vision.gguf` | `30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d` |

更多评测与验收记录：[查看陌生绘本逐点复验](docs/competition/陌生绘本单名称复验.html) · [首轮识别对比](docs/competition/点选识别对比.html) · [真实照片全链路评测报告](docs/competition/真实照片全链路评测报告.md) · [验收记录](docs/competition/验收记录.md)
