// 图鉴（万象收藏册）读写。
// 探索页继续写 pointatlas.atlas.v1（探索页不改），主页只读它；
// 成长字段（阶段、回访次数、下次回访时间）写 pointatlas.atlas.v2，
// 以 label 为键做增量覆盖。两库分离，避免把成长数据塞进探索页的大对象。

import { KEYS, STAGES, REVIEW_INTERVALS } from '../config.js'
import { readJSON, writeJSON } from './storage.js'

const DAY = 24 * 60 * 60 * 1000

function nextInterval(reviews) {
  const r = Math.max(0, Math.min(Number(reviews) || 0, REVIEW_INTERVALS.length - 1))
  return REVIEW_INTERVALS[r] * DAY
}

// v1 → v2 兼容：旧印章没有 stage 字段，按是否通过挑战推导，不清空已有收藏。
// 旧印章在探索页是「讲完之后」写入的，因此未通过挑战记为「聊过」，通过挑战记为「讲得出」。
function deriveStage(item, growth) {
  const explicit = growth.stage || item.stage
  if (explicit && STAGES.includes(explicit)) return explicit
  return (item.quizPassed || growth.quizPassed) ? 'can_tell' : 'talked'
}

// 同一轮的摘要和出处一起读写。旧版在 AI 补充时可能保留了同名印章的旧链接。
export function discoveryFields(item) {
  const text = (value, limit) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, limit)
  // 隔离旧版误收的同名文章。保留原始记录、照片、感言、复习进度和藏宝图。
  const subject = String(item.label || '').trim()
  const passage = [item.title, item.summary, item.excerpt].join(' ')
  const conflict = (/(?:蜻蜓|蝴蝶|甲虫|昆虫|蜗牛|翅脉|复眼)$/.test(subject)
    && /电商|鞋企|鞋业|皮鞋|业绩|市值|股价|股东|净利润|营收|财报|上市公司|品牌营销|市场份额|连锁门店/.test(passage))
    || (item.captureKind !== 'inspiration' && /(?:窗格|窗框|窗户)$/.test(subject)
      && /多标签|文件管理器|资源管理器|任务栏|菜单栏|快捷键|操作系统|选项卡|对话框|文件树/.test(passage))
  const url = conflict || item.mode === 'companion' || item.needsBounty ? '' : String(item.url || '').trim()
  return {
    captureKind: ['inspiration', 'camera', 'sample', 'upload'].includes(item.captureKind) ? item.captureKind : 'unknown',
    mode: url ? item.mode || 'science' : 'companion',
    summary: conflict ? '这条旧讲述与照片主题不符，重新点选可以更新。' : text(item.summary, 420),
    author: url ? text(item.author, 40) : '',
    title: url ? text(item.title, 120) : '',
    url,
    excerpt: url ? text(item.excerpt, 180) : ''
  }
}

function build(item, growth) {
  const ts = Number(item.ts) || 0
  const baseReviews = Number(growth.reviews) || 0
  // 探索页重新探索过这枚印章：v1 的 ts 比上次记录更新，视为完成一次回访。
  const reexplored = typeof growth.ts === 'number' && ts > growth.ts
  const reviews = reexplored ? baseReviews + 1 : baseReviews
  const dueAt = (typeof growth.due_at === 'number' && !reexplored)
    ? growth.due_at
    : ts + nextInterval(reviews)
  return {
    label: String(item.label || '').trim(),
    ...discoveryFields(item),
    thumb: item.captureKind === 'inspiration' ? '' : String(item.thumb || ''),
    quizPassed: !!(item.quizPassed || growth.quizPassed),
    ts,
    stage: deriveStage(item, growth),
    reviews,
    r: reviews,
    due_at: dueAt,
    due: dueAt <= Date.now()
  }
}

function growthMap() {
  const v2 = readJSON(KEYS.atlasV2, {})
  return v2 && typeof v2 === 'object' && !Array.isArray(v2) ? v2 : {}
}

function v1List() {
  const v1 = readJSON(KEYS.atlasV1, [])
  return Array.isArray(v1) ? v1 : []
}

// v1 决定「有哪些印章」，v2 只补充成长字段。
// 探索页清空收藏后，主页也随之清空，不会因为 v2 残留而复活旧印章。
export function readAtlas() {
  const map = growthMap()
  const seen = new Set()
  const list = []
  for (const item of v1List()) {
    const label = String(item?.label || '').trim()
    if (!label || seen.has(label)) continue
    seen.add(label)
    list.push(build(item, map[label] || {}))
  }
  return list.sort((a, b) => b.ts - a.ts)
}

// 把「重新探索过」这件事落到 v2，否则下次读取会重复计数。
// 新出现的印章先写一条基线，避免把探索页写入的时间当成一次回访。
export function syncGrowth() {
  const map = { ...growthMap() }
  let changed = false
  for (const item of v1List()) {
    const label = String(item?.label || '').trim()
    if (!label) continue
    const ts = Number(item.ts) || 0
    const growth = map[label]
    if (!growth) {
      map[label] = { reviews: 0, r: 0, ts, due_at: ts + nextInterval(0) }
      changed = true
      continue
    }
    if (typeof growth.ts === 'number' && ts > growth.ts) {
      const reviews = (Number(growth.reviews) || 0) + 1
      map[label] = { ...growth, reviews, r: reviews, ts, due_at: ts + nextInterval(reviews) }
      changed = true
    }
  }
  if (changed) writeJSON(KEYS.atlasV2, map)
}

// 统计条：印章数 / 真实答主数 / 会讲数 / 待回访数
export function atlasStats(list) {
  const authors = new Set(list.map(i => i.author).filter(Boolean))
  return {
    total: list.length,
    authors: authors.size,
    canTell: list.filter(i => i.stage === 'can_tell').length,
    due: list.filter(i => i.due).length
  }
}
