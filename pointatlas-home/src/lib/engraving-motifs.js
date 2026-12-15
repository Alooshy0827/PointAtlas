// 自制线刻图案库：铜版画 / 木刻风，全部由本地 SVG 路径绘制。
// 图案统一画在 0..100 的坐标里，由 lib/engraving.js 负责缩放、排版与虚线边框。
// 不引用外链图片、字体或外部库；同一图案与随机种子下输出完全一致。

export const num = (v) => Math.round(v * 10) / 10

function paint(o = {}) {
  const parts = []
  if (o.fill) parts.push(`fill="${o.fill}"`)
  else parts.push('fill="none"')
  if (o.stroke !== 'none') {
    parts.push(`stroke="${o.stroke || 'currentColor'}"`)
    parts.push(`stroke-width="${num(o.width ?? 1.3)}"`)
    if (o.opacity != null) parts.push(`opacity="${o.opacity}"`)
    if (o.dash) parts.push(`stroke-dasharray="${o.dash}"`)
    parts.push('stroke-linecap="round" stroke-linejoin="round"')
  } else if (o.opacity != null) {
    parts.push(`opacity="${o.opacity}"`)
  }
  if (o.transform) parts.push(`transform="${o.transform}"`)
  return parts.join(' ')
}

export function path(d, o) {
  return `<path d="${d}" ${paint(o)}/>`
}

export function line(x1, y1, x2, y2, o) {
  return `<line x1="${num(x1)}" y1="${num(y1)}" x2="${num(x2)}" y2="${num(y2)}" ${paint(o)}/>`
}

export function circle(cx, cy, r, o) {
  return `<circle cx="${num(cx)}" cy="${num(cy)}" r="${num(r)}" ${paint(o)}/>`
}

export function ellipse(cx, cy, rx, ry, o) {
  return `<ellipse cx="${num(cx)}" cy="${num(cy)}" rx="${num(rx)}" ry="${num(ry)}" ${paint(o)}/>`
}

export function rect(x, y, w, h, o) {
  const rx = o && o.rx != null ? ` rx="${num(o.rx)}"` : ''
  return `<rect x="${num(x)}" y="${num(y)}" width="${num(w)}" height="${num(h)}"${rx} ${paint(o)}/>`
}

export function polygon(points, o) {
  const p = points.map(([x, y]) => `${num(x)},${num(y)}`).join(' ')
  return `<polygon points="${p}" ${paint(o)}/>`
}

export function rot(cx, cy, deg) {
  return `rotate(${num(deg)} ${num(cx)} ${num(cy)})`
}

function pen(ctx) {
  const s = (o = {}) => ({ stroke: ctx.ink, ...o })
  const a = (o = {}) => ({ stroke: ctx.accent, ...o })
  return {
    p: (d, o) => path(d, s(o)),
    l: (x1, y1, x2, y2, o) => line(x1, y1, x2, y2, s(o)),
    cir: (x, y, r, o) => circle(x, y, r, s(o)),
    ell: (x, y, rx, ry, o) => ellipse(x, y, rx, ry, s(o)),
    rect: (x, y, w, h, o) => rect(x, y, w, h, s(o)),
    poly: (pts, o) => polygon(pts, s(o)),
    ap: (d, o) => path(d, a(o)),
    al: (x1, y1, x2, y2, o) => line(x1, y1, x2, y2, a(o)),
    acir: (x, y, r, o) => circle(x, y, r, a(o)),
    dot: (x, y, r = 0.9) => circle(x, y, r, { fill: ctx.ink, stroke: 'none' }),
    adot: (x, y, r = 0.9) => circle(x, y, r, { fill: ctx.accent, stroke: 'none' })
  }
}

// ── 动物 ────────────────────────────────────────────────

function cicada(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  out.push(p('M44 44 C33 46 27 57 31 67 C35 74 44 68 44 57', { width: 1.4 }))
  out.push(p('M56 44 C67 46 73 57 69 67 C65 74 56 68 56 57', { width: 1.4 }))
  for (const [x1, y1, x2, y2] of [
    [43, 47, 34, 60], [43, 50, 37, 64], [43, 54, 40, 66],
    [57, 47, 66, 60], [57, 50, 63, 64], [57, 54, 60, 66]
  ]) out.push(l(x1, y1, x2, y2, { width: 0.7, opacity: 0.8 }))
  out.push(p('M42 40 Q50 35 58 40 Q57 47 50 49 Q43 47 42 40 Z', { width: 1.5 }))
  out.push(p('M44 49 Q50 46 56 49 Q57 60 50 68 Q43 60 44 49 Z', { width: 1.5 }))
  out.push(p('M45 54 Q50 56 55 54', { width: 0.7 }))
  out.push(p('M45 59 Q50 61 55 59', { width: 0.7 }))
  out.push(p('M46 64 Q50 66 54 64', { width: 0.7 }))
  out.push(cir(50, 33, 4.2, { width: 1.4 }))
  out.push(dot(48.6, 32.4, 0.7))
  out.push(dot(51.4, 32.4, 0.7))
  out.push(l(47, 29, 43, 24, { width: 0.8 }))
  out.push(l(53, 29, 57, 24, { width: 0.8 }))
  out.push(l(43, 42, 35, 38, { width: 0.8 }))
  out.push(l(57, 42, 65, 38, { width: 0.8 }))
  out.push(l(43, 50, 34, 53, { width: 0.8 }))
  out.push(l(57, 50, 66, 53, { width: 0.8 }))
  out.push(l(44, 58, 36, 66, { width: 0.8 }))
  out.push(l(56, 58, 64, 66, { width: 0.8 }))
  out.push(ap('M44 45 C39 50 36 58 37 65', { width: 0.6, opacity: 0.8 }))
  out.push(ap('M56 45 C61 50 64 58 63 65', { width: 0.6, opacity: 0.8 }))
  return out.join('')
}

function bee(ctx) {
  const { p, l, cir, ell, dot, ap } = pen(ctx)
  const { paper } = ctx
  const out = []
  out.push(ell(38, 34, 10, 4.6, { transform: rot(38, 34, -28), fill: paper, width: 1.1 }))
  out.push(ell(62, 34, 10, 4.6, { transform: rot(62, 34, 28), fill: paper, width: 1.1 }))
  out.push(l(35, 31, 42, 37, { width: 0.6, opacity: 0.7 }))
  out.push(l(65, 31, 58, 37, { width: 0.6, opacity: 0.7 }))
  out.push(ell(50, 55, 8.5, 13.5, { width: 1.5 }))
  out.push(p('M42 50 Q50 53 58 50', { width: 0.8 }))
  out.push(p('M41.5 56 Q50 59 58.5 56', { width: 0.8 }))
  out.push(p('M43 62 Q50 65 57 62', { width: 0.8 }))
  out.push(cir(50, 40, 7, { width: 1.4 }))
  out.push(cir(50, 30, 4.5, { width: 1.3 }))
  out.push(dot(48.4, 29.4, 0.7))
  out.push(dot(51.6, 29.4, 0.7))
  out.push(l(47, 27, 43, 22, { width: 0.8 }))
  out.push(l(53, 27, 57, 22, { width: 0.8 }))
  out.push(l(44, 42, 38, 48, { width: 0.8 }))
  out.push(l(56, 42, 62, 48, { width: 0.8 }))
  out.push(l(43, 52, 36, 57, { width: 0.8 }))
  out.push(l(57, 52, 64, 57, { width: 0.8 }))
  out.push(l(45, 62, 40, 68, { width: 0.8 }))
  out.push(l(55, 62, 60, 68, { width: 0.8 }))
  out.push(l(50, 69, 50, 73, { width: 1 }))
  out.push(ap('M47 42 L47 36', { width: 0.6, opacity: 0.8 }))
  return out.join('')
}

