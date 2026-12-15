<script setup>
import '../styles/jnl-author-mindmap.css'
// 知乎答主墙全屏舞台：我 → 星球主题 → 答主 → 发现，四级层级。
// 默认中心星图总览（6 个星球分支放射），点分支后展开为横向思维导图；
// 坐标全部由本文件确定性计算，不引第三方布局库；位移/缩放一律走 transform。
// 横向导图是自由画布：指针拖拽平移（鼠标/触屏统一 Pointer Events）、滚轮以光标为锚缩放；
// 点第三级「发现」不再直接打开手记，而是在右侧弹出单例详情面板 + 跟随连线，
// 面板里「查看完整手记」才 emit pick。组件只通过 close / pick / filter 与 JournalPage 通信。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { planetOf } from '../store/home.js'
import { planetArt } from '../data/planet-art.js'
import { moodLabel } from '../lib/journal.js'
import StampArt from './StampArt.vue'

const props = defineProps({
  open: { type: Boolean, required: true },
  // 点击的那张卡片的视口矩形 { left, top, width, height }，用于 FLIP 放大/收回
  originRect: { type: Object, default: null },
  authors: { type: Array, default: () => [] },
  entries: { type: Array, default: () => [] },
  activeAuthor: { type: String, default: '' }
})
const emit = defineEmits(['close', 'pick', 'filter'])

// ── 确定性布局常量（虚拟坐标系，再整体 transform 缩放适配） ──────────────
const OV_W = 1200
const OV_H = 720
const OV_CX = 600
const OV_CY = 360

const THEME_W = 172
const THEME_H = 66
const AUTHOR_W = 184
const AUTHOR_H = 54
const LEAF_W = 252
const LEAF_H = 76
const COL_GAP = 58
const ROW_GAP = 12
const BAND_GAP = 18
const THEME_GAP = 46
const PAD_X = 30
const PAD_Y = 28
const AUTHOR_X = PAD_X + THEME_W + COL_GAP // 260
const LEAF_X = AUTHOR_X + AUTHOR_W + COL_GAP // 502
const BRANCH_W = LEAF_X + LEAF_W + PAD_X // 784

const reducedMotion = ref(false)
const mounted = ref(false)
const entered = ref(false)
const mode = ref('overview') // overview | branch
const selectedThemeId = ref('')
const focusAuthor = ref('')
const zoomFactor = ref(1)
const drawNonce = ref(0)

const rootRef = ref(null)
const ovRef = ref(null)
const branchRef = ref(null)
const stageRef = ref(null)
const connectorSvgRef = ref(null)
const panelRef = ref(null)
const ovFit = ref({ k: 1, tx: 0, ty: 0 })
const branchViewportW = ref(0)
const branchViewportH = ref(0)

// ── 横向导图自由画布：平移 / 缩放 / 拖拽阈值 ─────────────────────────────
const PAN_THRESHOLD = 6
const pan = ref({ x: 0, y: 0 })
const worldAnim = ref(false)
const canvasDragging = ref(false)
let panAnimTimer = 0
let dragState = null
let ovDrag = null
let inertiaRaf = 0
let inertiaVx = 0
let inertiaVy = 0
let lastPointer = { x: 0, y: 0, t: 0 }
// 拖拽超过阈值后吞掉紧随其后的 click，避免「拖画布」误触发节点点击
let suppressClick = false
let suppressResetTimer = 0

// ── 发现详情面板（全局唯一）+ 节点→面板跟随连线 ─────────────────────────
const panelEntry = ref(null)
const panelThemeId = ref('')
const panelNonce = ref(0)
const connectorD = ref('')
const connectorVisible = ref(false)
const connectorColor = ref('#70a0d1')
const connectorEnd = ref({ x: 0, y: 0 })
let connectorRaf = 0

let resizeObserver = null
let closeTimer = 0
let locked = false
let savedBodyOverflow = ''

// ── 数据归一化与四级树：手记 → 星球主题 → 答主 → 发现 ────────────────────
const validEntries = computed(() =>
  Array.isArray(props.entries) ? props.entries.filter(e => e && e.label) : []
)

// 顶部 chips 的全局筛选会先收窄数据；节点点击聚焦只做视觉淡出，不改数据
const scopedEntries = computed(() => {
  const name = String(props.activeAuthor || '').trim()
  if (!name) return validEntries.value
  return validEntries.value.filter(e => String(e.author || '').trim() === name)
})

const authorChips = computed(() => {
  const list = Array.isArray(props.authors)
    ? props.authors.filter(a => a && a.name).map(a => ({ name: String(a.name), count: Number(a.count) || 0 }))
    : []
  const name = String(props.activeAuthor || '').trim()
  if (name && !list.some(a => a.name === name)) {
    list.unshift({ name, count: scopedEntries.value.length })
  }
  return list
})

const tree = computed(() => {
  const themeMap = new Map()
  for (const entry of scopedEntries.value) {
    const planet = planetOf(entry.label) || { id: 'unknown', name: '迷雾星球' }
    const tid = String(planet.id || 'unknown')
    if (!themeMap.has(tid)) {
      themeMap.set(tid, {
        id: tid,
        name: String(planet.name || '未知星球'),
        shortName: String(planet.name || '未知星球').replace(/星球$/, ''),
        art: planetArt(tid),
        authorMap: new Map(),
        entries: []
      })
    }
    const theme = themeMap.get(tid)
    theme.entries.push(entry)

    // 没有 author 的手记归入「未关联答主」，绝不丢弃
    const aname = String(entry.author || '').trim()
    const akey = aname || '__none__'
    if (!theme.authorMap.has(akey)) {
      theme.authorMap.set(akey, { key: akey, name: aname, displayName: aname || '未关联答主', entries: [] })
    }
    theme.authorMap.get(akey).entries.push(entry)
  }

  const themes = [...themeMap.values()].map(theme => {
    const authors = [...theme.authorMap.values()]
      .map(a => ({
        ...a,
        count: a.entries.length,
        entries: [...a.entries].sort((x, y) => (Number(y.ts) || 0) - (Number(x.ts) || 0))
      }))
      .sort((a, b) => {
        if (a.key === '__none__') return 1
        if (b.key === '__none__') return -1
        return b.count - a.count || a.name.localeCompare(b.name, 'zh-CN')
      })
    return { ...theme, authors, count: theme.entries.length }
  }).sort((a, b) => b.count - a.count || a.shortName.localeCompare(b.shortName, 'zh-CN'))

  const authorSet = new Set()
  themes.forEach(t => t.authors.forEach(a => {
    if (a.key !== '__none__') authorSet.add(a.key)
  }))

  return { themes, totalEntries: scopedEntries.value.length, totalAuthors: authorSet.size }
})

