// 知乎探索手记本：读写本机手记、自动融合旧印章/记忆/藏宝图打卡、3 模式知乎反哺文案与 Canvas 手记图导出。
import { KEYS } from '../config.js'
import { readJSON, writeJSON } from './storage.js'
import { discoveryFields } from './atlas.js'
import { matchTreasure } from '../data/treasure-fallback.js'

export const JOURNAL_MOODS = [
  { id: 'wow', label: '✨ 哇原来如此' },
  { id: 'curious', label: '🔍 还想再看' },
  { id: 'love', label: '💛 超级喜欢' },
  { id: 'again', label: '🌿 下次再去找' }
]

const MAX_ENTRIES = 60
const MAX_PHOTOS = 24
const PAPER = '#fbf7ec'
const CARD_BG = '#fdfbf6'
const INK = '#26211b'
const MUTED = '#6e6253'
const ZHIHU_BLUE = '#2f5b96'
const AMBER = '#d98218'
const CINNABAR = '#c43f31'
const WEEKLY_W = 900
const WEEKLY_H = 1200
const KANSHAN_STICKER_SRC = './assets/kanshan-front.png'

export const WEEKLY_REPORT_TEMPLATES = [
  { id: 'scrapbook', name: '复古拼贴', note: '拍立得 · 胶带 · 暖纸' },
  { id: 'blue', name: '蓝金手账', note: '清爽留白 · 知乎蓝' },
  { id: 'adventure', name: '寻宝冒险', note: '地图 · 邮票 · 路线' }
]

function cleanText(value, max = 420) {
  return String(value || '').replace(/\s+/g, ' ').trim().slice(0, max)
}

function safeDataImage(value) {
  const s = String(value || '').trim()
  return s.startsWith('data:image/') ? s : ''
}

function rawJournalMap() {
  const raw = readJSON(KEYS.journal, {})
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {}
  return raw
}

function saveJournalMap(map) {
  // 按时间排序，保留最新 60 篇，且只为最近 24 篇保留宽幅拍立得图，防止超出 localStorage 配额
  const entries = Object.values(map)
    .filter(item => item && item.label)
    .sort((a, b) => (Number(b.ts) || 0) - (Number(a.ts) || 0))
    .slice(0, MAX_ENTRIES)

  const trimmed = {}
  entries.forEach((item, idx) => {
    trimmed[item.label] = idx < MAX_PHOTOS ? item : { ...item, photo: '' }
  })
  if (!writeJSON(KEYS.journal, trimmed)) {
    // 极端配额紧张时再降级清除 photo，保住全部文字与缩略图
    const textOnly = {}
    entries.forEach(item => {
      textOnly[item.label] = { ...item, photo: '' }
    })
    writeJSON(KEYS.journal, textOnly)
  }
  return trimmed
}

export function clearJournal() {
  writeJSON(KEYS.journal, {})
}

export function upsertJournalEntry(detail) {
  const label = cleanText(detail?.label, 40)
  if (!label) return null
  const map = rawJournalMap()
  const prev = map[label] || {}
  const prevQuestions = Array.isArray(prev.questions) ? prev.questions : []
  const newQ = cleanText(detail?.question, 80)
  const questions = newQ && !prevQuestions.includes(newQ)
    ? [newQ, ...prevQuestions].slice(0, 6)
    : prevQuestions

  const entry = {
    id: prev.id || ('journal-' + label),
    label,
    ts: Number(detail?.ts) || Date.now(),
    scene: cleanText(detail?.scene || prev.scene, 40),
    ...discoveryFields(detail),
    photo: detail.captureKind === 'inspiration' ? '' : safeDataImage(detail.photo),
    thumb: detail.captureKind === 'inspiration' ? '' : safeDataImage(detail.thumb),
    questions,
    myNote: cleanText(prev.myNote, 180),
    mood: prev.mood || ''
  }
  map[label] = entry
  saveJournalMap(map)
  return entry
}

export function updateJournalNote(label, patch = {}) {
  const cleanLabel = cleanText(label, 40)
  if (!cleanLabel) return null
  const map = rawJournalMap()
  const prev = map[cleanLabel] || { id: 'journal-' + cleanLabel, label: cleanLabel, ts: Date.now(), questions: [] }
  const next = {
    ...prev,
    label: cleanLabel,
    myNote: patch.myNote !== undefined ? cleanText(patch.myNote, 180) : (prev.myNote || ''),
    mood: patch.mood !== undefined ? String(patch.mood || '') : (prev.mood || ''),
    scene: patch.scene !== undefined ? cleanText(patch.scene, 40) : (prev.scene || '')
  }
  map[cleanLabel] = next
  saveJournalMap(map)
  return next
}

function findMemoryContext(label, memory) {
  const list = Array.isArray(memory?.long_term) ? memory.long_term : []
  for (const row of list) {
    const items = Array.isArray(row?.items) ? row.items : []
    if (items.some(it => String(it || '').includes(label) || label.includes(String(it || '')))) {
      return {
        scene: cleanText(row.scene, 40),
        summary: cleanText(row.summary, 200),
        questions: Array.isArray(row.questions) ? row.questions.map(q => cleanText(q, 80)).filter(Boolean) : []
      }
    }
  }
  return null
}

function findTreasureBadge(label, treasureItems, treasureProgress) {
  if (!Array.isArray(treasureItems) || !treasureProgress) return null
  for (const item of treasureItems) {
    const progress = treasureProgress[item?.id]
    if (!progress || progress.captureKind === 'inspiration') continue
    if (matchTreasure(item, label)) {
      return { id: item.id, target: item.target, routeId: item.route_id }
    }
  }
  return null
}

// 融合 journal.v1 + atlas.v1/v2 + memory.v1 + treasureProgress，保证老数据零丢失
export function readJournal(atlasList = [], memory = null, treasureItems = [], treasureProgress = {}) {
  const savedMap = rawJournalMap()
  const byLabel = new Map()

  for (const stamp of (Array.isArray(atlasList) ? atlasList : [])) {
    const label = cleanText(stamp?.label, 40)
    if (!label) continue
    byLabel.set(label, stamp)
  }

  const allLabels = new Set([...byLabel.keys(), ...Object.keys(savedMap)])
  const merged = []
  for (const label of allLabels) {
    const stamp = byLabel.get(label) || {}
    const saved = savedMap[label] || {}
    const mem = findMemoryContext(label, memory)
    const questions = Array.isArray(saved.questions) && saved.questions.length
      ? saved.questions
      : (mem?.questions || [])
    // 独立探索页只写印章。按轮次整体选取，保留手记中的个人笔记和成长数据。
    const hasTelling = saved.mode || saved.url || saved.summary || saved.captureKind
    const turn = hasTelling && (Number(saved.ts) || 0) >= (Number(stamp.ts) || 0) ? saved : stamp
    const fields = discoveryFields(turn)
    const inspiration = fields.captureKind === 'inspiration'
    if (!turn.mode && !fields.url && !fields.summary) fields.summary = cleanText(mem?.summary, 420)
    merged.push({
      id: saved.id || ('journal-' + label),
      label,
      ts: Math.max(Number(saved.ts) || 0, Number(stamp.ts) || 0) || Date.now(),
      scene: cleanText(saved.scene || mem?.scene, 40),
      ...fields,
      photo: inspiration ? '' : safeDataImage(turn.photo),
      thumb: inspiration ? '' : safeDataImage(turn.thumb),
      questions,
      myNote: cleanText(saved.myNote, 180),
      mood: String(saved.mood || ''),
      quizPassed: !!(stamp.quizPassed),
      stage: stamp.stage || (stamp.quizPassed ? 'can_tell' : 'talked'),
      reviews: Number(stamp.reviews) || 0,
      due_at: stamp.due_at || 0,
      due: !!stamp.due,
      fromTreasure: inspiration ? null : findTreasureBadge(label, treasureItems, treasureProgress)
    })
  }
  return merged.sort((a, b) => b.ts - a.ts)
}

