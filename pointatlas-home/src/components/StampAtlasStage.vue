<script setup>
import '../styles/jnl-stamp-atlas.css'
// 邮票收集册全屏舞台：从 originRect 卡片位置 FLIP 放大到全屏，
// 内部是「向左倾斜 12° 的多行错位邮票墙」，支持无缝自动横移、任意方向拖拽 + 惯性、
// 滚轮以光标为中心缩放、双指捏合缩放、双击/标题栏按钮复位、主题筛选、
// 已收集邮票 emit('pick')、未收集组件内轻提示。
// 仅新增本文件与 src/styles/jnl-stamp-atlas.css，不改动任何已有文件。
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { STAMP_ENTRIES, STAMP_THEMES_ALL } from '../data/stamp-library.js'
import PostalStamp from './PostalStamp.vue'
import { useEscape } from '../lib/useEscape.js'

const props = defineProps({
  // 受控开关：父组件挂载一次本组件，用 :open 切换；不要用 v-if 销毁，否则反向 FLIP 无法播放
  open: { type: Boolean, required: true },
  // 点击的那张卡片的视口矩形 { left, top, width, height }
  originRect: { type: Object, default: null },
  // 已收集邮票的 name 列表
  collected: { type: Array, default: () => [] }
})
const emit = defineEmits(['close', 'pick'])

const FLIP_MS = 480
const FLIP_EASE = 'cubic-bezier(.22,1,.36,1)'
const AUTO_SPEED = 24 // 自动巡游速度（px/s，沿倾斜画布的局部横轴）
const IDLE_RESUME_MS = 2000 // 松手/停手 2 秒后恢复自动横移
const INERTIA_FRICTION = 3.1
const INERTIA_STOP = 12
const DRAG_THRESHOLD = 8
const TILT_RAD = (12 * Math.PI) / 180
// 缩放上下限（0.6×–2.5×），滚轮/捏合都被夹在区间内
const ZOOM_MIN = 0.6
const ZOOM_MAX = 2.5
const ZOOM_WHEEL_STEP = 0.0016 // 滚轮每 deltaY 的指数缩放系数
const ZOOM_SMOOTH_K = 18 // 滚轮平滑跟随速率（越大越跟手）
const RESET_MS = 320 // 复位补间时长

const stageRef = ref(null)
const closeBtnRef = ref(null)
const viewportRef = ref(null)
const dragRef = ref(null)
const stripRef = ref(null)
const copyRef = ref(null)

const rendered = ref(false)
const phase = ref('closed') // closed | entering | open | leaving
const stageStyle = ref({})
const activeTheme = ref('all')
const toastMsg = ref('')
const toastVisible = ref(false)
const dragging = ref(false)
const copyCount = ref(2)
// 缩放偏离 1× 时，标题栏「复位」按钮高亮（仅在布尔变化时写 ref，避免每帧触发渲染）
const zoomed = ref(false)

const collectedSet = computed(() => new Set((props.collected || []).map(name => String(name ?? ''))))
const collectedCount = computed(() => STAMP_ENTRIES.filter(entry => collectedSet.value.has(entry.name)).length)
const isCollected = name => collectedSet.value.has(name)

const filteredStamps = computed(() => {
  if (activeTheme.value === 'all') return STAMP_ENTRIES
  return STAMP_ENTRIES.filter(entry => entry.planet === activeTheme.value)
})

// 每行枚数随屏宽调整：手机 4 列、平板 5 列、桌面 6 列
const perRow = ref(6)
const rows = computed(() => {
  const list = filteredStamps.value
  const size = perRow.value
  const out = []
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size))
  return out
})
// 第一份副本可交互，其余副本只用于无缝循环与宽屏覆盖
const extraCopies = computed(() => Math.max(0, copyCount.value - 1))

// 每行横向错位量（确定性，避免重渲染跳动）
const ROW_SHIFTS = [0, 56, 24, 72, 36, 60, 18, 48, 66]
function rowStyle(index) {
  return { '--jnlsa-shift': `${ROW_SHIFTS[index % ROW_SHIFTS.length]}px` }
}
// 每枚邮票的轻微随机倾角（-3° ~ 3°）
function stampTilt(index) {
  const deg = ((index * 37 + 11) % 7) - 3
  return { '--jnlsa-tilt': `${deg}deg` }
}