function penguin(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const { paper } = ctx
  const out = []
  out.push(p('M50 20 C40 20 35 31 36 44 C36 58 40 72 50 72 C60 72 64 58 64 44 C65 31 60 20 50 20 Z', { width: 1.5 }))
  out.push(p('M50 34 C45 36 43 47 45 58 C46 66 54 66 55 58 C57 47 55 36 50 34 Z', { width: 1 }))
  out.push(p('M50 22 C45 22 42 27 43 31', { width: 1 }))
  out.push(p('M50 22 C55 22 58 27 57 31', { width: 1 }))
  out.push(p('M50 30 L57 33 L50 36 Z', { width: 1.1, fill: paper }))
  out.push(dot(47, 28, 0.7))
  out.push(dot(53, 28, 0.7))
  out.push(p('M37 42 C30 48 31 58 36 62', { width: 1.3 }))
  out.push(p('M63 42 C70 48 69 58 64 62', { width: 1.3 }))
  out.push(p('M43 72 L38 77 L47 76', { width: 1.1 }))
  out.push(p('M57 72 L62 77 L53 76', { width: 1.1 }))
  for (let i = 0; i < 4; i++) out.push(l(46, 44 + i * 4, 54, 44 + i * 4, { width: 0.5, opacity: 0.5 }))
  out.push(p('M20 81 Q35 78 50 81 Q65 84 80 81', { width: 0.8, opacity: 0.8 }))
  out.push(ap('M39 35 Q35 38 35 43', { width: 0.6, opacity: 0.8 }))
  return out.join('')
}

function goose(ctx) {
  const { p, l, cir, dot } = pen(ctx)
  const out = []
  out.push(p('M30 60 C34 46 46 38 58 40 C52 48 44 55 40 64', { width: 1 }))
  out.push(p('M24 62 C34 54 49 52 62 56 C68 58 70 62 66 65 C54 70 36 69 24 62 Z', { width: 1.5 }))
  out.push(p('M62 56 C68 52 70 45 67 40 C65 36 62 35 60 37', { width: 1.4 }))
  out.push(cir(59.5, 36.5, 3, { width: 1.2 }))
  out.push(p('M57 36 L51 38 L57 40', { width: 1 }))
  out.push(dot(60, 36, 0.6))
  out.push(p('M24 62 L17 59 L21 67', { width: 1 }))
  out.push(p('M36 58 C40 44 52 37 62 42 C54 49 48 53 45 64', { width: 1.3 }))
  for (let i = 0; i < 4; i++) out.push(l(43 + i * 3, 53 - i * 2, 49 + i * 3, 59 - i * 2, { width: 0.6, opacity: 0.8 }))
  out.push(l(47, 68, 43, 76, { width: 0.8 }))
  out.push(l(52, 69, 52, 77, { width: 0.8 }))
  out.push(p('M18 34 Q24 30 30 34 Q36 30 42 34', { width: 0.7, opacity: 0.7 }))
  out.push(p('M60 24 Q65 21 70 24 Q75 21 80 24', { width: 0.7, opacity: 0.7 }))
  return out.join('')
}