// ── 星图总览坐标：中心「我」+ 环绕主题分支 ────────────────────────────────
function curvePath(x0, y0, x1, y1, bend = 0.5) {
  const dx = x1 - x0
  const c1x = x0 + dx * bend
  const c2x = x1 - dx * bend
  return `M ${x0} ${y0} C ${c1x} ${y0}, ${c2x} ${y1}, ${x1} ${y1}`
}

const ovLayout = computed(() => {
  const themes = tree.value.themes
  const n = themes.length
  const rx = n <= 4 ? 350 : 330 + Math.min(120, n * 10)
  const ry = n <= 4 ? 225 : 210 + Math.min(70, n * 6)
  const items = themes.map((t, i) => {
    const angle = n === 1 ? 0 : -Math.PI / 2 + (i / n) * Math.PI * 2
    const x = OV_CX + Math.cos(angle) * rx
    const y = OV_CY + Math.sin(angle) * ry
    const sats = [0, 1, 2].map(k => {
      const a = angle + (k - 1) * 0.5
      return { x: x + Math.cos(a) * 74, y: y + Math.sin(a) * 74, r: 3.2 + (k === 1 ? 1.4 : 0) }
    })
    return { ...t, x, y, angle, edge: curvePath(OV_CX, OV_CY, x, y, 0.45), sats }
  })
  return { items, rx, ry }
})

const ovWorldStyle = computed(() => ({
  width: `${OV_W}px`,
  height: `${OV_H}px`,
  transform: `translate(${ovFit.value.tx}px, ${ovFit.value.ty}px) scale(${ovFit.value.k})`
}))

// ── 横向导图坐标：主题列 → 答主列 → 发现叶子列，按行排布不重叠 ────────────
const branchLayout = computed(() => {
  const themes = tree.value.themes
  let cursorY = PAD_Y

  const laidThemes = themes.map(theme => {
    const top = cursorY
    const authorRows = theme.authors.map(author => {
      const m = author.entries.length
      const bandH = Math.max(AUTHOR_H, m * LEAF_H + (m - 1) * ROW_GAP)
      const authorY = cursorY + bandH / 2 - AUTHOR_H / 2
      const leaves = author.entries.map((entry, i) => {
        const y = cursorY + i * (LEAF_H + ROW_GAP)
        return { entry, y, cy: y + LEAF_H / 2 }
      })
      const row = {
        key: author.key,
        name: author.name,
        displayName: author.displayName,
        count: author.count,
        y: authorY,
        cy: authorY + AUTHOR_H / 2,
        bandH,
        leaves
      }
      cursorY += bandH + BAND_GAP
      return row
    })
    const themeH = Math.max(THEME_H, cursorY - BAND_GAP - top)
    const themeY = top + themeH / 2 - THEME_H / 2
    const laid = {
      ...theme,
      top,
      height: themeH,
      y: themeY,
      cy: themeY + THEME_H / 2,
      authors: authorRows
    }
    cursorY = top + themeH + THEME_GAP
    return laid
  })

  const h = cursorY - THEME_GAP + PAD_Y

  const edges = []
  for (const t of laidThemes) {
    for (const a of t.authors) {
      edges.push({
        id: `ta-${t.id}-${a.key}`,
        level: 0,
        themeId: t.id,
        authorKey: a.key,
        d: curvePath(PAD_X + THEME_W, t.cy, AUTHOR_X, a.cy, 0.5)
      })
      for (const l of a.leaves) {
        edges.push({
          id: `al-${t.id}-${a.key}-${l.entry.id || l.entry.label}`,
          level: 1,
          themeId: t.id,
          authorKey: a.key,
          d: curvePath(AUTHOR_X + AUTHOR_W, a.cy, LEAF_X, l.cy, 0.5)
        })
      }
    }
  }

  return { themes: laidThemes, edges, w: BRANCH_W, h }
})

const activeTheme = computed(() =>
  branchLayout.value.themes.find(t => t.id === selectedThemeId.value)
  || branchLayout.value.themes[0]
  || null
)

// 宽度自适应基准（与旧版一致：宽屏最多 100%，窄屏最低 0.42），再乘手动 zoomFactor
const branchAutoFit = computed(() => {
  const w = branchLayout.value.w
  return Math.min(1, Math.max(0.42, (branchViewportW.value - 6) / w))
})

const branchScale = computed(() =>
  Math.min(1.7, Math.max(0.4, branchAutoFit.value * zoomFactor.value))
)

const worldStyle = computed(() => ({
  width: `${branchLayout.value.w}px`,
  height: `${branchLayout.value.h}px`,
  transform: `translate(${pan.value.x}px, ${pan.value.y}px) scale(${branchScale.value})`,
  transition: worldAnim.value ? 'transform .38s cubic-bezier(.22,1,.36,1)' : 'none'
}))

// ── FLIP 根节点：从 originRect 放大到全屏，关闭时反向收回 ─────────────────
const rootStyle = computed(() => {
  if (entered.value) return null
  const vw = typeof window !== 'undefined' ? window.innerWidth : OV_W
  const vh = typeof window !== 'undefined' ? window.innerHeight : OV_H
  let rect = props.originRect
  const valid = rect
    && [rect.left, rect.top, rect.width, rect.height].every(Number.isFinite)
    && rect.width > 8 && rect.height > 8
  if (!valid) {
    rect = { left: vw * 0.08, top: vh * 0.12, width: vw * 0.84, height: vh * 0.76 }
  }
  return {
    transform: `translate(${rect.left}px, ${rect.top}px) scale(${rect.width / vw}, ${rect.height / vh})`,
    borderRadius: '20px'
  }
})

// ── 通用小工具 ───────────────────────────────────────────────────────────
function clamp(v, lo, hi) {
  return Math.min(hi, Math.max(lo, v))
}

function entryKey(e) {
  return String(e?.id || e?.label || '')
}

function isNarrowViewport() {
  return typeof window !== 'undefined' && window.matchMedia
    && window.matchMedia('(max-width: 860px)').matches
}