let origin = null
let copyWidth = 0
let pan = 0
let dragX = 0
let dragY = 0
let zoom = 1
let rafId = 0
let loopRunning = false
let lastTs = 0
let enterTimer = 0
let leaveTimer = 0
let idleTimer = 0
let toastTimer = 0
let resizeTimer = 0
let resizeObserver = null
let lastFocused = null
let suppressClick = false

// 任意指针按下（单指拖拽或双指捏合）期间为 true，用于暂停自动横移
const gesture = { active: false }
const inertia = { active: false, vx: 0, vy: 0 }
let autoPanning = false

// 多点触控：pointers 记录当前按下的指针；single 为单指平移状态；pinch 为双指捏合状态
const pointers = new Map()
let single = null
let pinch = null
let pointerListenersBound = false

// 滚轮平滑缩放（rAF 插值，锚点固定在光标）；复位补间（rAF easeOutCubic）
const zoomAnim = { active: false, ax: 0, ay: 0, cx: 0, cy: 0, goal: 1 }
const resetTween = { active: false, t0: 0, dur: RESET_MS, fromZoom: 1, fromX: 0, fromY: 0 }

// 背景滚动锁：body / documentElement / 页面自身的 .page 滚动容器都要锁，关闭时逐个还原
const lockedEls = new Map()

function clamp(v, min, max) {
  return Math.min(max, Math.max(min, v))
}

