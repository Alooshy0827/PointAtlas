// 主页状态机。
// 三种基础状态由数据推导，不靠人工切换：
//   cold   首次使用：没有记忆也没有印章
//   review 有待回访印章
//   memory 有历史探索
// 两种覆盖层按需叠加：topic（知乎卡展开）、atlas（收藏册）。

import { reactive } from 'vue'
import * as api from '../lib/api.js'
import { readAtlas, syncGrowth, atlasStats } from '../lib/atlas.js'
import { readMemory, writeMemory, lastVisit, clearMemory } from '../lib/memory.js'
import { readJSON, writeJSON, appendEvent } from '../lib/storage.js'
import { KEYS, EXPLORE_URL, STAGE_LABEL } from '../config.js'
import {
  pickChildTopics, openingFor, greetingFor, taskFor, fallbackExplain, DEMO_SAMPLES, isChildSafe
} from '../data/seed.js'
import {
  classify, localDefinitions, planetById, planetProgress
} from '../data/planets.js'

export const state = reactive({
  booted: false,
  online: false,
  mode: 'cold',
  memory: null,
  atlas: [],
  topics: [],
  greeting: '',
  bubble: '',
  cards: [],
  overlay: '',
  activeTopic: null,
  // 印章库与星球库
  stampFilter: 'all',
  collectionTab: 'stamps',
  activePlanet: '',
  activeStamp: null,
  planets: localDefinitions(),
  planetMap: {},
  explain: null,
  explainBusy: false,
  explainError: '',
  settings: false,
  messages: [],
  lastError: '',
  // 主界面阶段：ar（只有镜头与看山）→ talk（第一次呼出）→ cards（第二次呼出）
  homeStage: 'ar',
})

let messageSeq = 0
let explainController = null

// 提示也走消息栈：后进来的压在栈顶，超出上限的旧消息从底部掉出去
export function toast(message, ms = 4200) {
  const id = ++messageSeq
  state.messages = [{ id, text: String(message || '') }, ...state.messages].slice(0, 4)
  setTimeout(() => dismissMessage(id), ms)
}

export function dismissMessage(id) {
  state.messages = state.messages.filter(m => m.id !== id)
}

// ── 推导 ────────────────────────────────────────────────

function deriveMode() {
  if (!state.atlas.length && !state.memory?.long_term?.length) return 'cold'
  if (state.atlas.some(i => i.due)) return 'review'
  return 'memory'
}

function dueStamp() {
  return state.atlas.filter(i => i.due).sort((a, b) => a.due_at - b.due_at)[0] || null
}

// 与上次发现的关联度：标题里出现上次物品名的二字片段才算相关。
// 虚词片段（什么、为什么、可以…）在问题标题里极常见，必须剔除，否则会误判成「有关」。
const STOP_GRAMS = new Set([
  '什么', '为什', '怎么', '可以', '时候', '我们', '你们', '他们', '这个', '那个', '一个', '没有',
  '是不', '不是', '哪里', '多少', '怎样', '知道', '觉得', '应该', '需要', '这些', '那些', '如果',
  '因为', '所以', '但是', '还是', '就是', '会有', '不会', '能不', '能不', '为什么', '有没有'
])

function relevance(topic, visit) {
  if (!visit) return 0
  const title = String(topic.title || '')
  let hits = 0
  // 物品名权重更高：命中物品名才算强相关
  for (const word of visit.items || []) {
    const w = String(word || '')
    for (let i = 0; i + 2 <= w.length; i++) {
      const gram = w.slice(i, i + 2)
      if (gram.trim().length === 2 && !STOP_GRAMS.has(gram) && title.includes(gram)) hits += 2
    }
  }
  for (const word of visit.questions || []) {
    const w = String(word || '')
    for (let i = 0; i + 2 <= w.length; i++) {
      const gram = w.slice(i, i + 2)
      if (gram.trim().length === 2 && !STOP_GRAMS.has(gram) && title.includes(gram)) hits += 1
    }
  }
  return hits
}