export function groupJournalByDay(entries = []) {
  const now = new Date()
  const todayKey = `${now.getFullYear()}-${now.getMonth() + 1}-${now.getDate()}`
  const yest = new Date(now.getTime() - 86400000)
  const yestKey = `${yest.getFullYear()}-${yest.getMonth() + 1}-${yest.getDate()}`

  const groups = new Map()
  for (const entry of entries) {
    const d = new Date(Number(entry.ts) || Date.now())
    const key = `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`
    let label = `${d.getMonth() + 1} 月 ${d.getDate()} 日`
    if (key === todayKey) label = `今天 · ${d.getMonth() + 1} 月 ${d.getDate()} 日`
    else if (key === yestKey) label = `昨天 · ${d.getMonth() + 1} 月 ${d.getDate()} 日`
    if (!groups.has(key)) groups.set(key, { key, label, items: [] })
    groups.get(key).items.push(entry)
  }
  return [...groups.values()]
}

export function journalAuthors(entries = []) {
  const counts = new Map()
  for (const entry of entries) {
    const name = entry && discoveryFields(entry).author
    if (!name) continue
    counts.set(name, (counts.get(name) || 0) + 1)
  }
  return [...counts.entries()]
    .map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-CN'))
}

export function moodLabel(moodId) {
  return JOURNAL_MOODS.find(m => m.id === moodId)?.label || ''
}

// ── 3 模式反哺知乎社区文案（零虚构答主） ─────────────────────────

function discoveryLine(entry) {
  if (entry.captureKind === 'inspiration') return `我从一个问题里认识了「${entry.label}」。`
  if (entry.captureKind === 'sample') return `我在示范图里发现了「${entry.label}」。`
  if (entry.captureKind === 'upload') return `我在照片中发现了「${entry.label}」。`
  return `我发现了「${entry.label}」。`
}

export function buildIdeaText(entry) {
  if (!entry) return ''
  const parts = [discoveryLine(entry)]
  const { author, title } = discoveryFields(entry)
  if (entry.myNote) parts.push(`孩子记下自己的发现：“${entry.myNote}”`)
  else if (entry.summary) parts.push(entry.summary.slice(0, 68) + (entry.summary.length > 68 ? '…' : ''))
  if (author) parts.push(`特别感谢知乎答主 @${author}${title ? ` 在《${title}》里` : ''}的科普分享～`)
  else if (entry.mode === 'companion' && !entry.myNote && entry.summary) parts.push('讲解来自第三方 AI 补充。')
  parts.push('#指间万象 #知乎探索手记')
  return parts.join('\n')
}

export function buildHomeworkText(entry) {
  if (!entry) return ''
  const parts = [discoveryLine(entry)]
  const { author } = discoveryFields(entry)
  if (author) parts.push(`感谢知乎答主 @${author} 的科普线索！`)
  if (entry.myNote) parts.push(`孩子的发现：“${entry.myNote}”`)
  if (entry.questions?.length) parts.push(`顺便还冒出一个新问题：${entry.questions[0]}`)
  parts.push('#指间万象 #知乎探索手记')
  return parts.join('\n')
}

export function buildAskMoreText(entry) {
  if (!entry) return ''
  const q = entry.questions?.[0] || entry.myNote
  if (q) {
    return `和孩子观察「${entry.label}」记手记时，冒出一个好奇问题：${q} 请问知乎上的行家和亲历者，怎么用孩子能听懂的方式讲讲呀？ #指间万象`
  }
  return `${discoveryLine(entry)}它背后有哪些好玩的小原理或冷知识适合讲给小朋友听？ #指间万象`
}

export function buildWeeklyText(entries = []) {
  const list = entries.slice(0, 6)
  if (!list.length) return ''
  const names = list.map(e => `「${e.label}」`).join('、')
  const authors = journalAuthors(list).map(item => item.name)
  const questions = list.flatMap(e => e.questions || []).slice(0, 2)
  const lines = [`最近的亲子探索手记合集！和孩子一起记录了 ${names} 共 ${list.length} 处奇妙发现。`]
  if (questions.length) lines.push(`孩子冒出的好问题：${questions.join(' / ')}`)
  if (authors.length) lines.push(`感谢一路带我们认识世界的知乎答主：${authors.map(a => '@' + a).join('、')}！`)
  lines.push('#指间万象 #知乎探索手记')
  return lines.join('\n')
}

// ── 纯前端 Canvas 拍立得手记卡 & 探索周报长图 ─────────────────────

function loadCanvasImg(src, { trustedAsset = false } = {}) {
  const safe = safeDataImage(src) || (trustedAsset ? String(src || '') : '')
  if (!safe || typeof Image === 'undefined') return Promise.resolve(null)
  return new Promise(resolve => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => resolve(null)
    img.src = safe
  })
}

function loadLocalImg(src) {
  return loadCanvasImg(src)
}

function drawRoundedRect(ctx, x, y, w, h, r) {
  ctx.beginPath()
  ctx.moveTo(x + r, y)
  ctx.arcTo(x + w, y, x + w, y + h, r)
  ctx.arcTo(x + w, y + h, x, y + h, r)
  ctx.arcTo(x, y + h, x, y, r)
  ctx.arcTo(x, y, x + w, y, r)
  ctx.closePath()
}

function wrapLines(ctx, text, maxW, maxLines) {
  const chars = [...String(text || '')]
  const lines = []
  let line = ''
  for (const ch of chars) {
    if (ch === '\n') {
      lines.push(line)
      line = ''
      if (lines.length >= maxLines) break
      continue
    }
    const next = line + ch
    if (ctx.measureText(next).width > maxW && line) {
      lines.push(line)
      line = ch
      if (lines.length >= maxLines) break
    } else {
      line = next
    }
  }
  if (line && lines.length < maxLines) lines.push(line)
  if (lines.length === maxLines && chars.length > lines.join('').length) {
    lines[maxLines - 1] = lines[maxLines - 1].slice(0, -1) + '…'
  }
  return lines
}

function drawCover(ctx, img, x, y, w, h) {
  const ir = img.width / img.height
  const br = w / h
  let sx = 0, sy = 0, sw = img.width, sh = img.height
  if (ir > br) {
    sw = img.height * br
    sx = (img.width - sw) / 2
  } else {
    sh = img.width / br
    sy = (img.height - sh) / 2
  }
  ctx.drawImage(img, sx, sy, sw, sh, x, y, w, h)
}