function findLeafEl(entry) {
  const root = branchRef.value
  if (!root || !entry) return null
  const key = entryKey(entry)
  return [...root.querySelectorAll('.jnlam-b-leaf')]
    .find(n => n.dataset.leafKey === key) || null
}

// ── 视口测量与缩放适配 ───────────────────────────────────────────────────
function measure() {
  const ov = ovRef.value
  if (ov && ov.clientWidth > 0 && ov.clientHeight > 0) {
    const k = Math.min(ov.clientWidth / OV_W, ov.clientHeight / OV_H, 1.08)
    ovFit.value = {
      k,
      tx: (ov.clientWidth - OV_W * k) / 2,
      ty: (ov.clientHeight - OV_H * k) / 2
    }
  }
  const br = branchRef.value
  if (br) {
    branchViewportW.value = br.clientWidth
    branchViewportH.value = br.clientHeight
  }
}

function ensureObserver() {
  if (typeof ResizeObserver === 'undefined') return
  // 每次打开都断开重建：关闭后根节点被 v-if 销毁，重开时要观察新的 ref 元素
  if (resizeObserver) resizeObserver.disconnect()
  resizeObserver = new ResizeObserver(() => measure())
  if (ovRef.value) resizeObserver.observe(ovRef.value)
  if (branchRef.value) resizeObserver.observe(branchRef.value)
}

// ── body 滚动锁：打开期间锁定，关闭/卸载务必还原 ──────────────────────────
function lockScroll() {
  if (locked || typeof document === 'undefined') return
  savedBodyOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  locked = true
}

function restoreScroll() {
  if (!locked) return
  document.body.style.overflow = savedBodyOverflow
  locked = false
}

// ── 开合生命周期 ─────────────────────────────────────────────────────────
function openStage() {
  // 关闭收回动画（480ms）期间又打开：取消待卸载定时器，直接从收回态重新展开
  window.clearTimeout(closeTimer)
  if (mounted.value) {
    entered.value = true
    return
  }
  mounted.value = true
  lockScroll()
  mode.value = 'overview'
  selectedThemeId.value = ''
  focusAuthor.value = ''
  zoomFactor.value = 1
  pan.value = { x: 0, y: 0 }
  closePanel()
  drawNonce.value += 1
  nextTick(() => {
    ensureObserver()
    measure()
    bindStageListeners()
    requestAnimationFrame(() => {
      entered.value = true
      measure()
    })
  })
}

function closeStage() {
  entered.value = false
  focusAuthor.value = ''
  closePanel()
  cancelInertia()
  window.clearTimeout(closeTimer)
  closeTimer = window.setTimeout(() => {
    mounted.value = false
    restoreScroll()
  }, reducedMotion.value ? 0 : 480)
}

watch(() => props.open, (value) => {
  if (value) openStage()
  else closeStage()
})

function onKeydown(event) {
  if (event.key !== 'Escape' || !props.open || !mounted.value) return
  event.preventDefault()
  event.stopPropagation()
  // 面板优先：面板开着时 Esc 只关面板，面板关了才关整个舞台
  if (panelEntry.value) {
    closePanel()
    return
  }
  emit('close')
}

onMounted(() => {
  reducedMotion.value = typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  window.addEventListener('keydown', onKeydown, true)
  window.addEventListener('resize', measure)
  if (props.open) openStage()
  nextTick(() => {
    ensureObserver()
    measure()
    bindStageListeners()
  })
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true)
  window.removeEventListener('resize', measure)
  if (resizeObserver) resizeObserver.disconnect()
  window.clearTimeout(closeTimer)
  window.clearTimeout(panAnimTimer)
  window.clearTimeout(suppressResetTimer)
  cancelInertia()
  stopConnectorLoop()
  restoreScroll()
})

// ── 画布事件：捕获阶段吞掉拖拽后的 click（防止误触节点） ──────────────────
function onCaptureClick(event) {
  if (suppressClick) {
    event.stopPropagation()
    event.preventDefault()
    suppressClick = false
    window.clearTimeout(suppressResetTimer)
  }
}

function bindStageListeners() {
  const root = rootRef.value
  if (root && !root._jnlamClickBound) {
    root.addEventListener('click', onCaptureClick, true)
    root._jnlamClickBound = true
  }
  const br = branchRef.value
  if (br && !br._jnlamWheelBound) {
    br.addEventListener('wheel', onWheelNative, { passive: false })
    br._jnlamWheelBound = true
  }
}

function onWheelNative(event) {
  if (mode.value !== 'branch') return
  event.preventDefault()
  onWheel(event)
}

// ── 横向导图：平移 / 缩放 / 主题定位 ─────────────────────────────────────
function clampPan() {
  const s = branchScale.value
  const W = branchLayout.value.w * s
  const H = branchLayout.value.h * s
  const vw = branchViewportW.value
  const vh = branchViewportH.value
  if (!vw || !vh) return
  // 内容比视口宽/高时：保留边距钳制，保证画布始终盖住视口；
  // 放得下的轴：以居中为中心给一段弹性余量，拖拽能跟手、又不会把内容拖丢。
  const SLACK = 260
  if (W >= vw) pan.value.x = clamp(pan.value.x, vw - W - 64, 64)
  else {
    const c = (vw - W) / 2
    pan.value.x = clamp(pan.value.x, c - SLACK, c + SLACK)
  }
  if (H >= vh) pan.value.y = clamp(pan.value.y, vh - H - 80, 80)
  else {
    const c = (vh - H) / 2
    pan.value.y = clamp(pan.value.y, c - SLACK, c + SLACK)
  }
}

function centerPanX() {
  return (branchViewportW.value - branchLayout.value.w * branchScale.value) / 2
}

function animatePanTo(next) {
  worldAnim.value = true
  window.clearTimeout(panAnimTimer)
  pan.value = next
  panAnimTimer = window.setTimeout(() => { worldAnim.value = false }, 420)
}

// 进入某主题分支：水平居中、把该主题带顶部放到视口上方
function fitBranchView(themeId, animate = false) {
  const t = branchLayout.value.themes.find(x => x.id === themeId) || branchLayout.value.themes[0]
  const s = branchScale.value
  const next = { x: centerPanX(), y: t ? 14 - t.top * s : 14 }
  if (animate) animatePanTo(next)
  else pan.value = next
  nextTick(clampPan)
}

