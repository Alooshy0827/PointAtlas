// 雕刻生成：确定性哈希 + 图案排版 + 星球球面纹理。
//
// 同一组 (planet, name) 永远得到同一幅线刻：种子只来自字符串哈希，
// 图案库全部是本地 SVG 路径，不含外链、字体文件、随机数或时间戳。
//
// 对外：
//   engravingSpec(planetId, name, opts)   取生成参数（也用于测试 / 文档）
//   stampArt(planetId, name, opts)        返回 { spec, svg }；照片模式只返回装饰边框
//   planetSurfaceSvg(planetId)            球面基础线刻（透明底）
//   planetCrestSvg(planetId)              星球纹章徽记（透明底）

import { PLANET_ART, planetArt } from '../data/planet-art.js'
import { stampEngravingFor } from '../data/stamp-library.js'
import { MOTIFS, circle, ellipse, line, num, path, polygon, rect } from './engraving-motifs.js'

// ── 确定性随机 ──────────────────────────────────────────

export function hash32(str) {
  let h = 0x811c9dc5
  const text = String(str)
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return h >>> 0
}

function rngFrom(seed) {
  let a = seed >>> 0
  return function next() {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

const MOTIF_POOL = {
  animal: ['cicada', 'bee', 'penguin', 'goose', 'spider', 'whale'],
  plant: ['ginkgo', 'dandelion', 'lotus', 'rings', 'pinecone', 'bamboo', 'leaf'],
  space: ['dipper', 'eclipse', 'moon', 'meteor', 'saturn', 'galaxy'],
  build: ['mortise', 'bracket', 'sundial', 'arch', 'ridgebeast', 'gablewall', 'pagoda'],
  nature: ['rainbow', 'stalactite', 'volcano', 'tide', 'snowflake', 'amber', 'mountain'],
  life: ['stamp', 'abacus', 'compass', 'key', 'hourglass', 'thermometer'],
  huaxin: ['plum', 'camellia', 'jasmine', 'daisy', 'umbel', 'globular', 'funnel', 'spike'],
  qingre: ['daisy', 'funnel', 'globular', 'spike'],
  liqi: ['jasmine', 'plum', 'umbel', 'camellia'],
  huoxue: ['funnel', 'spike', 'camellia', 'daisy'],
  zhixue: ['spike', 'umbel', 'daisy', 'funnel'],
  zhike: ['camellia', 'jasmine', 'plum', 'globular'],
  anshen: ['globular', 'umbel', 'jasmine', 'daisy'],
  unknown: ['question']
}

function normalizePlanet(planetId) {
  return PLANET_ART[planetId] ? planetId : 'unknown'
}

// ── 参数 ────────────────────────────────────────────────

export function engravingSpec(planetId, name, opts = {}) {
  const planet = normalizePlanet(planetId)
  const cleanName = String(name || '').trim()
  const fixed = stampEngravingFor(cleanName)
  const pool = MOTIF_POOL[planet] || MOTIF_POOL.unknown

  const baseSeed = hash32(`${planet}|${cleanName}`)
  const pick = pool[baseSeed % pool.length]
  const motif = [opts.motif, fixed?.motif].find(key => key && MOTIFS[key]) || pick
  const variant = Number(opts.variant ?? fixed?.variant ?? 0) || 0
  const seed = hash32(`${planet}|${cleanName}|${motif}|${variant}`)
  const rng = rngFrom(seed ^ 0x9e3779b9)

  return {
    planetId: planet,
    name: cleanName,
    motif,
    variant,
    seed,
    hatchAngle: -58 + Math.floor(rng() * 116),
    hatchGap: 5.6 + rng() * 2.6,
    guilloche: 2 + Math.floor(rng() * 3),
    turn: rng() * 8 - 4,
    density: 0.78 + rng() * 0.44,
    phase: rng() * Math.PI * 2
  }
}

// ── 基础笔法 ────────────────────────────────────────────

function xmlEscape(text) {
  return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function text(x, y, value, o = {}) {
  const attrs = [
    `x="${num(x)}"`,
    `y="${num(y)}"`,
    `text-anchor="${o.anchor || 'middle'}"`,
    `font-family="Georgia, 'Times New Roman', 'Songti SC', 'Noto Serif CJK SC', serif"`,
    `font-size="${num(o.size ?? 2.4)}"`,
    o.spacing != null ? `letter-spacing="${o.spacing}"` : '',
    `fill="${o.fill || 'currentColor'}"`,
    o.opacity != null ? `opacity="${o.opacity}"` : ''
  ].filter(Boolean)
  return `<text ${attrs.join(' ')}>${xmlEscape(value)}</text>`
}

function wavyCirclePath(cx, cy, r, amp, waves, phase = 0, steps = 72) {
  const pts = []
  for (let i = 0; i <= steps; i++) {
    const a = (i / steps) * Math.PI * 2
    const rr = r + Math.sin(a * waves + phase) * amp
    pts.push(`${num(cx + Math.cos(a) * rr)} ${num(cy + Math.sin(a) * rr)}`)
  }
  return `M${pts[0]} L${pts.slice(1).join(' L')} Z`
}

// 钞票上的扭索纹：内摆线族，收紧到纹章外圈，线细、墨淡。
function spiroPath(cx, cy, R, r, d, turns, phase, steps = 170) {
  const pts = []
  const k = (R - r) / r
  for (let i = 0; i <= steps; i++) {
    const t = phase + (i / steps) * Math.PI * 2 * turns
    const x = cx + (R - r) * Math.cos(t) + d * Math.cos(k * t)
    const y = cy + (R - r) * Math.sin(t) - d * Math.sin(k * t)
    pts.push(`${num(x)} ${num(y)}`)
  }
  return `M${pts.join(' L')}`
}

function svgWrap(body, fit = 'slice') {
  const par = fit === 'none' ? 'none' : `xMidYMid ${fit}`
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100%" height="100%" preserveAspectRatio="${par}" aria-hidden="true">${body}</svg>`
}

function motifMarkup(spec, palette) {
  const draw = MOTIFS[spec.motif] || MOTIFS.question
  const rng = rngFrom(spec.seed ^ 0x85ebca6b)
  return draw({
    ink: palette.ink,
    accent: palette.accent,
    paper: palette.paper,
    variant: spec.variant,
    rng
  })
}

// ── 邮票边框 ────────────────────────────────────────────

// 细双线 + 角标 + 微型铭文位；照片章面只留更轻的外框和四角。
function fineFrame(palette, { photo = false } = {}) {
  const { ink, accent } = palette
  const out = []
  out.push(rect(2.6, 2.6, 94.8, 94.8, { stroke: ink, width: 0.68, opacity: 0.72 }))
  out.push(rect(5.1, 5.1, 89.8, 89.8, { stroke: accent, width: 0.34, opacity: 0.7 }))

  const corners = [
    [8.6, 8.6, 1, 1], [91.4, 8.6, -1, 1], [8.6, 91.4, 1, -1], [91.4, 91.4, -1, -1]
  ]
  for (const [x, y, sx, sy] of corners) {
    out.push(path(`M${x} ${num(y + 3 * sy)} L${x} ${y} L${num(x + 3 * sx)} ${y}`, {
      stroke: ink, width: 0.5, opacity: 0.6
    }))
    out.push(circle(x, y, 0.55, { fill: accent, stroke: 'none', opacity: 0.9 }))
  }

  if (photo) {
    out.push(polygon([[50, 7.4], [50.9, 8.3], [50, 9.2], [49.1, 8.3]], { fill: accent, stroke: 'none', opacity: 0.65 }))
    out.push(polygon([[50, 90.8], [50.9, 91.7], [50, 92.6], [49.1, 91.7]], { fill: accent, stroke: 'none', opacity: 0.65 }))
    return out.join('')
  }

  for (const y of [15.4, 84.6]) {
    out.push(line(9.4, y, 34.5, y, { stroke: ink, width: 0.24, opacity: 0.38 }))
    out.push(line(65.5, y, 90.6, y, { stroke: ink, width: 0.24, opacity: 0.38 }))
    out.push(polygon([[40, y - 0.9], [40.9, y], [40, y + 0.9], [39.1, y]], { fill: accent, stroke: 'none', opacity: 0.8 }))
    out.push(polygon([[60, y - 0.9], [60.9, y], [60, y + 0.9], [59.1, y]], { fill: accent, stroke: 'none', opacity: 0.8 }))
  }
  return out.join('')
}

// ── 邮票纹样 ────────────────────────────────────────────

function securityLines(spec, palette) {
  const out = []
  const gap = spec.hatchGap * 2.6
  for (let y = 20 + (spec.seed % 5); y < 92; y += gap) {
    out.push(path(`M5 ${num(y)} C22 ${num(y - 1.4)} 40 ${num(y + 1.2)} 58 ${num(y - 0.5)} S86 ${num(y - 0.8)} 95 ${num(y + 0.6)}`, {
      stroke: palette.accent,
      width: 0.18,
      opacity: 0.18 + spec.density * 0.04
    }))
  }
  return out.join('')
}

// 章面中心只放一团很细的 guilloche 花环，四周留白。
function stampGuilloche(spec, palette) {
  const cx = 50
  const cy = 48.5
  const out = []
  const sets = [
    [25, 5, 5.6, 1],
    [24, 6, 4.8, 1],
    [24, 5, 3.8, 5],
    [26, 4, 6.2, 2]
  ]
  const count = 3 + spec.guilloche
  for (let i = 0; i < count; i++) {
    const [R, r, d, turns] = sets[i % sets.length]
    const s = 1 - i * 0.018
    out.push(path(spiroPath(cx, cy, R * s, r * s, d * s, turns, spec.phase + i * 0.83, 190), {
      stroke: i % 2 ? palette.accent : palette.ink,
      width: 0.22,
      opacity: (0.22 + (i % 3) * 0.04) * spec.density
    }))
  }
  out.push(path(wavyCirclePath(cx, cy, 29.4, 0.55, 28, spec.phase), {
    stroke: palette.accent, width: 0.24, opacity: 0.42
  }))
  out.push(path(wavyCirclePath(cx, cy, 30.2, 0.4, 34, spec.phase + 1), {
    stroke: palette.ink, width: 0.2, opacity: 0.26
  }))
  for (let i = 0; i < 48; i++) {
    const a = (i / 48) * Math.PI * 2
    const r1 = i % 4 === 0 ? 31.2 : 31.9
    out.push(line(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1, cx + Math.cos(a) * 33.3, cy + Math.sin(a) * 33.3, {
      stroke: i % 4 === 0 ? palette.accent : palette.ink,
      width: 0.2,
      opacity: i % 4 === 0 ? 0.48 : 0.26
    }))
  }
  return out.join('')
}

function medallion(palette) {
  return [
    circle(50, 48.5, 27.4, { fill: palette.accent, stroke: 'none', opacity: 0.05 }),
    circle(50, 48.5, 27.6, { stroke: palette.ink, width: 0.5, opacity: 0.55 }),
    circle(50, 48.5, 29.1, { stroke: palette.accent, width: 0.3, opacity: 0.5, dash: '0.6 2.1' })
  ].join('')
}

// ── 邮票 ────────────────────────────────────────────────

function fullStampSvg(spec, palette) {
  const clip = `s${spec.seed.toString(36)}`
  const wash = `w${spec.seed.toString(36)}`
  const motif = motifMarkup(spec, palette)
  const name = spec.name.length <= 8 ? spec.name : ''
  const nameSize = name.length > 4 ? 2.3 : 3.3
  const serial = `N°${String(spec.seed % 1000).padStart(3, '0')}`
  const label = palette.label || ''

  const body = [
    `<defs>`,
    `<clipPath id="${clip}"><rect x="5.1" y="5.1" width="89.8" height="89.8" rx="4"/></clipPath>`,
    `<linearGradient id="${wash}" x1="0" y1="0" x2="1" y2="1" gradientTransform="rotate(${num(spec.hatchAngle)} 0.5 0.5)">`,
    `<stop offset="0" stop-color="${palette.accent}" stop-opacity="0.06"/>`,
    `<stop offset="0.55" stop-color="${palette.accent}" stop-opacity="0.012"/>`,
    `<stop offset="1" stop-color="${palette.ink}" stop-opacity="0.03"/>`,
    `</linearGradient>`,
    `</defs>`,
    rect(0, 0, 100, 100, { fill: palette.paper, stroke: 'none' }),
    `<g clip-path="url(#${clip})">`,
    rect(5.1, 5.1, 89.8, 89.8, { fill: `url(#${wash})`, stroke: 'none' }),
    securityLines(spec, palette),
    stampGuilloche(spec, palette),
    '</g>',
    medallion(palette),
    `<g transform="translate(50 48.5) scale(0.57) translate(-50 -48.5) rotate(${num(spec.turn)} 50 48.5)">${motif}</g>`,
    fineFrame(palette),
    text(50, 11.8, label, { size: 2.7, spacing: 2.2, fill: palette.ink, opacity: 0.7 }),
    name ? text(50, 90.9, name, { size: nameSize, spacing: 1.4, fill: palette.ink, opacity: 0.85 }) : '',
    text(8.8, 90.9, serial, { anchor: 'start', size: 1.8, spacing: 0.5, fill: palette.ink, opacity: 0.4 })
  ]
  return svgWrap(body.join(''))
}

function photoFrameSvg(spec, palette) {
  return svgWrap(fineFrame(palette, { photo: true }), 'none')
}

const stampCache = new Map()

export function stampArt(planetId, name, opts = {}) {
  const spec = engravingSpec(planetId, name, opts)
  const photo = !!opts.photo
  const key = `${spec.seed}|${photo ? 'p' : 'f'}`
  const cached = stampCache.get(key)
  if (cached) return { spec, svg: cached }
  const palette = planetArt(spec.planetId)
  const svg = photo ? photoFrameSvg(spec, palette) : fullStampSvg(spec, palette)
  stampCache.set(key, svg)
  return { spec, svg }
}

// ── 星球球面纹理 ────────────────────────────────────────

// 细经纬网：竖椭圆当经线，横椭圆当纬线，线宽压到 0.3 上下。
function globeNet(p, opacity = 0.24, width = 0.3) {
  const out = []
  for (let i = 0; i < 4; i++) {
    out.push(ellipse(50, 50, 45 - i * 7.6, 46, { stroke: p.ink, width, opacity }))
  }
  for (let i = 0; i < 3; i++) {
    out.push(ellipse(50, 50, 46, 14 + i * 13, { stroke: p.ink, width, opacity }))
  }
  out.push(circle(50, 50, 46.5, { stroke: p.ink, width: width + 0.1, opacity: opacity + 0.08 }))
  return out
}

function surfaceFurrow(p, rng) {
  const out = globeNet(p, 0.2)
  for (let i = 0; i < 4; i++) {
    const y = 24 + i * 17
    out.push(path(`M4 ${y} C24 ${num(y - 2.4)} 40 ${num(y + 2)} 58 ${num(y - 0.8)} S86 ${num(y + 2.2)} 96 ${y}`, {
      stroke: p.ink, width: 0.26, opacity: 0.26
    }))
  }
  for (let i = 0; i < 10; i++) {
    const x = 12 + rng() * 76
    const y = 18 + rng() * 64
    out.push(line(x, y, x + 1.6, y - 2.2, { stroke: p.accent, width: 0.22, opacity: 0.22 }))
  }
  return out.join('')
}

function surfaceVein(p, rng) {
  const out = []
  for (let i = 0; i < 5; i++) {
    const x = 10 + i * 19
    out.push(path(`M${x} 98 C${num(x + 10)} 74 ${num(x - 5)} 50 ${num(x + 16)} 34 C${num(x + 30)} 22 ${num(x + 22)} 12 ${num(x + 26)} 4`, {
      stroke: p.ink, width: 0.3, opacity: 0.26
    }))
    for (let j = 0; j < 3; j++) {
      const y = 74 - j * 18
      out.push(path(`M${num(x + 5 + j * 2)} ${y} Q${num(x + 17 + j * 4)} ${num(y - 5)} ${num(x + 24 + j * 5)} ${num(y - 2)}`, {
        stroke: p.accent, width: 0.22, opacity: 0.24
      }))
    }
  }
  for (let i = 0; i < 9; i++) {
    out.push(circle(10 + rng() * 80, 12 + rng() * 76, 0.42, { fill: p.accent, stroke: 'none', opacity: 0.28 }))
  }
  return out.join('')
}

function surfaceGrid(p, rng) {
  const out = globeNet(p, 0.27)
  out.push(ellipse(50, 50, 54, 17, { stroke: p.accent, width: 0.26, opacity: 0.3, transform: 'rotate(-14 50 50)' }))
  out.push(ellipse(50, 50, 54, 17, { stroke: p.ink, width: 0.16, opacity: 0.16, transform: 'rotate(-14 50 50)' }))
  for (let i = 0; i < 7; i++) {
    const x = 12 + rng() * 76
    const y = 12 + rng() * 76
    out.push(line(x - 1.1, y, x + 1.1, y, { stroke: p.accent, width: 0.24, opacity: 0.36 }))
    out.push(line(x, y - 1.1, x, y + 1.1, { stroke: p.accent, width: 0.24, opacity: 0.36 }))
  }
  return out.join('')
}

function surfaceCourse(p) {
  const out = []
  for (let row = 0; row < 10; row++) {
    const y = 8 + row * 9.4
    out.push(line(0, y, 100, y, { stroke: p.ink, width: 0.26, opacity: 0.24 }))
    const offset = row % 2 ? 8 : 0
    for (let x = -4 + offset; x < 104; x += 16) {
      out.push(line(x, y, x, y + 9.4, { stroke: p.ink, width: 0.18, opacity: 0.16 }))
    }
  }
  for (let i = 0; i < 5; i++) {
    out.push(line(14 + i * 18, 10 + i * 3, 18 + i * 18, 13 + i * 3, { stroke: p.accent, width: 0.2, opacity: 0.2 }))
  }
  return out.join('')
}

function surfaceContour(p, rng) {
  const out = []
  for (let i = 0; i < 9; i++) {
    out.push(path(wavyCirclePath(50, 52, 7 + i * 4.7, 0.9 + (i % 3) * 0.35, 3 + (i % 3), i * 1.3, 64), {
      stroke: i % 4 === 0 ? p.accent : p.ink, width: 0.26, opacity: 0.26
    }))
  }
  for (let i = 0; i < 4; i++) {
    out.push(circle(14 + rng() * 72, 14 + rng() * 72, 0.4, { fill: p.ink, stroke: 'none', opacity: 0.26 }))
  }
  return out.join('')
}

function surfaceGuilloche(p) {
  const out = []
  for (let i = 0; i < 3; i++) {
    out.push(path(spiroPath(50, 50, 34 - i * 7, 5, 4.4, 5, i * 0.9, 170), {
      stroke: i === 1 ? p.accent : p.ink, width: 0.24, opacity: 0.22
    }))
  }
  for (let i = 0; i < 3; i++) {
    out.push(ellipse(50, 50, 46, 16 + i * 14, { stroke: p.accent, width: 0.2, opacity: 0.16 }))
  }
  return out.join('')
}

function surfaceFog(p, rng) {
  const out = []
  for (let i = 0; i < 4; i++) {
    const y = 22 + i * 17
    out.push(path(`M2 ${y} C22 ${num(y - 4)} 40 ${num(y + 4)} 60 ${num(y - 1)} S84 ${num(y + 4)} 98 ${num(y - 1)}`, {
      stroke: p.ink, width: 0.24, opacity: 0.24, dash: '3 5'
    }))
  }
  out.push(circle(50, 50, 26, { stroke: p.accent, width: 0.18, opacity: 0.18, dash: '0.7 3' }))
  for (let i = 0; i < 12; i++) {
    out.push(circle(10 + rng() * 80, 12 + rng() * 76, 0.5, { fill: p.accent, stroke: 'none', opacity: 0.3 }))
  }
  return out.join('')
}

const SURFACE_DRAW = {
  furrow: surfaceFurrow,
  vein: surfaceVein,
  grid: surfaceGrid,
  course: surfaceCourse,
  contour: surfaceContour,
  guilloche: surfaceGuilloche,
  fog: surfaceFog
}

const surfaceCache = new Map()

export function planetSurfaceSvg(planetId) {
  const id = normalizePlanet(planetId)
  if (surfaceCache.has(id)) return surfaceCache.get(id)
  const art = planetArt(id)
  const draw = SURFACE_DRAW[art.surface?.style] || surfaceFog
  const rng = rngFrom(hash32(`surface|${id}`))
  const svg = svgWrap(draw(art, rng))
  surfaceCache.set(id, svg)
  return svg
}

// ── 星球纹章 ────────────────────────────────────────────

const crestCache = new Map()

export function planetCrestSvg(planetId) {
  const id = normalizePlanet(planetId)
  if (crestCache.has(id)) return crestCache.get(id)
  const art = planetArt(id)
  const spec = engravingSpec(id, art.crest?.motif || 'question', {
    motif: art.crest?.motif || 'question',
    variant: art.crest?.variant || 0
  })
  const unknown = id === 'unknown'
  const motif = motifMarkup(spec, art)
  const out = []

  for (let i = 0; i < 36; i++) {
    const a = (i / 36) * Math.PI * 2
    const major = i % 6 === 0
    const r1 = 35.2 - (major ? 1.1 : 0.35)
    out.push(line(50 + Math.cos(a) * r1, 50 + Math.sin(a) * r1, 50 + Math.cos(a) * 36.4, 50 + Math.sin(a) * 36.4, {
      stroke: major ? art.accent : art.ink,
      width: major ? 0.4 : 0.28,
      opacity: major ? 0.62 : 0.34
    }))
  }
  out.push(circle(50, 50, 32.6, { fill: art.accent, stroke: 'none', opacity: 0.05 }))
  out.push(circle(50, 50, 34.2, { stroke: art.ink, width: 0.68, opacity: 0.55, dash: unknown ? '3.4 2.6' : null }))
  out.push(circle(50, 50, 30.8, { stroke: art.accent, width: 0.42, opacity: 0.6, dash: unknown ? '1.4 2.2' : '0.8 2.6' }))
  out.push(circle(50, 50, 28.2, { stroke: art.ink, width: 0.3, opacity: 0.3 }))
  for (let i = 0; i < 3; i++) {
    out.push(circle(50, 50, 11 + i * 5.4, { stroke: art.accent, width: 0.14, opacity: 0.12 }))
  }
  out.push(`<g transform="translate(50 50.5) scale(${unknown ? 0.5 : 0.56}) translate(-50 -50)">${motif}</g>`)
  for (const [x, y] of [[50, 15.8], [84.2, 50], [50, 84.2], [15.8, 50]]) {
    out.push(polygon([[x, y - 1.1], [x + 1.1, y], [x, y + 1.1], [x - 1.1, y]], {
      fill: art.accent, stroke: 'none', opacity: 0.75
    }))
  }
  const svg = svgWrap(out.join(''), 'meet')
  crestCache.set(id, svg)
  return svg
}

// 供文档 / 调试：当前图案库清单
export const MOTIF_NAMES = Object.keys(MOTIFS)