function weeklyFont(ctx, weight, size) {
  ctx.font = `${weight} ${size}px "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif`
}

function drawPaperGrain(ctx, w, h, color = 'rgba(126, 93, 55, .07)', count = 1300, seed = 17) {
  let state = seed >>> 0
  ctx.save()
  ctx.fillStyle = color
  for (let i = 0; i < count; i++) {
    state = (state * 1664525 + 1013904223) >>> 0
    const x = state % (w + 1)
    state = (state * 1664525 + 1013904223) >>> 0
    const y = state % (h + 1)
    const r = 0.6 + (state % 3) * 0.35
    ctx.fillRect(x, y, r, r)
  }
  ctx.restore()
}

function drawTape(ctx, x, y, w, h, rotate, color, alpha = 0.82) {
  ctx.save()
  ctx.translate(x + w / 2, y + h / 2)
  ctx.rotate(rotate || 0)
  ctx.globalAlpha = alpha
  ctx.fillStyle = color
  drawRoundedRect(ctx, -w / 2, -h / 2, w, h, 4)
  ctx.fill()
  ctx.globalAlpha = alpha * 0.45
  ctx.strokeStyle = '#ffffff'
  ctx.lineWidth = 2
  for (let px = -w / 2 + 12; px < w / 2; px += 18) {
    ctx.beginPath()
    ctx.moveTo(px, -h / 2 + 4)
    ctx.lineTo(px + 8, h / 2 - 4)
    ctx.stroke()
  }
  ctx.restore()
}

function drawDashedLines(ctx, x, y, w, rows, gap, color = 'rgba(135, 103, 62, .34)') {
  ctx.save()
  ctx.strokeStyle = color
  ctx.lineWidth = 2
  ctx.setLineDash([3, 10])
  ctx.lineCap = 'round'
  for (let i = 0; i < rows; i++) {
    ctx.beginPath()
    ctx.moveTo(x, y + i * gap)
    ctx.lineTo(x + w, y + i * gap)
    ctx.stroke()
  }
  ctx.restore()
}

function drawPawPrint(ctx, x, y, scale = 1, color = '#9ec8c9') {
  ctx.save()
  ctx.translate(x, y)
  ctx.scale(scale, scale)
  ctx.fillStyle = color
  ctx.beginPath()
  ctx.ellipse(0, 5, 8, 7, 0, 0, Math.PI * 2)
  ctx.fill()
  for (const [px, py] of [[-10, -3], [-4, -9], [4, -9], [10, -3]]) {
    ctx.beginPath()
    ctx.ellipse(px, py, 3.4, 4.2, 0, 0, Math.PI * 2)
    ctx.fill()
  }
  ctx.restore()
}

function drawCameraGlyph(ctx, cx, cy, size = 54, color = '#8fb9c3') {
  ctx.save()
  ctx.strokeStyle = color
  ctx.lineWidth = 5
  ctx.lineJoin = 'round'
  drawRoundedRect(ctx, cx - size * 0.52, cy - size * 0.32, size * 1.04, size * 0.72, 8)
  ctx.stroke()
  ctx.beginPath()
  ctx.moveTo(cx - size * 0.28, cy - size * 0.32)
  ctx.lineTo(cx - size * 0.18, cy - size * 0.48)
  ctx.lineTo(cx + size * 0.18, cy - size * 0.48)
  ctx.lineTo(cx + size * 0.28, cy - size * 0.32)
  ctx.stroke()
  ctx.beginPath()
  ctx.arc(cx, cy + 0.04 * size, size * 0.18, 0, Math.PI * 2)
  ctx.stroke()
  ctx.restore()
}

function drawScrapPhoto(ctx, img, x, y, w, h, rotate, options = {}) {
  const frame = options.frame || '#fffef9'
  const tint = options.tint || '#cfe1e5'
  const label = cleanText(options.label, 20)
  const pad = options.pad || 20
  const captionH = options.captionH || 58
  ctx.save()
  ctx.translate(x + w / 2, y + h / 2)
  ctx.rotate(rotate || 0)
  ctx.shadowColor = 'rgba(58, 43, 25, .22)'
  ctx.shadowBlur = 22
  ctx.shadowOffsetY = 10
  drawRoundedRect(ctx, -w / 2, -h / 2, w, h, 16)
  ctx.fillStyle = frame
  ctx.fill()
  ctx.shadowColor = 'transparent'
  const iw = w - pad * 2
  const ih = h - captionH - pad * 1.25
  drawRoundedRect(ctx, -w / 2 + pad, -h / 2 + pad, iw, ih, 8)
  ctx.fillStyle = tint
  ctx.fill()
  if (img) {
    ctx.save()
    drawRoundedRect(ctx, -w / 2 + pad, -h / 2 + pad, iw, ih, 8)
    ctx.clip()
    drawCover(ctx, img, -w / 2 + pad, -h / 2 + pad, iw, ih)
    ctx.restore()
  } else {
    drawCameraGlyph(ctx, 0, -h / 2 + pad + ih / 2, Math.min(iw, ih) * 0.32, '#8fb9c3')
  }
  weeklyFont(ctx, 700, options.labelSize || 22)
  ctx.fillStyle = options.labelColor || INK
  ctx.textAlign = 'left'
  ctx.fillText(label, -w / 2 + pad + 2, h / 2 - 20)
  if (options.paws) {
    for (let i = 0; i < 3; i++) drawPawPrint(ctx, w / 2 - 82 + i * 25, h / 2 - 29, 0.72, options.pawColor || '#aacfd2')
  }
  ctx.restore()
}

function drawMiniDiscovery(ctx, img, item, x, y, w, h, palette = {}) {
  const bg = palette.bg || '#fffdf7'
  const border = palette.border || 'rgba(58, 43, 25, .16)'
  const accent = palette.accent || ZHIHU_BLUE
  ctx.save()
  ctx.shadowColor = 'rgba(36, 45, 62, .14)'
  ctx.shadowBlur = 14
  ctx.shadowOffsetY = 5
  drawRoundedRect(ctx, x, y, w, h, 14)
  ctx.fillStyle = bg
  ctx.fill()
  ctx.shadowColor = 'transparent'
  ctx.strokeStyle = border
  ctx.lineWidth = 2
  ctx.stroke()
  const horizontal = w > h * 1.35
  const imgW = horizontal ? Math.min(h - 20, Math.round(w * 0.40)) : w - 20
  const imgH = horizontal ? h - 20 : Math.max(48, h - 48)
  const ix = x + 10
  const iy = y + 10
  ctx.save()
  drawRoundedRect(ctx, ix, iy, imgW, imgH, 9)
  ctx.clip()
  if (img) drawCover(ctx, img, ix, iy, imgW, imgH)
  else {
    ctx.fillStyle = palette.photoBg || '#eaf0f6'
    ctx.fillRect(ix, iy, imgW, imgH)
    drawCameraGlyph(ctx, ix + imgW / 2, iy + imgH / 2, Math.min(imgW, imgH) * 0.36, accent)
  }
  ctx.restore()
  const tx = horizontal ? ix + imgW + 12 : x + 12
  const ty = horizontal ? y + 36 : y + h - 25
  const maxW = horizontal ? Math.max(50, w - imgW - 14) : w - 24
  weeklyFont(ctx, 700, horizontal ? 14 : 15)
  ctx.fillStyle = palette.text || INK
  ctx.textAlign = 'left'
  const line = wrapLines(ctx, item?.label || '新发现', maxW, horizontal ? 2 : 1)[0] || ''
  ctx.fillText(line, tx, ty)
  if (horizontal) {
    weeklyFont(ctx, 500, 13)
    ctx.fillStyle = accent
    const author = item?.author ? `@${cleanText(item.author, 14)}` : (item?.scene || '本周发现')
    ctx.fillText(cleanText(author, 20), tx, ty + 28)
  }
  ctx.restore()
}

