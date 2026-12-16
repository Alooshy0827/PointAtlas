// 只在本地生成草稿与 PNG。分享时不带时间、定位、检索词或会话信息。
const TAGS = '#指间万象 #知乎藏宝图'
const INK = '#393b35'
const BLUE = '#2f5b96'
const RED = '#ad503c'
const PAPER = '#f7f4ec'
const FONT = '"Kaiti SC", KaiTi, "Songti SC", serif'

function authorName(value) {
  const name = typeof value === 'string' ? value.trim().replace(/^[@＠]+/, '').trim() : ''
  return /^(匿名|匿名用户|知乎用户|知乎答主|未知|未知作者|unknown|null|none)$/i.test(name) ? '' : name
}

function thanks(authors) {
  const names = [...new Set(authors.map(authorName).filter(Boolean))]
  return names.length ? `谢谢知乎答主 ${names.map(name => '@' + name).join('、')} 分享的线索！` : ''
}

export function discoveryLabel(progress) {
  if (progress?.captureKind === 'sample') return '示例图发现'
  if (progress?.captureKind === 'camera') return '相机照片发现'
  if (progress?.captureKind === 'upload') return '上传照片发现'
  return '照片发现'
}

function receipt(item, progress, childNote) {
  const label = progress?.label?.trim()
  const discovery = label && label !== item.target
    ? `${discoveryLabel(progress)} · 「${label}」点亮了「${item.target}」！`
    : `${discoveryLabel(progress)} · 我点亮了「${item.target}」！`
  return {
    observation: [discovery, childNote.trim()].filter(Boolean).join('\n'),
    credit: thanks([authorName(item.zhihu_author) || progress?.author])
  }
}

export function buildReceiptText(item, progress, childNote = '') {
  if (progress?.captureKind === 'inspiration') return ''
  const { observation, credit } = receipt(item, progress, childNote)
  return [observation, credit, TAGS].filter(Boolean).join('\n')
}

export function buildBountyText(item, childNote = '') {
  // 后端可能把家长输入的具体地点拼入提示，不把这类地点带进公开草稿。
  const where = item.where_to_find?.endsWith('附近的安全步行区')
    ? '附近的安全步行区' : item.where_to_find
  return [
    `请教知乎的朋友们，观察「${item.target}」时，有哪些容易错过的小细节？`,
    where && `可以去${where}找找看。`,
    childNote.trim(),
    '能不能用小朋友听得懂的方式，讲讲背后的原理？',
    '#指间万象'
  ].filter(Boolean).join('\n')
}

// 手账可直接接收宝藏条目，也可传入 { item, progress } 或带 progress 的条目。
function journal(litItems) {
  const entries = litItems.map(entry => ({
    item: entry.item || entry,
    progress: entry.progress || entry
  })).filter(({ progress }) => progress.captureKind !== 'inspiration')
  const credit = thanks(entries.flatMap(({ item, progress }) => [item.zhihu_author, progress.author]))
  return { entries, credit }
}

export function buildJournalText(routeName, litItems) {
  const { entries, credit } = journal(litItems)
  return [
    `「${routeName}」寻宝手账`,
    `从照片里点亮了 ${entries.length} 处宝藏。`,
    entries.map(({ item }) => item.target).join('、'),
    credit,
    TAGS
  ].filter(Boolean).join('\n')
}

function text(ctx, value, x, y, size, color = INK, width = 620, align = 'left') {
  ctx.font = `bold ${size}px ${FONT}`
  ctx.fillStyle = color
  ctx.textAlign = align
  ctx.fillText(value, x, y, width)
}

function paragraph(ctx, value, x, y, width, size, maxLines, color = INK) {
  ctx.font = `${size}px ${FONT}`
  ctx.textAlign = 'left'
  ctx.fillStyle = color
  const lines = []
  let line = ''
  for (const char of value) {
    if (char === '\n' || ctx.measureText(line + char).width > width) {
      lines.push(line)
      if (lines.length === maxLines) {
        lines[maxLines - 1] = Array.from(line).slice(0, -1).join('') + '…'
        break
      }
      line = ''
    }
    if (char !== '\n') line += char
  }
  if (lines.length < maxLines && line) lines.push(line)
  lines.forEach((row, i) => ctx.fillText(row, x, y + i * Math.round(size * 1.45), width))
}

function seal(ctx, x, y, label, radius = 44) {
  ctx.save()
  ctx.translate(x, y)
  ctx.rotate(-0.15)
  ctx.strokeStyle = RED
  for (const r of [radius, radius - 6]) {
    ctx.beginPath()
    ctx.arc(0, 0, r, 0, 2 * Math.PI)
    ctx.lineWidth = r === radius ? 3 : 1
    ctx.stroke()
  }
  text(ctx, label, 0, radius * 0.18, radius * 0.48, RED, radius * 1.6, 'center')
  ctx.restore()
}