function stampCard(entry, { due = false } = {}) {
  return {
    id: 'stamp-' + entry.label,
    type: 'stamp',
    tag: due ? '你的印章 · 待回访' : '你的印章',
    title: entry.label,
    meta: due
      ? '点一下再看看'
      : `成长阶段：${STAGE_LABEL[entry.stage]} · ${formatAgo(entry.ts)}`,
    stamp: entry,
    due
  }
}

function zhihuCard(topic, visit) {
  const related = relevance(topic, visit) > 0
  return {
    id: 'zhihu-' + (topic.url || topic.title),
    type: 'zhihu',
    tag: '知乎',
    title: topic.title,
    meta: related ? '与你上次的发现有关' : '来自知乎热榜 · 今日热议',
    topic
  }
}

function formatAgo(ts) {
  if (!ts) return '刚刚'
  const days = Math.floor((Date.now() - ts) / 86400000)
  if (days <= 0) return '今天'
  if (days === 1) return '昨天'
  return `${days} 天前`
}

function buildCards() {
  const visit = lastVisit(state.memory)
  const due = dueStamp()
  const cards = []

  if (state.mode === 'cold') {
    cards.push({
      id: 'demo',
      type: 'demo',
      tag: '先试试看',
      title: '用示范图体验一次',
      meta: '内置图片 · 不用拍照',
      demo: DEMO_SAMPLES[0]
    })
    for (const topic of state.topics.slice(0, 2)) cards.push(zhihuCard(topic, null))
    return cards
  }

  // 记忆开场与待回访都先递出与上次相关的知乎卡，再给印章与任务
  const sorted = [...state.topics].sort((a, b) => relevance(b, visit) - relevance(a, visit))
  if (state.mode === 'review' && due) {
    cards.push(stampCard(due, { due: true }))
    if (sorted[0]) cards.push(zhihuCard(sorted[0], visit))
  } else {
    if (sorted[0]) cards.push(zhihuCard(sorted[0], visit))
    const latest = state.atlas[0]
    if (latest) cards.push(stampCard(latest))
  }
  cards.push({
    id: 'task',
    type: 'task',
    tag: '去探索',
    title: taskFor({ items: visit?.items || [] }).title,
    meta: taskFor({ items: visit?.items || [] }).meta,
    task: true
  })
  return cards
}

export function rebuild() {
  state.mode = deriveMode()
  const visit = lastVisit(state.memory)
  const due = dueStamp()
  const top = [...state.topics].sort((a, b) => relevance(b, visit) - relevance(a, visit))[0]
  state.greeting = greetingFor(state.mode)
  state.bubble = openingFor(state.mode, {
    openQuestion: visit?.openQuestion || '',
    items: visit?.items || [],
    dueLabel: due?.label || '',
    hasRelated: !!top && relevance(top, visit) > 0
  })
  state.cards = buildCards()
}

// ── 悬浮窗呼出 ──────────────────────────────────────────

export function openCards() {
  state.homeStage = 'cards'
  appendEvent(KEYS.events, { type: 'cards' })
}

export function closeCards() {
  state.homeStage = 'talk'
}

export function closeTalk() {
  state.homeStage = 'ar'
}

// ── 星球 ────────────────────────────────────────────────

// 某枚印章属于哪个星球：优先用服务端分类，其次用本机缓存，最后本地规则兜底
export function planetOf(label) {
  const hit = state.planetMap[label]
  return planetById(hit?.planet || classify(label), state.planets)
}

export function planetList() {
  return planetProgress(state.atlas, state.planets, state.planetMap)
}

