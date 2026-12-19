# 指间万象 · PointAtlas

**孩子叫不出名字，也能指着照片问「这是什么？」**

指间万象面向 **6–12 岁孩子和家长**。孩子点一下照片里好奇的地方，刘看山就跑到指尖落下的位置，帮忙认出眼前的东西，再去知乎找相关回答。孩子可以用语音或文字追问「为什么」。找到合适的回答后，家长可以打开「看依据」，和孩子一起读答主的原话。

[快速启动](#快速启动与部署自检) · [试试屋脊兽](#跟着屋脊兽问下去) · [记忆与隐私](#记忆与隐私) · [接入真实服务](#接入真实服务) · [现场部署](#同一-wifi-下的多人体验) · [开发与测试](#开发与测试)

![指间万象项目封面，刘看山站在孩子点选的屋脊兽旁，讲解卡下方可以查看出处和继续提问](docs/competition/assets/project_cover_16x9.png)

知乎黑客松 S3 · 湾区共创季 · 赛道 2「AI × 陪伴与交互」决赛入围作品。交互设计重点照顾 7–11 岁孩子，支持手机和电脑浏览器。

[项目简介](docs/项目简介.md) · [产品介绍](docs/competition/产品介绍.md) · [产品说明计划书 PDF](docs/competition/指间万象-产品说明计划书.pdf) · [赛事指南](https://hackathon-s3.event.zhihu.com/)

## 评委离线体验

Windows 64 位免安装包请先**完整解压**，双击 [00-一键体验指间万象.cmd](00-一键体验指间万象.cmd)。保留终端窗口，网页就绪后会自动打开屋脊兽示例。点蓝色圆点，再点「看依据」。[体验指南](01-评委体验指南.html)和[本地录屏](frontend/home/demo/pointatlas.mp4)也可直接打开。

离线模式沿用正式页面、会话校验和预设资料。安全复核不可用时，儿童可点预设示例和查看依据。需要追问或示例手记时，由家长完成验证，再从设置打开「体验完整示例」。设置中的「素材与署名」收录示例照片和印章信息。

从 GitHub 下载的源码不含 Windows 运行环境。按下节安装网页依赖后，可双击启动脚本或运行 python tools/launch_experience.py。开发者在 Windows x64 全新的网页虚拟环境中运行 python tools/package_source.py --windows 可生成含独立运行环境的评委包。省略 --windows 生成纯网页源码包。打包前需重新构建首页，产物和 SHA-256 校验值写入 dist/。

## 快速启动与部署自检

第一次体验只需 **Python 3.12 或更高版本**。仓库已包含构建好的主页。安装网页依赖后，用同一个 Python 环境启动服务即可。屋脊兽示例无需登录、API 密钥、摄像头或本机模型。

在项目根目录选择一组命令运行。已有虚拟环境可跳过第一行。准备现场演示时，建议先做[部署自检](#部署自检)。

**macOS / Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-explore.txt
.venv/bin/python run_explore.py
```

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-explore.txt
.\.venv\Scripts\python.exe run_explore.py
```

保留终端窗口，打开 **[屋脊兽示例](http://127.0.0.1:18765/home/?view=offline)**。按 `Ctrl+C` 停止服务。macOS 安装依赖后也可双击 [启动探索网页.command](启动探索网页.command)，它会直接打开互动示例。

### 跟着屋脊兽问下去

初次安装未配置语义复核时，看到「请家长来帮忙」可选 **「体验屋脊兽示例」**。儿童此时只能点选屋脊兽，阅读预先准备好的讲解。若想自由提问、拍照或换图，请家长长按 3 秒并解一道方程，验证后切换到家长模式。也可以[配置儿童探索的语义复核](#儿童探索的语义复核)后再体验。

家长模式或儿童语义复核可用时，可以继续体验完整流程。

1. **点照片右侧较大的那只小兽**，刘看山会告诉你它叫「屋脊兽」。打开「看依据」，能看到筑思想的《中国古建筑中的小构件大学问》。
2. **追问「它有什么用？」** 这次的回答会讲到木栓和铁钉。再看依据，资料换成了伯洛古建的《探索中国古建筑屋顶上的脊兽》。
3. **点「考考我」**，试试能否答对。再打开「查看示例手记」，看看刚才的发现。

> 这个示例由本地服务根据点位和问题匹配[两份留存资料](frontend/assets/sample-eaves.md)。原帖地址尚未核实，示例只展示作者、标题和摘录。它不调用在线识图或实时检索，也不写入个人手记或寻宝进度。

### 换成自己的照片

| 从这里开始 | 可以做什么 |
| --- | --- |
| [探索主页](http://127.0.0.1:18765/) | 自动进入 `/home/`。确认安全提醒后拍照，或上传自己的照片。点选物品后可以继续看局部，认错了可以改名称。 |
| [普通样图](http://127.0.0.1:18765/home/?view=sample) | 点屋檐上的小兽，体验实时识图和检索。与固定示例共用一张照片，回答和来源随检索结果变化。点「找宝藏点」会扫描整张照片，标出可继续探索的位置。 |
| [藏宝图](http://127.0.0.1:18765/home/?page=map) | 选一条线索，带着任务去找实物。回来拍下并指给刘看山看，记录寻宝进度。 |
| [发现手记](http://127.0.0.1:18765/home/?page=journal) | 翻看手记、邮票册和发现星图，按主题回顾提问与答主。家长可导出带图钉和署名的 PNG 手记，或生成探索周报。 |

儿童语义复核可用时，点灵感卡可以直接在应用里探索。要打开知乎原文，家长需长按 3 秒并解题，切换到家长模式。想把新问题带到知乎，可以生成提问草稿、下载标注图片，再由家长检查并自行发布。应用不会自动发帖。

## 一次回答是怎么来的

点一下杯柄和点一下杯口，问题可能完全不同。指间万象同时看整张图和落点附近的小块图，先判断是什么物品，再找孩子指的部位。检索时会把两者放在一起，必要时扩大到所属物品，再核对原文能否解释这个细节。

| 问题或情况 | 系统怎么回答 | 可以核对什么 |
| --- | --- | --- |
| 「它有什么用？」 | 优先用已有的知乎原文，证据不足时再检索。材料充足时，最多可以切换 3 位答主的视角。 | 「看依据」列出作者、标题和片段。原文角标用于定位，部分关联由文本相似度计算。 |
| 「旁边还有几只？」 | 判断为画面问题后，视觉服务结合缩小的整图、局部和问题作答。 | 「AI 看图观察」描述这张照片。混合回答中，知乎署名只对应有原文支持的部分。 |
| 找不到对应的知乎原文 | 各轮检索正常完成仍无可用材料时，可由配置好的补充模型提供独立讲解。 | 「看山小百科 · 第三方 AI 补充」不附知乎作者或链接。检索故障、隐私或安全拦截不会触发这项补充。 |

点选新位置会切换话题，旧请求晚到的文字和语音会被丢弃。实景取景可以引导孩子在安全范围内观察身边实物。上传相册照片时，引导会围绕画面展开，避免让孩子去摸或闻照片中的东西。

## 记忆与隐私

**刷新或再次点击已选中的「探索」，都会回到默认入口。** 当前照片、点位和对话会清空，已经写入的手记、图鉴和寻宝进度仍可查看。

| 记录 | 保存位置与范围 |
| --- | --- |
| 当前照片的对话 | 服务端会话保留最近 16 轮。追问时优先选取当前物品最近 8 轮，再按相关性补充最多 2 条记录，上下文最多 1,200 字。 |
| 同一标签页刷新 | 浏览器在 `sessionStorage` 中短暂保存一次性页面标识，供服务端沿用限流计数。新版页面不在此保存照片预览或问答内容。 |
| 刘看山的跨图记忆 | 浏览器 `localStorage` 保存讲解偏好、最多 6 张照片的探索摘要、当前任务和最近 12 条寻宝记录。需要时将筛选后的记忆同步到当前会话。 |
| 藏宝图、图鉴与手记 | 同一浏览器按站点保存，寻宝进度按任务 ID 关联。手记最多保留 60 篇，最近 24 篇可保留大图，空间紧张时优先保留文字。 |

- **刷新**不会重新上传上一张照片、重发问题、重播讲解或重复发放印章。重新进入主页时会再做启动检查，儿童每次打开相机前都有安全提醒。
- **网站更新**时，沿用相同协议、域名、端口和兼容的[存储键](pointatlas-home/src/config.js)，通常可以继续读取本机记录。修改任务 ID 要考虑旧进度的对应关系。换设备、换浏览器或清除站点数据后，登录知乎也无法恢复这些本机记录。重要手记建议先导出。
- **共用设备**时，家长可在设置里清空本机陪伴记忆、手记和寻宝进度。独立探索页管理的已有图鉴印章仍会保留。
- **拍摄前**请避开人脸、门牌和证件。服务接受 JPEG、PNG、WebP，单张上限 8 MiB 和 1,600 万像素，处理时去除 EXIF。浏览器会为超过 500 KB 的普通照片生成等比例 JPEG 上传副本，目标大小为 500,000 字节以内，预览保留原图。内置屋脊兽示例保持原文件，浏览器不支持压缩或转换失败时沿用原上传流程。`local` 指运行服务的机器。使用云端识图、讲解或语音服务时，相应的图片、文本或录音会交给所选服务处理。

## 接入真实服务

**先配知乎检索，就可以用文字验证真实来源。** 即使没有视觉模型，也能点灵感卡，或在点图后选「填写名称」输入「咖啡杯」，核对答主和原文。想让孩子只指不说，再配一个识图服务。

服务读取进程环境和根目录的 `.env`。仅在没有该文件时复制 [`.env.example`](.env.example)，取消所需配置行的注释并填入自己的值。已有的同名配置直接修改，模板未列出的键可按下表补充。保存后重启服务。**密钥仅保存在服务端，不要提交 `.env` 或写进前端构建变量。**

| 能力 | 在服务端配置 |
| --- | --- |
| 知乎检索和直答 | 用运行服务的系统账户安装并认证 `zhihu-cli`，或设置开放平台的 `POINTATLAS_ZHIHU_ACCESS_SECRET`。同时配置时优先走 CLI，CLI 不可用时可切换到 HTTP API。 |
| 本机识图 | 默认 `POINTATLAS_VISION_PROVIDER=local`。准备 [Qwen3-VL 权重与推理程序](#本机识图)，无需云端视觉密钥。 |
| 云端识图 | `POINTATLAS_VISION_PROVIDER=qwen` 配 `POINTATLAS_QWEN_VISION_API_KEY`，或 `POINTATLAS_VISION_PROVIDER=deepseek` 配 `POINTATLAS_DEEPSEEK_API_KEY`。 |
| 讲解与追问 | 首讲、追问和多观点默认由千问根据知乎搜索返回的片段生成。设置 `POINTATLAS_QWEN_TEXT_API_KEY` 启用文本通道，默认模型为 `qwen-plus`。只有手动设置 `POINTATLAS_NARRATION_PROVIDER=zhida` 并重启，才会使用知乎直答 `zhida-fast-1p5`。 |
| 语音 | 默认 `POINTATLAS_REMOTE_TTS=0`，网页只显示文字。开启并配置定制语音后才能朗读。语音输入优先走百炼转写，未启用时可用浏览器支持的语音识别，也可以打字。 |
| 知乎登录 | 只在需要账号昵称、收藏等功能时配置 OAuth。匿名探索可用。 |

### 儿童探索的语义复核

默认的 `POINTATLAS_NARRATION_PROVIDER=qwen` 模式不调用知乎直答。知乎搜索和千问仍各自计量。搜索接口提供摘要，程序从中选择能支持回答的片段，把讲述与作者、标题、链接分开处理。千问超时或输出不合格时，只有通过核对和儿童安全审核的片段才能作为摘录。材料不足会继续查找或提示没有合适资料。独立的 AI 补充不显示知乎署名。切换讲解模型后，已启用的千问审核、引导和出题通道仍可使用。

主页和独立探索页都通过 [健康接口](http://127.0.0.1:18765/api/explore/health) 检查实际讲述所用的 Qwen 复核通道。服务端设置 `POINTATLAS_FOLLOWUP_PROVIDER=qwen`（也支持 `bailian`）、`POINTATLAS_NARRATION_AUDIT=true` 和有权调用文本模型的 `POINTATLAS_QWEN_TEXT_API_KEY`，保存后重启。默认模型为 `qwen-plus`，可用 `POINTATLAS_QWEN_TEXT_MODEL` 和 `POINTATLAS_QWEN_TEXT_WORKSPACE` 指定模型与工作区。单独配置 Ollama 或 DeepSeek 无法启用这项复核。

- **可用性**取决于有效的模型回复。近期讲述即使被模型否决，也说明复核通道可用。通道关闭、未配置、超时、响应异常或无法确认时，儿童只能点选屋脊兽示例。家长需完成验证才能切换模式。确定性内容过滤始终生效。
- **自检可能产生模型调用费用**，包括页面复检和下方部署自检。健康接口优先复用近期复核状态，可用时缓存 30 秒，不可用时缓存 8 秒。启用并配置通道后，没有有效缓存或近期复核记录时，自检会向同一模型发送一句固定短句，最多生成 24 个 token，最长等待 2.5 秒。同一服务进程的并发自检共用一次请求，不发送用户照片、提问或会话内容。
- **演练离线**可设置 `POINTATLAS_MODERATION_OFFLINE=1` 并重启。健康接口会跳过模型探测，返回 `moderation=offline` 和 `moderation_reason=forced`。演练后改回 `0` 并重启，再确认 `moderation=ready`。

<details>
<summary>展开模型、语音、检索和登录的详细配置</summary>

| 模块 | 配置与默认行为 |
| --- | --- |
| 知乎 CLI | `POINTATLAS_ZHIHU_CLI` 可指定可执行文件的绝对路径。`POINTATLAS_ZHIHU_TIMEOUT` 默认 10 秒。多个 HTTP 凭证可写在 `POINTATLAS_ZHIHU_ACCESS_SECRETS`，以逗号或空白分隔。凭证失效时支持轮换，额度耗尽时不会轮换。 |
| 视觉模型 | `POINTATLAS_QWEN_VISION_MODEL` 默认 `qwen3-vl-plus`。`POINTATLAS_DEEPSEEK_VISION_MODEL` 缺省读取 `DEEPSEEK_VLM_MODEL`，再回退到 `deepseek-flash`。DeepSeek 密钥也可从 `DEEPSEEK_API_KEY` 读取。 |
| 百炼密钥 | `POINTATLAS_QWEN_TEXT_MODEL` 默认 `qwen-plus`。没有专用文本密钥时会尝试视觉密钥。文本和视觉还可依次复用 `POINTATLAS_BAILIAN_TTS_API_KEY`、`DASHSCOPE_API_KEY`。按实际授权选择。 |
| 第三方 AI 补充 | `POINTATLAS_FALLBACK_LLM_ENABLED` 默认 `true`，需有可用模型。可复用已启用的 Qwen 追问通道，或同时填入 `POINTATLAS_FALLBACK_LLM_BASE_URL`、`POINTATLAS_FALLBACK_LLM_MODEL`、`POINTATLAS_FALLBACK_LLM_API_KEY`。地址使用 HTTPS 的 OpenAI 兼容聊天接口完整路径。独立配置不完整时停用补充。 |
| 定制朗读 | 设置 `POINTATLAS_REMOTE_TTS=1`。默认 `POINTATLAS_TTS_PROVIDER=loopback` 连接本机 `127.0.0.1:17860` 的语音进程。选 `bailian` 时填写 `POINTATLAS_BAILIAN_TTS_API_KEY` 和 `POINTATLAS_BAILIAN_TTS_VOICE`，音色须绑定 `qwen-audio-3.1-tts-flash`。工作区 `POINTATLAS_BAILIAN_TTS_WORKSPACE` 可选。 |
| 语音追问 | `POINTATLAS_BAILIAN_ASR_MODEL` 默认 `qwen3-asr-flash`。`POINTATLAS_BAILIAN_ASR_API_KEY` 和 `POINTATLAS_BAILIAN_ASR_WORKSPACE` 留空时复用百炼朗读配置。有可用密钥时默认启用，设 `POINTATLAS_REMOTE_ASR=0` 可关闭百炼转写。 |
| OAuth 登录 | 同时设置 `ZHIHU_OAUTH_APP_ID`、`ZHIHU_OAUTH_APP_KEY` 和 `ZHIHU_OAUTH_REDIRECT_URI`。回调地址与登记值保持一致，路径为站点根目录 `/`。用户登录与服务端的检索授权分别配置。 |

</details>

### 部署自检

以下命令从根目录运行。Windows 将 `.venv/bin/python` 换成 `.\.venv\Scripts\python.exe`。

```sh
.venv/bin/python tools/check_deploy.py --json
```

自检会在进程内访问页面、静态资源、健康接口和会话接口，无需先开网页服务。去掉 `--json` 可看文字报告。

- **`warn`** 表示有功能受限。新安装缺少本机模型、知乎通道或抠图资源时仍可体验屋脊兽示例。
- **`fail`** 时退出码为 1。先按报告核对依赖、主页产物、模型文件或指定的云端凭证。
- **验证线上能力**时，先看 [运行状态](http://127.0.0.1:18765/api/explore/health)，再用普通样图实际点一次屋檐上的小兽，检查名称、作者和原文片段。自检不会向云端发图或实际搜索，服务商的授权、连通性和额度要通过真实请求确认。

### 本机识图

<details>
<summary>安装 Qwen3-VL-4B-Instruct 和 llama-server，两份权重合计约 2.75 GiB</summary>

将与操作系统和 CPU 架构匹配的 `llama-server` 及依赖库放在 `models/qwen3-vl-4b/llama-b12602/`。也支持 `models/point-vision/llama-b12602/`。Windows 使用 `llama-server.exe`，其他平台请确保程序可执行。

将下表文件下载到 `models/qwen3-vl-4b/`，按本地文件名保存并核对 SHA-256。

| 官方文件 | 本地文件名 | SHA-256 |
| --- | --- | --- |
| [Qwen3VL-4B-Instruct-Q4_K_M.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/Qwen3VL-4B-Instruct-Q4_K_M.gguf) | `language.gguf` | `66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a` |
| [mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/blob/1cd86afb9a95c410a6038ab3b40d8b578c892266/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf) | `vision.gguf` | `30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d` |

将 `POINTATLAS_VISION_PROVIDER` 设为 `local`，在启动网页服务前运行深度自检。它会单独启动推理进程，用咖啡样图实际识别一次，结束后关闭该进程。请预留足够内存。本机识图可以离线运行，实时知乎检索仍需联网。

```sh
.venv/bin/python tools/check_deploy.py --deep --json
```

首次启动失败时检查模型日志。已就绪的模型进程意外退出后，服务约每 15 秒检查一次，尝试恢复后至少等待 5 分钟再试。印刷文字识别在 macOS 上优先使用系统 Vision 框架，其他平台可另装 RapidOCR。

</details>

### 浏览器抠图资源（可选）

<details>
<summary>安装点选时的主体光晕效果，约 25.4 MiB</summary>

浏览器在本地分割主体，缺少资源时仍可按区域聚焦。这个模型只负责视觉效果，物体名称由识图服务给出。

```sh
.venv/bin/python tools/install_marquee.py
.venv/bin/python tools/install_marquee.py --check
```

脚本核对大小和 SHA-256，发现已有文件不匹配时会停止。离线安装可复制同版环境的 `frontend/assets/models/u2netp/` 和 `frontend/assets/vendor/marquee/`，再运行第二条命令。安装后重启服务。独立页 `/?marquee=1` 显示耗时，`/?marquee=0` 关闭效果。

</details>

## 同一 WiFi 下的多人体验

手机和电脑可以访问同一个探索服务。默认地址 `127.0.0.1` 只供本机使用。局域网演示可用 `.venv/bin/python run_explore.py --host 0.0.0.0`，其他设备访问 `http://服务器局域网地址:18765/home/`。用手机浏览器拍照和录音时，建议通过受信任的 HTTPS 地址访问。相机权限受限时可选相册上传。

**公开部署只暴露 [`run_explore.py`](run_explore.py) 提供的页面与接口。** 保持页面和 API 同源，使用单个工作进程。会话和限流计数都在进程内。调试接口、`/outputs` 和项目目录都应留在内网。

50 人同时体验时，建议从 [屋脊兽示例](http://127.0.0.1:18765/home/?view=offline) 进入，个人照片分批尝试。示例有本地配套内容。个人照片需要现场识图，单槽每张占用 3 秒时，21 秒内理论上至多处理 7 张，检索和讲解还需要时间。扩大排队名额无法提高模型吞吐。

[共享网络回归](tests/test_shared_wifi.py)覆盖同一出口 IP 下 50 个会话同时点选，使用模拟上游。现场体验还取决于网络、模型响应与服务商额度。遇到 `429` 时按 `Retry-After` 给出的秒数等待，反复刷新仍会消耗共享额度。

<details>
<summary>查看反向代理、会话回收、请求限额与排队规则</summary>

- 用 `POINTATLAS_EXPLORE_HOST`、`POINTATLAS_EXPLORE_PORT` 设置**监听地址和端口**，命令行参数优先。由可信反向代理终止 HTTPS 时加 `--proxy-headers`，或设 `POINTATLAS_PROXY_HEADERS=true`。用 `FORWARDED_ALLOW_IPS` 指定可信代理地址，避免所有访客都被识别为同一个代理。
- 主页和内嵌探索页在同一标签页内**按需共用会话**。灵感、星球和藏宝图的公开数据缓存 90 秒，健康检查与登录状态单独读取。离开页面时尝试释放会话，60 秒内重新操作可沿用限流计数。刷新后首次操作走正常建会话流程，无需额外请求恢复接口。
- 单进程默认最多保留 **128 个活动会话**（`POINTATLAS_SESSION_LIMIT`）。未认领的新页面 30 秒过期，已使用的会话闲置 20 分钟过期。满员时优先回收空闲至少 120 秒且没有进行中请求、排队点选或后台任务的最久未用会话。所有人都在使用时，新访客收到 429。被回收的旧凭证会收到 401，页面需重新建会话。
- 新版页面离开时不申请保留对话。旧客户端可显式申请暂存，最长 5 分钟，份数受会话上限约束，图片合计不超过 64 MiB。

以下额度按滚动 60 秒计算，同一出口 IP 的设备共享最后一列的额度。

| 请求 | 每个有效会话 | 每个出口 IP |
| --- | ---: | ---: |
| 创建会话 | — | 240 次 |
| 读取灵感、读取藏宝图 | — | 各 120 次 |
| 点选与流式点选合计 | 60 次 | 360 次 |
| 上传、语音识别、雷达、问答、视角切换、分类、自定义宝藏、手记延伸阅读 | 各 60 次 | 各 240 次 |
| 朗读 | 180 次 | 720 次 |

`POINTATLAS_POINT_IP_FACTOR` 只调整有效点选的共享额度，默认值为 6。过期或无效的 Bearer 凭证按 IP 和接口组单独计数，每分钟最多 240 次，便于服务重启后客户端收到 401 并重建会话。停止任务和释放会话不消耗上表额度。藏宝图普通读取公开，强制刷新需要会话，5 分钟内复用刚生成的结果。

- HTTP 并发上限默认 1024（`POINTATLAS_HTTP_CONCURRENCY`），包含浏览器保持的连接。工作进程保持为 1。
- 点选同时处理 24 个，另有 32 个排队名额，最多等 7 秒。排队时间计入 21 秒总预算。排队超时返回 429，已开始的点选耗尽预算会返回 `unavailable`。评估成功率时应检查流式结果中的 `status`。
- 本机视觉模型保持单槽。模型忙时，后台整图预分析推迟到首次点选，最多同时准备两张照片的识别任务。不同会话各自保留照片和结果。
- 图片和语音共用 24 个上传名额，最多等 6 秒，同时解码最多 3 张图。调高上传或解码并发会增加内存占用。
- 并发参数和取值范围见 [环境配置示例](.env.example)。越界时回退默认值，修改配置后重启生效。

同机 Nginx 直接接收访客请求时，可在现有 HTTPS 站点中配置以下转发，并在应用侧设置 `POINTATLAS_PROXY_HEADERS=true`、`FORWARDED_ALLOW_IPS=127.0.0.1`，只监听回环地址。若前方还有 CDN 或其他代理，先按实际拓扑确定可信来源。

```nginx
location / {
    proxy_pass http://127.0.0.1:18765;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    client_max_body_size 9m;
}
```

语音合成与识别默认各允许 4 个并发请求，可分别设置 `POINTATLAS_TTS_CONCURRENCY` 和 `POINTATLAS_ASR_CONCURRENCY`，范围 1–16。识别最多等待 12 秒。合成最多排队 64 项、等待 20 秒，优先播放首段，续段等待 5 秒后优先于新请求。改动配置后重启服务。

</details>

## 开发与测试

### 从哪里改

| 要改的部分 | 从这些文件开始 |
| --- | --- |
| 主页、手记、藏宝图和家长模式 | [Vue 3 源码](pointatlas-home/src/) · [状态与页面切换](pointatlas-home/src/store/home.js) · [探索舞台](pointatlas-home/src/components/ExploreStage.vue) |
| 点选、对话和刘看山 | [探索页](frontend/explore.html) · [交互脚本](frontend/assets/explore.js) · [页面会话](frontend/assets/page-session.mjs) · [3D 形象](frontend/assets/mascot3d.js)。不支持 WebGL 时使用手绘线稿。 |
| 接口、会话和限流 | [FastAPI 应用](backend/explore_web.py) · [探索路由](backend/explore_routes.py) · [HTTP 策略](backend/explore_http.py) |
| 识图、检索和回答 | [物品与细节](backend/agents/object_detail.py) · [画面追问](backend/agents/photo_followup.py) · [知乎检索](backend/agents/zhihu_search.py) · [证据匹配](backend/agents/source_match.py) · [讲解](backend/agents/explanation.py) |
| 连续对话和语音 | [陪伴记忆](backend/agents/companion_memory.py) · [讲述与模型选择](backend/agents/zhida_narrator.py) · [转写](backend/explore_asr.py) · [合成](backend/explore_speech.py) |

### 调试与构建主页

访问 `/` 会跳转到 `/home/`，保留示例、手记和藏宝图等页面参数。知乎登录仍由根路径先处理回调。主页通过 [`ExploreStage.vue`](pointatlas-home/src/components/ExploreStage.vue) 从 `/explore-page` 加载探索界面，从 `/assets/` 加载样式和脚本。修改共用交互后，检查从根地址进入首页和点选探索是否正常。修改 Vue 组件时，保持后端运行，在另一个终端执行以下命令。

```sh
cd pointatlas-home
npm ci
npm run dev
```

打开 Vite 输出的地址，默认端口为 `5173`。[开发代理](pointatlas-home/vite.config.js)指向 `127.0.0.1:18765`。发布前，在 `pointatlas-home/` 运行 `npm run build:home`，将构建结果同步到 [`frontend/home/`](frontend/home/)。请在源码中修改界面，直接编辑构建文件会在同步时被覆盖。

### 回归测试

回到项目根目录。先验证屋脊兽示例、旧版会话兼容性和共享网络，再用 Node.js 运行前端测试，检查刷新重置和同图追问。

```sh
PYTHONPATH=.:tests .venv/bin/python -m unittest tests.test_explore_example tests.test_dialogue_reload tests.test_shared_wifi
node --test tests/frontend/*.test.cjs
```

<details>
<summary>展开网页后端回归命令</summary>

在 macOS 或 Linux 上逐个运行网页相关测试模块。Windows PowerShell 可先设 `$env:PYTHONPATH='.;tests'`，再用 `.\.venv\Scripts\python.exe -m unittest tests.test_explore_example` 的形式逐个运行。

```sh
for module in \
  tests.test_point_vision tests.test_object_detail tests.test_source_match \
  tests.test_explanation tests.test_explore_web tests.test_finals_features \
  tests.test_zhida_narrator tests.test_guide_dialogue tests.test_single_point_name \
  tests.test_explore_session tests.test_explore_timing tests.test_vision_optimization \
  tests.test_zhihu_oauth tests.test_planets_and_fallback tests.test_fallback_algorithm \
  tests.test_check_deploy tests.test_explore_reliability tests.test_treasure_map \
  tests.test_shared_wifi tests.test_point_queue tests.test_explore_capacity tests.test_source_context_mismatch \
  tests.test_topic_explain tests.test_zhihu_cli_auth tests.test_explore_example \
  tests.test_explore_health tests.test_companion_memory_and_asr tests.test_narration_audit \
  tests.test_voice_venue tests.test_companion_context tests.test_photo_followup \
  tests.test_dialogue_resilience tests.test_page_session tests.test_dialogue_reload \
  tests.test_journal_related
do
  PYTHONPATH=.:tests .venv/bin/python -m unittest "$module" || break
done
```

自动化回归、真实知乎搜索、公网部署和 Windows 真机分别验收，历史报告中的数字只适用于当时的版本和环境。

</details>

<details>
<summary>离线安装、旧版迁移和静态资源维护</summary>

要**离线安装网页依赖**，在与目标机操作系统、CPU 架构及 Python 版本一致的联网设备执行第一行。把生成的目录复制到目标机项目的同级目录，创建虚拟环境后执行第二行。

```sh
.venv/bin/python -m pip wheel -r requirements-explore.txt --wheel-dir ../pointatlas-wheels
.venv/bin/python -m pip install --no-index --find-links ../pointatlas-wheels -r requirements-explore.txt
```

只有沿用旧配置前缀的设备需要**迁移旧版配置**。先停止本地服务，将系统环境、服务配置和启动脚本中的旧前缀改成 `POINTATLAS_`，保留原值。根目录 `.env` 由[迁移工具](tools/migrate_namespace.py)处理。输入原配置前缀，不含末尾下划线。先预览，核对无冲突后再执行带 `--apply` 的一行。

```sh
read -r OLD_PREFIX
.venv/bin/python tools/migrate_namespace.py --from-prefix "$OLD_PREFIX"
.venv/bin/python tools/migrate_namespace.py --from-prefix "$OLD_PREFIX" --apply
```

PowerShell 用 `$OLD_PREFIX = Read-Host '原配置前缀'` 读取前缀。工具在改写配置前备份到 `.env.pre-pointatlas`，将默认书籍索引复制为 `pointatlas.sqlite3`，保留原库及自定义路径。迁机时一并复制数据目录中的 `.video-seed-v1`。如需迁移临时音频，在预览和执行时都加 `--cache-dir` 并指定原临时目录。配置备份及本机数据不要入库。

页面和 API 响应使用 `no-store`，带构建哈希的**主页静态资源**可长期缓存，其他静态文件通过 ETag 复核。更新两端共用的 WOFF2 字集时，安装 `fonttools[woff]` 后运行 `python tools/build_web_fonts.py`，保留原字体与授权文件。

</details>

## 资料与素材来源

- **设计与验收** · [前端功能与交互接口清单](docs/前端功能与交互接口清单.md) · [真实照片全链路评测](docs/competition/真实照片全链路评测报告.md) · [点选识别对比](docs/competition/点选识别对比.html) · [陌生绘本复验](docs/competition/陌生绘本单名称复验.html) · [分阶段验收记录](docs/competition/验收记录.md)
- **刘看山** · [原图素材](assets/kanshan/)来自[赛事官方三视图包](https://hackathon-s3.event.zhihu.com/assets/kanshan-three-views.zip)。公开演示请选用有权展示的图片，注明采用的知乎作者和原文出处。
- **故宫屋檐** · Jan Bockaert 摄影，项目版本经过裁切和调色，按 CC BY-SA 2.0 共享。[照片及两份讲解资料的署名](frontend/assets/sample-eaves.md)分别列出，照片许可仅适用于照片。
- **灵感配图、测试素材和印章** · 示范车票由团队绘制。小猫与咖啡杯为 CC0 样本，宇航员为 NASA 公域照片。参见 [scikit-image 样本说明](https://scikit-image.org/docs/stable/api/skimage.data.html)及[印章来源与许可](docs/stamp-art-pack/reports/写实照片印章-来源与许可.md)。
- **浏览器资源** · [Three.js 许可](frontend/assets/three-LICENSE.txt) · [u2netp.onnx](https://github.com/danielgatis/rembg/releases/tag/v0.0.0) · [ONNX Runtime Web](https://www.npmjs.com/package/onnxruntime-web/v/1.22.0-dev.20250409-89f8206ba4)。抠图资源的固定版本与校验值见[安装脚本](tools/install_marquee.py)，再分发时请逐项核对许可。