function drawMascotSticker(ctx, img, cx, cy, w, h, options = {}) {
  const backing = options.backing || '#fffaf0'
  const border = options.border || 'rgba(79, 55, 28, .14)'
  const tape = options.tape || '#9ec7d8'
  ctx.save()
  ctx.translate(cx, cy)
  ctx.rotate(options.rotate || -0.035)
  ctx.shadowColor = 'rgba(49, 40, 27, .24)'
  ctx.shadowBlur = 24
  ctx.shadowOffsetY = 10
  drawRoundedRect(ctx, -w / 2 - 16, -h / 2 - 16, w + 32, h + 32, 42)
  ctx.fillStyle = backing
  ctx.fill()
  ctx.shadowColor = 'transparent'
  ctx.strokeStyle = border
  ctx.lineWidth = 3
  ctx.stroke()
  if (img) {
    ctx.drawImage(img, -w / 2, -h / 2, w, h)
  } else {
    ctx.fillStyle = '#fff'
    ctx.beginPath()
    ctx.ellipse(0, 22, w * 0.32, h * 0.33, 0, 0, Math.PI * 2)
    ctx.fill()
    ctx.fillStyle = '#222'
    ctx.beginPath()
    ctx.ellipse(0, -8, w * 0.16, h * 0.1, 0, 0, Math.PI * 2)
    ctx.fill()
  }
  if (tape) {
    drawTape(ctx, -46, -h / 2 - 27, 92, 26, 0.04, tape, 0.86)
  }
  ctx.restore()
}

function drawStatChip(ctx, x, y, w, h, label, value, colors = {}) {
  drawRoundedRect(ctx, x, y, w, h, h / 2)
  ctx.fillStyle = colors.bg || '#fff'
  ctx.fill()
  ctx.strokeStyle = colors.border || 'rgba(47, 91, 150, .22)'
  ctx.lineWidth = 2
  ctx.stroke()
  weeklyFont(ctx, 800, 20)
  ctx.fillStyle = colors.value || ZHIHU_BLUE
  ctx.textAlign = 'left'
  ctx.fillText(String(value), x + 18, y + h * 0.58)
  const vw = ctx.measureText(String(value)).width
  weeklyFont(ctx, 600, 15)
  ctx.fillStyle = colors.label || MUTED
  ctx.fillText(label, x + 28 + vw, y + h * 0.57)
}

function weeklyPayload(entries = []) {
  const all = entries.filter(Boolean).map(entry => ({ ...entry, ...discoveryFields(entry) }))
  const list = all.slice(0, 4)
  const main = list[0] || {
    label: '本周的新发现',
    summary: '这一周还没有留下探索手记，下一次拍到好奇的东西时，这里就会长出新的故事。',
    questions: [],
    myNote: '',
    author: '',
    title: ''
  }
  const authors = [...new Set(all.map(e => cleanText(e.author, 30)).filter(Boolean))]
  const questions = all.flatMap(e => Array.isArray(e.questions) ? e.questions : [])
    .map(q => cleanText(q, 70)).filter(Boolean)
  return {
    all,
    list,
    main,
    rest: list.slice(1),
    authors,
    questions,
    total: all.length,
    authorCount: authors.length,
    questionCount: questions.length
  }
}