function prefersReducedMotion() {
  return typeof window !== 'undefined'
    && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

function twoFrames() {
  return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
}

function snapshotOrigin() {
  const r = props.originRect
  if (r && Number.isFinite(Number(r.left)) && Number.isFinite(Number(r.top))
    && Number(r.width) > 0 && Number(r.height) > 0) {
    origin = {
      left: Number(r.left),
      top: Number(r.top),
      width: Number(r.width),
      height: Number(r.height)
    }
  } else {
    // 没有传矩形时，从屏幕中央的小卡片位置展开
    const vw = window.innerWidth || 1280
    const vh = window.innerHeight || 800
    origin = { left: vw / 2 - 72, top: vh / 2 - 104, width: 144, height: 208 }
  }
}

// 全屏根节点（vw×vh）缩放到 originRect 的 transform，transform-origin 取左上角
function fromTransform() {
  const vw = window.innerWidth || 1
  const vh = window.innerHeight || 1
  const sx = Math.max(0.001, origin.width / vw)
  const sy = Math.max(0.001, origin.height / vh)
  return `translate3d(${origin.left.toFixed(2)}px, ${origin.top.toFixed(2)}px, 0) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`
}

function lockScroll() {
  if (lockedEls.size) return
  const candidates = [document.body, document.documentElement]
  document.querySelectorAll('.page').forEach(el => candidates.push(el))
  for (const el of candidates) {
    if (!el) continue
    lockedEls.set(el, el.style.overflow)
    el.style.overflow = 'hidden'
  }
}

function unlockScroll() {
  for (const [el, previous] of lockedEls) {
    el.style.overflow = previous
  }
  lockedEls.clear()
}

function measureCopy() {
  const el = copyRef.value
  if (!el) return
  const w = el.offsetWidth
  if (w <= 0) return
  copyWidth = w
  if (pan >= w) pan = pan % w
  // 宽屏/高屏时多铺几份相同副本，保证任意平移位置画布都铺满视口；
  // 循环周期始终是一份副本宽度 W，pan 对 W 取模即可无缝。
  const vw = window.innerWidth || 1280
  const visibleLocalWidth = vw / Math.cos(TILT_RAD) + 260
  const need = Math.ceil(visibleLocalWidth / w) + 1
  const next = Math.max(2, Math.min(6, need))
  if (next !== copyCount.value) copyCount.value = next
}

function scheduleMeasure() {
  nextTick(() => {
    measureCopy()
    requestAnimationFrame(() => measureCopy())
  })
}

// 拖拽层未变换时的左上角在视口坐标系中的客户端坐标。
// 拖拽层 transform 为 translate3d(tx,ty,0) scale(z)、transform-origin:0 0，
// 其左上角 (0,0) 只受平移影响、不受 scale 影响，故用「实际绘制 rect 左上 - 已绘制平移」
// 反推原点：不依赖 offsetLeft/边框语义，也不受 rAF 一帧延迟影响。
function dragClientOrigin() {
  const dr = dragRef.value
  if (!dr) return { x: 0, y: 0 }
  const r = dr.getBoundingClientRect()
  const m = /translate3d\(\s*(-?[\d.]+)px,\s*(-?[\d.]+)px/.exec(dr.style.transform || '')
  const tx = m ? parseFloat(m[1]) : dragX
  const ty = m ? parseFloat(m[2]) : dragY
  return { x: r.left - tx, y: r.top - ty }
}

function midpoint(a, b) {
  return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }
}
function distance(a, b) {
  return Math.hypot(a.x - b.x, a.y - b.y)
}

// 停手 2 秒后恢复自动横移（滚轮/捏合/拖拽都算“操作”，会重置该计时）
function scheduleResume() {
  clearTimeout(idleTimer)
  idleTimer = setTimeout(() => {
    if (!prefersReducedMotion() && !gesture.active && !pinch) autoPanning = true
  }, IDLE_RESUME_MS)
}

function updateZoomedFlag() {
  const z = Math.abs(zoom - 1) > 0.01
  if (zoomed.value !== z) zoomed.value = z
}

function cancelZoomMotion() {
  zoomAnim.active = false
  resetTween.active = false
}

// 画布位移一律只写 transform（拖拽层：屏幕空间位移 + 缩放；轨道层：沿倾斜横轴循环）
function writeTransforms() {
  if (dragRef.value) {
    dragRef.value.style.transform =
      `translate3d(${dragX.toFixed(2)}px, ${dragY.toFixed(2)}px, 0) scale(${zoom.toFixed(4)})`
  }
  if (stripRef.value) {
    stripRef.value.style.transform = `translate3d(${(-pan).toFixed(2)}px, 0, 0)`
  }
}

function frame(now) {
  if (!loopRunning) return
  rafId = requestAnimationFrame(frame)
  const dt = Math.min(0.05, Math.max(0, (now - lastTs) / 1000))
  lastTs = now

  // 复位补间：zoom/drag 平滑回到 1× / 0,0（reduced-motion 下不启动，直接到位）
  if (resetTween.active) {
    const p = Math.min(1, (now - resetTween.t0) / resetTween.dur)
    const e = 1 - Math.pow(1 - p, 3) // easeOutCubic
    zoom = resetTween.fromZoom + (1 - resetTween.fromZoom) * e
    dragX = resetTween.fromX + (0 - resetTween.fromX) * e
    dragY = resetTween.fromY + (0 - resetTween.fromY) * e
    if (p >= 1) {
      zoom = 1
      dragX = 0
      dragY = 0
      resetTween.active = false
    }
  } else if (zoomAnim.active) {
    // 滚轮平滑缩放：zoom 跟随目标，同时按光标锚点反算 drag，保证光标下的点不漂移
    const k = 1 - Math.exp(-dt * ZOOM_SMOOTH_K)
    zoom += (zoomAnim.goal - zoom) * k
    if (Math.abs(zoomAnim.goal - zoom) < 0.0015) {
      zoom = zoomAnim.goal
      zoomAnim.active = false
    }
    dragX = zoomAnim.cx - zoom * zoomAnim.ax
    dragY = zoomAnim.cy - zoom * zoomAnim.ay
  }

  // 松手惯性：速度指数衰减（复位/滚轮补间期间不叠加）
  if (inertia.active && !resetTween.active && !zoomAnim.active) {
    dragX += inertia.vx * dt
    dragY += inertia.vy * dt
    const decay = Math.exp(-dt * INERTIA_FRICTION)
    inertia.vx *= decay
    inertia.vy *= decay
    if (Math.hypot(inertia.vx, inertia.vy) < INERTIA_STOP) inertia.active = false
  }

  // 自动横移：任意指针手势 / 捏合 / 滚轮补间 / 复位补间中暂停；reduced-motion 下彻底关闭
  if (autoPanning && !gesture.active && !pinch && !zoomAnim.active && !resetTween.active
    && copyWidth > 0 && !prefersReducedMotion()) {
    pan += AUTO_SPEED * dt
    if (pan >= copyWidth) pan = pan % copyWidth
  }

  writeTransforms()
  updateZoomedFlag()
}

function startLoop() {
  if (loopRunning) return
  loopRunning = true
  lastTs = performance.now()
  rafId = requestAnimationFrame(frame)
}

function stopLoop() {
  loopRunning = false
  if (rafId) cancelAnimationFrame(rafId)
  rafId = 0
}

function focusClose() {
  try { closeBtnRef.value?.focus({ preventScroll: true }) } catch { /* 忽略 */ }
}

function restoreFocus() {
  try {
    if (lastFocused && typeof lastFocused.focus === 'function') {
      lastFocused.focus({ preventScroll: true })
    }
  } catch { /* 触发元素可能已被父组件移除 */ }
}

/* ── 滚轮缩放：以光标为中心（非画布中心），passive:false 才能 preventDefault ── */
function bindViewport() {
  const el = viewportRef.value
  if (!el || el.__jnlsaWheelBound) return
  el.addEventListener('wheel', onWheel, { passive: false })
  el.__jnlsaWheelBound = true
}

function unbindViewport() {
  const el = viewportRef.value
  if (el && el.__jnlsaWheelBound) {
    el.removeEventListener('wheel', onWheel)
    el.__jnlsaWheelBound = false
  }
}

function onWheel(event) {
  if (phase.value !== 'open') return
  event.preventDefault()
  cancelZoomMotion()
  inertia.active = false
  autoPanning = false
  scheduleResume()

  const origin = dragClientOrigin()
  const cx = event.clientX - origin.x
  const cy = event.clientY - origin.y
  // 以当前渲染 zoom 为基准，求光标下的拖拽层局部锚点
  const ax = (cx - dragX) / zoom
  const ay = (cy - dragY) / zoom
  const factor = Math.exp(-event.deltaY * ZOOM_WHEEL_STEP)
  const goal = clamp(zoom * factor, ZOOM_MIN, ZOOM_MAX)

  if (prefersReducedMotion()) {
    // 减少动态：直接到位，不做插值
    zoom = goal
    dragX = cx - zoom * ax
    dragY = cy - zoom * ay
    zoomAnim.active = false
  } else {
    zoomAnim.active = true
    zoomAnim.ax = ax
    zoomAnim.ay = ay
    zoomAnim.cx = cx
    zoomAnim.cy = cy
    zoomAnim.goal = goal
  }
  updateZoomedFlag()
}

/* ── 复位：双击画布空白处 或 标题栏「复位」按钮；缩放偏离 1× 时按钮高亮 ── */
function resetView() {
  if (phase.value !== 'open') return
  inertia.active = false
  zoomAnim.active = false
  autoPanning = false
  scheduleResume()
  if (prefersReducedMotion()) {
    zoom = 1
    dragX = 0
    dragY = 0
    resetTween.active = false
    updateZoomedFlag()
    return
  }
  resetTween.active = true
  resetTween.t0 = performance.now()
  resetTween.dur = RESET_MS
  resetTween.fromZoom = zoom
  resetTween.fromX = dragX
  resetTween.fromY = dragY
  startLoop()
}

function onDoubleClick(event) {
  // 双击邮票本身不触发复位（保留两次点击的 pick/轻提示），只复位画布空白处
  if (event.target && event.target.closest && event.target.closest('.jnlsa-stamp')) return
  resetView()
}

async function openStage() {
  clearTimeout(leaveTimer)
  snapshotOrigin()
  lastFocused = document.activeElement
  rendered.value = true
  phase.value = 'entering'
  lockScroll()
  activeTheme.value = 'all'
  pan = 0
  dragX = 0
  dragY = 0
  zoom = 1
  zoomAnim.active = false
  resetTween.active = false
  inertia.active = false
  autoPanning = false
  suppressClick = false
  pointers.clear()
  single = null
  pinch = null
  gesture.active = false
  zoomed.value = false
  copyCount.value = 2

  await nextTick()
  bindViewport()
  measureCopy()
  observeCopy()

  const reduced = prefersReducedMotion()
  if (reduced) {
    // 减少动态：只做淡入，不做 FLIP 缩放
    stageStyle.value = { opacity: '0', transform: 'none', transition: 'opacity .22s ease' }
    await nextTick()
    await twoFrames()
    stageStyle.value = { opacity: '1', transform: 'none', transition: 'opacity .22s ease' }
    enterTimer = setTimeout(() => {
      phase.value = 'open'
      autoPanning = true
      startLoop()
      scheduleMeasure()
      focusClose()
    }, 240)
    return
  }

  // 先把根节点摆到 originRect 的缩放态（无过渡），强制绘制一帧后再切到全屏，触发 FLIP
  stageStyle.value = {
    opacity: '1',
    transform: fromTransform(),
    transformOrigin: '0 0',
    transition: 'none'
  }
  await nextTick()
  void stageRef.value?.offsetWidth
  await twoFrames()
  stageStyle.value = {
    opacity: '1',
    transform: 'translate3d(0,0,0) scale(1,1)',
    transformOrigin: '0 0',
    transition: `transform ${FLIP_MS}ms ${FLIP_EASE}, opacity .2s ease`
  }
  enterTimer = setTimeout(() => {
    phase.value = 'open'
    autoPanning = true
    startLoop()
    scheduleMeasure()
    focusClose()
  }, FLIP_MS + 40)
}

function closeStage() {
  if (!rendered.value || phase.value === 'leaving') return
  clearTimeout(enterTimer)
  clearTimeout(idleTimer)
  clearTimeout(toastTimer)
  toastVisible.value = false
  autoPanning = false
  inertia.active = false
  zoomAnim.active = false
  resetTween.active = false
  gesture.active = false
  pointers.clear()
  single = null
  pinch = null
  dragging.value = false
  removePointerListeners()
  unbindViewport()
  phase.value = 'leaving'

  const reduced = prefersReducedMotion()
  if (reduced) {
    stageStyle.value = { opacity: '0', transform: 'none', transition: 'opacity .2s ease' }
    leaveTimer = setTimeout(finishClose, 220)
    return
  }

  // 反向收回 originRect
  snapshotOrigin()
  stageStyle.value = {
    opacity: '1',
    transform: fromTransform(),
    transformOrigin: '0 0',
    transition: `transform ${FLIP_MS}ms ${FLIP_EASE}, opacity .18s ease`
  }
  leaveTimer = setTimeout(finishClose, FLIP_MS + 40)
}

function finishClose() {
  rendered.value = false
  phase.value = 'closed'
  stageStyle.value = {}
  stopLoop()
  unlockScroll()
  restoreFocus()
  unbindViewport()
  pan = 0
  dragX = 0
  dragY = 0
  zoom = 1
  zoomAnim.active = false
  resetTween.active = false
  pointers.clear()
  single = null
  pinch = null
  gesture.active = false
  zoomed.value = false
  copyWidth = 0
  copyCount.value = 2
}

function requestClose() {
  if (!props.open || phase.value === 'leaving') return
  emit('close')
}

// Esc 关闭：复用项目统一的捕获阶段 Escape 组合式函数
useEscape(() => requestClose(), {
  enabled: () => props.open && rendered.value && phase.value !== 'leaving'
})

/* ── 指针手势：单指/鼠标平移（带惯性）+ 双指捏合缩放（两指中心为锚） ── */
function ensurePointerListeners() {
  if (pointerListenersBound) return
  pointerListenersBound = true
  window.addEventListener('pointermove', onPointerMove)
  window.addEventListener('pointerup', onPointerUp)
  window.addEventListener('pointercancel', onPointerUp)
}

function removePointerListeners() {
  if (!pointerListenersBound) return
  pointerListenersBound = false
  window.removeEventListener('pointermove', onPointerMove)
  window.removeEventListener('pointerup', onPointerUp)
  window.removeEventListener('pointercancel', onPointerUp)
}

function onPointerDown(event) {
  if (phase.value !== 'open') return
  if (event.pointerType === 'mouse' && event.button !== 0) return
  ensurePointerListeners()
  pointers.set(event.pointerId, { x: event.clientX, y: event.clientY })
  clearTimeout(idleTimer)
  inertia.active = false
  cancelZoomMotion()
  autoPanning = false
  suppressClick = false
  gesture.active = true
  dragging.value = true

  if (pointers.size === 1) {
    // 第一根手指/鼠标：进入单指平移
    const p = pointers.get(event.pointerId)
    single = {
      pointerId: event.pointerId,
      startX: p.x, startY: p.y,
      baseX: dragX, baseY: dragY,
      lastX: p.x, lastY: p.y, lastT: performance.now(),
      vx: 0, vy: 0, moved: 0
    }
    pinch = null
  } else if (pointers.size === 2) {
    // 第二根手指落下：切换为捏合，取消单指平移
    single = null
    const [a, b] = [...pointers.values()]
    const mid = midpoint(a, b)
    const origin = dragClientOrigin()
    const cx = mid.x - origin.x
    const cy = mid.y - origin.y
    pinch = {
      dist: Math.max(1, distance(a, b)),
      zoom,
      // 捏合起点两指中心对应的拖拽层局部锚点
      ax: (cx - dragX) / zoom,
      ay: (cy - dragY) / zoom
    }
    suppressClick = true
  }
}

function onPointerMove(event) {
  if (!pointers.has(event.pointerId)) return
  pointers.set(event.pointerId, { x: event.clientX, y: event.clientY })

  // 双指捏合：以两指中心为锚缩放，同时中心移动时整体跟随（双指平移）
  if (pointers.size === 2 && pinch) {
    const [a, b] = [...pointers.values()]
    const mid = midpoint(a, b)
    const dist = distance(a, b)
    zoom = clamp(pinch.zoom * (dist / pinch.dist), ZOOM_MIN, ZOOM_MAX)
    const origin = dragClientOrigin()
    const cx = mid.x - origin.x
    const cy = mid.y - origin.y
    dragX = cx - zoom * pinch.ax
    dragY = cy - zoom * pinch.ay
    suppressClick = true
    scheduleResume()
    updateZoomedFlag()
    return
  }

  // 单指/鼠标平移
  if (pointers.size === 1 && single && event.pointerId === single.pointerId) {
    const now = performance.now()
    const dx = event.clientX - single.startX
    const dy = event.clientY - single.startY
    dragX = single.baseX + dx
    dragY = single.baseY + dy
    single.moved = Math.max(single.moved, Math.hypot(dx, dy))
    // 拖过阈值后，松手时的 click 不再触发邮票选择
    if (single.moved > DRAG_THRESHOLD) suppressClick = true
    const dt = Math.max(1, now - single.lastT) / 1000
    const instantVx = (event.clientX - single.lastX) / dt
    const instantVy = (event.clientY - single.lastY) / dt
    single.vx = single.vx * 0.55 + instantVx * 0.45
    single.vy = single.vy * 0.55 + instantVy * 0.45
    single.lastX = event.clientX
    single.lastY = event.clientY
    single.lastT = now
  }
}

function onPointerUp(event) {
  if (!pointers.has(event.pointerId)) return
  pointers.delete(event.pointerId)

  if (pointers.size === 0) {
    // 全部抬起：结束手势，单指平移给惯性，随后 2 秒恢复自动横移
    const wasPinch = !!pinch
    const speed = single ? Math.hypot(single.vx, single.vy) : 0
    if (!wasPinch && single && !prefersReducedMotion() && speed > 28) {
      inertia.vx = clamp(single.vx, -2600, 2600)
      inertia.vy = clamp(single.vy, -2600, 2600)
      inertia.active = true
    }
    single = null
    pinch = null
    gesture.active = false
    dragging.value = false
    removePointerListeners()
    scheduleResume()
    // click 在 pointerup 之后派发，稍延后再解除抑制
    setTimeout(() => { suppressClick = false }, 320)
  } else if (pointers.size === 1) {
    // 捏合中抬起一根手指：以剩余手指重新基线，避免视图跳变，且不继承捏合速度
    const [id, p] = [...pointers.entries()][0]
    pinch = null
    single = {
      pointerId: id,
      startX: p.x, startY: p.y,
      baseX: dragX, baseY: dragY,
      lastX: p.x, lastY: p.y, lastT: performance.now(),
      vx: 0, vy: 0, moved: 0
    }
  }
}

/* ── 邮票点击：已收集 emit pick；未收集组件内轻提示 ── */
function onStampClick(entry) {
  if (suppressClick) {
    suppressClick = false
    return
  }
  if (isCollected(entry.name)) {
    emit('pick', entry.name)
  } else {
    showToast(`「${entry.name}」还没收集，去探索页拍下它，就能把彩色邮票收进册子～`)
  }
}

function showToast(message) {
  toastMsg.value = message
  toastVisible.value = true
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastVisible.value = false }, 2400)
}

