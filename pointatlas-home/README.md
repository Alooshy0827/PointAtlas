# 指间万象 · 新主页前端

Vite + Vue 3 实现的 PointAtlas 新主页。构建产物为纯静态文件，由现有 FastAPI 探索服务挂载。

## 运行

```sh
npm ci
npm run dev      # 开发：http://127.0.0.1:5173 ，/api 代理到 127.0.0.1:18765
npm run build    # 产出 dist/
```

开发期需要本机探索服务在 `127.0.0.1:18765` 运行（`run_explore.py`）。主页从该服务加载探索界面、字体和示例素材。服务未启动时，先启动服务再刷新页面。

## 更新本地服务中的主页

在本目录运行 `npm run build:home`。脚本先生成 `dist/`，再同步到 FastAPI 的 `frontend/home/`，刷新 `/home/` 即可查看。探索页的脚本、共享字体和示例图片由同源服务提供。

同步时先复制新资源，再更新入口。脚本只移走旧的 Vite 哈希脚本、样式和已改用共享路径的旧字体，备份到 `data/cache/` 下独立目录。正在使用旧版的标签页需刷新后加载新资源。其他文件原样保留。

`/api/version` 返回构建时的 Git 提交号、工作区状态和时间。若有未提交修改，`dirty` 为 `true`。后续单独提交静态产物时，提交号会自然领先于构建时的源码版本。

## 视觉与结构

**探索流程已经装进主页**：探索页的 DOM、样式与脚本在运行时挂进同一个文档，
不再有页面跳转——点镜头里的东西就直接开始「这是什么」的过程。

| 层 | 内容 |
|---|---|
| 探索页（`.explore-root`） | 整屏摄像头、看山、点选、识别、证据链、讲述、底部操作栏 |
| 主页导航 | 探索、手记、藏宝图、教程、模式切换和设置 |

儿童每次打开镜头前都要确认安全提醒。用 `/?view=sample` 进入示例首页，用 `/?page=journal&view=stars` 打开发现星图。选图后先点照片里的细节，查找结果和文字追问留在同一页。点「今天有什么」可打开灵感卡。

### 合并是怎么做的

- **DOM**：从探索页 HTML 取 `#call` 注入（开发和生产环境均使用 `GET /explore-page`）。
- **样式**：把 `explore.css` 拉回来后按 `.explore-root` 作用域化（`lib/scopeCss.js`），
  避免两套类名互相污染；主页自己与探索页同名的 8 个类加了 `h-` 前缀。
- **脚本**：探索页的 `explore.js` 是自启动的 IIFE，DOM 就位后再加载。
- **层级**：探索页自身最高到 99，主页悬浮窗用 110 以上。

> 探索页本体（`D:\Project\PointAtlas\frontend`）没有被改动结构，只在 `explore.css` 末尾追加了蓝色暖绒感主题、
> 扩大了推荐点热区、放慢并丰富了证据链动画。

### 纸感与主操作

底色与卡片都叠一层 SVG 纸张颗粒（`--grain`）并加柔和纸边；暖黄全页只给一个主操作。

## 目录

```
src/
  App.vue                 页面骨架
  config.js               接口地址、存储键、印章阶段、回访间隔
  components/
    ExploreStage.vue      把探索页的 DOM / 样式 / 脚本装进主页
    TopBar.vue            顶栏：今天有什么 / 印章库 / 星球库
    CardSheet.vue         卡片悬浮窗（设置入口也在这里）
    CardDeck.vue          卡片区
    TopicOverlay.vue      灵感讲解、原文出处与重试
    StampLibrary.vue      印章库
    PlanetLibrary.vue     星球库
    StampDetail.vue       印章详情
    TypeDialog.vue        打字提问
    SettingsDialog.vue    设置
  store/home.js           状态机与动作
  lib/api.js              探索服务客户端
  lib/scopeCss.js         把探索页样式作用域化
  lib/atlas.js            图鉴 v1+v2 读写、阶段推导、待回访
  lib/memory.js           陪伴记忆读写
  lib/speech.js           浏览器语音合成
  lib/recorder.js         16kHz WAV 录音
  lib/storage.js          本机存储容错封装
  lib/format.js           日期格式化
  data/seed.js            文案、适龄过滤、灵感来源标记
  data/planets.js         星球本地兜底定义与分组计算
  assets/mascot/          mascot3d.js + three.module.min.js（复用探索页）
docs/
  调用树与兜底策略.md      对外调用链与每一层的降级路径
```

## 状态机

三种基础状态由数据推导，不靠人工切换：

| 状态 | 条件 | 开场与卡片 |
|---|---|---|
| `cold` 首次使用 | 无记忆且无印章 | 自我介绍；示范图卡 + 2 张知乎卡 |
| `review` 待回访 | 有到期印章 | 提起淡化的印章；印章卡 + 知乎卡 + 任务卡 |
| `memory` 记忆开场 | 有历史探索 | 提起上次发现；知乎卡 + 印章卡 + 任务卡 |

覆盖层按需叠加，包括 `topic` 灵感讲解、`stamps` 印章库、`planets` 星球库和 `detail` 印章详情。

### 演示开关

路演第一屏是冷启动，要演示记忆开场需要预置记忆。地址带参数即可：

- `?seed=memory` 预置记忆与印章（不含任何知乎答主）
- `?seed=review` 同上，另加一枚到期印章
- `?overlay=topic|stamps|planets|detail|type|settings` 直接打开对应层
- `?overlay=planets&planet=animal` 直接打开某个星球
- `?stage=talk|cards` 直接停在某个呼出阶段
- `?ar=0.3,0.5` 直接落一个好奇点