export async function renderJournalCardCanvas(entry) {
  if (typeof document === 'undefined') return ''
  entry = { ...entry, ...discoveryFields(entry) }
  const W = 750, H = 980
  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const ctx = canvas.getContext('2d')
  if (!ctx) return ''

  // 暖纸底 + 横线笔记本纹理
  ctx.fillStyle = PAPER
  ctx.fillRect(0, 0, W, H)
  ctx.strokeStyle = 'rgba(110, 92, 68, 0.11)'
  ctx.lineWidth = 1
  for (let y = 120; y < H - 80; y += 36) {
    ctx.beginPath()
    ctx.moveTo(48, y)
    ctx.lineTo(W - 48, y)
    ctx.stroke()
  }
  // 纸张外框
  ctx.strokeStyle = 'rgba(38, 33, 27, 0.18)'
  ctx.lineWidth = 2
  drawRoundedRect(ctx, 26, 26, W - 52, H - 52, 24)
  ctx.stroke()

  // 顶部知乎手记页眉
  drawRoundedRect(ctx, 56, 52, 34, 34, 9)
  ctx.fillStyle = ZHIHU_BLUE
  ctx.fill()
  ctx.fillStyle = '#fff'
  ctx.font = '700 20px sans-serif'
  ctx.fillText('知', 63, 76)
  ctx.fillStyle = INK
  ctx.font = '700 24px sans-serif'
  ctx.fillText('指间万象 · 探索手记', 102, 77)

  const d = new Date(Number(entry.ts) || Date.now())
  ctx.fillStyle = MUTED
  ctx.font = '500 18px sans-serif'
  ctx.textAlign = 'right'
  ctx.fillText(`${d.getFullYear()}.${d.getMonth() + 1}.${d.getDate()}${entry.scene ? ' · ' + entry.scene : ''}`, W - 56, 76)
  ctx.textAlign = 'left'

  // 拍立得照片相框
  ctx.save()
  ctx.translate(W / 2, 295)
  ctx.rotate(-0.025)
  drawRoundedRect(ctx, -230, -180, 460, 360, 14)
  ctx.fillStyle = '#ffffff'
  ctx.shadowColor = 'rgba(38, 33, 27, 0.14)'
  ctx.shadowBlur = 18
  ctx.shadowOffsetY = 8
  ctx.fill()
  ctx.shadowColor = 'transparent'
  ctx.strokeStyle = 'rgba(38, 33, 27, 0.12)'
  ctx.lineWidth = 1.5
  ctx.stroke()

  const img = await loadLocalImg(entry.photo || entry.thumb)
  if (img) {
    ctx.save()
    drawRoundedRect(ctx, -208, -158, 416, 272, 8)
    ctx.clip()
    drawCover(ctx, img, -208, -158, 416, 272)
    ctx.restore()
  } else {
    drawRoundedRect(ctx, -208, -158, 416, 272, 8)
    ctx.fillStyle = '#f2ead8'
    ctx.fill()
    ctx.fillStyle = MUTED
    ctx.font = '700 44px sans-serif'
    ctx.textAlign = 'center'
    ctx.fillText(entry.label, 0, -8)
    ctx.textAlign = 'left'
  }
  ctx.fillStyle = INK
  ctx.font = '700 26px sans-serif'
  ctx.fillText(entry.label, -204, 152)
  if (entry.mood) {
    ctx.fillStyle = AMBER
    ctx.font = '600 18px sans-serif'
    ctx.textAlign = 'right'
    ctx.fillText(moodLabel(entry.mood), 204, 150)
    ctx.textAlign = 'left'
  }
  ctx.restore()

  // 正文区：讲稿摘录 + 我的发现便签
  let cursorY = 532
  const bodyText = entry.summary || discoveryLine(entry)
  ctx.fillStyle = INK
  ctx.font = '500 21px sans-serif'
  for (const line of wrapLines(ctx, bodyText, W - 128, 4)) {
    ctx.fillText(line, 64, cursorY)
    cursorY += 34
  }

  if (entry.myNote) {
    cursorY += 14
    drawRoundedRect(ctx, 56, cursorY - 24, W - 112, 86, 14)
    ctx.fillStyle = '#fff3cf'
    ctx.fill()
    ctx.strokeStyle = 'rgba(217, 130, 24, 0.45)'
    ctx.lineWidth = 1.5
    ctx.stroke()
    ctx.fillStyle = '#734206'
    ctx.font = '700 17px sans-serif'
    ctx.fillText('我的发现小记', 74, cursorY + 2)
    ctx.font = '500 19px sans-serif'
    const noteLines = wrapLines(ctx, `“${entry.myNote}”`, W - 152, 2)
    noteLines.forEach((line, i) => ctx.fillText(line, 74, cursorY + 30 + i * 24))
    cursorY += 94
  }

  // 知乎出处小票
  const footerTop = H - 156
  drawRoundedRect(ctx, 56, footerTop, W - 112, 82, 14)
  ctx.fillStyle = '#eef4fc'
  ctx.fill()
  ctx.strokeStyle = 'rgba(47, 91, 150, 0.25)'
  ctx.stroke()
  ctx.fillStyle = ZHIHU_BLUE
  ctx.font = '700 18px sans-serif'
  if (entry.author || entry.title) {
    ctx.fillText(`知乎原帖出处${entry.author ? ' · 感谢答主 @' + entry.author : ''}`, 76, footerTop + 31)
    ctx.fillStyle = INK
    ctx.font = '500 18px sans-serif'
    const tLines = wrapLines(ctx, entry.title || '知乎真实科普内容', W - 156, 1)
    ctx.fillText(tLines[0] || '', 76, footerTop + 60)
  } else {
    ctx.fillText('看山小百科 · 第三方 AI 补充，尚未关联知乎原帖', 76, footerTop + 47)
  }

  // 底部印章
  ctx.fillStyle = CINNABAR
  ctx.font = '700 16px sans-serif'
  ctx.fillText('#指间万象  #知乎探索手记', 60, H - 42)
  return canvas.toDataURL('image/png')
}