function spider(ctx) {
  const { p, l, cir, dot } = pen(ctx)
  const out = []
  out.push(p('M14 14 Q28 18 34 32', { width: 0.7, opacity: 0.75 }))
  out.push(p('M14 22 Q25 24 31 34', { width: 0.7, opacity: 0.75 }))
  out.push(p('M14 31 Q23 31 28 36', { width: 0.7, opacity: 0.75 }))
  out.push(l(14, 14, 33, 36, { width: 0.5, opacity: 0.5 }))
  out.push(p('M86 14 Q72 18 66 32', { width: 0.7, opacity: 0.75 }))
  out.push(p('M86 22 Q75 24 69 34', { width: 0.7, opacity: 0.75 }))
  out.push(p('M86 31 Q77 31 72 36', { width: 0.7, opacity: 0.75 }))
  out.push(p('M42 43 L30 35 L23 39', { width: 1 }))
  out.push(p('M42 48 L27 45 L21 51', { width: 1 }))
  out.push(p('M42 53 L27 56 L23 63', { width: 1 }))
  out.push(p('M43 58 L32 65 L31 73', { width: 1 }))
  out.push(p('M58 43 L70 35 L77 39', { width: 1 }))
  out.push(p('M58 48 L73 45 L79 51', { width: 1 }))
  out.push(p('M58 53 L73 56 L77 63', { width: 1 }))
  out.push(p('M57 58 L68 65 L69 73', { width: 1 }))
  out.push(cir(50, 43, 5, { width: 1.2 }))
  out.push(l(50, 37, 50, 34, { width: 0.8 }))
  out.push(dot(48, 42, 0.6))
  out.push(dot(52, 42, 0.6))
  out.push(dot(50, 45, 0.6))
  out.push(cir(50, 55, 9, { width: 1.5 }))
  out.push(l(50, 47, 50, 63, { width: 0.6, opacity: 0.7 }))
  out.push(p('M44 55 Q50 59 56 55', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function whale(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  out.push(p('M38 44 C38 36 36 32 32 28', { width: 1 }))
  out.push(p('M38 44 C41 36 44 33 47 30', { width: 1 }))
  out.push(dot(31, 26, 1.1))
  out.push(dot(46, 28, 1))
  out.push(p('M20 58 C24 46 40 40 54 44 C62 46 66 50 66 54 C66 59 58 64 46 64 C34 64 24 62 20 58 Z', { width: 1.5 }))
  out.push(p('M66 54 C73 48 78 47 82 50 C78 54 78 58 82 61 C77 63 71 60 66 57', { width: 1.3 }))
  out.push(p('M22 58 Q38 55 50 57', { width: 0.8 }))
  out.push(dot(38, 52, 0.9))
  out.push(p('M44 60 C44 67 48 70 53 69', { width: 1.1 }))
  for (let i = 0; i < 4; i++) {
    out.push(p(`M${34 + i * 5} 63 Q${38 + i * 5} 67 ${42 + i * 5} 64`, { width: 0.5, opacity: 0.55 }))
  }
  out.push(p('M16 74 Q28 71 40 74 Q52 77 64 74 Q76 71 88 74', { width: 0.8, opacity: 0.8 }))
  out.push(ap('M26 76 Q34 74 42 76', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

// ── 植物 ────────────────────────────────────────────────

function leaf(ctx) {
  const { p, l, ap } = pen(ctx)
  const out = []
  out.push(p('M50 80 C40 70 28 56 32 40 C36 26 50 21 67 24 C69 42 64 61 50 80 Z', { width: 1.5 }))
  out.push(p('M50 78 C49 62 49 45 51 27', { width: 0.9 }))
  const veins = [[50, 42, 38, 34], [50, 50, 36, 44], [50, 58, 38, 54], [50, 66, 41, 63],
    [50, 42, 61, 33], [50, 50, 63, 44], [50, 58, 61, 55], [50, 66, 59, 64]]
  for (const [x1, y1, x2, y2] of veins) out.push(l(x1, y1, x2, y2, { width: 0.6, opacity: 0.75 }))
  for (let i = 0; i < 5; i++) out.push(l(55 + i * 1.4, 35 + i * 4, 60 + i * 1.4, 39 + i * 4, { width: 0.45, opacity: 0.45 }))
  out.push(ap('M50 78 C47 60 47 42 50 28', { width: 0.6, opacity: 0.75 }))
  return out.join('')
}

function ginkgo(ctx) {
  const { p, l, ap } = pen(ctx)
  const out = []
  out.push(p('M50 80 L50 62', { width: 1.2 }))
  out.push(p('M50 62 C38 61 26 48 30 36 C34 27 44 24 50 31 C56 24 66 27 70 36 C74 48 62 61 50 62 Z', { width: 1.5 }))
  out.push(p('M50 31 L50 40', { width: 1 }))
  const tips = [[32, 38], [36, 31], [42, 27], [58, 27], [64, 31], [68, 38], [65, 47], [35, 47]]
  for (const [x, y] of tips) out.push(l(50, 60, x, y, { width: 0.6, opacity: 0.75 }))
  out.push(l(50, 62, 50, 42, { width: 0.7, opacity: 0.8 }))
  for (let i = 0; i < 5; i++) out.push(l(54 + i * 2, 44 - i * 2, 58 + i * 2, 52 - i * 2, { width: 0.5, opacity: 0.45 }))
  out.push(ap('M50 60 C42 56 36 48 34 40', { width: 0.7, opacity: 0.8 }))
  return out.join('')
}

function dandelion(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  out.push(p('M50 80 C48 70 52 60 50 52', { width: 1.2 }))
  out.push(p('M50 74 C42 70 34 72 30 78 C38 80 44 78 50 74', { width: 1 }))
  out.push(p('M50 76 C58 71 66 73 70 79 C62 81 56 79 50 76', { width: 1 }))
  out.push(cir(50, 36, 13, { width: 0.7, opacity: 0.5, dash: '2 3' }))
  out.push(cir(50, 36, 2.6, { width: 1 }))
  const rays = 15
  for (let i = 0; i < rays; i++) {
    const a = (i / rays) * Math.PI * 2 + ctx.rng() * 0.12
    const x = 50 + Math.cos(a) * 13
    const y = 36 + Math.sin(a) * 13
    out.push(l(50, 36, x, y, { width: 0.55, opacity: 0.8 }))
    const a1 = a - 0.18
    const a2 = a + 0.18
    out.push(l(x, y, x + Math.cos(a1) * 3, y + Math.sin(a1) * 3, { width: 0.5, opacity: 0.7 }))
    out.push(l(x, y, x + Math.cos(a2) * 3, y + Math.sin(a2) * 3, { width: 0.5, opacity: 0.7 }))
    out.push(dot(x, y, 0.5))
  }
  for (const [x, y] of [[70, 22], [78, 33], [62, 18]]) {
    out.push(l(x - 2, y + 4, x, y, { width: 0.6, opacity: 0.8 }))
    out.push(l(x, y, x - 3, y - 1, { width: 0.5, opacity: 0.7 }))
    out.push(l(x, y, x + 1, y - 4, { width: 0.5, opacity: 0.7 }))
    out.push(l(x, y, x + 3, y - 1, { width: 0.5, opacity: 0.7 }))
    out.push(dot(x, y + 5, 0.5))
  }
  out.push(ap('M48 63 Q43 60 39 64', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function lotus(ctx) {
  const { p, l, cir, ell, dot, ap } = pen(ctx)
  const out = []
  out.push(ell(50, 78, 26, 4, { width: 0.6, opacity: 0.55 }))
  out.push(ell(50, 78, 18, 2.6, { width: 0.5, opacity: 0.45 }))
  out.push(p('M50 30 C66 30 78 42 76 56 C74 68 62 76 50 76 C38 76 26 68 24 56 C22 42 34 30 50 30 Z', { width: 1.5 }))
  out.push(p('M50 76 L50 58', { width: 0.9 }))
  const rim = [[26, 52], [30, 42], [38, 34], [48, 31], [60, 32], [68, 38], [74, 48], [74, 60], [68, 68], [60, 73], [40, 73], [31, 66]]
  for (const [x, y] of rim) out.push(l(50, 56, x, y, { width: 0.55, opacity: 0.7 }))
  out.push(cir(50, 56, 3.4, { width: 0.9 }))
  out.push(p('M50 26 C46 20 47 14 50 11 C53 14 54 20 50 26 Z', { width: 1.1 }))
  out.push(p('M46 25 C44 20 44 16 46 13', { width: 0.7, opacity: 0.7 }))
  out.push(p('M54 25 C56 20 56 16 54 13', { width: 0.7, opacity: 0.7 }))
  out.push(dot(72, 34, 1.1))
  out.push(dot(28, 38, 0.9))
  out.push(ap('M36 62 Q40 58 45 60', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function rings(ctx) {
  const { l, cir, dot } = pen(ctx)
  const out = []
  for (let i = 0; i < 7; i++) {
    const r = 6 + i * 4.2
    out.push(cir(50 + (ctx.rng() - 0.5) * 1.6, 50 + (ctx.rng() - 0.5) * 1.6, r, {
      width: i < 3 ? 1.1 : 0.8,
      opacity: 0.55 + i * 0.05,
      dash: i % 2 ? '26 3 9 3' : null
    }))
  }
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2 + 0.4
    out.push(l(50 + Math.cos(a) * 17, 50 + Math.sin(a) * 17, 50 + Math.cos(a) * 32, 50 + Math.sin(a) * 32, { width: 0.7, opacity: 0.8 }))
  }
  for (let i = 0; i < 18; i++) {
    const a = (i / 18) * Math.PI * 2
    out.push(l(50 + Math.cos(a) * 33, 50 + Math.sin(a) * 33, 50 + Math.cos(a) * 37, 50 + Math.sin(a) * 37, { width: 0.5, opacity: 0.5 }))
  }
  out.push(dot(50, 50, 1.2))
  return out.join('')
}

function pinecone(ctx) {
  const { p, l, cir, ap } = pen(ctx)
  const out = []
  out.push(l(50, 22, 50, 29, { width: 1.1 }))
  out.push(p('M50 26 C62 26 68 36 66 48 C64 61 58 72 50 76 C42 72 36 61 34 48 C32 36 38 26 50 26 Z', { width: 1.5 }))
  out.push(l(50, 28, 50, 74, { width: 0.7, opacity: 0.65 }))
  for (let row = 0; row < 5; row++) {
    const y = 35 + row * 8
    const count = row % 2 ? 4 : 5
    const start = row % 2 ? 77 : 83
    for (let i = 0; i < count; i++) {
      const x = 50 - (count - 1) * 6 + i * 12 - (row % 2 ? 3 : 0)
      out.push(p(`M${x - 5} ${y} Q${x} ${y + 4} ${x + 5} ${y}`, { width: 0.75, opacity: 0.85 }))
    }
    out.push(l(50 - 15 + (row % 2 ? 3 : 0), y - 1, 50 + 15 - (row % 2 ? 3 : 0), y - 1, { width: 0.35, opacity: 0.3 }))
  }
  for (let i = 0; i < 6; i++) out.push(l(57 + i * 1.4, 39 + i * 5, 62 + i * 1.4, 44 + i * 5, { width: 0.45, opacity: 0.45 }))
  out.push(ap('M50 27 C58 29 63 36 63 45', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function bamboo(ctx) {
  const { p, l, ap } = pen(ctx)
  const out = []
  out.push(p('M37 80 C35 60 37 40 35 22', { width: 1.4 }))
  out.push(p('M53 80 C52 60 54 36 52 20', { width: 1.3 }))
  for (const y of [32, 44, 56, 68]) {
    out.push(l(33.5, y, 39.5, y - 0.5, { width: 1 }))
    out.push(l(51.5, y + 2, 56.5, y + 1.5, { width: 0.9 }))
  }
  out.push(l(36, 26, 52, 24, { width: 0.7, opacity: 0.6 }))
  const leaves = [
    ['M37 40 C29 34 22 32 17 35 C23 40 30 44 37 42'],
    ['M37 48 C29 46 21 48 17 52 C24 55 32 53 37 49'],
    ['M53 34 C60 28 68 27 73 30 C67 35 60 38 53 36'],
    ['M53 42 C61 40 69 42 73 47 C66 50 58 47 53 43']
  ]
  for (const d of leaves) out.push(p(d, { width: 1.1 }))
  for (let i = 0; i < 3; i++) out.push(l(37 + i * 1.2, 50 + i * 8, 42 + i * 1.2, 53 + i * 8, { width: 0.45, opacity: 0.45 }))
  out.push(ap('M52 72 C52 58 53 42 52 28', { width: 0.55, opacity: 0.65 }))
  return out.join('')
}

// ── 太空 ────────────────────────────────────────────────

function dipper(ctx) {
  const { p, l, cir } = pen(ctx)
  const out = []
  const pts = [[23, 58], [30, 70], [43, 68], [49, 56], [59, 54], [69, 47], [79, 51]]
  out.push(p('M23 58 L30 70 L43 68 L49 56 L59 54 L69 47 L79 51', { width: 0.9, opacity: 0.8 }))
  for (const [x, y] of pts) {
    out.push(l(x, y - 4, x, y + 4, { width: 0.9 }))
    out.push(l(x - 4, y, x + 4, y, { width: 0.9 }))
    out.push(cir(x, y, 1.4, { width: 0.8 }))
  }
  for (let i = 0; i < 14; i++) {
    out.push(circle(18 + ctx.rng() * 64, 22 + ctx.rng() * 54, 0.5, {
      fill: ctx.accent, stroke: 'none', opacity: 0.65
    }))
  }
  out.push(p('M18 80 Q50 85 84 78', { width: 0.5, opacity: 0.5, dash: '1 4' }))
  return out.join('')
}

function eclipse(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const { paper } = ctx
  const out = []
  for (let i = 0; i < 20; i++) {
    const a = (i / 20) * Math.PI * 2
    const r1 = 21
    const r2 = i % 2 ? 28 : 31
    out.push(l(50 + Math.cos(a) * r1, 50 + Math.sin(a) * r1, 50 + Math.cos(a) * r2, 50 + Math.sin(a) * r2, {
      width: 0.8, opacity: 0.75
    }))
  }
  out.push(cir(50, 50, 19, { width: 1.5 }))
  out.push(cir(50, 50, 22, { width: 0.5, opacity: 0.5, dash: '1 3' }))
  out.push(cir(57, 47, 16, { fill: paper, width: 1.5 }))
  for (let i = 0; i < 5; i++) {
    out.push(p(`M${60 + i * 2} ${36 + i * 3} Q${66 + i * 2} ${44 + i * 3} ${62 + i * 2} ${54 + i * 3}`, {
      width: 0.55, opacity: 0.55
    }))
  }
  out.push(dot(31, 50, 1.1))
  out.push(ap('M31 50 L34 50', { width: 0.6, opacity: 0.8 }))
  return out.join('')
}

function moon(ctx) {
  const { p, l, cir, dot } = pen(ctx)
  const { paper } = ctx
  const out = []
  out.push(cir(50, 50, 28, { width: 0.5, opacity: 0.45, dash: '2 4' }))
  out.push(p('M61 25 C46 29 37 43 42 57 C47 69 59 73 69 68 C59 65 51 55 51 45 C51 36 55 29 61 25 Z', {
    fill: paper, width: 1.5
  }))
  out.push(cir(53, 43, 3.2, { width: 0.7, opacity: 0.6 }))
  out.push(cir(57, 56, 2.2, { width: 0.6, opacity: 0.6 }))
  out.push(cir(48, 63, 1.6, { width: 0.6, opacity: 0.6 }))
  for (const [x, y] of [[28, 30], [34, 20], [78, 30], [82, 44], [22, 52]]) {
    out.push(l(x, y - 2.6, x, y + 2.6, { width: 0.7, opacity: 0.85 }))
    out.push(l(x - 2.6, y, x + 2.6, y, { width: 0.7, opacity: 0.85 }))
  }
  out.push(dot(70, 44, 1))
  return out.join('')
}

function meteor(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  for (let i = 0; i < 5; i++) {
    const off = i * 2.2
    out.push(l(62 - off, 34 + off, 22 + off * 1.2, 74 - off, {
      width: 1.2 - i * 0.15, opacity: 0.85 - i * 0.12
    }))
  }
  out.push(cir(66, 32, 3.2, { width: 1.2 }))
  out.push(l(66, 25, 66, 39, { width: 1 }))
  out.push(l(59, 32, 73, 32, { width: 1 }))
  out.push(l(61.5, 27.5, 70.5, 36.5, { width: 0.6, opacity: 0.7 }))
  out.push(l(61.5, 36.5, 70.5, 27.5, { width: 0.6, opacity: 0.7 }))
  out.push(dot(52, 44, 1))
  out.push(dot(45, 52, 0.8))
  out.push(dot(80, 40, 0.7))
  out.push(p('M16 80 Q50 72 84 80', { width: 0.8, opacity: 0.7 }))
  out.push(ap('M30 78 Q50 74 70 78', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function saturn(ctx) {
  const { p, l, cir, ell, dot } = pen(ctx)
  const { paper } = ctx
  const out = []
  out.push(ell(50, 52, 31, 9, { transform: rot(50, 52, -18), width: 1, opacity: 0.55 }))
  out.push(ell(50, 52, 27, 7, { transform: rot(50, 52, -18), width: 0.6, opacity: 0.4 }))
  out.push(cir(50, 52, 18, { fill: paper, width: 1.5 }))
  out.push(p('M34 45 Q50 49 66 45', { width: 0.7, opacity: 0.7 }))
  out.push(p('M32 52 Q50 57 68 52', { width: 0.7, opacity: 0.7 }))
  out.push(p('M35 60 Q50 65 65 60', { width: 0.7, opacity: 0.7 }))
  out.push(p('M20 61 Q50 68 80 43', { width: 1.5 }))
  out.push(p('M22 64 Q50 70 78 46', { width: 0.7, opacity: 0.7 }))
  for (let i = 0; i < 5; i++) {
    out.push(p(`M${37 + i * 2} ${64 + i * 0.5} Q${40 + i * 2} ${67 + i * 0.5} ${43 + i * 2} ${64 + i * 0.5}`, {
      width: 0.5, opacity: 0.45
    }))
  }
  out.push(dot(76, 24, 0.8))
  out.push(dot(24, 30, 0.7))
  return out.join('')
}

function galaxy(ctx) {
  const { p, l, cir, ell, dot } = pen(ctx)
  const out = []
  out.push(p('M50 50 C58 46 64 38 60 30 C56 22 44 22 38 30 C30 40 34 54 46 60 C60 66 74 58 76 44', {
    width: 1.2, opacity: 0.9
  }))
  out.push(p('M50 50 C42 54 36 62 40 70 C44 78 56 78 62 70 C70 60 66 46 54 40 C40 34 26 42 24 56', {
    width: 1.2, opacity: 0.75
  }))
  out.push(ell(50, 50, 8, 5, { width: 1.1, transform: rot(50, 50, -20) }))
  out.push(l(44, 49, 56, 51, { width: 0.5, opacity: 0.6 }))
  for (let i = 0; i < 14; i++) {
    const a = ctx.rng() * Math.PI * 2
    const r = 10 + ctx.rng() * 26
    out.push(dot(50 + Math.cos(a) * r, 50 + Math.sin(a) * r * 0.7, 0.5 + ctx.rng() * 0.5))
  }
  for (const [x, y] of [[22, 26], [78, 30], [26, 76], [80, 70]]) {
    out.push(l(x, y - 2, x, y + 2, { width: 0.6, opacity: 0.7 }))
    out.push(l(x - 2, y, x + 2, y, { width: 0.6, opacity: 0.7 }))
  }
  return out.join('')
}

// ── 建筑 ────────────────────────────────────────────────

function mortise(ctx) {
  const { p, l, ap } = pen(ctx)
  const out = []
  out.push(p('M16 30 L50 30 L50 38 L58 42 L50 46 L50 54 L58 58 L50 62 L50 70 L16 70 Z', { width: 1.4 }))
  out.push(p('M84 30 L50 30 L50 38 L42 42 L50 46 L50 54 L42 58 L50 62 L50 70 L84 70 Z', { width: 1.4 }))
  for (let i = 0; i < 5; i++) {
    out.push(p(`M20 ${34 + i * 7} Q30 ${32 + i * 7} 46 ${34 + i * 7}`, { width: 0.5, opacity: 0.55 }))
    out.push(p(`M54 ${34 + i * 7} Q66 ${36 + i * 7} 80 ${34 + i * 7}`, { width: 0.5, opacity: 0.55 }))
  }
  out.push(l(50, 30, 50, 38, { width: 0.8, opacity: 0.7 }))
  out.push(l(50, 62, 50, 70, { width: 0.8, opacity: 0.7 }))
  for (let i = 0; i < 5; i++) {
    out.push(l(22 + i * 4, 32 + i * 6, 26 + i * 4, 35 + i * 6, { width: 0.4, opacity: 0.4 }))
  }
  out.push(ap('M58 42 L50 46 L58 50', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function bracket(ctx) {
  const { p, l, rect } = pen(ctx)
  const out = []
  out.push(l(18, 24, 82, 24, { width: 1.5 }))
  out.push(l(18, 31, 82, 31, { width: 1.2 }))
  out.push(rect(45, 70, 10, 16, { width: 1.2 }))
  out.push(rect(45, 54, 10, 6, { width: 1 }))
  out.push(l(50, 31, 50, 44, { width: 1.2 }))
  out.push(p('M36 44 C32 40 27 40 24 43', { width: 1.2 }))
  out.push(p('M64 44 C68 40 73 40 76 43', { width: 1.2 }))
  out.push(l(36, 44, 64, 44, { width: 1.3 }))
  out.push(p('M42 54 C38 50 34 50 31 53', { width: 1.1 }))
  out.push(p('M58 54 C62 50 66 50 69 53', { width: 1.1 }))
  out.push(l(42, 54, 58, 54, { width: 1.2 }))
  out.push(l(40, 44, 44, 54, { width: 1 }))
  out.push(l(60, 44, 56, 54, { width: 1 }))
  for (let i = 0; i < 4; i++) out.push(l(24 + i * 3, 26, 27 + i * 3, 30, { width: 0.4, opacity: 0.45 }))
  out.push(l(30, 86, 70, 86, { width: 1 }))
  return out.join('')
}

function sundial(ctx) {
  const { p, l, cir, ell, dot, ap } = pen(ctx)
  const out = []
  out.push(p('M42 62 L58 62 L61 72 L39 72 Z', { width: 1 }))
  out.push(ell(50, 72, 14, 4, { width: 1 }))
  out.push(ell(50, 52, 24, 11, { width: 1.5 }))
  out.push(ell(50, 52, 20, 8.5, { width: 0.6, opacity: 0.6 }))
  for (let i = 0; i < 7; i++) {
    const a = -Math.PI + (i * Math.PI) / 6
    out.push(l(50, 52, 50 + Math.cos(a) * 22, 52 + Math.sin(a) * 9.5, { width: 0.6, opacity: 0.7 }))
  }
  out.push(p('M50 52 L50 27 L63 50 Z', { width: 1.4, fill: ctx.paper }))
  out.push(l(50, 52, 50, 30, { width: 0.6, opacity: 0.5 }))
  out.push(cir(78, 24, 4, { width: 1 }))
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2
    out.push(l(78 + Math.cos(a) * 6, 24 + Math.sin(a) * 6, 78 + Math.cos(a) * 9, 24 + Math.sin(a) * 9, {
      width: 0.55, opacity: 0.8
    }))
  }
  out.push(dot(35, 50, 1))
  out.push(ap('M36 58 Q50 62 64 58', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function arch(ctx) {
  const { p, l, ap } = pen(ctx)
  const out = []
  out.push(l(16, 42, 84, 42, { width: 1.4 }))
  out.push(l(16, 48, 84, 48, { width: 1.1 }))
  out.push(p('M26 66 Q50 30 74 66', { width: 1.6 }))
  out.push(p('M33 66 Q50 38 67 66', { width: 1.3 }))
  out.push(p('M36 48 Q39 42 43 48', { width: 0.9 }))
  out.push(p('M57 48 Q61 42 65 48', { width: 0.9 }))
  out.push(p('M45 48 Q50 42 55 48', { width: 0.8 }))
  for (let i = 0; i < 5; i++) {
    out.push(l(30 + i * 10, 52 + i * 1.5, 30 + i * 10, 60 + i * 1.2, { width: 0.4, opacity: 0.45 }))
  }
  for (let i = 0; i < 7; i++) out.push(l(20 + i * 10, 38, 20 + i * 10, 42, { width: 0.7 }))
  out.push(l(16, 38, 84, 38, { width: 0.8 }))
  out.push(p('M14 76 Q28 72 42 76 Q56 80 70 76 Q80 73 88 76', { width: 0.8, opacity: 0.8 }))
  out.push(ap('M22 80 Q32 77 42 80', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function ridgebeast(ctx) {
  const { p, l, cir, dot } = pen(ctx)
  const out = []
  out.push(p('M14 38 C34 34 58 33 76 36', { width: 1.3 }))
  out.push(p('M14 62 C30 57 48 55 64 57 C74 58 82 62 86 68', { width: 1.5 }))
  out.push(p('M14 57 C30 52 48 50 64 52 C74 53 80 56 83 60', { width: 0.9, opacity: 0.8 }))
  for (let i = 0; i < 9; i++) out.push(l(20 + i * 7, 56 - i * 0.6, 20 + i * 7, 62 - i * 0.6, { width: 0.45, opacity: 0.5 }))
  out.push(p('M86 68 C88 72 86 76 81 77', { width: 1.1 }))
  out.push(p('M66 34 C69 27 76 26 79 30 C81 33 79 36 75 36 C73 36 71 38 70 41', { width: 1.3 }))
  out.push(cir(78, 29, 2.4, { width: 1 }))
  out.push(l(77, 27, 75, 23, { width: 0.8 }))
  out.push(l(80, 29, 83, 27, { width: 0.7 }))
  out.push(l(75, 36, 73, 41, { width: 0.9 }))
  out.push(l(70, 36, 67, 40, { width: 0.9 }))
  out.push(dot(78.6, 29, 0.5))
  out.push(p('M66 34 C62 33 60 30 61 27', { width: 0.8 }))
  for (let i = 0; i < 6; i++) out.push(l(24 + i * 6, 58, 26 + i * 6, 61, { width: 0.4, opacity: 0.45 }))
  return out.join('')
}

function gablewall(ctx) {
  const { p, l } = pen(ctx)
  const out = []
  out.push(p('M20 78 L20 34 L30 34 L30 28 L40 28 L40 22 L60 22 L60 28 L70 28 L70 34 L80 34 L80 78 Z', {
    width: 1.5
  }))
  out.push(p('M22 36 L50 17 L78 36', { width: 1.1 }))
  out.push(l(20, 78, 80, 78, { width: 1.1 }))
  out.push(p('M44 50 L56 50 L56 64 L44 64 Z', { width: 0.9 }))
  out.push(p('M44 50 Q50 43 56 50', { width: 0.9 }))
  out.push(l(50, 50, 50, 64, { width: 0.5, opacity: 0.6 }))
  out.push(l(44, 57, 56, 57, { width: 0.5, opacity: 0.6 }))
  for (let i = 0; i < 9; i++) {
    out.push(l(24 + i * 6, 38 + (i % 2) * 2, 27 + i * 6, 41 + (i % 2) * 2, { width: 0.4, opacity: 0.4 }))
  }
  for (let i = 0; i < 4; i++) out.push(l(22 + i * 2.5, 42 + i * 4, 27 + i * 2.5, 45 + i * 4, { width: 0.4, opacity: 0.4 }))
  return out.join('')
}

function pagoda(ctx) {
  const { p, l, cir } = pen(ctx)
  const out = []
  out.push(l(28, 84, 72, 84, { width: 1.3 }))
  out.push(l(34, 78, 66, 78, { width: 0.9 }))
  for (let i = 0; i < 3; i++) {
    const y = 66 - i * 14
    const w = 22 - i * 5
    out.push(l(50 - w + 6, y, 50 - w + 6, y + 8, { width: 0.9 }))
    out.push(l(50 + w - 6, y, 50 + w - 6, y + 8, { width: 0.9 }))
    out.push(l(50 - w + 6, y + 8, 50 + w - 6, y + 8, { width: 1 }))
    out.push(p(`M${50 - w} ${y} Q50 ${y - 7} ${50 + w} ${y}`, { width: 1.3 }))
    out.push(p(`M${50 - w} ${y} Q${50 - w - 4} ${y + 2} ${50 - w - 1} ${y + 4}`, { width: 0.8 }))
    out.push(p(`M${50 + w} ${y} Q${50 + w + 4} ${y + 2} ${50 + w + 1} ${y + 4}`, { width: 0.8 }))
    out.push(l(47, y + 3, 47, y + 7, { width: 0.6, opacity: 0.7 }))
    out.push(l(53, y + 3, 53, y + 7, { width: 0.6, opacity: 0.7 }))
  }
  out.push(l(50, 24, 50, 16, { width: 1 }))
  out.push(cir(50, 14, 2, { width: 0.8 }))
  for (let i = 0; i < 5; i++) out.push(l(30 + i * 4, 80 - i * 2, 33 + i * 4, 82 - i * 2, { width: 0.4, opacity: 0.4 }))
  return out.join('')
}

// ── 自然 ────────────────────────────────────────────────

function mountain(ctx) {
  const { p, l, cir } = pen(ctx)
  const out = []
  out.push(p('M12 76 L38 32 L50 52 L60 38 L88 76 Z', { width: 1.5 }))
  out.push(p('M30 44 L38 32 L46 44 L42 41 L38 45 L34 41 Z', { width: 0.9 }))
  out.push(p('M54 46 L60 38 L66 46 L62 43 L60 46 L57 43 Z', { width: 0.8 }))
  out.push(cir(76, 24, 4, { width: 0.9 }))
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2
    out.push(l(76 + Math.cos(a) * 6, 24 + Math.sin(a) * 6, 76 + Math.cos(a) * 8.5, 24 + Math.sin(a) * 8.5, {
      width: 0.5, opacity: 0.7
    }))
  }
  out.push(p('M18 30 Q24 26 30 30 Q36 26 42 30', { width: 0.8, opacity: 0.7 }))
  for (let i = 0; i < 6; i++) out.push(l(56 + i * 3, 52 + i * 4, 60 + i * 3, 55 + i * 4, { width: 0.4, opacity: 0.4 }))
  return out.join('')
}

function rainbow(ctx) {
  const { p, l, cir, ap } = pen(ctx)
  const out = []
  out.push(p('M12 70 A38 38 0 0 1 88 70', { width: 1.5 }))
  out.push(p('M18 70 A32 32 0 0 1 82 70', { width: 1.2, opacity: 0.9 }))
  out.push(p('M24 70 A26 26 0 0 1 76 70', { width: 1, opacity: 0.8 }))
  out.push(p('M30 70 A20 20 0 0 1 70 70', { width: 0.8, opacity: 0.7 }))
  out.push(cir(78, 26, 4, { width: 1 }))
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2
    out.push(l(78 + Math.cos(a) * 6, 26 + Math.sin(a) * 6, 78 + Math.cos(a) * 9, 26 + Math.sin(a) * 9, {
      width: 0.55, opacity: 0.75
    }))
  }
  out.push(p('M10 64 Q16 58 22 62 Q28 56 34 62 Q40 59 44 65', { width: 0.9 }))
  out.push(p('M56 68 Q62 62 68 66 Q74 61 80 66 Q86 63 90 68', { width: 0.9 }))
  for (let i = 0; i < 4; i++) out.push(l(22 + i * 16, 74, 19 + i * 16, 80, { width: 0.6, opacity: 0.6 }))
  out.push(ap('M18 70 A32 32 0 0 1 82 70', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function stalactite(ctx) {
  const { p, l, dot } = pen(ctx)
  const out = []
  out.push(p('M10 22 C30 18 70 18 90 22', { width: 1.3 }))
  const spikes = [[20, 38], [27, 50], [34, 34], [42, 46], [50, 58], [58, 42], [66, 52], [74, 32], [82, 44]]
  for (const [x, y] of spikes) {
    out.push(p(`M${x - 4} 22 L${x} ${y} L${x + 4} 22`, { width: 1.1 }))
    out.push(dot(x, y + 2, 0.7))
  }
  for (const [x, y] of [[24, 58], [38, 60], [62, 60], [78, 56]]) out.push(dot(x, y, 0.9))
  out.push(p('M12 82 C30 78 70 78 88 82', { width: 1.1 }))
  out.push(p('M34 78 L38 66 L42 78', { width: 1 }))
  out.push(p('M54 78 L59 62 L64 78', { width: 1 }))
  out.push(p('M26 84 Q50 80 74 84', { width: 0.8, opacity: 0.7 }))
  for (let i = 0; i < 6; i++) out.push(l(16 + i * 3, 30 + i * 4, 20 + i * 3, 33 + i * 4, { width: 0.4, opacity: 0.4 }))
  return out.join('')
}

function volcano(ctx) {
  const { p, l, cir, ap } = pen(ctx)
  const out = []
  out.push(p('M14 76 L40 36 L47 44 L53 32 L84 76 Z', { width: 1.5 }))
  out.push(p('M36 42 Q44 48 51 40', { width: 0.9, opacity: 0.8 }))
  out.push(p('M50 30 C46 22 52 16 48 10', { width: 1 }))
  out.push(p('M55 29 C59 23 57 17 61 13', { width: 0.9 }))
  out.push(p('M46 26 C42 21 44 16 41 12', { width: 0.8, opacity: 0.8 }))
  out.push(cir(48, 8, 2.2, { width: 0.8, opacity: 0.7 }))
  out.push(cir(62, 11, 2, { width: 0.8, opacity: 0.7 }))
  out.push(cir(39, 10, 1.8, { width: 0.8, opacity: 0.7 }))
  out.push(ap('M45 46 C42 54 38 60 34 68', { width: 1.1 }))
  out.push(ap('M55 44 C58 52 62 58 68 68', { width: 1 }))
  out.push(ap('M50 46 C50 54 52 60 50 70', { width: 0.8, opacity: 0.8 }))
  for (let i = 0; i < 7; i++) out.push(l(54 + i * 3, 48 + i * 4, 58 + i * 3, 51 + i * 4, { width: 0.45, opacity: 0.4 }))
  out.push(p('M10 80 Q50 76 90 80', { width: 0.8, opacity: 0.7 }))
  return out.join('')
}

function tide(ctx) {
  const { p, l, dot, ap } = pen(ctx)
  const out = []
  out.push(p('M14 72 C20 50 40 34 58 38 C74 42 80 56 69 62 C60 67 53 57 60 52 C65 49 69 54 66 58', {
    width: 1.5
  }))
  out.push(p('M18 76 C26 58 42 46 58 48 C70 50 76 58 70 64', { width: 0.9, opacity: 0.7 }))
  for (const [x, y] of [[62, 30], [70, 26], [58, 24], [76, 34]]) out.push(dot(x, y, 1))
  out.push(p('M76 16 C69 17 65 24 68 30 C70 34 76 36 80 33 C75 32 72 28 72 24 C72 20 74 17 76 16 Z', {
    width: 1
  }))
  out.push(p('M12 80 Q26 76 40 80 Q54 84 68 80 Q78 77 88 80', { width: 0.8, opacity: 0.75 }))
  out.push(p('M26 84 Q38 81 50 84 Q62 87 74 84', { width: 0.6, opacity: 0.55 }))
  for (let i = 0; i < 6; i++) out.push(l(28 + i * 4, 58 + i * 2, 34 + i * 4, 61 + i * 2, { width: 0.4, opacity: 0.45 }))
  out.push(ap('M20 70 C26 54 40 42 54 42', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function snowflake(ctx) {
  const { l, cir, dot } = pen(ctx)
  const out = []
  out.push(cir(50, 50, 3, { width: 1 }))
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2 - Math.PI / 2
    const x2 = 50 + Math.cos(a) * 30
    const y2 = 50 + Math.sin(a) * 30
    out.push(l(50 + Math.cos(a) * 4, 50 + Math.sin(a) * 4, x2, y2, { width: 1.2 }))
    for (const t of [10, 17, 24]) {
      const x = 50 + Math.cos(a) * t
      const y = 50 + Math.sin(a) * t
      for (const s of [-1, 1]) {
        const b = a + (s * Math.PI) / 4
        out.push(l(x, y, x + Math.cos(b) * 5, y + Math.sin(b) * 5, { width: 0.7 }))
      }
    }
  }
  out.push(cir(50, 50, 7, { width: 0.4, opacity: 0.5 }))
  out.push(dot(50, 20, 1))
  return out.join('')
}

function amber(ctx) {
  const { p, l, ap } = pen(ctx)
  const out = []
  out.push(p('M50 18 C62 32 72 44 72 56 C72 70 62 78 50 78 C38 78 28 70 28 56 C28 44 38 32 50 18 Z', {
    width: 1.5
  }))
  out.push(p('M50 24 C60 36 66 46 66 55 C66 66 59 72 50 72 C41 72 34 66 34 55 C34 46 40 36 50 24 Z', {
    width: 0.6, opacity: 0.5
  }))
  out.push(p('M40 44 C38 50 38 56 42 60', { width: 0.7, opacity: 0.7 }))
  out.push(p('M52 50 C49 56 49 62 53 66 C57 62 57 54 52 50 Z', { width: 1 }))
  out.push(l(52, 51, 53, 65, { width: 0.5, opacity: 0.7 }))
  for (let i = 0; i < 3; i++) out.push(p(`M30 ${70 - i * 3} Q50 ${76 - i * 3} 70 ${70 - i * 3}`, { width: 0.5, opacity: 0.45 }))
  out.push(p('M18 82 Q50 78 82 82', { width: 0.9, opacity: 0.7 }))
  out.push(ap('M54 37 C58 43 60 50 58 56', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

// ── 生活 ────────────────────────────────────────────────

function stamp(ctx) {
  const { p, l, cir, rect } = pen(ctx)
  const { paper } = ctx
  const out = []
  out.push(rect(22, 24, 56, 52, { width: 1.3 }))
  for (let i = 0; i < 7; i++) {
    out.push(cir(28 + i * 8, 24, 2.2, { fill: paper, width: 0.8 }))
    out.push(cir(28 + i * 8, 76, 2.2, { fill: paper, width: 0.8 }))
  }
  for (let i = 0; i < 6; i++) {
    out.push(cir(22, 30 + i * 8, 2.2, { fill: paper, width: 0.8 }))
    out.push(cir(78, 30 + i * 8, 2.2, { fill: paper, width: 0.8 }))
  }
  out.push(rect(28, 30, 44, 40, { width: 0.8, opacity: 0.8 }))
  out.push(rect(31, 33, 38, 34, { width: 0.5, opacity: 0.5 }))
  out.push(p('M32 62 L42 47 L49 56 L57 44 L68 62 Z', { width: 1.3 }))
  out.push(cir(62, 40, 3.6, { width: 1 }))
  for (let i = 0; i < 5; i++) out.push(l(36 + i * 5, 60 - i * 2, 39 + i * 5, 62 - i * 2, { width: 0.4, opacity: 0.45 }))
  out.push(p('M26 70 Q36 66 46 70 Q56 74 66 70', { width: 0.7, opacity: 0.7 }))
  return out.join('')
}

function abacus(ctx) {
  const { l, cir, rect } = pen(ctx)
  const out = []
  out.push(rect(18, 22, 64, 56, { width: 1.4 }))
  out.push(rect(23, 27, 54, 46, { width: 0.8 }))
  out.push(l(18, 46, 82, 46, { width: 1.2 }))
  for (let i = 0; i < 6; i++) {
    const x = 28 + i * 9
    out.push(l(x, 27, x, 73, { width: 0.6, opacity: 0.75 }))
    for (const y of [34, 40, 53, 60, 67]) out.push(cir(x, y, 2.4, { width: 0.8 }))
  }
  for (let i = 0; i < 5; i++) out.push(l(25 + i * 11, 68, 29 + i * 11, 71, { width: 0.4, opacity: 0.35 }))
  return out.join('')
}

function compass(ctx) {
  const { p, l, cir, ap } = pen(ctx)
  const out = []
  out.push(cir(50, 50, 27, { width: 1.5 }))
  out.push(cir(50, 50, 22, { width: 0.6, opacity: 0.6, dash: '2 3' }))
  for (const [x, y] of [[50, 23], [77, 50], [50, 77], [23, 50]]) out.push(l(50, 50, x, y, { width: 1.1 }))
  for (const [x, y] of [[69, 31], [69, 69], [31, 69], [31, 31]]) out.push(l(50, 50, x, y, { width: 0.7, opacity: 0.75 }))
  out.push(p('M50 33 L56 50 L50 67 L44 50 Z', { width: 1.2, fill: ctx.paper }))
  out.push(l(50, 33, 50, 67, { width: 0.7 }))
  out.push(ap('M50 33 L56 50 L50 50 Z', { width: 0.6 }))
  out.push(cir(50, 50, 2.4, { width: 0.9 }))
  for (let i = 0; i < 24; i++) {
    const a = (i / 24) * Math.PI * 2
    const r1 = i % 3 ? 25 : 23
    out.push(l(50 + Math.cos(a) * r1, 50 + Math.sin(a) * r1, 50 + Math.cos(a) * 27, 50 + Math.sin(a) * 27, {
      width: 0.45, opacity: 0.6
    }))
  }
  return out.join('')
}

function key(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  out.push(cir(50, 29, 10, { width: 1.5 }))
  out.push(cir(50, 29, 5, { width: 0.8 }))
  out.push(l(50, 39, 50, 72, { width: 1.5 }))
  out.push(p('M50 58 L63 58 L63 64 L56 64 L56 69 L63 69 L63 72 L50 72', { width: 1.4 }))
  out.push(l(56, 64, 56, 69, { width: 0.6, opacity: 0.7 }))
  out.push(p('M42 29 C42 24 46 21 50 21', { width: 0.7, opacity: 0.7 }))
  out.push(dot(50, 29, 1))
  out.push(p('M78 40 L86 40 L86 54 L78 54 Z', { width: 0.9, opacity: 0.8 }))
  out.push(cir(82, 45, 2, { width: 0.8 }))
  out.push(l(82, 47, 82, 50, { width: 0.8 }))
  out.push(ap('M52 42 L52 55', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function hourglass(ctx) {
  const { p, l, rect, dot } = pen(ctx)
  const { accent } = ctx
  const out = []
  out.push(rect(31, 15, 38, 5, { width: 1.2 }))
  out.push(rect(31, 80, 38, 5, { width: 1.2 }))
  out.push(p('M37 20 C37 34 46 43 50 48 C46 53 37 62 37 80', { width: 1.4 }))
  out.push(p('M63 20 C63 34 54 43 50 48 C54 53 63 62 63 80', { width: 1.4 }))
  out.push(p('M43 29 L57 29 L50 43 Z', { fill: accent, stroke: 'none', opacity: 0.55 }))
  out.push(l(50, 44, 50, 70, { width: 1, opacity: 0.8 }))
  out.push(p('M41 74 Q50 66 59 74 Z', { fill: accent, stroke: 'none', opacity: 0.55 }))
  for (let i = 0; i < 6; i++) out.push(dot(46 + i * 1.4, 33 + i * 1.3, 0.35))
  for (let i = 0; i < 4; i++) out.push(dot(47 + i * 1.6, 72, 0.35))
  return out.join('')
}

function thermometer(ctx) {
  const { p, l, cir, rect, dot } = pen(ctx)
  const { accent } = ctx
  const out = []
  out.push(rect(45, 18, 10, 50, { width: 1.3 }))
  out.push(cir(50, 74, 9, { width: 1.4 }))
  out.push(cir(50, 74, 5, { fill: accent, stroke: 'none', opacity: 0.6 }))
  out.push(rect(48, 34, 4, 38, { fill: accent, stroke: 'none', opacity: 0.6 }))
  for (let i = 0; i < 9; i++) {
    const y = 24 + i * 5
    out.push(l(58, y, 63, y, { width: 0.6, opacity: 0.75 }))
  }
  out.push(l(56, 22, 56, 66, { width: 0.5, opacity: 0.5 }))
  out.push(cir(72, 24, 3, { width: 0.8 }))
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2
    out.push(l(72 + Math.cos(a) * 4.5, 24 + Math.sin(a) * 4.5, 72 + Math.cos(a) * 6.5, 24 + Math.sin(a) * 6.5, {
      width: 0.5, opacity: 0.7
    }))
  }
  out.push(p('M72 36 L78 36 M75 33 L75 39 M72.5 34 L77.5 38 M72.5 38 L77.5 34', { width: 0.6, opacity: 0.6 }))
  out.push(dot(50, 80, 0.9))
  return out.join('')
}

function question(ctx) {
  const { p, l, cir } = pen(ctx)
  const out = []
  out.push(cir(50, 50, 28, { width: 0.7, opacity: 0.55, dash: '3 5' }))
  out.push(cir(50, 50, 20, { width: 0.5, opacity: 0.35, dash: '2 6' }))
  for (let i = 0; i < 3; i++) {
    out.push(p(`M22 ${38 + i * 10} Q36 ${34 + i * 10} 50 ${38 + i * 10} Q64 ${42 + i * 10} 78 ${38 + i * 10}`, {
      width: 0.7, opacity: 0.45, dash: '4 4'
    }))
  }
  out.push(p('M38 36 C38 25 62 23 64 35 C66 45 50 47 50 57 L50 64', { width: 2.2 }))
  out.push(cir(50, 72, 2.6, { fill: ctx.ink, stroke: 'none' }))
  out.push(l(30, 24, 30, 28, { width: 0.6, opacity: 0.6 }))
  out.push(l(28, 26, 32, 26, { width: 0.6, opacity: 0.6 }))
  out.push(l(72, 64, 72, 68, { width: 0.6, opacity: 0.6 }))
  out.push(l(70, 66, 74, 66, { width: 0.6, opacity: 0.6 }))
  return out.join('')
}

// ── 花（花信与专注花）───────────────────────────────────

// 一枚花瓣：从花心向外，根部收窄、中段鼓起、尖端收口
function petalPath(cx, cy, a, r0, r1, w) {
  const nx = Math.cos(a)
  const ny = Math.sin(a)
  const px = -ny
  const py = nx
  const mx = cx + nx * (r0 + r1) / 2
  const my = cy + ny * (r0 + r1) / 2
  return [
    `M${num(cx + nx * r0 + px * w)} ${num(cy + ny * r0 + py * w)}`,
    `Q${num(mx + px * w * 1.3)} ${num(my + py * w * 1.3)} ${num(cx + nx * r1)} ${num(cy + ny * r1)}`,
    `Q${num(mx - px * w * 1.3)} ${num(my - py * w * 1.3)} ${num(cx + nx * r0 - px * w)} ${num(cy + ny * r0 - py * w)}`
  ].join(' ')
}

function plum(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2 - Math.PI / 2
    out.push(cir(50 + Math.cos(a) * 15, 50 + Math.sin(a) * 15, 10, { width: 1.4 }))
  }
  out.push(cir(50, 50, 4.6, { width: 1 }))
  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2 + 0.2
    out.push(l(50 + Math.cos(a) * 4.6, 50 + Math.sin(a) * 4.6, 50 + Math.cos(a) * 8.6, 50 + Math.sin(a) * 8.6, {
      width: 0.5, opacity: 0.8
    }))
    out.push(dot(50 + Math.cos(a) * 9.2, 50 + Math.sin(a) * 9.2, 0.55))
  }
  out.push(p('M50 84 C51 78 54 74 60 71', { width: 1.1 }))
  out.push(ap('M60 71 C63 69 66 69 69 70', { width: 0.8, opacity: 0.75 }))
  return out.join('')
}

function camellia(ctx) {
  const { p, cir, dot } = pen(ctx)
  const out = []
  const rings = [[8, 27, 0], [6, 20, 0.4], [5, 13, 0.8]]
  for (const [n, r, turn] of rings) {
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + turn
      out.push(p(petalPath(50, 50, a, r * 0.3, r, r * 0.34), { width: r > 20 ? 1.3 : 1 }))
    }
  }
  out.push(cir(50, 50, 3.6, { width: 0.9 }))
  out.push(dot(50, 50, 1))
  out.push(p('M50 80 L50 86', { width: 1.1 }))
  return out.join('')
}

function jasmine(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  for (let i = 0; i < 6; i++) {
    const a = (i / 6) * Math.PI * 2 - Math.PI / 2
    out.push(p(petalPath(50, 50, a, 7, 28, 6), { width: 1.3 }))
    out.push(l(50 + Math.cos(a) * 9, 50 + Math.sin(a) * 9, 50 + Math.cos(a) * 22, 50 + Math.sin(a) * 22, {
      width: 0.45, opacity: 0.5
    }))
  }
  out.push(cir(50, 50, 4.2, { width: 0.9 }))
  out.push(dot(50, 50, 1.1))
  out.push(ap('M50 50 C46 46 42 46 40 49', { width: 0.5, opacity: 0.6 }))
  return out.join('')
}

function daisy(ctx) {
  const { p, cir, dot } = pen(ctx)
  const out = []
  const n = 16
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2 + ctx.rng() * 0.05
    out.push(p(petalPath(50, 50, a, 10, 28, 2.6), { width: 1 }))
  }
  out.push(cir(50, 50, 10, { width: 1.2 }))
  for (let i = 0; i < 10; i++) {
    const a = (i / 10) * Math.PI * 2
    out.push(dot(50 + Math.cos(a) * 6, 50 + Math.sin(a) * 6, 0.55))
  }
  out.push(dot(50, 50, 0.8))
  out.push(p('M50 80 L50 88', { width: 1.1 }))
  return out.join('')
}

function funnel(ctx) {
  const { p, l, cir, ap } = pen(ctx)
  const out = []
  out.push(p('M50 86 L50 72', { width: 1.2 }))
  out.push(p('M46 72 C45 60 40 50 28 42', { width: 1.4 }))
  out.push(p('M54 72 C55 60 60 50 72 42', { width: 1.4 }))
  out.push(p('M28 42 C30 33 36 29 42 33 C44 26 56 26 58 33 C64 29 70 33 72 42', { width: 1.5 }))
  for (const [x1, x2] of [[47, 36], [50, 50], [53, 64]]) {
    out.push(l(x1, 70, x2, 36, { width: 0.5, opacity: 0.55 }))
  }
  out.push(cir(50, 73, 3, { width: 0.9 }))
  out.push(ap('M50 70 C49 60 46 50 41 43', { width: 0.6, opacity: 0.7 }))
  return out.join('')
}

function spike(ctx) {
  const { p, cir, ap } = pen(ctx)
  const out = []
  out.push(p('M50 86 C49 72 51 50 50 26', { width: 1.2 }))
  for (let i = 0; i < 6; i++) {
    const y = 28 + i * 6.4
    const w = 5.5 + (i % 2) * 1.4
    out.push(cir(50 - w, y, 2.6, { width: 0.9 }))
    out.push(cir(50 + w, y + 2, 2.6, { width: 0.9 }))
  }
  out.push(cir(50, 22, 2.8, { width: 1 }))
  out.push(p('M50 76 C42 72 34 72 28 76 C36 80 44 80 50 76', { width: 1 }))
  out.push(p('M50 68 C58 64 66 64 72 68 C64 72 56 72 50 68', { width: 1 }))
  out.push(ap('M50 62 C49 54 51 46 50 38', { width: 0.55, opacity: 0.6 }))
  return out.join('')
}

function umbel(ctx) {
  const { l, cir, dot, ap } = pen(ctx)
  const out = []
  out.push(l(50, 86, 50, 64, { width: 1.2 }))
  const heads = [[50, 30], [35, 36], [65, 36], [27, 50], [73, 50], [50, 46]]
  for (const [x, y] of heads) {
    out.push(l(50, 64, x, y, { width: 0.6, opacity: 0.7 }))
    out.push(cir(x, y, 5.4, { width: 1.1 }))
    out.push(dot(x, y, 0.9))
  }
  out.push(ap('M50 64 C46 56 42 50 36 44', { width: 0.6, opacity: 0.6 }))
  return out.join('')
}

function globular(ctx) {
  const { p, l, cir, dot, ap } = pen(ctx)
  const out = []
  out.push(p('M50 86 C48 74 52 62 50 54', { width: 1.2 }))
  const n = 26
  for (let i = 0; i < n; i++) {
    const a = (i / n) * Math.PI * 2 + ctx.rng() * 0.1
    const r = 19 + (i % 3) * 3.2
    const x = 50 + Math.cos(a) * r
    const y = 40 + Math.sin(a) * r
    out.push(l(50, 40, x, y, { width: 0.5, opacity: 0.8 }))
    out.push(dot(x, y, 0.7))
  }
  out.push(cir(50, 40, 3.2, { width: 0.9 }))
  out.push(p('M50 72 C42 68 34 70 30 76', { width: 1 }))
  out.push(p('M50 66 C58 62 66 64 70 70', { width: 1 }))
  out.push(ap('M50 54 C49 48 51 44 50 40', { width: 0.6, opacity: 0.6 }))
  return out.join('')
}

// 图案注册表：lib/engraving.js 按 motif 名称取用。
export const MOTIFS = {
  cicada,
  bee,
  penguin,
  goose,
  spider,
  whale,
  leaf,
  ginkgo,
  dandelion,
  lotus,
  rings,
  pinecone,
  bamboo,
  dipper,
  eclipse,
  moon,
  meteor,
  saturn,
  galaxy,
  mortise,
  bracket,
  sundial,
  arch,
  ridgebeast,
  gablewall,
  pagoda,
  rainbow,
  stalactite,
  volcano,
  tide,
  snowflake,
  amber,
  mountain,
  stamp,
  abacus,
  compass,
  key,
  hourglass,
  thermometer,
  plum,
  camellia,
  jasmine,
  daisy,
  funnel,
  spike,
  umbel,
  globular,
  question
}