已有真实数据时不会覆盖。

## 印章库

- 按成长阶段筛选：全部 / 见到 / 聊过 / 讲得出 / 待回访。
- 每枚印章显示名称、阶段、所属星球。
- 点开是印章详情：成长轨迹三格、上次探索时间、下次回访时间、出处（答主与原文链接）。
- 详情页的主操作是「去回访」或「再拍一次」，带印章名进入探索页。

### 回访流程

回访不是「点一下就算完成」。真正回访后探索页会更新 `atlas.v1` 的 `ts`，主页下次启动时由 `syncGrowth()` 识别到 `ts` 前进，记一次回访并按间隔表推后下次回访时间。

## 星球库

印章按主题落到不同星球。**定义与分类都由后端提供**，前端只做缓存与兜底：

| 接口 | 用途 |
|---|---|
| `GET /api/explore/planets` | 星球定义（名称、说明、配色、收集目标） |
| `POST /api/explore/topic/classify` | 印章归类，返回 `{label: {planet, source}}` |

服务端分类链路：规则关键词 → 规则判不出来时调知乎搜索，用真实检索结果重新计分。
`source` 为 `rules` 或 `zhihu_search`。前端把服务端结果缓存到 `pointatlas.home.planets.v1`；
后端不可达时退回本地关键词规则，且**本地结果不写缓存**，后端恢复后会自动重试。

星球分组：动物、植物、太空、建筑、自然、生活，加一个「迷雾星球」承接判不出来的印章。
每个星球默认目标 6 枚，集满点亮。

完整的调用树与兜底策略见 [`docs/调用树与兜底策略.md`](docs/调用树与兜底策略.md)。

## 数据契约

### 接口（`/api/explore`）

| 接口 | 用途 |
|---|---|
| `POST /session` | 每标签页短期会话，取 token |
| `POST /memory` | 用本机记忆注水（`MemorySync` 严格校验，只发 `long_term` / `persona`） |
| `GET /memory` | 读取陪伴记忆 |
| `GET /inspirations` | 返回适龄知乎热榜问题和精选灵感。题目链接不作为讲解出处 |
| `POST /asr` | 语音转写（16kHz 单声道 WAV，≤ 1.5 MB） |
| `POST /topic/explain` | 提交灵感卡的 `title` 获取无图讲解。只展示本次返回的署名和知乎原文链接，第三方 AI 补充单独标注 |

### 本机存储

| 键 | 写入方 | 内容 |
|---|---|---|
| `pointatlas.companion.memory.v1` | 探索页 | `{long_term, persona}`，主页只读 |
| `pointatlas.atlas.v1` | 探索页 | 印章列表，决定「有哪些印章」 |
| `pointatlas.atlas.v2` | 主页 | `{label: {stage, reviews, r, due_at, ts}}` 成长字段 |
| `pointatlas.home.events.v1` | 主页 | 事件记录，限 40 条 |
| `pointatlas.home.prefs.v1` | 主页 | 朗读开关 |

v1 → v2 兼容：按旧印章是否通过挑战推导阶段（通过 → 讲得出，未通过 → 聊过），不清空已有收藏。探索页清空收藏后主页随之清空。

## 3D 看山

复用探索页的 `mascot3d.js`。当前接线：

| 触发 | 动作 / 状态 |
|---|---|
| 主页启动 | `wave` 挥手 |
| 打开知乎卡 | `mood: curious` + `point` 指向 |
| 朗读中 | `speaking: true` |
| 讲解加载中 / 语音转写中 | `busy: true` |
| 26 秒无操作 | `asleep: true` 打盹 |
| 任意点击或按键 | 唤醒 |

没有 WebGL 时回退静态线稿。

## 设计红线落实

1. **暖黄唯一主操作**：全页只有 `.cta` 使用 `--yellow`。
2. **纸感**：底色与卡片都叠纸张颗粒，卡片加柔和纸边。
3. 在「今天有什么」里选问题可以直接阅读讲解。「去拍实物」收起弹层，回到当前探索画面。
4. **儿童隐私**：零登录、无服务端账号；数据只存本机；设置里可一键清空。
5. 讲解暂不可用时保留题目并允许手动重试。没有匹配原文时，页面不展示答主和链接。

## 已知缺口

| 缺口 | 现状 | 需要 |
|---|---|---|
| 记忆开场取相关灵感卡 | 按关键词匹配热榜和精选题目，相关性与原文命中分别判断 | 更多适龄问题 |
| 主页朗读 | 用浏览器语音合成 | 主页无法复用 `/api/explore/speech`（该接口要求活动指认会话，且本机未开启远程语音） |
| 热榜儿童适龄 | 本地启发式过滤（黑名单 + 友好词排序） | 人工复核的「儿童好奇池」 |
| 星球分类 | 后端规则 + 知乎搜索；后端不可达时退回本地关键词 | 已接入 `POST /api/explore/topic/classify` |
| 「拍一张」携带话题 | 探索页暂不读取 `topic` / `demo` 参数 | 探索页接入 |
| 3D 看山情绪 | 只接了 ready / curious / loading / speaking / asleep | 接入更多情绪与动作 |

## 素材来源

- 刘看山 3D：`frontend/assets/mascot3d.js` + `three.module.min.js`（MIT，许可证见 `src/assets/mascot/three-LICENSE.txt`）
- 刘看山线稿：`frontend/assets/kanshan-line-front.png`，裁切自赛事官方三视图
- 示范图：`sample-cat / ticket / coffee / astronaut`，来源与许可见正式项目 README
- 字体：ZCOOL KuaiLe（OFL）