// 切换主题：保持水平位置，纵向平滑滚到该主题带
function panToTheme(themeId, animate = true) {
  const t = branchLayout.value.themes.find(x => x.id === themeId)
  if (!t) return
  const s = branchScale.value
  const next = { x: pan.value.x, y: 14 - t.top * s }
  if (animate) animatePanTo(next)
  else pan.value = next
  nextTick(clampPan)
}

function zoomAt(clientX, clientY, nextScale) {
  const stage = stageRef.value || branchRef.value
  if (!stage) return
  const rect = stage.getBoundingClientRect()
  const mx = clientX - rect.left
  const my = clientY - rect.top
  const s0 = branchScale.value
  const s1 = clamp(nextScale, 0.4, 1.7)
  // 光标下的世界点在缩放前后保持不动
  const wx = (mx - pan.value.x) / s0
  const wy = (my - pan.value.y) / s0
  const auto = branchAutoFit.value || 1
  zoomFactor.value = clamp(s1 / auto, 0.7, 1.7)
  const s2 = branchScale.value
  pan.value = { x: mx - wx * s2, y: my - wy * s2 }
  nextTick(clampPan)
}

function zoomBy(delta) {
  const stage = stageRef.value || branchRef.value
  const rect = stage ? stage.getBoundingClientRect() : { left: 0, top: 0, width: 0, height: 0 }
  zoomAt(rect.left + rect.width / 2, rect.top + rect.height / 2, branchScale.value + delta * 0.1)
}

function resetZoom() {
  zoomFactor.value = 1
  nextTick(() => {
    const t = activeTheme.value
    fitBranchView(t ? t.id : selectedThemeId.value, true)
  })
}

function onWheel(event) {
  if (mode.value !== 'branch') return
  const factor = Math.exp(-event.deltaY * 0.0016)
  zoomAt(event.clientX, event.clientY, branchScale.value * factor)
}

// ── 指针拖拽（鼠标 / 触屏 / 笔统一），6px 阈值区分点击与拖拽 ──────────────
function onCanvasPointerDown(event) {
  if (mode.value !== 'branch') return
  if (event.pointerType === 'mouse' && event.button !== 0) return
  cancelInertia()
  dragState = {
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    origX: pan.value.x,
    origY: pan.value.y,
    moved: false
  }
  lastPointer = { x: event.clientX, y: event.clientY, t: performance.now() }
}

function onCanvasPointerMove(event) {
  const d = dragState
  if (!d || event.pointerId !== d.pointerId) return
  const dx = event.clientX - d.startX
  const dy = event.clientY - d.startY
  if (!d.moved && Math.hypot(dx, dy) > PAN_THRESHOLD) {
    d.moved = true
    canvasDragging.value = true
    suppressClick = true
    try { branchRef.value?.setPointerCapture(event.pointerId) } catch { /* noop */ }
  }
  if (d.moved) {
    event.preventDefault()
    pan.value = { x: d.origX + dx, y: d.origY + dy }
    const now = performance.now()
    const dt = Math.max(1, now - lastPointer.t)
    inertiaVx = ((event.clientX - lastPointer.x) / dt) * 16
    inertiaVy = ((event.clientY - lastPointer.y) / dt) * 16
    lastPointer = { x: event.clientX, y: event.clientY, t: now }
    clampPan()
  }
}

function onCanvasPointerUp(event) {
  const d = dragState
  if (!d || (event && event.pointerId !== d.pointerId)) return
  if (d.moved) {
    startInertia()
    window.clearTimeout(suppressResetTimer)
    suppressResetTimer = window.setTimeout(() => { suppressClick = false }, 140)
    try {
      if (branchRef.value?.hasPointerCapture?.(event.pointerId)) {
        branchRef.value.releasePointerCapture(event.pointerId)
      }
    } catch { /* noop */ }
  }
  canvasDragging.value = false
  dragState = null
}

function cancelInertia() {
  if (inertiaRaf) {
    cancelAnimationFrame(inertiaRaf)
    inertiaRaf = 0
  }
}

function startInertia() {
  cancelInertia()
  let vx = inertiaVx
  let vy = inertiaVy
  const step = () => {
    vx *= 0.92
    vy *= 0.92
    if (Math.abs(vx) < 0.2 && Math.abs(vy) < 0.2) {
      inertiaRaf = 0
      return
    }
    pan.value = { x: pan.value.x + vx, y: pan.value.y + vy }
    clampPan()
    inertiaRaf = requestAnimationFrame(step)
  }
  inertiaRaf = requestAnimationFrame(step)
}

// ── 星图总览也允许拖拽平移（无缩放控件，仅平移） ─────────────────────────
function onOvPointerDown(event) {
  if (event.pointerType === 'mouse' && event.button !== 0) return
  ovDrag = {
    pointerId: event.pointerId,
    sx: event.clientX,
    sy: event.clientY,
    tx: ovFit.value.tx,
    ty: ovFit.value.ty,
    moved: false
  }
}

function onOvPointerMove(event) {
  const d = ovDrag
  if (!d || event.pointerId !== d.pointerId) return
  const dx = event.clientX - d.sx
  const dy = event.clientY - d.sy
  if (!d.moved && Math.hypot(dx, dy) > PAN_THRESHOLD) {
    d.moved = true
    suppressClick = true
    try { ovRef.value?.setPointerCapture(event.pointerId) } catch { /* noop */ }
  }
  if (d.moved) {
    event.preventDefault()
    ovFit.value = { ...ovFit.value, tx: d.tx + dx, ty: d.ty + dy }
  }
}

function onOvPointerUp(event) {
  const d = ovDrag
  if (!d || (event && event.pointerId !== d.pointerId)) return
  if (d.moved) {
    window.clearTimeout(suppressResetTimer)
    suppressResetTimer = window.setTimeout(() => { suppressClick = false }, 140)
    try {
      if (ovRef.value?.hasPointerCapture?.(event.pointerId)) {
        ovRef.value.releasePointerCapture(event.pointerId)
      }
    } catch { /* noop */ }
  }
  ovDrag = null
}

// ── 形态切换 / 答主聚焦 / 筛选 ────────────────────────────────────────────
function openBranch(themeId) {
  closePanel()
  mode.value = 'branch'
  selectedThemeId.value = themeId
  drawNonce.value += 1
  const theme = tree.value.themes.find(t => t.id === themeId)
  focusAuthor.value = props.activeAuthor
    && theme?.authors.some(a => a.name === props.activeAuthor)
    ? props.activeAuthor
    : ''
  nextTick(() => {
    measure()
    requestAnimationFrame(() => fitBranchView(themeId, false))
  })
}