function paper(height, badge) {
  const canvas = document.createElement('canvas')
  canvas.width = 750
  canvas.height = height
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('当前浏览器无法生成手账图片。')
  ctx.fillStyle = PAPER
  ctx.fillRect(0, 0, 750, height)
  // 固定分布的细密纸纹与两笔微错开的边线。
  ctx.fillStyle = 'rgba(107, 77, 40, .07)'
  for (let i = 0; i < 4500; i++) ctx.fillRect(i * 137 % 750, (i * 97 + i * i) % height, 2, 1)
  ctx.strokeStyle = INK
  ctx.lineWidth = 1.5
  ctx.strokeRect(26, 26, 698, height - 52)
  ctx.save()
  ctx.rotate(-0.003)
  ctx.lineWidth = 0.7
  ctx.strokeRect(32, 33, 682, height - 62)
  ctx.restore()
  ctx.fillStyle = BLUE
  ctx.fillRect(68, 66, 230, 49)
  text(ctx, badge, 183, 99, 25, PAPER, 210, 'center')
  text(ctx, '指 间 万 象', 681, 100, 24, INK, 240, 'right')
  ctx.fillStyle = '#c6bfac'
  ctx.fillRect(68, height - 153, 614, 2)
  text(ctx, TAGS, 68, height - 87, 25, BLUE)
  seal(ctx, 627, height - 95, '已发现')
  return ctx
}

// 探索页仅保存 120×120 的 JPEG 局部缩略图。拒绝远程地址、SVG 和过大的内容。
function loadThumb(src) {
  if (typeof Image !== 'function' || typeof src !== 'string' || src.length > 1024 * 1024
    || !/^data:image\/(?:jpeg|png|webp);base64,[a-z0-9+/]+=*$/i.test(src)) return null
  return new Promise(resolve => {
    const image = new Image()
    const timer = setTimeout(() => finish(null), 3000)
    function finish(result) {
      clearTimeout(timer)
      image.onload = image.onerror = null
      resolve(result)
    }
    image.onload = () => finish(image)
    image.onerror = () => finish(null)
    image.src = src
  }).catch(() => null)
}

function photo(ctx, image, x, y, side, label) {
  ctx.fillStyle = '#fffdf6'
  ctx.fillRect(x, y, side, side)
  ctx.strokeStyle = '#b4aa91'
  ctx.lineWidth = 1
  ctx.strokeRect(x, y, side, side)
  if (image) {
    try {
      ctx.drawImage(image, x + 8, y + 8, side - 16, side - 16)
      return
    } catch { /* 图片解码失败时保留纸质印章 */ }
  }
  seal(ctx, x + side / 2, y + side / 2, label, side * 0.34)
}

export async function renderReceiptCanvas(item, progress, childNote = '') {
  if (progress?.captureKind === 'inspiration') return ''
  const ctx = paper(960, '藏宝图 · 发现回执')
  text(ctx, item.target, 375, 193, 52, INK, 610, 'center')
  const image = await loadThumb(progress?.thumb || item.thumb)
  ctx.save()
  ctx.translate(375, 389)
  ctx.rotate(-0.035)
  photo(ctx, image, -151, -151, 302, '发现')
  ctx.fillStyle = 'rgba(223, 199, 139, .66)'
  ctx.fillRect(-62, -165, 124, 27)
  ctx.restore()
  const { observation, credit } = receipt(item, progress, childNote)
  paragraph(ctx, observation, 70, 606, 610, 28, 3)
  paragraph(ctx, credit, 70, 744, 610, 23, 2, BLUE)
  return ctx.canvas.toDataURL('image/png')
}

export async function renderJournalCanvas(routeName, litItems) {
  const ctx = paper(1040, '藏宝图 · 照片手账')
  const { entries, credit } = journal(litItems)
  text(ctx, routeName, 375, 193, 50, INK, 610, 'center')
  const images = await Promise.all(entries.slice(0, 4).map(({ progress }) => loadThumb(progress.thumb)))
  for (let i = 0; i < 4; i++) {
    const x = 215 + (i % 2) * 320
    const y = 234 + Math.floor(i / 2) * 263
    ctx.save()
    ctx.translate(x, y)
    ctx.rotate(i === 0 || i === 3 ? -0.036 : 0.032)
    if (entries[i]) {
      photo(ctx, images[i], -96, 0, 192, '点亮')
      text(ctx, entries[i].item.target, 0, 227, 26, INK, 276, 'center')
    } else {
      ctx.strokeStyle = '#c6bfac'
      ctx.strokeRect(-96, 0, 192, 192)
      text(ctx, '待探索', 0, 106, 24, '#867d67', 144, 'center')
    }
    ctx.restore()
  }
  paragraph(ctx, credit || `从照片里点亮了 ${entries.length} 处宝藏。`, 70, 788, 610, 23, 3, BLUE)
  return ctx.canvas.toDataURL('image/png')
}

export function downloadDataUrl(dataUrl, filename) {
  if (typeof document === 'undefined' || !/^data:image\/(png|jpeg|webp);base64,/i.test(dataUrl)) return false
  const link = document.createElement('a')
  link.href = dataUrl
  link.download = filename
  link.click()
  return true
}

export async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value)
    return true
  } catch {
    // 本地非 HTTPS 环境可能没有 Clipboard API。
    if (typeof document === 'undefined') return false
    const field = document.createElement('textarea')
    const previous = document.activeElement
    try {
      field.value = value
      field.readOnly = true
      field.style.position = 'fixed'
      field.style.opacity = '0'
      document.body.appendChild(field)
      field.select()
      return !!document.execCommand('copy')
    } catch {
      return false
    } finally {
      field.remove()
      previous?.focus()
    }
  }
}
