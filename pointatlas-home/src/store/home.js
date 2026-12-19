// 主页状态机。
// 三种基础状态由数据推导，不靠人工切换：
//   cold   首次使用：没有记忆也没有印章
//   review 有待回访印章
//   memory 有历史探索
// 覆盖层按需显示知乎卡、印章详情或宝藏任务。

import { reactive, nextTick } from 'vue'
import * as api from '../lib/api.js'
import { readAtlas, syncGrowth, atlasStats } from '../lib/atlas.js'
import { readMemory, writeMemory, lastVisit, clearMemory } from '../lib/memory.js'
import { readJSON, writeJSON, removeKey, appendEvent } from '../lib/storage.js'
import { KEYS, EXPLORE_URL, STAGES, STAGE_LABEL, REVIEW_INTERVALS } from '../config.js'
import {
  pickChildTopics, openingFor, greetingFor, taskFor, DEMO_SAMPLE
} from '../data/seed.js'
import {
  classify, localDefinitions, planetById, planetProgress
} from '../data/planets.js'
import { STAMP_LIBRARY, stampEntry } from '../data/stamp-library.js'
import { FLOWER_LIBRARY } from '../data/flower-library.js'
import { FALLBACK_ROUTES, FALLBACK_TREASURES, matchTreasure } from '../data/treasure-fallback.js'
import { readJournal, upsertJournalEntry, updateJournalNote, clearJournal, journalAuthors } from '../lib/journal.js'
import { clearThreads, removeThread } from '../lib/zhihu-thread.js'
import {
  recommendTreasure,
  personaGrowthMeta,
  applyLocalTreasureMemory,
  cleanMemory
} from '../lib/memory-treasure.js'

const custom = readJSON(KEYS.treasureCustom, [])
const progress = readJSON(KEYS.treasureProgress, {})
const quest = readJSON(KEYS.activeQuest, null)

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
  // 渲染用：关闭时先清它触发退出动画，面板内容由 settleOverlay() 在动画结束后清空
  overlayShown: '',
  activeTopic: null,
  // 探索 / 印章 / 藏宝图是三个独立页面，顶栏切换条只负责换页
  page: 'explore',
  // 印章库与星球库
  stampFilter: 'all',
  journal: [],
  journalFilter: 'all',
  journalAuthorFilter: '',
  activeJournal: null,
  journalDetailOrder: [],
  journalRelated: [],
  journalRelatedBusy: false,
  activePlanet: '',
  activeStamp: null,
  planets: localDefinitions(),
  planetMap: {},
  treasureRoutes: FALLBACK_ROUTES,
  treasureItems: FALLBACK_TREASURES,
  treasureCustom: Array.isArray(custom) ? custom.filter(item => item?.id && item.target) : [],
  treasureProgress: typeof progress === 'object' && !Array.isArray(progress) ? progress : {},
  treasureFilter: 'all',
  treasureBusy: false,
  treasureDiscoverBusy: false,
  treasureLive: false,
  activeTreasure: null,
  activeQuest: quest?.id && quest.target ? quest : null,
  questCelebration: null,
  explain: null,
  explainBusy: false,
  explainError: '',
  settings: false,
  messages: [],
  lastError: '',
  // 主界面阶段：ar（只有镜头与看山）→ talk（第一次呼出）→ cards（第二次呼出）
  homeStage: 'ar',
  // 使用者模式：child 儿童（默认）/ parent 家长。注意别和上面的 state.mode（cold/review/memory）混了
  userMode: 'child',
  // 家长门禁是否打开；刷新后一律重新门禁，不记「已解锁」
  parentGate: false,
  parentGateHelp: '',  // 功能暂不可用时，给家长说明本次需要协助的原因
  // 护眼 / 每日时长提醒（只提醒不锁定）：{ kind: 'eye' | 'daily', minutes, at }，没有提醒时为 null
  restReminder: null,
  // 模式切换前的「后端内容过滤机制」可视化：{ target: 'parent' | 'child' }，动画播完才真正切
  modeSwitch: null,
  // 离开应用去知乎前的确认：存着待打开的链接
  linkConfirm: '',
  // 儿童模式点到外部链接时的提醒：不跳转，也不直接打开家长门禁
  linkReminder: false,
  // 内容审查模型（安全复核 LLM）状态：checking | ready | offline；离线时儿童不能使用探索页
  moderation: 'checking',
  moderationReason: '',
  recheckingAccess: false,
  // 安全复核不可用时，只有明确选择的留存示例可以进入探索舞台。
  exampleOnly: false,
})

let messageSeq = 0
let explainController = null
// 提示也走消息栈：后进来的压在栈顶，超出上限的旧消息从底部掉出去
export function toast(message, ms = 4200) {
  const id = ++messageSeq
  // 儿童态提示停留收敛到 2.6 秒以内（家长态保持 4.2 秒）；字号由 kid-mode.css 抬到 16px
  const life = isChildMode() ? Math.min(ms, 2600) : ms
  state.messages = [{ id, text: String(message || '') }, ...state.messages].slice(0, 4)
  setTimeout(() => dismissMessage(id), life)
}

export function dismissMessage(id) {
  state.messages = state.messages.filter(m => m.id !== id)
}

// ── 家长 / 儿童模式 ──────────────────────────────────────
// 默认儿童模式。家长模式需长按 3 秒并解一道一元一次方程。
// 持久化只走 state.prefs（KEYS.prefs）这一份，探索页也从同一个键读。

