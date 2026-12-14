// 知乎探索手记本：读写本机手记、自动融合旧印章/记忆/藏宝图打卡、3 模式知乎反哺文案与 Canvas 手记图导出。
import { KEYS } from '../config.js'
import { readJSON, writeJSON } from './storage.js'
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
  try {
    writeJSON(KEYS.journal, trimmed)
  } catch {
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
    photo: safeDataImage(detail?.photo) || safeDataImage(prev.photo),
    thumb: safeDataImage(detail?.thumb) || safeDataImage(prev.thumb),
    mode: detail?.mode || prev.mode || (detail?.url || prev.url ? 'science' : 'companion'),
    summary: cleanText(detail?.summary, 420) || cleanText(prev.summary, 420),
    questions,
    myNote: cleanText(prev.myNote, 180),
    mood: prev.mood || '',
    author: cleanText(detail?.author, 40) || cleanText(prev.author, 40),
    title: cleanText(detail?.title, 120) || cleanText(prev.title, 120),
    url: String(detail?.url || prev.url || '').trim(),
    excerpt: cleanText(detail?.excerpt, 180) || cleanText(prev.excerpt, 180)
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
    if (!treasureProgress[item?.id]) continue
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
    const author = cleanText(saved.author || stamp.author, 40)
    const title = cleanText(saved.title || stamp.title, 120)
    const url = String(saved.url || stamp.url || '').trim()
    merged.push({
      id: saved.id || ('journal-' + label),
      label,
      ts: Math.max(Number(saved.ts) || 0, Number(stamp.ts) || 0) || Date.now(),
      scene: cleanText(saved.scene || mem?.scene, 40),
      photo: safeDataImage(saved.photo),
      thumb: safeDataImage(saved.thumb || stamp.thumb),
      mode: saved.mode || (url ? 'science' : 'companion'),
      summary: cleanText(saved.summary || mem?.summary, 420),
      questions,
      myNote: cleanText(saved.myNote, 180),
      mood: String(saved.mood || ''),
      author,
      title,
      url,
      excerpt: cleanText(saved.excerpt, 180),
      quizPassed: !!(stamp.quizPassed),
      stage: stamp.stage || (stamp.quizPassed ? 'can_tell' : 'talked'),
      reviews: Number(stamp.reviews) || 0,
      due_at: stamp.due_at || 0,
      due: !!stamp.due,
      fromTreasure: findTreasureBadge(label, treasureItems, treasureProgress)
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
    const name = cleanText(entry?.author, 40)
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

export function buildIdeaText(entry) {
  if (!entry) return ''
  const parts = []
  const where = entry.scene ? `在${entry.scene}` : '出门探索时'
  parts.push(`今天带孩子${where}拍到了「${entry.label}」！`)
  if (entry.myNote) parts.push(`孩子记下自己的发现：“${entry.myNote}”`)
  else if (entry.summary) parts.push(entry.summary.slice(0, 68) + (entry.summary.length > 68 ? '…' : ''))
  if (entry.author) {
    parts.push(`特别感谢知乎答主 @${entry.author}${entry.title ? ` 在《${entry.title}》里` : ''}的科普分享～`)
  }
  parts.push('#指间万象 #知乎探索手记')
  return parts.join('\n')
}

export function buildHomeworkText(entry) {
  if (!entry) return ''
  const parts = []
  if (entry.author) {
    parts.push(`感谢知乎答主 @${entry.author} 的科普线索！今天和孩子在现实里亲眼找到了「${entry.label}」并拍下来打卡验证啦～`)
  } else {
    parts.push(`今天和孩子在现实里找到了「${entry.label}」，来和大家交一份实地观察作业！`)
  }
  if (entry.myNote) parts.push(`孩子的现场感受：“${entry.myNote}”`)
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
  return `和孩子在现实里拍到了「${entry.label}」，除了常见外观之外，它背后还有哪些好玩的小原理或冷知识适合讲给小朋友听？ #指间万象`
}

export function buildWeeklyText(entries = []) {
  const list = entries.slice(0, 6)
  if (!list.length) return ''
  const names = list.map(e => `「${e.label}」`).join('、')
  const authors = [...new Set(list.map(e => e.author).filter(Boolean))]
  const questions = list.flatMap(e => e.questions || []).slice(0, 2)
  const lines = [`最近的亲子探索手记合集！和孩子一起记录了 ${names} 共 ${list.length} 处奇妙发现。`]
  if (questions.length) lines.push(`孩子冒出的好问题：${questions.join(' / ')}`)
  if (authors.length) lines.push(`感谢一路带我们认识世界的知乎答主：${authors.map(a => '@' + a).join('、')}！`)
  lines.push('#指间万象 #知乎探索手记')
  return lines.join('\n')
}

// ── 纯前端 Canvas 拍立得手记卡 & 探索周报长图 ─────────────────────

function loadLocalImg(src) {
  const safe = safeDataImage(src)
  if (!safe || typeof Image === 'undefined') return Promise.resolve(null)
  return new Promise(resolve => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = () => resolve(null)
    img.src = safe
  })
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

export async function renderJournalCardCanvas(entry) {
  if (typeof document === 'undefined') return ''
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
  const bodyText = entry.summary || '在现实世界里发现了这个有趣的细节，并和刘看山聊了聊它背后的原理。'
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
    ctx.fillText('知乎社区待共创 · 欢迎来知乎分享你的观察', 76, footerTop + 47)
  }

  // 底部印章
  ctx.fillStyle = CINNABAR
  ctx.font = '700 16px sans-serif'
  ctx.fillText('#指间万象  #知乎探索手记', 60, H - 42)
  return canvas.toDataURL('image/png')
}

export async function renderWeeklyJournalCanvas(entries = []) {
  if (typeof document === 'undefined') return ''
  const list = entries.slice(0, 4)
  const W = 750, H = 1080
  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const ctx = canvas.getContext('2d')
  if (!ctx) return ''

  ctx.fillStyle = PAPER
  ctx.fillRect(0, 0, W, H)
  ctx.strokeStyle = 'rgba(38, 33, 27, 0.18)'
  ctx.lineWidth = 2
  drawRoundedRect(ctx, 26, 26, W - 52, H - 52, 24)
  ctx.stroke()

  // 标题区
  drawRoundedRect(ctx, 56, 56, 36, 36, 9)
  ctx.fillStyle = ZHIHU_BLUE
  ctx.fill()
  ctx.fillStyle = '#fff'
  ctx.font = '700 20px sans-serif'
  ctx.fillText('知', 64, 81)
  ctx.fillStyle = INK
  ctx.font = '700 30px sans-serif'
  ctx.fillText('我的知乎探索手记周报', 106, 84)
  ctx.fillStyle = MUTED
  ctx.font = '500 18px sans-serif'
  ctx.fillText(`共收录 ${entries.length} 篇探索手记 · 记录孩子亲眼验证世界的每一刻`, 58, 122)

  // 2x2 拍立得网格
  const imgs = await Promise.all(list.map(e => loadLocalImg(e.photo || e.thumb)))
  for (let i = 0; i < 4; i++) {
    const col = i % 2
    const row = Math.floor(i / 2)
    const x = 56 + col * 330
    const y = 152 + row * 288
    const item = list[i]
    drawRoundedRect(ctx, x, y, 308, 266, 14)
    ctx.fillStyle = CARD_BG
    ctx.fill()
    ctx.strokeStyle = item ? 'rgba(38, 33, 27, 0.14)' : 'rgba(38, 33, 27, 0.08)'
    ctx.lineWidth = 1.5
    ctx.stroke()
    if (!item) {
      ctx.fillStyle = '#b4a895'
      ctx.font = '600 18px sans-serif'
      ctx.textAlign = 'center'
      ctx.fillText('留给下一次好奇发现', x + 154, y + 140)
      ctx.textAlign = 'left'
      continue
    }
    const img = imgs[i]
    if (img) {
      ctx.save()
      drawRoundedRect(ctx, x + 14, y + 14, 280, 174, 10)
      ctx.clip()
      drawCover(ctx, img, x + 14, y + 14, 280, 174)
      ctx.restore()
    } else {
      drawRoundedRect(ctx, x + 14, y + 14, 280, 174, 10)
      ctx.fillStyle = '#f2ead8'
      ctx.fill()
      ctx.fillStyle = MUTED
      ctx.font = '700 30px sans-serif'
      ctx.textAlign = 'center'
      ctx.fillText(item.label, x + 154, y + 112)
      ctx.textAlign = 'left'
    }
    ctx.fillStyle = INK
    ctx.font = '700 21px sans-serif'
    ctx.fillText(item.label, x + 18, y + 218)
    ctx.fillStyle = ZHIHU_BLUE
    ctx.font = '500 15px sans-serif'
    ctx.fillText(item.author ? `答主 @${item.author}` : '探索发现', x + 18, y + 244)
  }

  // 致谢真实知乎启蒙答主区
  const authors = [...new Set(entries.map(e => e.author).filter(Boolean))]
  const boxY = 746
  drawRoundedRect(ctx, 56, boxY, W - 112, 136, 16)
  ctx.fillStyle = '#eef4fc'
  ctx.fill()
  ctx.strokeStyle = 'rgba(47, 91, 150, 0.24)'
  ctx.stroke()
  ctx.fillStyle = ZHIHU_BLUE
  ctx.font = '700 20px sans-serif'
  ctx.fillText('致谢带我认识世界的知乎答主', 78, boxY + 38)
  ctx.fillStyle = INK
  ctx.font = '500 19px sans-serif'
  const authorLine = authors.length
    ? authors.slice(0, 8).map(a => '@' + a).join('  ')
    : '下一次拍下好奇实物，就能在这里点亮你的第一位知乎启蒙答主！'
  wrapLines(ctx, authorLine, W - 156, 3).forEach((l, i) => ctx.fillText(l, 78, boxY + 72 + i * 28))

  // 孩子好问题摘录
  const qs = entries.flatMap(e => e.questions || []).slice(0, 2)
  ctx.fillStyle = MUTED
  ctx.font = '600 18px sans-serif'
  if (qs.length) {
    ctx.fillText(`孩子问过的好问题：${qs.join(' / ')}`.slice(0, 38), 58, 932)
  }
  ctx.fillStyle = CINNABAR
  ctx.font = '700 18px sans-serif'
  ctx.fillText('#指间万象  #知乎探索手记', 58, H - 54)
  return canvas.toDataURL('image/png')
}
