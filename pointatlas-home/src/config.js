// 运行期配置：开发期由 vite 代理到本机探索服务，生产期与探索页同源托管。
export const API_BASE = import.meta.env?.VITE_API_BASE || '/api/explore'

// 探索页地址：主页的「拍一张」「传照片」「去拍实物」都跳到这里。
// 生产期探索页由后端挂在 / ；开发期主页跑在 5173，需要指向本机探索服务。
export const EXPLORE_URL = import.meta.env?.VITE_EXPLORE_URL || '/'

// 探索流程已经装进主页：这两项用来把探索页的 DOM、样式与脚本取回来。
// 开发期由 vite 代理到本机探索服务，生产期与主页同源。
export const EXPLORE_HTML_URL = import.meta.env?.VITE_EXPLORE_HTML || (import.meta.env?.DEV ? '/explore-page' : '/')
export const EXPLORE_ASSET_BASE = import.meta.env?.VITE_EXPLORE_ASSETS || '/assets/'

// 本机存储键。探索页写入 v1 键，主页只读不改；成长字段写 v2 键。
export const KEYS = {
  memory: 'pointatlas.companion.memory.v1',
  atlasV1: 'pointatlas.atlas.v1',
  atlasV2: 'pointatlas.atlas.v2',
  events: 'pointatlas.home.events.v1',
  prefs: 'pointatlas.home.prefs.v1',
  planets: 'pointatlas.home.planets.v1',
  treasureCache: 'pointatlas.treasure.cache.v1',
  treasureProgress: 'pointatlas.treasure.progress.v1',
  activeQuest: 'pointatlas.treasure.active.v1',
  treasureCustom: 'pointatlas.treasure.custom.v1',
  journal: 'pointatlas.journal.v1',
  onboarding: 'pointatlas.onboarding.v1',
  tutorial: 'pointatlas.tutorial.v2',
  // 儿童态使用时长（按天累计，只存在本机）：护眼与每日时长提醒用
  usage: 'pointatlas.home.usage.v1'
}

// 印章三阶段：见到 → 聊过 → 讲得出
export const STAGES = ['met', 'talked', 'can_tell']
export const STAGE_LABEL = { met: '见到', talked: '聊过', can_tell: '讲得出' }

// 回访间隔（天）：每完成一次回访，下次间隔拉长一档。
// 首轮回访放在 3 天后，避免孩子刚拍完就被催着复习。
export const REVIEW_INTERVALS = [3, 7, 14, 30, 60]