function drawWeeklyScrapbook(ctx, data, imgs, mascot) {
  const { main, rest, total, authorCount, questionCount, authors, questions } = data
  ctx.fillStyle = '#eadbc1'
  ctx.fillRect(0, 0, WEEKLY_W, WEEKLY_H)
  // 纸张边缘的花色垫纸
  ctx.fillStyle = '#f1cbd2'
  drawRoundedRect(ctx, 18, -26, 148, 176, 22); ctx.fill()
  ctx.fillStyle = '#c9e4d1'
  drawRoundedRect(ctx, 748, -20, 170, 150, 24); ctx.fill()
  ctx.fillStyle = '#b9d9ef'
  drawRoundedRect(ctx, -18, 610, 94, 250, 22); ctx.fill()
  ctx.fillStyle = '#dfbfd2'
  drawRoundedRect(ctx, 842, 760, 84, 180, 20); ctx.fill()

  ctx.save()
  ctx.shadowColor = 'rgba(72, 49, 24, .22)'
  ctx.shadowBlur = 28
  ctx.shadowOffsetY = 12
  drawRoundedRect(ctx, 24, 24, 852, 1152, 30)
  ctx.fillStyle = '#fbf2dd'
  ctx.fill()
  ctx.restore()
  ctx.strokeStyle = '#6e462a'
  ctx.lineWidth = 5
  drawRoundedRect(ctx, 24, 24, 852, 1152, 30)
  ctx.stroke()
  drawPaperGrain(ctx, WEEKLY_W, WEEKLY_H, 'rgba(111, 80, 45, .075)', 1700, 23)

  drawScrapPhoto(ctx, imgs[0], 62, 76, 354, 392, -0.035, {
    label: cleanText(main.label, 16),
    tint: '#d3e5e4',
    paws: true,
    labelSize: 25
  })
  drawTape(ctx, 92, 62, 108, 26, -0.1, '#b8d6e4', 0.9)
  ctx.save()
  ctx.strokeStyle = '#a7815a'; ctx.lineWidth = 5; ctx.lineCap = 'round'
  ctx.beginPath(); ctx.ellipse(76, 110, 20, 42, -0.2, 0.5, Math.PI * 1.72); ctx.stroke()
  ctx.beginPath(); ctx.ellipse(76, 110, 11, 32, -0.2, 0.5, Math.PI * 1.72); ctx.stroke()
  ctx.restore()

  drawRoundedRect(ctx, 452, 86, 384, 188, 30)
  ctx.fillStyle = '#f4e5c4'; ctx.fill()
  weeklyFont(ctx, 800, 22); ctx.fillStyle = '#8d6d40'; ctx.textAlign = 'left'
  ctx.fillText('本次分享的事物 / 知识', 480, 128)
  weeklyFont(ctx, 800, 34); ctx.fillStyle = '#3e3428'
  ctx.fillText(wrapLines(ctx, cleanText(main.label, 18), 324, 1)[0] || '', 480, 177)
  weeklyFont(ctx, 600, 18); ctx.fillStyle = ZHIHU_BLUE
  ctx.fillText(main.author ? `感谢知乎答主 @${cleanText(main.author, 16)}` : (main.scene || '本周的一次新发现'), 480, 219)
  weeklyFont(ctx, 500, 16); ctx.fillStyle = '#806f58'
  ctx.fillText('从一个问题出发，把好奇一点点讲明白。', 480, 249)

  drawStatChip(ctx, 452, 294, 118, 40, '个发现', total, { bg: '#fffaf0', border: 'rgba(120, 90, 48, .22)', value: '#8a5c19', label: '#735f43' })
  drawStatChip(ctx, 580, 294, 118, 40, '位答主', authorCount, { bg: '#fffaf0', border: 'rgba(120, 90, 48, .22)', value: ZHIHU_BLUE, label: '#735f43' })
  drawStatChip(ctx, 708, 294, 128, 40, '个好问题', questionCount, { bg: '#fffaf0', border: 'rgba(120, 90, 48, .22)', value: '#3f8b61', label: '#735f43' })

  weeklyFont(ctx, 800, 18); ctx.fillStyle = '#7f603a'; ctx.textAlign = 'left'
  ctx.fillText('这周还点亮了', 456, 378)
  for (let i = 0; i < 3; i++) {
    const item = rest[i]
    const x = 454 + i * 128
    if (item) drawMiniDiscovery(ctx, imgs[i + 1], item, x, 394, 114, 132, { bg: '#fffaf0', border: 'rgba(120, 90, 48, .18)', accent: '#8a6534' })
    else {
      ctx.save(); ctx.setLineDash([6, 8]); ctx.strokeStyle = 'rgba(123, 93, 54, .25)'; ctx.lineWidth = 2
      drawRoundedRect(ctx, x, 394, 114, 132, 14); ctx.stroke(); ctx.restore()
      drawPawPrint(ctx, x + 57, 452, 0.9, 'rgba(141, 111, 70, .32)')
    }
  }

  drawRoundedRect(ctx, 64, 544, 772, 362, 34)
  ctx.fillStyle = '#f4e4c2'; ctx.fill()
  weeklyFont(ctx, 800, 25); ctx.fillStyle = '#8d6c3f';
  ctx.fillText('我的解说', 104, 590)
  drawDashedLines(ctx, 102, 640, 696, 6, 44)
  weeklyFont(ctx, 500, 22); ctx.fillStyle = '#463a2d'; ctx.textAlign = 'left'
  const body = cleanText(main.summary || discoveryLine(main), 170)
  wrapLines(ctx, body, 650, 3).forEach((line, i) => ctx.fillText(line, 104, 676 + i * 43))
  if (main.myNote) {
    weeklyFont(ctx, 700, 20); ctx.fillStyle = '#8a5311'
    ctx.fillText(`我的发现：${cleanText(main.myNote, 38)}`, 104, 824)
  } else if ((main.questions || [])[0]) {
    weeklyFont(ctx, 700, 20); ctx.fillStyle = ZHIHU_BLUE
    ctx.fillText(`我还在想：${cleanText(main.questions[0], 38)}`, 104, 824)
  }
  weeklyFont(ctx, 500, 17); ctx.fillStyle = '#806d55'
  ctx.fillText(cleanText(main.title || (main.mode === 'companion' ? '看山小百科 · 第三方 AI 补充' : '我的探索记录'), 46), 104, 872)

  drawRoundedRect(ctx, 70, 936, 550, 178, 26)
  ctx.fillStyle = 'rgba(255, 252, 244, .88)'; ctx.fill()
  ctx.strokeStyle = 'rgba(120, 90, 48, .22)'; ctx.lineWidth = 2; ctx.stroke()
  weeklyFont(ctx, 800, 21); ctx.fillStyle = ZHIHU_BLUE
  ctx.fillText('本周带我认识世界的知乎答主', 98, 978)
  weeklyFont(ctx, 600, 18); ctx.fillStyle = '#463b2f'
  const authorLine = authors.length ? authors.slice(0, 6).map(a => '@' + a).join('  ') : '下一次探索，就能在这里认识第一位答主'
  wrapLines(ctx, authorLine, 492, 2).forEach((line, i) => ctx.fillText(line, 98, 1016 + i * 28))
  weeklyFont(ctx, 600, 17); ctx.fillStyle = '#7c6b52'
  const qLine = questions.length ? `孩子的好问题：${questions.slice(0, 2).join(' / ')}` : '孩子的好问题，会继续从每一次指一指里长出来。'
  ctx.fillText(wrapLines(ctx, qLine, 482, 1)[0] || '', 98, 1081)
  weeklyFont(ctx, 700, 15); ctx.fillStyle = CINNABAR
  ctx.fillText('#指间万象  #知乎探索手记', 98, 1118)

  // 右上与左下的小装饰
  ctx.fillStyle = '#d8ab58'
  for (const [sx, sy, r] of [[794, 466, 11], [832, 492, 7], [428, 790, 8]]) {
    ctx.beginPath(); ctx.arc(sx, sy, r, 0, Math.PI * 2); ctx.fill()
  }
  ctx.fillStyle = '#8bb16f'
  for (const [lx, ly, rot] of [[806, 86, .35], [842, 112, -.3], [790, 124, .8]]) {
    ctx.save(); ctx.translate(lx, ly); ctx.rotate(rot); ctx.beginPath(); ctx.ellipse(0, 0, 32, 13, 0, 0, Math.PI * 2); ctx.fill(); ctx.restore()
  }
  drawMascotSticker(ctx, mascot, 768, 1008, 190, 285, { rotate: -0.035, backing: '#fff8e7', border: 'rgba(120, 87, 46, .2)', tape: '#94c0d5' })
}