function backToOverview() {
  closePanel()
  mode.value = 'overview'
  focusAuthor.value = ''
  drawNonce.value += 1
}

function selectTheme(themeId) {
  if (themeId === selectedThemeId.value) return
  closePanel()
  selectedThemeId.value = themeId
  focusAuthor.value = ''
  drawNonce.value += 1
  nextTick(() => {
    measure()
    requestAnimationFrame(() => panToTheme(themeId, true))
  })
}

function onAuthorClick(author) {
  focusAuthor.value = focusAuthor.value === author.key ? '' : author.key
}

function onBlankClick() {
  focusAuthor.value = ''
}

function onChip(name) {
  emit('filter', name || '')
}

// 外部 chips 筛选回流：若当前在导图里，自动聚焦/切换到对应答主所在主题
watch(() => props.activeAuthor, (name) => {
  if (!mounted.value || mode.value !== 'branch') return
  const current = branchLayout.value.themes.find(t => t.id === selectedThemeId.value)
  if (name && current && current.authors.some(a => a.name === name)) {
    focusAuthor.value = name
  } else if (name) {
    const hit = tree.value.themes.find(t => t.authors.some(a => a.name === name))
    if (hit) {
      selectedThemeId.value = hit.id
      focusAuthor.value = name
      drawNonce.value += 1
      nextTick(() => requestAnimationFrame(() => panToTheme(hit.id, true)))
    } else {
      focusAuthor.value = ''
    }
  } else {
    focusAuthor.value = ''
  }
  nextTick(() => { if (panelEntry.value && !panelInActiveView()) closePanel() })
})

// 数据刷新导致当前面板节点消失时，收掉孤儿面板
watch(scopedEntries, () => {
  if (panelEntry.value && !panelInActiveView()) closePanel()
})

// ── 发现详情面板（单例）+ 跟随连线 ────────────────────────────────────────
function onLeafClick(entry, themeId) {
  openPanel(entry, themeId)
}

function openPanel(entry, themeId) {
  if (!entry) return
  panelEntry.value = entry
  panelThemeId.value = themeId || ''
  panelNonce.value += 1
  connectorColor.value = themeColor(themeId) || '#70a0d1'
  connectorVisible.value = true
  nextTick(() => {
    ensureLeafVisible(entry)
    startConnectorLoop()
    updateConnector()
  })
}

function closePanel() {
  panelEntry.value = null
  connectorVisible.value = false
  connectorD.value = ''
  stopConnectorLoop()
}

function onPanelPick() {
  const entry = panelEntry.value
  if (entry) emit('pick', entry)
}

function panelInActiveView() {
  const entry = panelEntry.value
  if (!entry || mode.value !== 'branch') return false
  const key = entryKey(entry)
  const t = activeTheme.value
  if (!t) return false
  return t.authors.some(a => a.entries.some(en => entryKey(en) === key))
}

// 打开面板后，若被点叶子被面板遮住或跑出视口，平滑把它挪到舒适区
function ensureLeafVisible(entry) {
  const el = findLeafEl(entry)
  const stage = stageRef.value
  if (!el || !stage) return
  const sr = stage.getBoundingClientRect()
  const lr = el.getBoundingClientRect()
  const narrow = isNarrowViewport()
  const panel = panelRef.value

  const leafLeft = lr.left - sr.left
  const leafRight = lr.right - sr.left
  const leafTop = lr.top - sr.top
  const leafBottom = lr.bottom - sr.top

  let rightBound = sr.width - 24
  let bottomBound = sr.height - 24
  if (panel) {
    // 用 offset* 布局值（相对 stage），避免面板入场动画的 translateX 让一次性避让算偏
    const pl = panel.offsetLeft
    const pt = panel.offsetTop
    if (narrow) bottomBound = Math.min(bottomBound, pt - 14)
    else rightBound = Math.min(rightBound, pl - 22)
  }
  const leftBound = 24
  const topBound = 56

  let dx = 0
  let dy = 0
  if (leafRight > rightBound) dx = rightBound - leafRight
  else if (leafLeft < leftBound) dx = leftBound - leafLeft
  if (leafBottom > bottomBound) dy = bottomBound - leafBottom
  else if (leafTop < topBound) dy = topBound - leafTop

  if (Math.abs(dx) > 2 || Math.abs(dy) > 2) {
    animatePanTo({ x: pan.value.x + dx, y: pan.value.y + dy })
  }
}

function startConnectorLoop() {
  stopConnectorLoop()
  const tick = () => {
    updateConnector()
    connectorRaf = requestAnimationFrame(tick)
  }
  connectorRaf = requestAnimationFrame(tick)
}

function stopConnectorLoop() {
  if (connectorRaf) {
    cancelAnimationFrame(connectorRaf)
    connectorRaf = 0
  }
}

function updateConnector() {
  const entry = panelEntry.value
  const svg = connectorSvgRef.value
  const panel = panelRef.value
  if (!entry || !svg || !panel) {
    connectorVisible.value = false
    return
  }
  const el = findLeafEl(entry)
  if (!el) {
    connectorVisible.value = false
    return
  }
  // 窄屏为底部抽屉，连线隐藏（CSS 也隐藏），不画穿屏怪线
  if (isNarrowViewport()) {
    connectorD.value = ''
    connectorVisible.value = false
    return
  }
  const sr = svg.getBoundingClientRect()
  const lr = el.getBoundingClientRect()
  const pr = panel.getBoundingClientRect()

  // 起点：叶子中心，钳制在舞台可视区内，避免节点被拖出屏幕后线穿到屏外
  const pad = 12
  const x1 = clamp(lr.left + lr.width / 2 - sr.left, pad, sr.width - pad)
  const y1 = clamp(lr.top + lr.height / 2 - sr.top, pad, sr.height - pad)
  // 终点：面板左缘，纵向夹在面板范围内
  const x2 = pr.left - sr.left
  const y2 = clamp(
    lr.top + lr.height / 2 - sr.top,
    pr.top - sr.top + 36,
    pr.bottom - sr.top - 36
  )
  const dir = x2 >= x1 ? 1 : -1
  const dx = Math.max(42, Math.abs(x2 - x1) * 0.5)
  const c1x = x1 + dir * dx
  const c2x = x2 - dir * dx
  connectorD.value = `M ${x1.toFixed(1)} ${y1.toFixed(1)} C ${c1x.toFixed(1)} ${y1.toFixed(1)}, ${c2x.toFixed(1)} ${y2.toFixed(1)}, ${x2.toFixed(1)} ${y2.toFixed(1)}`
  connectorEnd.value = { x: x2, y: y2 }
  connectorVisible.value = true
}