// 星球定义与分类都走后端；任何一步失败都退回本地，不阻塞主页。
async function resolvePlanets() {
  const cached = readJSON(KEYS.planets, {}) || {}
  const labels = state.atlas.map(i => i.label)
  const missing = labels.filter(label => !cached[label])

  if (state.online) {
    try {
      const data = await api.getPlanets()
      if (Array.isArray(data?.planets) && data.planets.length) state.planets = data.planets
    } catch {
      /* 保留本地定义 */
    }
    if (missing.length) {
      try {
        const data = await api.classifyLabels(missing)
        const got = data?.planets || {}
        let changed = false
        for (const label of missing) {
          if (got[label]?.planet) {
            cached[label] = got[label]
            changed = true
          }
        }
        // 只缓存服务端结果：本地规则的结果不写缓存，等后端恢复后还能再问一次
        if (changed) writeJSON(KEYS.planets, cached)
      } catch {
        /* 保留本地规则兜底 */
      }
    }
  }

  const map = {}
  for (const label of labels) {
    map[label] = cached[label] || { planet: classify(label), source: 'local' }
  }
  state.planetMap = map
}

// ── 启动 ────────────────────────────────────────────────

// 演示用示例数据：仅在地址带 ?seed=memory|review 时写入，且不覆盖已有真实数据。
// 路演第一屏是冷启动，要演示「记忆开场」需要预置记忆。
// 示例印章不含任何知乎答主姓名或链接，避免与「答主必须真实检索」的红线冲突。
function applySeedFromUrl() {
  const kind = new URLSearchParams(window.location.search).get('seed')
  if (!kind) return false
  if (readMemory()?.long_term?.length || readAtlas().length) return false
  const day = 86400000
  const now = Date.now()
  const atlas = [
    { label: '蝉蜕', author: '', title: '', url: '', thumb: '', quizPassed: false, ts: now - 1 * day },
    { label: '日晷', author: '', title: '', url: '', thumb: '', quizPassed: true, ts: now - 2 * day }
  ]
  // 12 天前写入且未回访的印章会到期，用于演示「待回访」
  if (kind === 'review') {
    atlas.push({ label: '屋脊兽', author: '', title: '', url: '', thumb: '', quizPassed: false, ts: now - 12 * day })
  }
  writeJSON(KEYS.atlasV1, atlas)
  writeMemory({
    long_term: [{
      scene: '',
      items: ['蝉蜕'],
      questions: ['蝉为什么要蜕壳'],
      summary: '一起观察了蝉蜕，还聊到了「蝉为什么要蜕壳」。'
    }],
    persona: {}
  })
  return true
}

export async function boot() {
  const seeded = applySeedFromUrl()
  state.prefs = { speech: true, ...(readJSON(KEYS.prefs, {}) || {}) }
  state.memory = readMemory()
  syncGrowth()
  state.atlas = readAtlas()
  rebuild()
  state.booted = true
  if (seeded) toast('已载入演示用示例数据。')

  // 后端联调：先注水本机记忆，再读热榜。失败时保持本机数据可用，不白屏。
  try {
    const stored = readMemory()
    if (stored) {
      const synced = await api.syncMemory(stored)
      if (synced?.memory) {
        state.memory = { long_term: synced.memory.long_term || [], persona: synced.memory.persona || {} }
        writeMemory(state.memory)
      }
    }
    const data = await api.getInspirations()
    state.topics = pickChildTopics(data?.items || [], 4)
    state.online = true
  } catch (err) {
    state.online = false
    state.lastError = err?.message || '探索服务暂时连不上。'
  }
  await resolvePlanets()
  rebuild()
  appendEvent(KEYS.events, { type: 'boot', mode: state.mode, online: state.online })

  // 演示用：地址带 ?overlay=topic|stamps|planets|detail|type|settings 时直接打开对应层
  const params = new URLSearchParams(window.location.search)
  const overlay = params.get('overlay')
  if (overlay === 'stamps' || overlay === 'atlas' || overlay === 'collection') openCollection('stamps')
  else if (overlay === 'planets') {
    openPlanets()
    const planet = params.get('planet')
    if (planet) openPlanet(planet)
  }
  else if (overlay === 'detail') {
    const entry = state.atlas.find(i => i.due) || state.atlas[0]
    if (entry) openStampDetail(entry)
  }
  else if (overlay === 'settings') state.settings = true
  else if (overlay === 'topic') {
    const card = state.cards.find(c => c.type === 'zhihu')
    if (card) openTopic(card)
  }

  // 演示用：?stage=talk|cards 直接停在某个呼出阶段
  const stage = params.get('stage')
  if (stage === 'talk' || stage === 'cards') state.homeStage = stage
}