function setTheme(id) {
  if (activeTheme.value === id) return
  activeTheme.value = id
  pan = 0
  dragX = 0
  dragY = 0
  zoom = 1
  zoomAnim.active = false
  resetTween.active = false
  inertia.active = false
  suppressClick = false
  zoomed.value = false
  clearTimeout(idleTimer)
  if (!prefersReducedMotion()) autoPanning = true
  scheduleMeasure()
}

function updatePerRow() {
  const w = window.innerWidth
  perRow.value = w < 560 ? 4 : w < 920 ? 5 : 6
}

function onResize() {
  updatePerRow()
  clearTimeout(resizeTimer)
  resizeTimer = setTimeout(() => {
    measureCopy()
    scheduleMeasure()
  }, 120)
}

function observeCopy() {
  if (typeof ResizeObserver === 'undefined' || !copyRef.value) return
  if (!resizeObserver) resizeObserver = new ResizeObserver(() => measureCopy())
  resizeObserver.disconnect()
  resizeObserver.observe(copyRef.value)
}

watch(() => props.open, open => {
  if (open) openStage()
  else closeStage()
}, { immediate: true })

onMounted(() => {
  updatePerRow()
  window.addEventListener('resize', onResize)
})

onBeforeUnmount(() => {
  stopLoop()
  clearTimeout(enterTimer)
  clearTimeout(leaveTimer)
  clearTimeout(idleTimer)
  clearTimeout(toastTimer)
  clearTimeout(resizeTimer)
  removePointerListeners()
  unbindViewport()
  pointers.clear()
  single = null
  pinch = null
  zoomAnim.active = false
  resetTween.active = false
  window.removeEventListener('resize', onResize)
  if (resizeObserver) resizeObserver.disconnect()
  unlockScroll()
  restoreFocus()
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="rendered"
      ref="stageRef"
      class="jnlsa-stage"
      :data-phase="phase"
      :style="stageStyle"
      role="dialog"
      aria-modal="true"
      aria-labelledby="jnlsa-stage-title"
    >
      <!-- 纸质标题栏：标题 + 主题筛选 + 提示 + 复位/关闭 -->
      <header class="jnlsa-bar">
        <div class="jnlsa-bar-row">
          <h2 id="jnlsa-stage-title" class="jnlsa-title">
            <i class="jnlsa-title-mark" aria-hidden="true">邮</i>
            <span>邮票收集册 · 已收集 <strong class="jnlsa-title-count">{{ collectedCount }}</strong> / {{ STAMP_ENTRIES.length }}</span>
          </h2>
          <div class="jnlsa-bar-actions">
            <button
              type="button"
              class="jnlsa-reset"
              :class="{ 'is-active': zoomed }"
              :aria-pressed="zoomed"
              aria-label="复位缩放与平移"
              title="复位缩放与平移（也可双击画布空白处）"
              @click="resetView"
            >
              <svg class="jnlsa-reset-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M3 12a9 9 0 1 0 2.64-6.36" />
                <path d="M3 4v5h5" />
              </svg>
              <span class="jnlsa-reset-label">复位</span>
            </button>
            <button
              ref="closeBtnRef"
              type="button"
              class="jnlsa-close"
              aria-label="关闭邮票收集册"
              @click="requestClose"
            >
              <span class="jnlsa-close-hole" aria-hidden="true"></span>
              <span class="jnlsa-close-x" aria-hidden="true">×</span>
              <span class="jnlsa-close-label">关闭</span>
            </button>
          </div>
        </div>
        <div class="jnlsa-bar-sub">
          <div class="jnlsa-filters" role="tablist" aria-label="按主题筛选邮票">
            <button
              type="button"
              class="jnlsa-filter"
              :class="{ 'is-active': activeTheme === 'all' }"
              :aria-pressed="activeTheme === 'all'"
              @click="setTheme('all')"
            >全部</button>
            <button
              v-for="theme in STAMP_THEMES_ALL"
              :key="theme.id"
              type="button"
              class="jnlsa-filter"
              :class="{ 'is-active': activeTheme === theme.id }"
              :aria-pressed="activeTheme === theme.id"
              @click="setTheme(theme.id)"
            >{{ theme.name }}</button>
          </div>
          <p class="jnlsa-hint">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
              <path d="M5 9l-3 3 3 3" />
              <path d="M9 5l3-3 3 3" />
              <path d="M15 19l-3 3-3-3" />
              <path d="M19 9l3 3-3 3" />
              <path d="M2 12h20" />
              <path d="M12 2v20" />
            </svg>
            拖拽查看更多 · 松手自动巡游
          </p>
        </div>
      </header>

      <!-- 倾斜平铺画布：拖拽层 → 倾斜层 → 无缝轨道（第一份可交互，其余为复制副本） -->
      <div
        ref="viewportRef"
        class="jnlsa-viewport"
        :class="{ 'is-dragging': dragging }"
        @pointerdown="onPointerDown"
        @dblclick="onDoubleClick"
      >
        <div ref="dragRef" class="jnlsa-drag">
          <div class="jnlsa-tilt">
            <div ref="stripRef" class="jnlsa-strip">
              <div ref="copyRef" class="jnlsa-copy">
                <div
                  v-for="(row, rowIndex) in rows"
                  :key="`a-${rowIndex}`"
                  class="jnlsa-row"
                  :style="rowStyle(rowIndex)"
                >
                  <button
                    v-for="(entry, colIndex) in row"
                    :key="`a-${entry.id}`"
                    type="button"
                    class="jnlsa-stamp"
                    :data-collected="isCollected(entry.name)"
                    :style="stampTilt(rowIndex * perRow + colIndex)"
                    :aria-label="`${entry.name}，${isCollected(entry.name) ? '已收集' : '未收集'}`"
                    :title="entry.fact"
                    @click="onStampClick(entry)"
                  >
                    <span v-if="isCollected(entry.name)" class="jnlsa-stamp-badge" aria-hidden="true">✓</span>
                    <PostalStamp
                      :label="entry.name"
                      :collected="isCollected(entry.name)"
                    />
                    <span class="jnlsa-stamp-name">{{ entry.name }}</span>
                  </button>
                </div>
              </div>

              <div
                v-for="copyIndex in extraCopies"
                :key="`copy-${copyIndex}`"
                class="jnlsa-copy"
                aria-hidden="true"
              >
                <div
                  v-for="(row, rowIndex) in rows"
                  :key="`b-${copyIndex}-${rowIndex}`"
                  class="jnlsa-row"
                  :style="rowStyle(rowIndex)"
                >
                  <button
                    v-for="(entry, colIndex) in row"
                    :key="`b-${copyIndex}-${entry.id}`"
                    type="button"
                    class="jnlsa-stamp jnlsa-stamp--dup"
                    tabindex="-1"
                    :data-collected="isCollected(entry.name)"
                    :style="stampTilt(rowIndex * perRow + colIndex)"
                    :aria-label="`${entry.name}，${isCollected(entry.name) ? '已收集' : '未收集'}`"
                    :title="entry.fact"
                    @click="onStampClick(entry)"
                  >
                    <span v-if="isCollected(entry.name)" class="jnlsa-stamp-badge" aria-hidden="true">✓</span>
                    <PostalStamp
                      :label="entry.name"
                      :collected="isCollected(entry.name)"
                    />
                    <span class="jnlsa-stamp-name">{{ entry.name }}</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <!-- 未收集轻提示：组件内纸签，不调用全局 toast -->
        <div v-if="toastVisible" class="jnlsa-toast" role="status" aria-live="polite">
          {{ toastMsg }}
        </div>
      </div>
    </div>
  </Teleport>
</template>