// ── 面板字段渲染辅助（缺字段优雅降级，绝不出现 undefined） ────────────────
function panelDate(ts) {
  const n = Number(ts)
  if (!n) return ''
  const d = new Date(n)
  if (Number.isNaN(d.getTime())) return ''
  return `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}`
}

function panelMood(m) {
  return moodLabel(m) || ''
}

function panelQuestions(entry) {
  return Array.isArray(entry?.questions) ? entry.questions.filter(Boolean).slice(0, 6) : []
}

function panelHeadImg(entry) {
  return entry?.thumb || entry?.photo || ''
}

function panelBannerImg(entry) {
  return entry?.photo || ''
}

// ── 模板辅助 ─────────────────────────────────────────────────────────────
function thumbSrc(entry) {
  return entry.photo || entry.thumb || ''
}

function authorInitial(name) {
  return String(name || '未').trim().slice(0, 1)
}

function themeColor(themeId) {
  return branchLayout.value.themes.find(t => t.id === themeId)?.art?.color || '#70a0d1'
}

function overviewThemeClass(t) {
  const cls = ['jnlam-ov-node']
  if (props.activeAuthor) {
    if (t.authors.some(a => a.name === props.activeAuthor)) cls.push('is-filtered')
    else cls.push('is-dim')
  }
  return cls.join(' ')
}

function themeBandClass(t) {
  const cls = ['jnlam-b-band']
  if (t.id === selectedThemeId.value) cls.push('is-active')
  else cls.push('is-dim')
  if (focusAuthor.value && t.id === selectedThemeId.value) cls.push('is-focusing')
  return cls.join(' ')
}

function authorClass(t, a) {
  const cls = ['jnlam-b-author']
  if (a.key === '__none__') cls.push('is-none')
  if (t.id === selectedThemeId.value && focusAuthor.value === a.key) cls.push('is-focused')
  return cls.join(' ')
}

function leafClass(t, a, l) {
  const cls = ['jnlam-b-leaf']
  if (t.id === selectedThemeId.value && focusAuthor.value === a.key) cls.push('is-focused-leaf')
  if (panelEntry.value && entryKey(l.entry) === entryKey(panelEntry.value)) cls.push('is-panel-leaf')
  return cls.join(' ')
}

function edgeClass(edge) {
  const cls = ['jnlam-b-edge']
  const isActive = edge.themeId === selectedThemeId.value
  if (edge.level === 0) cls.push('is-theme')
  if (!isActive) {
    cls.push('is-muted')
  } else {
    cls.push('is-drawn')
    if (focusAuthor.value && edge.authorKey !== focusAuthor.value) cls.push('is-focus-muted')
  }
  return cls.join(' ')
}

function edgeDelay(edge, index) {
  const base = edge.level === 0 ? 0.05 : 0.28
  return `${(base + Math.min(index, 12) * 0.03).toFixed(2)}s`
}
</script>