// ── 覆盖层 ──────────────────────────────────────────────

export async function openTopic(card) {
  const topic = card?.topic
  if (!topic) return
  state.overlay = 'topic'
  state.activeTopic = topic
  state.explain = null
  state.explainError = ''
  state.explainBusy = true
  appendEvent(KEYS.events, { type: 'topic', title: topic.title })

  explainController?.abort()
  explainController = new AbortController()
  try {
    const data = await api.explainTopic(topic, explainController.signal)
    state.explain = {
      fallback: false,
      text: data.text || '',
      guide: data.guide || '',
      sources: Array.isArray(data.sources) ? data.sources : []
    }
  } catch (err) {
    if (err?.name === 'AbortError') return
    // 讲解接口尚未提供：降级为本地文案，不虚构答主与原文
    state.explain = fallbackExplain(topic)
    state.explainError = '讲解接口尚未接入'
  } finally {
    state.explainBusy = false
  }
}

// 印章与星球合并成一个「我的收藏」，用标签切换
export function openCollection(tab = 'stamps') {
  state.overlay = 'collection'
  state.collectionTab = tab
  state.activePlanet = ''
  appendEvent(KEYS.events, { type: 'collection', tab })
}

export function openAtlas(filter = 'all') {
  state.stampFilter = filter
  openCollection('stamps')
}

export function openPlanets() {
  openCollection('planets')
}

export function openPlanet(id) {
  state.activePlanet = id
  openCollection('planets')
}

export function openStampDetail(entry) {
  if (!entry?.label) return
  state.overlay = 'detail'
  state.activeStamp = entry
  appendEvent(KEYS.events, { type: 'stamp-detail', label: entry.label })
}

export function closeOverlay() {
  state.overlay = ''
  state.activeTopic = null
  state.activeStamp = null
  state.activePlanet = ''
  state.explain = null
  explainController?.abort()
}

// ── 印章回访 ────────────────────────────────────────────

// 点印章先看详情，回访由「去拍实物」带进探索页。
// 真正回访后探索页会更新 v1 的 ts，主页下次读取时据此推后下次回访时间。
export function visitStamp(entry = state.activeStamp) {
  if (!entry?.label) return
  appendEvent(KEYS.events, { type: 'visit', label: entry.label, due: !!entry.due })
  closeOverlay()
  goExplore({ topic: entry.label })
}

export function ask(text) {
  const clean = String(text || '').trim()
  if (!clean) return
  if (!isChildSafe(clean)) return toast('这个问题我们换个说法再问一次吧。')
  appendEvent(KEYS.events, { type: 'ask', text: clean })
  // 主页不承担讲解：把问题带进探索页，由探索页的检索与讲述链路处理
  goExplore({ topic: clean })
}

// ── 跳转探索页 ──────────────────────────────────────────

export function goExplore({ topic = '', demo = '' } = {}) {
  // 探索流程已经装在主页里，不再跳页：收起悬浮窗，让孩子直接点画面
  state.overlay = ''
  state.homeStage = 'ar'
  try {
    window.sessionStorage.setItem('pointatlas.pendingTopic', JSON.stringify({ topic, demo, ts: Date.now() }))
  } catch {}
  toast(topic
    ? `点一下画面里和「${topic}」有关的地方，看山就去看`
    : '点一下画面里让你好奇的地方，看山就去看')
}

export function snap() {
  goExplore({ topic: state.activeTopic?.title || '' })
}

// ── 设置 ────────────────────────────────────────────────

export function clearAll() {
  clearMemory()
  state.memory = readMemory()
  state.atlas = readAtlas()
  rebuild()
  state.settings = false
  toast('本机记忆已清空。')
}

export function stats() {
  return atlasStats(state.atlas)
}