function drawWeeklyBlue(ctx, data, imgs, mascot) {
  const { main, rest, total, authorCount, questionCount, authors, questions } = data
  const bg = ctx.createLinearGradient(0, 0, WEEKLY_W, WEEKLY_H)
  bg.addColorStop(0, '#e7f1fd'); bg.addColorStop(1, '#f8fbff')
  ctx.fillStyle = bg; ctx.fillRect(0, 0, WEEKLY_W, WEEKLY_H)
  ctx.fillStyle = 'rgba(255,255,255,.55)'
  for (let y = 28; y < WEEKLY_H; y += 34) for (let x = 24; x < WEEKLY_W; x += 34) {
    ctx.beginPath(); ctx.arc(x, y, 2, 0, Math.PI * 2); ctx.fill()
  }
  ctx.save(); ctx.shadowColor = 'rgba(43, 75, 122, .16)'; ctx.shadowBlur = 28; ctx.shadowOffsetY = 12
  drawRoundedRect(ctx, 26, 28, 848, 1144, 34); ctx.fillStyle = '#fff'; ctx.fill(); ctx.restore()
  ctx.strokeStyle = '#d6e3f3'; ctx.lineWidth = 3; drawRoundedRect(ctx, 26, 28, 848, 1144, 34); ctx.stroke()

  const hero = ctx.createLinearGradient(48, 52, 852, 164)
  hero.addColorStop(0, '#1772f6'); hero.addColorStop(.55, '#0f5fd6'); hero.addColorStop(1, '#0b4bb0')
  drawRoundedRect(ctx, 48, 52, 804, 112, 26); ctx.fillStyle = hero; ctx.fill()
  weeklyFont(ctx, 800, 34); ctx.fillStyle = '#fff'; ctx.textAlign = 'left'
  ctx.fillText('我的知乎探索周报', 84, 103)
  weeklyFont(ctx, 600, 17); ctx.fillStyle = 'rgba(255,255,255,.86)'
  ctx.fillText(`本周 ${total} 个发现 · ${authorCount} 位知乎答主 · ${questionCount} 个好问题`, 84, 137)
  ctx.fillStyle = '#ffd34d'; ctx.beginPath(); ctx.arc(790, 108, 29, 0, Math.PI * 2); ctx.fill()
  weeklyFont(ctx, 900, 22); ctx.fillStyle = '#6d4900'; ctx.textAlign = 'center'; ctx.fillText('★', 790, 116)
  ctx.textAlign = 'left'

  drawScrapPhoto(ctx, imgs[0], 66, 196, 346, 362, -0.025, { frame: '#fff', tint: '#dcecff', label: cleanText(main.label, 16), labelColor: '#234873', labelSize: 25 })
  drawTape(ctx, 202, 180, 92, 26, -0.04, '#7eb2e8', 0.86)
  drawRoundedRect(ctx, 44, 192, 120, 40, 20); ctx.fillStyle = '#fff0b7'; ctx.fill()
  weeklyFont(ctx, 800, 17); ctx.fillStyle = '#865800'; ctx.fillText('本周主发现', 64, 219)

  weeklyFont(ctx, 800, 36); ctx.fillStyle = '#243f65'; ctx.textAlign = 'left'
  ctx.fillText(wrapLines(ctx, cleanText(main.label, 18), 350, 1)[0] || '', 452, 226)
  weeklyFont(ctx, 600, 18); ctx.fillStyle = ZHIHU_BLUE
  ctx.fillText(main.author ? `知乎答主 @${cleanText(main.author, 16)}` : (main.mode === 'companion' ? '看山小百科 · 第三方 AI 补充' : '我的探索记录'), 452, 260)
  drawRoundedRect(ctx, 448, 284, 376, 206, 24); ctx.fillStyle = '#edf5ff'; ctx.fill()
  ctx.strokeStyle = '#c6daf1'; ctx.lineWidth = 2; ctx.stroke()
  drawDashedLines(ctx, 472, 330, 328, 4, 42, 'rgba(63, 106, 168, .22)')
  weeklyFont(ctx, 500, 21); ctx.fillStyle = '#334a68'
  wrapLines(ctx, cleanText(main.summary, 122), 326, 3).forEach((line, i) => ctx.fillText(line, 472, 342 + i * 41))
  weeklyFont(ctx, 700, 17); ctx.fillStyle = '#0f5fd6'
  ctx.fillText(main.myNote ? `我的发现：${cleanText(main.myNote, 30)}` : cleanText((main.questions || [])[0] ? `我还在想：${main.questions[0]}` : main.title || '把身边的小细节，讲成自己的发现。', 36), 452, 544)

  weeklyFont(ctx, 800, 20); ctx.fillStyle = '#0f5fd6'; ctx.fillText('本周还发现了', 70, 594)
  for (let i = 0; i < 3; i++) {
    const x = 66 + i * 260
    const item = rest[i]
    if (item) drawMiniDiscovery(ctx, imgs[i + 1], item, x, 614, 244, 124, { bg: '#f8fbff', border: '#cfdef0', accent: ZHIHU_BLUE })
    else {
      ctx.save(); ctx.setLineDash([7, 8]); ctx.strokeStyle = '#cbdbea'; ctx.lineWidth = 2
      drawRoundedRect(ctx, x, 614, 244, 124, 16); ctx.stroke(); ctx.restore()
      weeklyFont(ctx, 600, 17); ctx.fillStyle = '#93a5ba'; ctx.textAlign = 'center'
      ctx.fillText('留给下一次好奇发现', x + 122, 683); ctx.textAlign = 'left'
    }
  }

  drawRoundedRect(ctx, 66, 766, 768, 286, 28); ctx.fillStyle = '#f2f7fe'; ctx.fill()
  ctx.strokeStyle = '#c9daed'; ctx.lineWidth = 2; ctx.stroke()
  weeklyFont(ctx, 800, 23); ctx.fillStyle = '#0f5fd6'; ctx.fillText('本周探索手账', 98, 810)
  drawDashedLines(ctx, 98, 856, 470, 4, 42, 'rgba(63, 106, 168, .22)')
  weeklyFont(ctx, 600, 21); ctx.fillStyle = '#344b68'
  const blueLine = cleanText(main.myNote || main.summary || '在探索里看见世界，在知乎里找到认真回答的人。', 86)
  wrapLines(ctx, blueLine, 474, 4).forEach((line, i) => ctx.fillText(line, 100, 870 + i * 40))
  weeklyFont(ctx, 800, 18); ctx.fillStyle = '#2f5b96'
  ctx.fillText('知乎答主', 98, 1050)
  weeklyFont(ctx, 600, 17); ctx.fillStyle = '#4c6687'
  const authorLine = authors.length ? authors.slice(0, 5).map(a => '@' + a).join('  ') : '等待下一次发现，认识第一位答主'
  ctx.fillText(cleanText(authorLine, 44), 190, 1050)
  weeklyFont(ctx, 600, 16); ctx.fillStyle = '#66809f'
  const qLine = questions.length ? `孩子的好问题：${questions.slice(0, 2).join(' / ')}` : '孩子的好问题，正在路上。'
  wrapLines(ctx, qLine, 500, 2).forEach((line, i) => ctx.fillText(line, 98, 1084 + i * 25))
  weeklyFont(ctx, 800, 15); ctx.fillStyle = '#0f5fd6'
  ctx.fillText('#指间万象  #知乎探索手记', 98, 1150)
  drawMascotSticker(ctx, mascot, 772, 1026, 174, 260, { rotate: 0.025, backing: '#fff', border: '#bfd4ed', tape: '#6fa3de' })
}