<template>
  <Teleport to="body">
    <div
      v-if="mounted"
      ref="rootRef"
      class="jnlam-root"
      :class="{ 'is-entered': entered }"
      :style="rootStyle"
      role="dialog"
      aria-modal="true"
      aria-labelledby="jnlam-stage-title"
    >
      <header class="jnlam-topbar">
        <div class="jnlam-toprow">
          <div class="jnlam-head-copy">
            <span class="jnlam-kicker"><i>知</i> 知乎答主墙 · 星图舞台</span>
            <h2 class="jnlam-title" id="jnlam-stage-title">我与答主的发现星图</h2>
            <p class="jnlam-sub">
              {{ tree.totalEntries }} 篇手记 · {{ tree.totalAuthors }} 位答主 · {{ tree.themes.length }} 个星球主题
              <template v-if="activeAuthor"> · 正在筛选 @{{ activeAuthor }}</template>
            </p>
          </div>
          <button
            type="button"
            class="jnlam-close"
            aria-label="关闭答主墙舞台"
            title="关闭答主墙舞台"
            @click="emit('close')"
          >
            <span class="jnlam-close-x" aria-hidden="true">×</span>
            <span class="jnlam-close-label">合上</span>
          </button>
        </div>

        <div class="jnlam-chips" role="group" aria-label="按答主筛选手记">
          <button
            type="button"
            class="jnlam-chip"
            :class="{ 'is-active': !activeAuthor }"
            :aria-pressed="!activeAuthor"
            @click="onChip('')"
          >
            全部答主 <em>{{ authors.length }}</em>
          </button>
          <button
            v-for="a in authorChips"
            :key="a.name"
            type="button"
            class="jnlam-chip"
            :class="{ 'is-active': activeAuthor === a.name }"
            :aria-pressed="activeAuthor === a.name"
            :title="`只看 @${a.name} 的发现`"
            @click="onChip(a.name)"
          >
            @{{ a.name }} <em>{{ a.count }}</em>
          </button>
        </div>
      </header>

      <main class="jnlam-body">
        <!-- 形态一：中心星图总览（我 → 星球主题） -->
        <section
          v-show="mode === 'overview' && tree.themes.length"
          ref="ovRef"
          class="jnlam-overview"
          aria-label="星球主题星图总览"
          @pointerdown="onOvPointerDown"
          @pointermove="onOvPointerMove"
          @pointerup="onOvPointerUp"
          @pointercancel="onOvPointerUp"
        >
          <div class="jnlam-ov-world" :style="ovWorldStyle">
            <svg
              class="jnlam-ov-svg"
              :width="OV_W"
              :height="OV_H"
              :viewBox="`0 0 ${OV_W} ${OV_H}`"
              aria-hidden="true"
            >
              <ellipse class="jnlam-orbit jnlam-orbit--spin" :cx="OV_CX" :cy="OV_CY" :rx="ovLayout.rx" :ry="ovLayout.ry" />
              <ellipse
                class="jnlam-orbit jnlam-orbit--spin-rev"
                :cx="OV_CX"
                :cy="OV_CY"
                :rx="ovLayout.rx - 46"
                :ry="ovLayout.ry - 34"
              />
              <g v-for="(t, i) in ovLayout.items" :key="`ov-edge-${t.id}`">
                <path
                  class="jnlam-ov-edge"
                  :d="t.edge"
                  pathLength="1"
                  :style="{ '--edge-color': t.art.color, '--d': `${(i * 0.09).toFixed(2)}s` }"
                />
                <circle
                  v-for="(s, si) in t.sats"
                  :key="`sat-${t.id}-${si}`"
                  class="jnlam-sat"
                  :cx="s.x"
                  :cy="s.y"
                  :r="s.r"
                  :style="{ '--edge-color': t.art.color }"
                />
              </g>
            </svg>

            <div
              class="jnlam-ov-center"
              :style="{ transform: `translate(${OV_CX - 60}px, ${OV_CY - 60}px)` }"
            >
              <div class="jnlam-center" role="img" aria-label="我，所有发现的中心">我</div>
            </div>

            <div
              v-for="t in ovLayout.items"
              :key="`ov-node-${t.id}`"
              :class="overviewThemeClass(t)"
              :style="{ transform: `translate(${t.x - 70}px, ${t.y - 47}px)` }"
            >
              <button
                type="button"
                class="jnlam-theme"
                :style="{ '--theme-color': t.art.color }"
                :aria-label="`展开${t.shortName}：${t.authors.length} 位答主，${t.count} 篇发现`"
                @click="openBranch(t.id)"
              >
                <span class="jnlam-theme-dot" aria-hidden="true"></span>
                <strong>{{ t.shortName }}</strong>
                <small>{{ t.authors.length }} 答主 · {{ t.count }} 发现</small>
              </button>
            </div>
          </div>
        </section>

        <!-- 形态二：横向思维导图（主题 → 答主 → 发现） -->
        <section
          v-show="mode === 'branch' && tree.themes.length"
          class="jnlam-branch"
          aria-label="主题答主发现横向思维导图"
        >
          <div class="jnlam-branch-bar">
            <button type="button" class="jnlam-back" aria-label="返回星图" title="返回星图" @click="backToOverview">
              <span class="jnlam-back-arrow" aria-hidden="true">←</span>
              <span class="jnlam-back-label">返回星图</span>
            </button>
            <div class="jnlam-branch-title">
              {{ activeTheme ? activeTheme.shortName : '全部星球' }}
              <small v-if="activeTheme">{{ activeTheme.authors.length }} 位答主 · {{ activeTheme.count }} 篇发现</small>
            </div>
            <span class="jnlam-branch-hint">拖动画布平移 · 滚轮缩放 · 点发现看详情</span>
            <div class="jnlam-zoom" role="group" aria-label="导图缩放">
              <button type="button" aria-label="缩小" @click="zoomBy(-0.1)">−</button>
              <span>{{ Math.round(branchScale * 100) }}%</span>
              <button type="button" aria-label="放大" @click="zoomBy(0.1)">＋</button>
              <button type="button" class="jnlam-zoom-reset" aria-label="适应宽度" @click="resetZoom">适宽</button>
            </div>
          </div>

          <div ref="stageRef" class="jnlam-branch-stage">
            <div
              ref="branchRef"
              class="jnlam-branch-scroll"
              :class="{ 'is-panning': canvasDragging }"
              @click="onBlankClick"
              @pointerdown="onCanvasPointerDown"
              @pointermove="onCanvasPointerMove"
              @pointerup="onCanvasPointerUp"
              @pointercancel="onCanvasPointerUp"
            >
              <div class="jnlam-branch-world" :style="worldStyle">
                <svg
                  :key="drawNonce"
                  class="jnlam-branch-svg"
                  :width="branchLayout.w"
                  :height="branchLayout.h"
                  :viewBox="`0 0 ${branchLayout.w} ${branchLayout.h}`"
                  aria-hidden="true"
                >
                  <path
                    v-for="(edge, i) in branchLayout.edges"
                    :key="edge.id"
                    :class="edgeClass(edge)"
                    :d="edge.d"
                    pathLength="1"
                    :style="{
                      '--edge-color': edge.themeId === selectedThemeId ? themeColor(edge.themeId) : '#93b4d8',
                      '--d': edgeDelay(edge, i)
                    }"
                  />
                </svg>

                <div
                  v-for="t in branchLayout.themes"
                  :key="`band-${t.id}`"
                  :class="themeBandClass(t)"
                  :style="{ transform: `translate(0, ${t.top}px)`, height: `${t.height}px` }"
                >
                  <!-- 主题节点 -->
                  <div
                    class="jnlam-b-node jnlam-b-theme-pos"
                    :style="{ transform: `translate(${PAD_X}px, ${t.y - t.top}px)` }"
                  >
                    <button
                      type="button"
                      class="jnlam-b-theme"
                      :style="{ '--theme-color': t.art.color }"
                      :aria-label="`切换到${t.shortName}主题`"
                      @click.stop="selectTheme(t.id)"
                    >
                      <strong>{{ t.shortName }}</strong>
                      <small>{{ t.authors.length }} 答主 · {{ t.count }} 发现</small>
                    </button>
                  </div>

                  <!-- 答主 → 发现 -->
                  <template v-for="a in t.authors" :key="`author-${t.id}-${a.key}`">
                    <div
                      class="jnlam-b-node jnlam-b-author-pos"
                      :style="{ transform: `translate(${AUTHOR_X}px, ${a.y - t.top}px)` }"
                    >
                      <button
                        type="button"
                        :class="authorClass(t, a)"
                        :aria-pressed="focusAuthor === a.key"
                        :title="a.key === '__none__' ? '没有署名的手记' : `聚焦 @${a.name} 的发现`"
                        @click.stop="onAuthorClick(a)"
                      >
                        <span
                          class="jnlam-author-avatar"
                          :style="{ '--theme-color': t.art.color }"
                          aria-hidden="true"
                        >{{ authorInitial(a.displayName) }}</span>
                        <span class="jnlam-author-name">{{ a.displayName }}</span>
                        <em>{{ a.count }}</em>
                      </button>
                    </div>

                    <div
                      v-for="l in a.leaves"
                      :key="`leaf-${t.id}-${a.key}-${l.entry.id || l.entry.label}`"
                      class="jnlam-b-node jnlam-b-leaf-pos"
                      :style="{ transform: `translate(${LEAF_X}px, ${l.y - t.top}px)` }"
                    >
                      <button
                        type="button"
                        class="jnlam-b-leaf"
                        :class="leafClass(t, a, l)"
                        :data-leaf-key="entryKey(l.entry)"
                        :aria-label="`查看发现详情：${l.entry.label}`"
                        @click.stop="onLeafClick(l.entry, t.id)"
                      >
                        <span class="jnlam-leaf-thumb">
                          <img
                            v-if="thumbSrc(l.entry)"
                            :src="thumbSrc(l.entry)"
                            :alt="l.entry.label"
                            loading="lazy"
                          />
                          <StampArt
                            v-else
                            :label="l.entry.label"
                            :planet="t.id"
                            :thumb="l.entry.thumb"
                          />
                        </span>
                        <span class="jnlam-leaf-copy">
                          <strong>{{ l.entry.label }}</strong>
                          <small>{{ l.entry.author ? '@' + l.entry.author : (l.entry.scene || t.shortName + '星球') }}</small>
                        </span>
                        <span class="jnlam-leaf-go" aria-hidden="true">›</span>
                      </button>
                    </div>
                  </template>
                </div>
              </div>
            </div>

            <!-- 连线覆盖层：被点叶子 → 详情面板左缘（随平移/缩放实时更新） -->
            <svg ref="connectorSvgRef" class="jnlam-connector" aria-hidden="true">
              <path
                v-if="connectorVisible"
                class="jnlam-connector-path"
                :d="connectorD"
                :style="{ '--edge-color': connectorColor }"
              />
              <circle
                v-if="connectorVisible"
                class="jnlam-connector-dot"
                :cx="connectorEnd.x"
                :cy="connectorEnd.y"
                r="4.5"
                :style="{ '--edge-color': connectorColor }"
              />
            </svg>

            <!-- 发现详情面板：全局唯一，固定在舞台右侧（窄屏变底部抽屉） -->
            <aside
              v-if="panelEntry"
              ref="panelRef"
              :key="panelNonce"
              class="jnlam-detail-panel"
              role="region"
              aria-label="发现详情"
            >
              <div class="jnlam-dp-head">
                <div class="jnlam-dp-thumb">
                  <img
                    v-if="panelHeadImg(panelEntry)"
                    :src="panelHeadImg(panelEntry)"
                    :alt="panelEntry.label"
                  />
                  <StampArt
                    v-else
                    :label="panelEntry.label"
                    :planet="panelThemeId"
                    :thumb="panelEntry.thumb"
                  />
                </div>
                <div class="jnlam-dp-head-copy">
                  <h3>{{ panelEntry.label || '未命名发现' }}</h3>
                  <p v-if="panelEntry.author" class="jnlam-dp-author">@{{ panelEntry.author }}</p>
                  <p v-if="panelDate(panelEntry.ts) || panelEntry.scene" class="jnlam-dp-meta">
                    <template v-if="panelDate(panelEntry.ts)">{{ panelDate(panelEntry.ts) }}</template>
                    <template v-if="panelDate(panelEntry.ts) && panelEntry.scene"> · </template>
                    <template v-if="panelEntry.scene">{{ panelEntry.scene }}</template>
                  </p>
                </div>
                <button
                  type="button"
                  class="jnlam-dp-close"
                  aria-label="关闭发现详情面板"
                  @click="closePanel"
                >×</button>
              </div>

              <div class="jnlam-dp-body">
                <div v-if="panelBannerImg(panelEntry)" class="jnlam-dp-banner">
                  <img :src="panelBannerImg(panelEntry)" :alt="panelEntry.label" />
                </div>

                <div v-if="panelEntry.title" class="jnlam-dp-block">
                  <span class="jnlam-dp-label">知乎原帖</span>
                  <p class="jnlam-dp-title">{{ panelEntry.title }}</p>
                </div>

                <div v-if="panelEntry.summary" class="jnlam-dp-block">
                  <span class="jnlam-dp-label">发现摘要</span>
                  <p class="jnlam-dp-summary">{{ panelEntry.summary }}</p>
                </div>

                <div v-if="panelEntry.myNote" class="jnlam-dp-note">
                  <span class="jnlam-dp-label">我的发现小记</span>
                  <p>“{{ panelEntry.myNote }}”</p>
                </div>

                <div v-if="panelQuestions(panelEntry).length" class="jnlam-dp-block">
                  <span class="jnlam-dp-label">好奇问题</span>
                  <ul class="jnlam-dp-questions">
                    <li v-for="(q, qi) in panelQuestions(panelEntry)" :key="qi">{{ q }}</li>
                  </ul>
                </div>

                <div v-if="panelMood(panelEntry.mood)" class="jnlam-dp-mood">
                  {{ panelMood(panelEntry.mood) }}
                </div>
              </div>

              <div class="jnlam-dp-foot">
                <button type="button" class="jnlam-dp-open" @click="onPanelPick">
                  查看完整手记
                </button>
              </div>
            </aside>
          </div>
        </section>

        <!-- 空态：无手记或筛选无结果 -->
        <div v-if="!tree.themes.length" class="jnlam-empty">
          <div class="jnlam-empty-card">
            <div class="jnlam-empty-mark" aria-hidden="true">✦</div>
            <h3>{{ activeAuthor ? `@${activeAuthor} 名下还没有手记` : '星图还是空白的' }}</h3>
            <p>
              {{ activeAuthor
                ? '换一位答主看看，或先去探索页拍下第一件好奇的东西。'
                : '先去探索页拍下身边好奇的事物，手记会自动汇成星球、答主与发现的星图。' }}
            </p>
            <button v-if="activeAuthor" type="button" class="jnlam-empty-btn" @click="onChip('')">
              查看全部答主
            </button>
          </div>
        </div>
      </main>

      <footer class="jnlam-foot">
        <span><b>我</b> → 星球主题 → 答主 → 发现</span>
        <span>点星球分支展开导图</span>
        <span>拖动画布平移 · 滚轮缩放</span>
        <span>点发现卡片看详情，再进完整手记</span>
        <span class="jnlam-foot-dot">Esc 或右上角「合上」关闭</span>
      </footer>
    </div>
  </Teleport>
</template>