function normalizeMode(mode) {
  return mode === 'parent' ? 'parent' : 'child'
}

// 把模式写到 <html> 与 #call 上，样式靠属性选择器收口；再广播给探索页
export function applyUserMode() {
  if (typeof document === 'undefined') return
  const mode = normalizeMode(state.userMode)
  document.documentElement.setAttribute('data-user-mode', mode)
  const call = document.getElementById('call')
  if (call) call.setAttribute('data-user-mode', mode)
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
    window.dispatchEvent(new CustomEvent('pointatlas:mode-changed', { detail: { mode } }))
  }
}

export function isChildMode() {
  return normalizeMode(state.userMode) === 'child'
}

export function setUserMode(next) {
  const mode = normalizeMode(next)
  state.userMode = mode
  state.prefs = { ...(state.prefs || {}), mode }
  writeJSON(KEYS.prefs, state.prefs)
  applyUserMode()
}

// 儿童态点顶栏按钮：弹门禁；家长态点一下直接切回儿童（切回不需要门禁）
// 两个方向都先播「内容过滤机制」动画，播完才真正切模式
export function toggleUserMode() {
  if (isChildMode()) {
    state.parentGate = true
    return
  }
  startModeSwitch('child')
}

export function closeParentGate() {
  state.parentGate = false
  state.parentGateHelp = ''
}

// 模式切换前的「内容过滤机制」可视化：先播动画，播完再真正切模式。
// 目标模式在点下的那一刻就已确定，动画期间不提供取消；点「跳过」也照常切。
export function startModeSwitch(target) {
  const next = normalizeMode(target)
  if (state.userMode === next) return
  state.modeSwitch = { target: next }
}

// 动画播完（或被跳过）时调用：真正落模式
export function finishModeSwitch() {
  const target = state.modeSwitch?.target
  state.modeSwitch = null
  if (!target) return
  setUserMode(target)
}

// 朗读偏好只做「关」这一侧的对齐：开声音会立刻朗读，交给用户自己点
export function applySpeechPref() {
  if (typeof document === 'undefined') return
  if (state.prefs?.speech !== false) return
  const btn = document.getElementById('read-aloud')
  if (btn && !btn.disabled && btn.getAttribute('aria-pressed') === 'true') btn.click()
}

export function unlockParentMode() {
  closeParentGate()
  startModeSwitch('parent')   // 门禁过了先播过滤动画，播完才真正切到家长态
}

// ── 护眼与时长提醒（家长可调；儿童无入口，只提醒不锁定）──────────────
// 默认每 20 分钟护眼提醒、每日累计 20 分钟提醒；家长可在设置里改阈值或整体关掉。
// 只统计儿童态、页面可见时的时间；提醒弹出后一键关掉，不锁任何功能。

const REST_TICK_MS = 15000
const REST_EYE_OPTIONS = [0, 10, 20, 30]
const REST_DAILY_OPTIONS = [0, 10, 20, 30, 60]

function normalizeRest(prefs) {
  const src = prefs?.rest || {}
  const pick = (value, fallback, allowed) => (allowed.includes(Number(value)) ? Number(value) : fallback)
  return {
    enabled: src.enabled !== false,
    eyeMin: pick(src.eyeMin, 20, REST_EYE_OPTIONS),
    dailyMin: pick(src.dailyMin, 20, REST_DAILY_OPTIONS)
  }
}

export function restPrefs() {
  return normalizeRest(state.prefs)
}

export function updateRestPrefs(patch) {
  const next = normalizeRest({ rest: { ...(state.prefs?.rest || {}), ...patch } })
  state.prefs = { ...(state.prefs || {}), rest: next }
  writeJSON(KEYS.prefs, state.prefs)
  return next
}