function drawWeeklyAdventure(ctx, data, imgs, mascot) {
  const { main, rest, total, authorCount, questionCount, authors, questions } = data
  ctx.fillStyle = '#f1e1bc'; ctx.fillRect(0, 0, WEEKLY_W, WEEKLY_H)
  drawPaperGrain(ctx, WEEKLY_W, WEEKLY_H, 'rgba(108, 75, 38, .085)', 1900, 41)
  ctx.strokeStyle = 'rgba(107, 79, 45, .11)'; ctx.lineWidth = 1.5
  for (let x = 0; x <= WEEKLY_W; x += 90) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, WEEKLY_H); ctx.stroke() }
  for (let y = 0; y <= WEEKLY_H; y += 90) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(WEEKLY_W, y); ctx.stroke() }
  ctx.strokeStyle = '#7a502f'; ctx.lineWidth = 5; drawRoundedRect(ctx, 24, 24, 852, 1152, 28); ctx.stroke()
  ctx.strokeStyle = 'rgba(122, 80, 47, .26)'; ctx.lineWidth = 2; ctx.setLineDash([11, 8]); drawRoundedRect(ctx, 38, 38, 824, 1124, 22); ctx.stroke(); ctx.setLineDash([])

  drawRoundedRect(ctx, 146, 54, 608, 74, 24); ctx.fillStyle = '#0f5fd6'; ctx.fill()
  ctx.strokeStyle = '#0b4bb0'; ctx.lineWidth = 5; ctx.stroke()
  weeklyFont(ctx, 800, 32); ctx.fillStyle = '#fff'; ctx.textAlign = 'center'
  ctx.fillText('本周寻宝手账', WEEKLY_W / 2, 103); ctx.textAlign = 'left'
  drawTape(ctx, 382, 44, 136, 24, 0.02, '#f3c54f', 0.9)

  drawScrapPhoto(ctx, imgs[0], 58, 150, 334, 352, 0.025, { frame: '#fff8e7', tint: '#e9d3a8', label: cleanText(main.label, 16), labelColor: '#523b26', labelSize: 25 })
  drawTape(ctx, 162, 134, 108, 27, -0.06, '#f1c84b', 0.88)
  drawStatChip(ctx, 438, 154, 132, 42, '个发现', total, { bg: '#fff7e2', border: '#d1a346', value: '#805206', label: '#705b3d' })
  drawStatChip(ctx, 580, 154, 132, 42, '位答主', authorCount, { bg: '#fff7e2', border: '#d1a346', value: '#0f5fd6', label: '#705b3d' })
  drawStatChip(ctx, 722, 154, 126, 42, '个问题', questionCount, { bg: '#fff7e2', border: '#d1a346', value: '#397e54', label: '#705b3d' })
  weeklyFont(ctx, 800, 34); ctx.fillStyle = '#3f3226'
  ctx.fillText(wrapLines(ctx, cleanText(main.label, 18), 366, 1)[0] || '', 438, 240)
  weeklyFont(ctx, 600, 18); ctx.fillStyle = ZHIHU_BLUE
  ctx.fillText(main.author ? `寻到的知乎答主 @${cleanText(main.author, 16)}` : (main.mode === 'companion' ? '看山小百科 · 第三方 AI 补充' : '我的探索记录'), 438, 274)
  weeklyFont(ctx, 500, 20); ctx.fillStyle = '#574836'
  wrapLines(ctx, cleanText(main.summary, 100), 372, 3).forEach((line, i) => ctx.fillText(line, 438, 316 + i * 31))

  // 虚线路线把主照片、其余发现与终点串联起来
  ctx.save(); ctx.strokeStyle = '#c98d25'; ctx.lineWidth = 4; ctx.setLineDash([8, 10]); ctx.lineCap = 'round'
  ctx.beginPath(); ctx.moveTo(398, 444); ctx.bezierCurveTo(480, 420, 540, 438, 610, 428); ctx.bezierCurveTo(700, 414, 760, 450, 824, 500); ctx.stroke(); ctx.restore()
  weeklyFont(ctx, 800, 19); ctx.fillStyle = '#7e5420'; ctx.fillText('这一路还找到了', 438, 408)
  for (let i = 0; i < 3; i++) {
    const pos = [[438, 440], [590, 454], [512, 548]][i]
    const item = rest[i]
    if (item) drawMiniDiscovery(ctx, imgs[i + 1], item, pos[0], pos[1], 150, 94, { bg: '#fff8e5', border: 'rgba(132, 92, 37, .25)', accent: '#8a5c17' })
    else {
      ctx.save(); ctx.setLineDash([5, 7]); ctx.strokeStyle = 'rgba(131, 93, 39, .28)'; ctx.lineWidth = 2
      drawRoundedRect(ctx, pos[0], pos[1], 150, 94, 15); ctx.stroke(); ctx.restore()
      drawPawPrint(ctx, pos[0] + 75, pos[1] + 48, 0.8, 'rgba(131, 93, 39, .32)')
    }
  }
  // 终点宝箱与统计奖章
  ctx.save(); ctx.translate(824, 500); ctx.fillStyle = '#c9860f'; drawRoundedRect(ctx, -42, -24, 84, 62, 14); ctx.fill()
  ctx.fillStyle = '#ffd647'; drawRoundedRect(ctx, -42, -24, 84, 28, 12); ctx.fill(); ctx.fillStyle = '#fff0a4'; drawRoundedRect(ctx, -10, -4, 20, 20, 5); ctx.fill(); ctx.restore()

  drawRoundedRect(ctx, 64, 654, 772, 286, 30); ctx.fillStyle = '#fff5d8'; ctx.fill()
  ctx.strokeStyle = 'rgba(124, 86, 36, .24)'; ctx.lineWidth = 2; ctx.stroke()
  weeklyFont(ctx, 800, 24); ctx.fillStyle = '#7d5520'; ctx.fillText('探索解说', 100, 700)
  drawDashedLines(ctx, 100, 744, 492, 4, 42, 'rgba(126, 87, 36, .3)')
  weeklyFont(ctx, 600, 21); ctx.fillStyle = '#473829'
  const text = cleanText(main.myNote || main.summary || discoveryLine(main), 90)
  wrapLines(ctx, text, 492, 4).forEach((line, i) => ctx.fillText(line, 102, 758 + i * 40))
  weeklyFont(ctx, 700, 18); ctx.fillStyle = ZHIHU_BLUE
  const q = questions.length ? `孩子的新问题：${questions[0]}` : (main.title ? `知乎原文：${main.title}` : '下一站，继续跟着好奇出发。')
  ctx.fillText(cleanText(q, 30), 102, 906)

  drawRoundedRect(ctx, 70, 968, 556, 170, 24); ctx.fillStyle = 'rgba(255, 248, 226, .92)'; ctx.fill()
  ctx.strokeStyle = 'rgba(124, 86, 36, .22)'; ctx.lineWidth = 2; ctx.stroke()
  weeklyFont(ctx, 800, 20); ctx.fillStyle = '#7d5520'; ctx.fillText('本周同行答主', 96, 1008)
  weeklyFont(ctx, 600, 18); ctx.fillStyle = '#4d4032'
  const authorLine = authors.length ? authors.slice(0, 6).map(a => '@' + a).join('  ') : '下一站会遇到第一位知乎答主'
  wrapLines(ctx, authorLine, 494, 2).forEach((line, i) => ctx.fillText(line, 96, 1044 + i * 27))
  weeklyFont(ctx, 600, 17); ctx.fillStyle = '#74634d'
  const adventureQuestion = questions.length ? `好问题：${questions.slice(0, 2).join(' / ')}` : '好问题会从下一处宝藏继续冒出来。'
  ctx.fillText(wrapLines(ctx, adventureQuestion, 500, 1)[0] || '', 96, 1110)
  weeklyFont(ctx, 800, 15); ctx.fillStyle = '#0f5fd6'; ctx.fillText('#指间万象  #知乎探索手记', 96, 1142)
  drawMascotSticker(ctx, mascot, 766, 1018, 182, 273, { rotate: -0.02, backing: '#fff7dc', border: '#d7aa4e', tape: '#e7b936' })
}

export async function renderWeeklyJournalCanvas(entries = [], { template = 'scrapbook' } = {}) {
  if (typeof document === 'undefined') return ''
  const data = weeklyPayload(entries)
  const canvas = document.createElement('canvas')
  canvas.width = WEEKLY_W
  canvas.height = WEEKLY_H
  const ctx = canvas.getContext('2d')
  if (!ctx) return ''
  const [imgs, mascot] = await Promise.all([
    Promise.all(data.list.map(e => loadLocalImg(e.photo || e.thumb))),
    loadCanvasImg(KANSHAN_STICKER_SRC, { trustedAsset: true })
  ])
  const draw = template === 'blue'
    ? drawWeeklyBlue
    : template === 'adventure' ? drawWeeklyAdventure : drawWeeklyScrapbook
  draw(ctx, data, imgs, mascot)
  return canvas.toDataURL('image/png')
}