function todayKey() {
  const d = new Date()
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`
}

// 今天的儿童态使用时长（秒）与提醒状态；跨天自动清零
export function usageToday() {
  const raw = readJSON(KEYS.usage, {}) || {}
  if (raw.day !== todayKey()) return { day: todayKey(), seconds: 0, eyeSeconds: 0, dailyShown: false }
  return {
    day: raw.day,
    seconds: Math.max(0, Number(raw.seconds) || 0),
    eyeSeconds: Math.max(0, Number(raw.eyeSeconds) || 0),
    dailyShown: !!raw.dailyShown
  }
}

function tickUsage() {
  if (state.restReminder || state.parentGate || state.settings) return
  if (!isChildMode()) return
  if (typeof document !== 'undefined' && document.visibilityState !== 'visible') return
  const rest = restPrefs()
  if (!rest.enabled) return

  const usage = usageToday()
  usage.seconds += REST_TICK_MS / 1000
  usage.eyeSeconds += REST_TICK_MS / 1000

  let kind = ''
  if (rest.dailyMin > 0 && !usage.dailyShown && usage.seconds >= rest.dailyMin * 60) {
    kind = 'daily'
    usage.dailyShown = true
  } else if (rest.eyeMin > 0 && usage.eyeSeconds >= rest.eyeMin * 60) {
    kind = 'eye'
    usage.eyeSeconds = 0
  }
  writeJSON(KEYS.usage, usage)

  if (kind) {
    state.restReminder = { kind, minutes: kind === 'daily' ? rest.dailyMin : rest.eyeMin, at: Date.now() }
  }
}

export function dismissRestReminder() {
  state.restReminder = null
}

let restTimer = 0

function startRestTimer() {
  if (restTimer || typeof setInterval !== 'function') return
  restTimer = setInterval(tickUsage, REST_TICK_MS)
}

// 儿童模式点到外部链接：先提醒切换家长模式，不直接跳转或弹家长门禁。
export function showChildLinkReminder() {
  state.linkConfirm = ''
  state.linkReminder = true
}

export function dismissLinkReminder() {
  state.linkReminder = false
}

// ── 离开应用去外部链接前的确认 ────────────────────────────────
// 家长模式下点知乎原文/外链：先弹确认，确认后才在新标签打开；儿童模式走上面的模式提醒。
export function askExternal(url) {
  if (!url || isChildMode()) return false
  state.linkReminder = false
  state.linkConfirm = String(url)
  return true
}

export function cancelExternal() {
  state.linkConfirm = ''
}

export function confirmExternal() {
  const url = state.linkConfirm
  state.linkConfirm = ''
  if (!url) return
  try {
    window.open(url, '_blank', 'noopener,noreferrer')
  } catch {}
}

// ── 推导 ────────────────────────────────────────────────

function deriveMode() {
  if (!state.atlas.length && !state.memory?.long_term?.length && !state.memory?.treasure_history?.length) return 'cold'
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
    tag: topic.originLabel,
    title: topic.title,
    meta: related ? '与你上次的发现有关' : '点开看看讲解',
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
      title: '点一点故宫屋檐上的小兽',
      meta: '内置图片 · 不用拍照',
      demo: DEMO_SAMPLE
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
  const rec = recommendTreasure(treasureList(), state.treasureProgress, state.memory, state.atlas)
  if (rec?.item) {
    const authorPrefix = rec.item.zhihu_ready && rec.item.zhihu_author ? `@${rec.item.zhihu_author} · ` : ''
    cards.push({
      id: 'treasure-' + rec.item.id,
      type: 'treasure',
      tag: '看山推荐 · 藏宝图',
      title: rec.item.target,
      meta: authorPrefix + rec.reason,
      treasure: rec.item
    })
  } else {
    cards.push({
      id: 'task',
      type: 'task',
      tag: '去探索',
      title: taskFor({ items: visit?.items || [] }).title,
      meta: taskFor({ items: visit?.items || [] }).meta,
      task: true
    })
  }
  return cards
}

export function rebuild() {
  state.mode = deriveMode()
  const visit = lastVisit(state.memory)
  const due = dueStamp()
  const top = [...state.topics].sort((a, b) => relevance(b, visit) - relevance(a, visit))[0]
  state.greeting = greetingFor(state.mode)
  if (state.mode === 'memory' && !visit?.openQuestion && !visit?.items?.length && visit?.lastTreasure?.target) {
    state.bubble = `上次我们在藏宝图里点亮了「${visit.lastTreasure.target}」呢！今天想接着去哪一关看看？`
  } else {
    state.bubble = openingFor(state.mode, {
      openQuestion: visit?.openQuestion || '',
      items: visit?.items || [],
      dueLabel: due?.label || '',
      hasRelated: !!top && relevance(top, visit) > 0
    })
  }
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

// 某枚印章属于哪个星球：内容库已登记的直接用库里的星球，
// 否则依次用服务端分类、本机缓存、本地规则兜底
export function planetOf(label) {
  const entry = stampEntry(label)
  if (entry?.planet) return planetById(entry.planet, state.planets)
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
  // 内容库里的印章归属是确定的，不必再问后端
  const missing = labels.filter(label => !cached[label] && !stampEntry(label)?.planet)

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
    const entry = stampEntry(label)
    map[label] = entry?.planet
      ? { planet: entry.planet, source: 'library' }
      : cached[label] || { planet: classify(label), source: 'local' }
  }
  state.planetMap = map
}

// ── 藏宝图 ──────────────────────────────────────────────

export function treasureList() {
  return [...state.treasureItems, ...state.treasureCustom]
}

export function routeTreasures(routeId) {
  return treasureList().filter(item => item.route_id === routeId)
}

export function treasureFoundInfo(item) {
  const progress = state.treasureProgress[item?.id]
  return progress?.captureKind === 'inspiration' ? null : progress || null
}

export function isTreasureFound(item) {
  return !!treasureFoundInfo(item)
}

export function treasureStats() {
  const list = treasureList()
  return {
    total: list.length,
    found: list.filter(isTreasureFound).length,
    zhihuCount: list.filter(item => item.zhihu_ready).length,
    bountyCount: list.filter(item => item.bounty).length,
    routesDone: state.treasureRoutes.filter(route => {
      const items = routeTreasures(route.id)
      return items.length && items.every(isTreasureFound)
    }).length
  }
}

// 即时发现和历史回填使用同一规则。旧印章没有来源标记，仍可作为照片发现。
function matchesPhoto(item, entry) {
  return entry.captureKind !== 'inspiration' && matchTreasure(item, entry.label)
}

function recordTreasure(item, entry) {
  const { label, thumb = '', author = '', title = '', url = '', ts, captureKind = 'unknown' } = entry
  const previous = treasureFoundInfo(item)
  // 追问、答题也会触发发现。缺图或缺出处的更新不能抹掉更完整的回执，亦不能借用旧署名。
  if (previous && ((previous.thumb && !thumb) || (previous.url && !url) || (previous.author && !author))) {
    return previous
  }
  const foundAt = previous?.foundAt || ts || Date.now()
  const progress = { foundAt, label, thumb, author, title, url, captureKind }
  state.treasureProgress[item.id] = progress
  return progress
}

// 只补齐缺失的历史发现，不重复庆祝，也不把清空前的旧印章重新点亮。
function syncTreasureHistory() {
  let changed = false
  const since = state.prefs?.treasureClearedAt || 0
  for (const item of treasureList()) {
    if (isTreasureFound(item)) continue
    const entry = state.atlas.find(stamp => (!since || stamp.ts > since) && matchesPhoto(item, stamp))
    if (!entry) continue
    recordTreasure(item, entry)
    changed = true
  }
  if (changed) writeJSON(KEYS.treasureProgress, state.treasureProgress)
}

function nextOnRoute(item) {
  const route = routeTreasures(item.route_id)
  const index = route.findIndex(point => point.id === item.id)
  return [...route.slice(index + 1), ...route.slice(0, index)].find(point => !isTreasureFound(point)) || null
}

function refreshJournal() {
  state.journal = readJournal(state.atlas, state.memory, treasureList(), state.treasureProgress)
  if (state.activeJournal?.label && state.activeJournal.example !== 'eaves') {
    const fresh = state.journal.find(e => e.label === state.activeJournal.label)
    if (fresh) state.activeJournal = fresh
  }
}

function notifyExploreMemory(detail) {
  try {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent('pointatlas:memory-updated', { detail }))
    }
  } catch {}
}

function notifyExploreQuest(quest) {
  try {
    if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
      window.dispatchEvent(new CustomEvent('pointatlas:quest-changed', { detail: { quest: quest || null } }))
    }
  } catch {}
}

function onMemorySynced({ detail }) {
  const next = detail?.memory || readMemory()
  state.memory = next ? cleanMemory(next) : cleanMemory({})
  refreshJournal()
  rebuild()
}

function recordTreasureToMemory(item) {
  if (!item?.id || !item?.target) return null
  const meta = personaGrowthMeta(item.route_id, item.planet)
  const optimistic = applyLocalTreasureMemory(state.memory || {}, item)
  state.memory = optimistic
  writeMemory(optimistic)
  notifyExploreMemory({ memory: optimistic })
  rebuild()

  if (state.online) {
    const pending = state.memory
    api.syncMemory({ treasure_event: item }).then(res => {
      if (res?.memory && state.memory === pending) {
        const authoritative = cleanMemory(res.memory)
        state.memory = authoritative
        writeMemory(authoritative)
        notifyExploreMemory({ memory: authoritative })
        rebuild()
      }
    }).catch(() => {})
  }
  return {
    label: meta.label,
    style: meta.style,
    domain: meta.domain,
    title: optimistic.persona?.title || '成长中的看山'
  }
}

function onDiscovered({ detail }) {
  if (!detail?.label || detail.example === 'eaves') return
  upsertJournalEntry(detail)
  syncGrowth()
  state.atlas = readAtlas()

  const quest = state.activeQuest
  const questMatched = !!(quest && matchesPhoto(quest, detail))
  const questWasFound = questMatched ? isTreasureFound(quest) : false
  const progress = questMatched ? recordTreasure(quest, detail) : null
  const newlyLit = []
  if (progress && !questWasFound) newlyLit.push(quest)

  let changed = !!progress
  for (const item of treasureList()) {
    if (progress && item.id === quest.id) continue
    if (!matchesPhoto(item, detail)) continue
    const wasFound = isTreasureFound(item)
    recordTreasure(item, detail)
    if (!wasFound) newlyLit.push(item)
    changed = true
  }
  if (changed) writeJSON(KEYS.treasureProgress, state.treasureProgress)

  let questGrowth = null
  for (const item of newlyLit) {
    const g = recordTreasureToMemory(item)
    if (quest && item.id === quest.id) questGrowth = g
  }

  refreshJournal()
  rebuild()

  if (progress) {
    cancelQuest({ silentSync: !!questGrowth })
    state.questCelebration = {
      item: quest,
      progress,
      nextItem: nextOnRoute(quest),
      growth: questGrowth
    }
    const suffix = questGrowth?.label ? `（看山记下了 · ${questGrowth.label}）` : ''
    toast(`在照片里发现了「${quest.target}」${suffix}！`)
  } else if (newlyLit.length) {
    const first = newlyLit[0]
    const meta = personaGrowthMeta(first.route_id, first.planet)
    toast(`照片里的「${first.target}」点亮了藏宝图（${meta.label}）！`)
  } else if (detail.captureKind === 'inspiration' && quest && matchTreasure(quest, detail.label)) {
    toast('这次看的是灵感卡。再从照片里指给我看，就能点亮这一关。')
  }
}

function setQuest(item) {
  state.activeQuest = item
  if (item) writeJSON(KEYS.activeQuest, item)
  else removeKey(KEYS.activeQuest)
}

// 地图刷新和悬赏解锁后，已打开的面板和任务也要使用同一份最新出处。
function updateTreasureRefs(item) {
  if (state.activeQuest?.id === item.id) setQuest(item)
  if (state.activeTreasure?.id === item.id) state.activeTreasure = item
  const celebration = state.questCelebration
  if (celebration?.item.id === item.id) celebration.item = item
  if (celebration?.nextItem?.id === item.id) celebration.nextItem = item
}

function applyTreasureMap(data) {
  if (!Array.isArray(data?.routes) || !data.routes.length || !data.routes.every(r => r?.id)
    || !Array.isArray(data.items) || !data.items.length || !data.items.every(i => i?.id && i.target)) return false
  state.treasureRoutes = data.routes
  state.treasureItems = data.items
  for (const item of data.items) updateTreasureRefs(item)
  return true
}

export async function loadTreasureMap(refresh = false) {
  if (state.treasureBusy) return
  state.treasureBusy = true
  try {
    if (!refresh) applyTreasureMap(readJSON(KEYS.treasureCache, null))
    syncTreasureHistory()
    const data = await api.getTreasureMap({ refresh })
    if (!applyTreasureMap(data)) throw new Error('地图数据不完整')
    state.treasureLive = !!data.zhihu_live
    writeJSON(KEYS.treasureCache, data)
    syncTreasureHistory()
    refreshJournal()
    rebuild()
  } catch {
    state.treasureLive = false
    if (refresh) toast('暂时连不上藏宝图，先沿着本机的线索找找吧。')
  } finally {
    state.treasureBusy = false
  }
}

export function openTreasure(item) {
  if (!item?.id) return
  if (state.homeStage === 'cards') state.homeStage = 'ar'
  state.activeTreasure = item
  state.overlay = 'treasure'
  state.overlayShown = 'treasure'
}

export function startQuest(item) {
  if (!item?.id) return
  dismissCelebration()
  setQuest(item)
  const nextMem = cleanMemory({ ...(state.memory || {}), active_quest: item })
  state.memory = nextMem
  writeMemory(nextMem)
  notifyExploreQuest(item)
  if (state.online) api.syncMemory({ active_quest: item }).catch(() => {})
  openPage('explore')
  state.homeStage = 'ar'
  toast(`一起找找「${item.target}」吧，拍一张或选张照片，点一点它。`)
}

export function cancelQuest({ silentSync = false } = {}) {
  setQuest(null)
  if (state.memory?.active_quest) {
    const nextMem = cleanMemory({ ...state.memory, active_quest: null })
    state.memory = nextMem
    writeMemory(nextMem)
  }
  if (!silentSync) {
    notifyExploreQuest(null)
    if (state.online) api.syncMemory({ clear_active_quest: true }).catch(() => {})
  }
}

export function dismissCelebration() {
  state.questCelebration = null
}

let discoveryRequest = null

async function discover(query, scene, bounty = null) {
  if (state.treasureDiscoverBusy) return null
  const request = { query, scene }
  discoveryRequest = request
  state.treasureDiscoverBusy = true
  try {
    const data = await api.discoverTreasure(request)
    if (request !== discoveryRequest) return null
    const result = data?.item
    if (!result?.id || !result.custom || !result.target) throw new Error('缺少宝藏信息')
    const id = bounty?.id || result.id
    const previous = state.treasureCustom.find(point => point.id === id)
    if (bounty && !previous) return null
    if (bounty && (result.bounty || !result.zhihu_ready || !result.zhihu_author || !result.zhihu_url)) {
      toast('还没有找到合适的知乎原帖，过些日子再来看看吧。')
      return { item: previous, bounty: true }
    }

    // 知乎分享链接可能在重查时被解析成目标名。沿用原 ID，保留已点亮的进度。
    const item = previous?.zhihu_ready && !result.zhihu_ready ? previous : { ...result, id, scene }
    state.treasureCustom = [item, ...state.treasureCustom.filter(point => point.id !== id)]
    writeJSON(KEYS.treasureCustom, state.treasureCustom)
    updateTreasureRefs(item)
    syncTreasureHistory()
    if (bounty) toast(`「${item.target}」已解锁知乎线索！`)
    else openTreasure(item)
    return { item, bounty: !!item.bounty }
  } catch (err) {
    if (request === discoveryRequest) {
      toast(err?.status === 422 ? err.message : '这次没能取到线索，稍后再试试吧。')
    }
    return null
  } finally {
    if (request === discoveryRequest) {
      discoveryRequest = null
      state.treasureDiscoverBusy = false
    }
  }
}

export function discoverCustomQuest(query = '', scene = '') {
  // 后端场景词表使用「老街」。
  const shortcut = value => value.trim() === '老街古建' ? '老街' : value.trim()
  return discover(shortcut(query), shortcut(scene))
}

export async function refreshSingleBounty(item) {
  if (!item?.bounty) return null
  const query = item.zhihu_query?.startsWith('https://') ? item.zhihu_query : item.target
  return discover(query, item.scene || '', item)
}

export function removeCustomTreasure(id) {
  if (!state.treasureCustom.some(point => point.id === id)) return
  removeThread('treasure:' + id)
  state.treasureCustom = state.treasureCustom.filter(point => point.id !== id)
  writeJSON(KEYS.treasureCustom, state.treasureCustom)
  delete state.treasureProgress[id]
  writeJSON(KEYS.treasureProgress, state.treasureProgress)
  if (state.activeQuest?.id === id) cancelQuest()
  if (state.activeTreasure?.id === id) closeOverlay()
  const celebration = state.questCelebration
  if (celebration?.item.id === id) dismissCelebration()
  else if (celebration?.nextItem?.id === id) celebration.nextItem = nextOnRoute(celebration.item)
}

// ── 启动 ────────────────────────────────────────────────

// 演示用示例数据：仅在地址带 ?seed=memory|review|gallery|flowers|all 时写入，且不覆盖已有真实数据。
// 路演第一屏是冷启动，要演示「记忆开场」需要预置记忆。
// 示例印章不含任何知乎答主姓名或链接，避免与「答主必须真实检索」的红线冲突。
// 把内容库条目铺成演示用的印章、成长与星球归属三份数据。
// 前 4 枚刻意做旧，落到「待回访」；其余按阶段错开回访日。
function seedFromLibrary(entries) {
  const atlas = []
  const growth = {}
  const planetMap = {}
  const day = 86400000
  const now = Date.now()
  entries.forEach((entry, i) => {
    const stage = STAGES[i % STAGES.length]
    const reviews = i % 4
    const interval = REVIEW_INTERVALS[Math.min(reviews, REVIEW_INTERVALS.length - 1)]
    const age = i < 4
      ? interval + 8 + i
      : Math.max(1, interval - 2 - (i % 3))
    const ts = now - age * day
    atlas.push({
      label: entry.name,
      author: '',
      title: '',
      url: '',
      thumb: '',
      quizPassed: stage === 'can_tell',
      ts
    })
    growth[entry.name] = {
      stage,
      reviews,
      r: reviews,
      ts,
      due_at: ts + interval * day,
      quizPassed: stage === 'can_tell'
    }
    planetMap[entry.name] = { planet: entry.planet, source: 'library' }
  })
  writeJSON(KEYS.atlasV1, atlas)
  writeJSON(KEYS.atlasV2, growth)
  writeJSON(KEYS.planets, planetMap)
}

function applySeedFromUrl() {
  const kind = new URLSearchParams(window.location.search).get('seed')
  if (!kind) return ''
  if (readMemory()?.long_term?.length || readAtlas().length) return ''
  const day = 86400000
  const now = Date.now()

  // ?seed=gallery：注入 36 条内容库印章，用来看完整星球进度与全部雕刻图案。
  // 分类直接写本机缓存，避免本地关键词把雪花、琥珀、指南针等归错星球。
  if (kind === 'gallery') {
    seedFromLibrary(STAMP_LIBRARY)
    writeMemory({
      long_term: [
        {
          scene: '傍晚的阳台',
          items: ['北斗七星', '流星'],
          questions: ['流星为什么会发光'],
          summary: '一起看了北斗七星和流星，聊到流星是尘粒划过大气层发出的光。'
        },
        {
          scene: '雨后的院子',
          items: ['彩虹', '银杏叶'],
          questions: ['彩虹为什么是弯的'],
          summary: '在院子里找彩虹，还捡到一片扇形的银杏叶。'
        },
        {
          scene: '书桌上',
          items: ['算盘', '沙漏'],
          questions: ['沙漏为什么能计时'],
          summary: '摆弄了算盘和沙漏，讨论它们各自怎么计量。'
        }
      ],
      persona: {}
    })
    return `已载入 ${STAMP_LIBRARY.length} 枚内容库印章。`
  }

  // ?seed=flowers：注入 72 条花信与专注花印章，用来看照片印章与图片来源面板。
  if (kind === 'flowers') {
    seedFromLibrary(FLOWER_LIBRARY)
    writeMemory({
      long_term: [{
        scene: '春天的院子',
        items: ['梅花', '山茶'],
        questions: ['花信风是什么'],
        summary: '在院子里看了梅花和山茶，聊到二十四番花信风。'
      }],
      persona: {}
    })
    return `已载入 ${FLOWER_LIBRARY.length} 枚花信与专注花印章。`
  }

  // ?seed=all：两套内容库全部收齐（36 枚主题印章 + 72 枚花），13 个星球全部点亮。
  if (kind === 'all') {
    const all = [...STAMP_LIBRARY, ...FLOWER_LIBRARY]
    seedFromLibrary(all)
    writeMemory({
      long_term: [
        {
          scene: '傍晚的阳台',
          items: ['北斗七星', '流星'],
          questions: ['流星为什么会发光'],
          summary: '一起看了北斗七星和流星，聊到流星是尘粒划过大气层发出的光。'
        },
        {
          scene: '春天的院子',
          items: ['梅花', '山茶'],
          questions: ['花信风是什么'],
          summary: '在院子里看了梅花和山茶，聊到二十四番花信风。'
        }
      ],
      persona: {}
    })
    return `已载入 ${all.length} 枚内容库印章。`
  }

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
  return '已载入演示用示例数据。'
}

let listeningForDiscoveries = false

export async function boot() {
  const seeded = applySeedFromUrl()
  state.prefs = { speech: true, ...(readJSON(KEYS.prefs, {}) || {}) }
  state.userMode = normalizeMode(state.prefs.mode)
  applyUserMode()
  state.memory = readMemory()
  syncGrowth()
  state.atlas = readAtlas()
  refreshJournal()
  rebuild()
  if (!listeningForDiscoveries) {
    window.addEventListener('pointatlas:discovered', onDiscovered)
    window.addEventListener('pointatlas:memory', onMemorySynced)
    listeningForDiscoveries = true
  }
  const mapReady = loadTreasureMap(false)
  const params = new URLSearchParams(window.location.search)
  const page = params.get('page')
  if (params.get('route')) state.treasureFilter = params.get('route')
  if (page === 'map' || page === 'planets') openPage('map')
  else if (page === 'journal' || page === 'stamps') openPage('journal')
  state.booted = true
  startRestTimer()
  if (seeded) toast(seeded)

  // 浏览主页只读本地记忆。首次需要鉴权时，getSession 统一创建会话并恢复记忆。
  try {
    const data = await api.getInspirations()
    state.topics = pickChildTopics(data?.items || [], 4)
    state.online = true
  } catch (err) {
    state.online = false
    state.lastError = err?.message || '探索服务暂时连不上。'
  }
  await resolvePlanets()
  refreshJournal()
  rebuild()
  appendEvent(KEYS.events, { type: 'boot', mode: state.mode, online: state.online })

  if (!['journal', 'stamps', 'map', 'planets'].includes(page)) {
    const overlay = params.get('overlay')
    if (overlay === 'detail') {
      openPage('journal')
      const entry = state.journal.find(i => i.due) || state.journal[0]
      if (entry) openJournalEntry(entry)
    }
    else if (overlay === 'settings') state.settings = true
    else if (overlay === 'topic') {
      const card = state.cards.find(c => c.type === 'zhihu')
      if (card) openTopic(card)
    }
  }

  // 演示用：?stage=talk|cards 直接停在某个呼出阶段
  const stage = params.get('stage')
  if (stage === 'talk' || stage === 'cards') state.homeStage = stage
  await mapReady
}

// ── 覆盖层 ──────────────────────────────────────────────

function cancelTopic() {
  explainController?.abort()
  explainController = null
  state.explainBusy = false
}

export async function openTopic(card) {
  if (state.userMode === 'child' && (state.moderation !== 'ready' || state.recheckingAccess)) return
  const topic = card?.topic
  if (!topic) return
  cancelTopic()
  if (state.homeStage === 'cards') state.homeStage = 'ar'
  state.overlay = 'topic'
  state.overlayShown = 'topic'
  state.activeTopic = topic
  state.explain = null
  state.explainError = ''
  state.explainBusy = true
  appendEvent(KEYS.events, { type: 'topic', title: topic.title })

  const controller = new AbortController()
  explainController = controller
  // 服务端讲解最长 15 秒，额外留出建会话和网络时间。取消或换卡后忽略晚到的结果。
  const timer = setTimeout(() => {
    if (explainController !== controller) return
    cancelTopic()
    state.explainError = '等得有点久了，想再试一次吗？'
  }, 20000)
  controller.signal.addEventListener('abort', () => clearTimeout(timer), { once: true })
  try {
    const data = await api.explainTopic(topic, controller.signal)
    if (explainController !== controller || state.overlayShown !== 'topic') return
    if (data.status === 'unavailable') state.explainError = '现在连不上讲解服务，请稍后再试。'
    else state.explain = data
  } catch (err) {
    if (explainController !== controller || state.overlayShown !== 'topic') return
    if (err?.status === 422) state.explain = { status: 'expired', sources: [] }
    else state.explainError = err?.status === 429
      ? '正在提问的人有点多，请稍后再试。' : '这次没能连上，请检查网络后再试。'
  } finally {
    clearTimeout(timer)
    if (explainController === controller) {
      explainController = null
      state.explainBusy = false
    }
  }
}

// 探索 / 印章 / 藏宝图是三个独立页面：切换条只换页，每页的美术各自挂在自己的 .page[data-page] 上。
// 探索页不卸载，留在新页面底下，切回来时镜头与讲稿状态都还在。
export function openPage(page = 'explore') {
  cancelTopic()
  if (state.homeStage === 'cards') state.homeStage = 'ar'
  state.page = page
  state.activePlanet = ''
  state.overlay = ''
  state.overlayShown = ''
  try {
    if (typeof window !== 'undefined' && window.history?.replaceState) {
      const url = new URL(window.location.href)
      if (page === 'explore') url.searchParams.delete('page')
      else url.searchParams.set('page', page)
      window.history.replaceState(null, '', url.pathname + url.search + url.hash)
    }
    if (typeof window !== 'undefined' && typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => {
        const el = document.querySelector(`.page[data-page="${page}"]`)
        if (el) el.scrollTop = 0
      })
    }
  } catch {}
  appendEvent(KEYS.events, { type: 'page', page })
}

export function openPlanet(id) {
  // openPage 会清空 activePlanet，先换页再选星球，否则单星球视图会被立刻重置
  openPage('planets')
  state.activePlanet = id
}

// 屋檐示例只借用手记浮层。保留当前探索画面，不按名称取真实手记，也不写浏览记录。
export function openExampleJournal(entry) {
  if (entry?.example !== 'eaves' || !entry.label) return
  const { label, ts, summary, author, title, excerpt, thumb, question, quizPassed } = entry
  state.activeJournal = {
    example: 'eaves', label, ts, summary, author, title, excerpt, thumb,
    questions: question ? [question] : [], quizPassed: quizPassed === true
  }
  state.journalDetailOrder = []
  state.journalRelated = []
  state.journalRelatedBusy = false
  state.overlay = 'journal'
  state.overlayShown = 'journal'
}

export function openJournalEntry(entry, entryList = null) {
  if (!entry?.label) return
  if (entry.example === 'eaves') return openExampleJournal(entry)
  if (state.homeStage === 'cards') state.homeStage = 'ar'
  const matched = state.journal.find(e => e.label === entry.label) || entry
  const source = Array.isArray(entryList) && entryList.length ? entryList : state.journal
  state.journalDetailOrder = source.map(item => item?.label).filter(Boolean)
  state.overlay = 'journal'
  state.overlayShown = 'journal'
  state.activeJournal = matched
  state.journalRelated = []
  state.journalRelatedBusy = false
  appendEvent(KEYS.events, { type: 'journal-detail', label: matched.label })
}

export function saveJournalNote(label, patch) {
  if (state.activeJournal?.example === 'eaves') return
  updateJournalNote(label, patch)
  refreshJournal()
  toast('已保存这篇探索手记 ✓')
}

export async function loadRelatedZhihu(entry = state.activeJournal) {
  if (!entry?.label || entry.example === 'eaves' || state.journalRelatedBusy) return []
  state.journalRelatedBusy = true
  try {
    const data = await api.getRelatedPosts({
      label: entry.label,
      exclude_url: entry.url || '',
      question: entry.questions?.[0] || ''
    })
    if (state.activeJournal?.example === 'eaves') return []
    const items = Array.isArray(data?.items) ? data.items : []
    state.journalRelated = items
    if (!items.length) toast('暂未在知乎找到更多不同角度的延伸好帖，可以直接去知乎发问！')
    return items
  } catch {
    toast('知乎延伸阅读暂时连不上，请稍后再试。')
    return []
  } finally {
    state.journalRelatedBusy = false
  }
}

export async function sendJournalToBounty(entry = state.activeJournal) {
  if (!entry?.label || entry.example === 'eaves' || isChildMode()) return
  closeOverlay()
  openPage('map')
  const res = await discoverCustomQuest(entry.label, entry.scene || '')
  if (res?.item) {
    state.treasureFilter = 'custom'
  }
}

export function journalStats() {
  const list = state.journal
  return {
    total: list.length,
    authors: journalAuthors(list).length,
    due: list.filter(i => i.due).length,
    withZhihu: list.filter(i => i.url || i.author).length,
    noted: list.filter(i => i.myNote).length
  }
}

export function journalAuthorList() {
  return journalAuthors(state.journal)
}

export function visitJournalEntry(entry = state.activeJournal) {
  if (!entry?.label || entry.example === 'eaves') return
  appendEvent(KEYS.events, { type: 'visit', label: entry.label, due: !!entry.due })
  closeOverlay()
  goExplore({ topic: entry.label })
}

export function openStampDetail(entry) {
  openJournalEntry(entry)
}

// 关闭：收起逻辑状态并触发退出动画；面板内容留到动画播完再清，
// 否则面板会在半空中瞬间消失。
export function closeOverlay() {
  cancelTopic()
  state.overlay = ''
  state.overlayShown = ''
}

export function settleOverlay() {
  if (state.overlayShown) return
  state.activeTopic = null
  state.activeStamp = null
  state.activeJournal = null
  state.journalDetailOrder = []
  state.journalRelated = []
  state.activeTreasure = null
  state.explain = null
  state.explainError = ''
  cancelTopic()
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

// ── 跳转探索页 ──────────────────────────────────────────

export function goExplore({ topic = '', demo = '' } = {}) {
  // 探索流程已经装在主页里，不再跳页：切回探索页，让孩子直接点画面
  openPage('explore')
  state.homeStage = 'ar'
  if (demo === DEMO_SAMPLE.id) nextTick(() => {
    if (state.page === 'explore') window.dispatchEvent(new CustomEvent('pointatlas:show-home', { detail: { view: 'sample' } }))
  })
  try {
    window.sessionStorage.setItem('pointatlas.pendingTopic', JSON.stringify({ topic, demo, ts: Date.now() }))
  } catch {}
  toast(topic
    ? `点一下画面里和「${topic}」有关的地方，看山就去看`
    : '点一下画面里让你好奇的地方，看山就去看')
}

export function snap() {
  goExplore({ topic: state.activeTopic?.title || '' })
  // 仅在用户点「去拍实物」的手势里请求相机权限。
  if (typeof document !== 'undefined' && !document.querySelector('#call[data-mode="camera"]')) {
    document.getElementById('btn-flip')?.click()
  }
}

// ── 设置 ────────────────────────────────────────────────

export function clearAll() {
  clearMemory()
  clearJournal()
  clearThreads()
  state.journalAuthorFilter = ''
  discoveryRequest = null
  state.treasureDiscoverBusy = false
  state.treasureProgress = {}
  state.treasureCustom = []
  cancelQuest({ silentSync: true })
  dismissCelebration()
  if (state.overlay === 'treasure' || state.overlay === 'journal') closeOverlay()
  state.activeTreasure = null
  removeKey(KEYS.treasureProgress)
  removeKey(KEYS.treasureCustom)
  // 探索页管理 v1 印章，保留它们，但下次启动只同步清空后的发现。
  state.prefs = { ...state.prefs, treasureClearedAt: Date.now() }
  writeJSON(KEYS.prefs, state.prefs)
  state.memory = readMemory()
  state.atlas = readAtlas()
  notifyExploreMemory({ reset: true })
  if (state.online) api.syncMemory({ reset: true }).catch(() => {})
  refreshJournal()
  rebuild()
  state.settings = false
  toast('本机记忆已清空。')
}

export function stats() {
  return atlasStats(state.atlas)
}
