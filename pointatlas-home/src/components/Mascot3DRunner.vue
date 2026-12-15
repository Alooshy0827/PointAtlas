<script setup>
// 刘看山 3D 跑动伙伴：在页面上跑动、指向被点到的宝藏、可摸头 / 拖拽 / 打招呼。
//
// 用法（把原来的 2D 线稿图整行换掉即可，排版占位不变）：
//   <Mascot3DRunner class="tmd-guide-img" />
//
// 组件自己做的事：
// - 占位块 .m3d-root 留在原排版位置（父级给的 class 照常生效），真正的 3D 看山放在
//   Teleport 到 body 的固定层里，跑动时不会被页面容器裁掉。
// - 跑动目标用选择器在页面里找（默认 .tmd-stone / .tmd-node-caption / .tmd-chest /
//   .tmd-banner-btn），所以不需要改 TreasureMapPage 的任何逻辑：用户点哪块踏脚石，
//   看山就跑过去指哪块。
// - 「看山记得你」气泡文案一变，看山就开口讲述；点气泡则把它叫回气泡旁。
// - 页面弹窗（.overlay）打开时整层隐藏并把看山收回原位，不会压在弹窗上。
// - 没有 WebGL / 3D 加载失败 / 上下文丢失时，自动退回原来的线稿图。
import '../styles/mascot3d-runner.css'
import { ref, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { EXPLORE_ASSET_BASE } from '../config.js'

const props = defineProps({
  // 画布显示尺寸（px）；0 = 按占位块宽度自动推算（画布约为占位宽度的 1.27 倍，看山身高≈占位高度）
  size: { type: Number, default: 0 },
  // 没人理它时自己在页面上跑动巡视
  roam: { type: Boolean, default: true },
  // 允许按住拖拽（拎起来）
  draggable: { type: Boolean, default: true },
  // 互动时冒一句悄悄话
  whispers: { type: Boolean, default: true },
  // 气泡选择器：文案变化 → 开口讲述；被点击 → 叫回来看山
  talkSelector: { type: String, default: '.tmd-guide-bubble' },
  // 可以跑过去指的目标
  targetSelectors: { type: Array, default: () => ['.tmd-stone', '.tmd-node-caption', '.tmd-chest', '.tmd-banner-btn'] },
  // 找目标的范围（藏宝图页容器）
  scopeSelector: { type: String, default: '.page[data-page="map"]' },
  // 展开时看山整层让位的浮层（页面弹窗 .overlay 之外）：手机端「＋添加目标」抽屉展开态就是其中之一。
  // 只有真正画出来（量得到尺寸）的才算展开；桌面端这些块整块 display:none，不会误伤。
  hideSelectors: { type: Array, default: () => ['.tmd-bury'] },
  // 3D 不可用时的线稿图
  fallbackSrc: { type: String, default: EXPLORE_ASSET_BASE + 'kanshan-line-front.png' }
})

const rootEl = ref(null)
const actorEl = ref(null)
const hitEl = ref(null)
const canvasEl = ref(null)
const ready = ref(false)        // 3D 是否就绪（false 时显示线稿图）
const hidden = ref(true)        // 占位块没布局 / 页面弹窗打开时整层隐藏
const whisperText = ref('')
const whisperShow = ref(false)
const actorSize = ref(96)

const RUN_SPEED = 330           // 跑动速度 px/s
const RUN_TIMEOUT = 6           // 一次跑动最长秒数：到不了就放弃，别原地空跑
const NAP_AFTER = 45            // 在家安静这么多秒就犯困
const NAP_FOR = [20, 30]        // 一觉睡多久（秒）
const ROAM_TRIPS_BEFORE_REST = 3 // 自己跑够这么多趟，就在家歇一会儿（歇够了才再出门）
const REST_FOR = [48, 60]       // 休息期（秒）：比 NAP_AFTER 长，歇着歇着才睡得着
const FEET = 0.894              // 画布内脚底距顶部的比例：相机可见 y∈[-0.135, 1.135]，脚在 y=0
const rand = (a, b) => a + Math.random() * (b - a)
const clamp = (v, lo, hi) => Math.min(Math.max(lo, v), Math.max(lo, hi))

let mascot = null
let raf = 0
let lastTs = 0
let alive = false
let px = 96
let sized = false
const pos = { x: 0, y: 0 }      // 脚底中心（视口坐标）
let placed = false
let mode = 'home'               // home | run | stay | return | drag | drop
let modeT = 0
let face = 'right'
let goalEl = null
let goalSide = 1
let lastGoalEl = null
let stayFor = 0
let roamChain = 0
let roamTrips = 0               // 这一轮已经自己跑了几趟
let restLeft = 0                // 休息期还剩多少秒（>0 时不出门）
let napping = false
let napLeft = 0
let quietFor = 0
let nextRoam = rand(7, 11)
let talkFor = 0
let hover = false
let drag = null
let suppressClick = 0
let whisperTimer = 0
let tapTimer = 0
let sizeRO = null
let talkMO = null
let talkNode = null
let bodyMO = null
let motionMQ = null
let reduceMotion = false
let modalOpen = false
let rescan = true                // 有人点过页面：下一帧就重新查一遍遮挡，别等 12 帧的例行扫描
let frameCount = 0
let topbarEl = null
let lastTalkText = ''
let lastBodyScan = 0
let lastModeAttr = ''
let lastSpeakAttr = null
let lastNapAttr = null
let lastEdge = ''
const token = {}

// 同一时刻只有一个看山在跑：共用一个 WebGL 渲染器，切换单元重建组件时不会反复申请上下文。
let mascotModule = null
let sharedRenderer = null
let sharedOwner = null

function say(text, ms = 2200) {
  if (!props.whispers || !text || !mascot) return
  whisperText.value = text
  whisperShow.value = true
  clearTimeout(whisperTimer)
  whisperTimer = setTimeout(() => { whisperShow.value = false }, ms)
}

function interact() {
  quietFor = 0
  napping = false
}

function setMode(next) {
  if (mode === next) return
  mode = next
  modeT = 0
}

// 顶栏底边：跑动范围的上界（刘海屏安全区也算在内）
function topGuard() {
  if (!topbarEl || !topbarEl.isConnected) topbarEl = document.querySelector('.topbar')
  const r = topbarEl?.getBoundingClientRect()
  return r && r.height > 0 ? Math.max(0, r.bottom) : 64
}

// 看山能站的范围：目标点先钳进这里，stepToward 就一定走得到
function bounds() {
  const guard = topGuard()
  return {
    minX: px * 0.35,
    maxX: window.innerWidth - px * 0.35,
    minY: guard + px * 0.9,
    maxY: Math.max(guard + px * 0.9, window.innerHeight - 4)
  }
}

function scopeRoot() {
  if (!props.scopeSelector) return document
  try {
    return document.querySelector(props.scopeSelector) || document
  } catch {
    return document
  }
}

// 页面弹窗（.overlay）与手机端「＋添加目标」抽屉（.tmd-bury，展开时才渲染）都会盖住地图：
// 它们开着的时候看山整层隐藏，收起后回到原位。
// 抽屉在桌面端整块 display:none（.tmd-mobile-wrap），量不到尺寸就不算展开，桌面端不受影响。
function blockerOpen() {
  if (document.querySelector('.overlay')) return true
  for (const sel of props.hideSelectors) {
    let nodes = []
    try { nodes = document.querySelectorAll(sel) } catch { continue }
    for (const n of nodes) {
      const r = n.getBoundingClientRect()
      if (r.width < 4 || r.height < 4) continue          // 没画出来：不算展开
      const cs = getComputedStyle(n)
      if (cs.display === 'none' || cs.visibility === 'hidden') continue
      return true
    }
  }
  return false
}

// 占位块（原来的 2D 图位置）在视口里的落点：看山在家时站在它底边中点
function homePoint() {
  const el = rootEl.value
  if (!el) return null
  const r = el.getBoundingClientRect()
  if (r.width < 4 || r.height < 4) return null
  return { x: r.left + r.width / 2, y: r.bottom, w: r.width }
}

// 目标元素旁的站位：默认站在靠屏幕中间的一侧，空间不够自动换边；最后钳进可站范围
function goalPoint() {
  const el = goalEl
  if (!el || !el.isConnected) return null
  const r = el.getBoundingClientRect()
  if (r.width < 4 || r.height < 4) return null
  const cx = r.left + r.width / 2
  let side = goalSide
  if (side > 0 && r.right + px * 0.45 > window.innerWidth - 6) side = -1
  else if (side < 0 && r.left - px * 0.45 < 6) side = 1
  const b = bounds()
  return {
    x: clamp(side > 0 ? r.right + px * 0.42 : r.left - px * 0.42, b.minX, b.maxX),
    y: clamp(r.bottom - Math.min(8, r.height * 0.08), b.minY, b.maxY),
    cx
  }
}

function visibleTargets() {
  const scope = scopeRoot()
  const vw = window.innerWidth
  const vh = window.innerHeight
  const floor = topGuard() + px * 0.9
  const out = []
  for (const sel of props.targetSelectors) {
    let nodes = []
    try { nodes = scope.querySelectorAll(sel) } catch { continue }
    for (const n of nodes) {
      const r = n.getBoundingClientRect()
      if (r.width < 16 || r.height < 16) continue
      if (r.bottom < floor || r.top > vh - 10) continue
      if (r.right < 0 || r.left > vw) continue
      if (n.closest('.overlay, .m3d-layer')) continue
      out.push(n)
    }
  }
  return out
}

function visit(el, byUser = false) {
  if (!mascot || !el) return
  goalEl = el
  lastGoalEl = el
  const r = el.getBoundingClientRect()
  goalSide = (r.left + r.width / 2) < window.innerWidth / 2 ? 1 : -1
  setMode('run')
  interact()
  if (byUser) say('我来看看这个！')
}

function comeHome() {
  goalEl = null
  const home = homePoint()
  if (home && Math.hypot(home.x - pos.x, home.y - pos.y) < 14) {
    setMode('home')
    roamChain = 0
    return
  }
  setMode('return')
}

function startRoam() {
  if (!props.roam || reduceMotion || modalOpen) {
    nextRoam = quietFor + rand(6, 10)
    return
  }
  const list = visibleTargets()
  if (!list.length) {
    nextRoam = quietFor + rand(6, 10)
    return
  }
  let pick = list[Math.floor(Math.random() * list.length)]
  if (pick === lastGoalEl && list.length > 1) pick = list[(list.indexOf(pick) + 1) % list.length]
  roamChain++
  roamTrips++
  if (roamTrips >= ROAM_TRIPS_BEFORE_REST) {
    roamTrips = 0
    restLeft = rand(REST_FOR[0], REST_FOR[1])   // 跑够了：这一趟指完就回家歇着
  }
  visit(pick, false)
}

// 朝目标走一步；到了返回 true
function stepToward(target, dt) {
  const dx = target.x - pos.x
  const dy = target.y - pos.y
  const dist = Math.hypot(dx, dy)
  if (dist < 9) {
    pos.x = target.x
    pos.y = target.y
    return true
  }
  if (Math.abs(dx) > 3) face = dx < 0 ? 'left' : 'right'
  const speed = Math.min(RUN_SPEED, dist * 5 + 60)     // 靠近时减速，落点不冲过头
  const stepLen = Math.min(dist, speed * dt)
  pos.x += (dx / dist) * stepLen
  pos.y += (dy / dist) * stepLen
  return false
}

// 站着的时候贴着目标走（页面滚动时看山跟着元素走）；位移太大直接归位
function follow(target, dt) {
  const dx = target.x - pos.x
  const dy = target.y - pos.y
  if (Math.hypot(dx, dy) > 90) {
    pos.x = target.x
    pos.y = target.y
    return
  }
  const k = Math.min(1, dt * 14)
  pos.x += dx * k
  pos.y += dy * k
}

function update(dt) {
  if (rescan || (frameCount++ % 12) === 0) {
    rescan = false
    modalOpen = blockerOpen()
  }
  if (modalOpen) {
    // 弹窗开着：整层隐藏，并把看山收回原位（看不见时瞬移，不留半路状态）
    if (mode === 'run' || mode === 'stay' || mode === 'return') {
      goalEl = null
      roamChain = 0
      setMode('home')
      placed = false
    }
    hidden.value = true
    return false
  }
  const home = homePoint()
  if (!home) {
    hidden.value = true
    return false
  }
  hidden.value = false
  if (!placed) {
    pos.x = home.x
    pos.y = home.y
    placed = true
  }
  modeT += dt
  if (mode !== 'home') napping = false            // 只有在家才会打盹

  let moving = false
  let view = null
  let mood = 'ready'

  if (mode === 'drag') {
    // 位置由指针驱动
  } else if (mode === 'drop') {
    if (modeT > 0.75) comeHome()
  } else if (mode === 'run') {
    const g = goalPoint()
    if (!g || modeT > RUN_TIMEOUT) {
      comeHome()
    } else {
      moving = !stepToward(g, dt)
      if (!moving) {
        setMode('stay')
        stayFor = rand(2.6, 4.2)
        mascot.play(g.cx > pos.x ? 'point' : 'pointLeft')
        say('就是这里～', 1600)
      }
    }
  } else if (mode === 'stay') {
    const g = goalPoint()
    if (!g) {
      comeHome()
    } else {
      follow(g, dt)
      view = g.cx > pos.x ? 0.8 : -0.8
      mood = 'looking'
      if (modeT > stayFor) {
        if (props.roam && !reduceMotion && restLeft <= 0 && roamChain < 2 && Math.random() < 0.5) startRoam()
        else {
          roamChain = 0
          comeHome()
        }
      }
    }
  } else if (mode === 'return') {
    moving = !stepToward(home, dt)
    if (!moving) {
      setMode('home')
      roamChain = 0
      nextRoam = rand(9, 16)
      mascot.play('hop')
    }
  } else {
    follow(home, dt)
    view = 0.26                                   // 站在气泡旁，身体微微朝气泡那边
    if (talkFor > 0) talkFor -= dt
    quietFor += dt
    if (restLeft > 0) restLeft = Math.max(0, restLeft - dt)
    if (hover) mood = 'curious'
    // 安静够久就犯困；睡着时不出门，被叫醒或自己睡醒后重新开始计时
    const canNap = quietFor > NAP_AFTER && !hover && talkFor <= 0
    if (napping) napLeft -= dt
    if (canNap && !napping) {
      napping = true
      napLeft = rand(NAP_FOR[0], NAP_FOR[1])
      roamTrips = 0
    } else if (napping && (!canNap || napLeft <= 0)) {
      napping = false
      quietFor = 0
      nextRoam = rand(9, 16)
    }
    if (!napping && restLeft <= 0 && props.roam && quietFor > nextRoam) startRoam()
  }

  if (mode !== 'home' && mode !== 'return') {
    const b = bounds()
    pos.x = clamp(pos.x, b.minX, b.maxX)
    pos.y = clamp(pos.y, b.minY, b.maxY)
  }

  const actor = actorEl.value
  const speaking = mode === 'home' && talkFor > 0
  if (actor) {
    actor.style.transform = `translate3d(${(pos.x - px / 2).toFixed(1)}px, ${(pos.y - px * FEET).toFixed(1)}px, 0)`
    if (mode !== lastModeAttr) {
      lastModeAttr = mode
      actor.dataset.mode = mode
    }
    if (speaking !== lastSpeakAttr) {
      lastSpeakAttr = speaking
      actor.dataset.speaking = speaking ? 'true' : 'false'
    }
    if (napping !== lastNapAttr) {
      lastNapAttr = napping
      actor.dataset.asleep = napping ? 'true' : 'false'
    }
    const edge = pos.x < 120 ? 'left' : pos.x > window.innerWidth - 120 ? 'right' : ''
    if (edge !== lastEdge) {
      lastEdge = edge
      if (edge) actor.dataset.edge = edge
      else delete actor.dataset.edge
    }
  }

  mascot.setState({
    mood,
    speaking,
    busy: false,
    moving,
    away: false,
    dragging: mode === 'drag',
    facing: face,
    view,
    asleep: napping,
    sitting: false
  })
  return true
}

function frame(now) {
  raf = 0
  if (!alive || !mascot || document.hidden) return
  const dt = Math.min(0.05, Math.max(0, (now - lastTs) / 1000))
  lastTs = now
  try {
    if (update(dt)) {
      mascot.step(dt)
      mascot.render()
    }
  } catch {
    fallback()      // 渲染抛错就退回线稿，别让看山卡在一张空白画布上
    return
  }
  raf = requestAnimationFrame(frame)
}

function kick() {
  if (raf || !alive || !mascot || document.hidden) return
  lastTs = performance.now()
  raf = requestAnimationFrame(frame)
}

function fallback() {
  if (raf) cancelAnimationFrame(raf)
  raf = 0
  const m = mascot
  mascot = null
  ready.value = false
  hidden.value = true
  clearTimeout(tapTimer)
  if (sharedOwner === token) sharedOwner = null
  try { m?.dispose() } catch { /* 已经坏了，忽略 */ }
}

function applySize(width) {
  // 相机可见高度 1.27 个单位、看山身高约 1 个单位：画布取 1.27 倍，看山才和原来的 2D 图一样高
  const next = props.size || clamp(Math.round(width * 1.27), 56, 128)
  if (sized && next === px) return
  px = next
  sized = true
  actorSize.value = px
  try { mascot?.setSize(px) } catch { /* 尺寸没到位就下一帧再说 */ }
}

async function boot() {
  const canvas = canvasEl.value
  if (!canvas || mascot) return
  try {
    // 与探索页共用同一份运行时模块（浏览器按 URL 去重），不再把 three 打进主页分包，
    // 避免页面上出现第二份 three 实例
    if (!mascotModule) {
      mascotModule = import(/* @vite-ignore */ `${EXPLORE_ASSET_BASE}mascot3d.js`).catch(err => {
        mascotModule = null      // 加载失败就清掉缓存，下次挂载还能再试
        throw err
      })
    }
    const mod = await mascotModule
    if (!alive) return
    let renderer
    if (!sharedOwner) {
      if (sharedRenderer === null) {
        try { sharedRenderer = mod.createRenderer(document.createElement('canvas')) } catch { sharedRenderer = false }
      }
      if (sharedRenderer) {
        sharedOwner = token
        renderer = sharedRenderer
      }
    }
    const m = mod.createMascot(canvas, { size: px, renderer })
    if (!m) {
      ready.value = false     // 没有 WebGL：退回线稿图
      return
    }
    mascot = m
    ready.value = true
    canvas.addEventListener('webglcontextlost', onContextLost)
    // 第一帧同步出图：别让画布「先显示、后出图」
    try {
      update(0)
      mascot.step(0)
      mascot.render()
    } catch {
      fallback()
      return
    }
    kick()
  } catch {
    ready.value = false
  }
}

function onContextLost(event) {
  event?.preventDefault?.()
  fallback()
}

function onVisibility() {
  if (document.hidden) {
    if (raf) cancelAnimationFrame(raf)
    raf = 0
  } else {
    kick()
  }
}

// ── 自身互动：拖拽 / 摸头 / 双击庆祝 ────────────────────────────
function onHitDown(event) {
  if (drag) return                                   // 已经有一根手指在拖了
  if (event.pointerType === 'mouse' && event.button !== 0) return
  interact()
  drag = {
    id: event.pointerId,
    x0: event.clientX,
    y0: event.clientY,
    dx: pos.x - event.clientX,
    dy: pos.y - event.clientY,
    active: false
  }
  try { hitEl.value?.setPointerCapture(event.pointerId) } catch { /* 捕获失败就退化成普通拖动 */ }
}

function onHitMove(event) {
  if (!drag || event.pointerId !== drag.id) return
  if (!drag.active) {
    if (!props.draggable || !mascot) return
    if (Math.hypot(event.clientX - drag.x0, event.clientY - drag.y0) < 6) return
    drag.active = true
    setMode('drag')
    say('诶——别拎我！', 1600)
  }
  pos.x = event.clientX + drag.dx
  pos.y = event.clientY + drag.dy
}

function onHitUp(event) {
  if (!drag || event.pointerId !== drag.id) return
  const wasDrag = drag.active
  drag = null
  try { hitEl.value?.releasePointerCapture(event.pointerId) } catch { /* 已经释放 */ }
  if (!wasDrag) return
  suppressClick = Date.now()
  setMode('drop')
  interact()
  mascot?.play('hop')
  say('落地啦～', 1500)
}

function onHitClick() {
  if (!mascot || Date.now() - suppressClick < 350) return
  interact()
  clearTimeout(tapTimer)
  tapTimer = setTimeout(() => {
    if (!mascot) return
    mascot.play('pet')
    say('嘿嘿，摸摸头～')
  }, 230)
}

function onHitDblClick() {
  clearTimeout(tapTimer)
  if (!mascot) return
  interact()
  mascot.play('celebrate')
  say('太棒啦！')
}

function onHitEnter() {
  hover = true
  interact()
}

function onHitLeave() {
  hover = false
}

// ── 页面互动：点踏脚石 / 铭牌 / 宝箱 / 横幅按钮 → 跑过去指；点气泡 → 叫回家 ──
function onDocPointerDown(event) {
  rescan = true                                  // 点过页面：下一帧就重查遮挡（抽屉 / 弹窗可能刚被打开或收起）
  if (!mascot || modalOpen) return
  if (event.pointerType === 'mouse' && event.button !== 0) return
  const t = event.target
  if (!(t instanceof Element) || t.closest('.m3d-layer, .overlay')) return
  for (const sel of props.targetSelectors) {
    let hit = null
    try { hit = t.closest(sel) } catch { continue }
    if (hit) {
      visit(hit, true)
      return
    }
  }
}

function onDocClick(event) {
  rescan = true
  if (!mascot || !props.talkSelector || modalOpen) return
  const t = event.target
  if (!(t instanceof Element) || t.closest('.m3d-layer, .overlay')) return
  let bubble = null
  try { bubble = t.closest(props.talkSelector) } catch { return }
  if (!bubble) return
  interact()
  talkFor = 2.6
  if (mode === 'home') mascot.play('wave')
  else if (mode !== 'drag') comeHome()
}

function onTalk() {
  if (!mascot) return
  const text = talkNode ? talkNode.textContent : ''
  if (text === lastTalkText) return          // 气泡只是重渲染、文案没变：不打断看山
  lastTalkText = text
  interact()
  talkFor = 3.2
  if (mode !== 'home' && mode !== 'drag') comeHome()
}

function watchTalk() {
  if (talkMO || !props.talkSelector) return
  let node = null
  try { node = document.querySelector(props.talkSelector) } catch { return }
  if (!node) return
  talkNode = node
  lastTalkText = node.textContent
  talkMO = new MutationObserver(onTalk)
  talkMO.observe(node, { childList: true, subtree: true, characterData: true })
}

function onBodyChange() {
  const now = performance.now()
  if (now - lastBodyScan < 400) return      // 别每次 DOM 变动都去查一遍
  lastBodyScan = now
  watchTalk()
  if (talkMO && bodyMO) {
    bodyMO.disconnect()
    bodyMO = null
  }
}

function onMotion(event) {
  reduceMotion = !!event?.matches
}

onMounted(async () => {
  alive = true
  document.addEventListener('visibilitychange', onVisibility)
  document.addEventListener('pointerdown', onDocPointerDown, { passive: true })
  document.addEventListener('click', onDocClick, { passive: true })
  if (typeof window.matchMedia === 'function') {
    motionMQ = window.matchMedia('(prefers-reduced-motion: reduce)')
    reduceMotion = motionMQ.matches
    motionMQ.addEventListener?.('change', onMotion)
  }
  await nextTick()
  if (!alive) return                           // 等渲染的这一个 tick 里被卸载了：到此为止
  const el = rootEl.value
  if (el) {
    applySize(el.getBoundingClientRect().width || 84)
    if (typeof ResizeObserver === 'function') {
      sizeRO = new ResizeObserver(entries => {
        const w = entries?.[0]?.contentRect?.width
        if (w > 0) applySize(w)
      })
      sizeRO.observe(el)
    }
  }
  watchTalk()
  if (!talkMO && typeof MutationObserver === 'function') {
    // 气泡可能还没渲染出来：先盯着 body，等它出现再挂上文案监听
    bodyMO = new MutationObserver(onBodyChange)
    bodyMO.observe(document.body, { childList: true, subtree: true })
  }
  boot()
})

onBeforeUnmount(() => {
  alive = false
  if (raf) cancelAnimationFrame(raf)
  raf = 0
  clearTimeout(whisperTimer)
  clearTimeout(tapTimer)
  sizeRO?.disconnect()
  talkMO?.disconnect()
  bodyMO?.disconnect()
  motionMQ?.removeEventListener?.('change', onMotion)
  document.removeEventListener('visibilitychange', onVisibility)
  document.removeEventListener('pointerdown', onDocPointerDown)
  document.removeEventListener('click', onDocClick)
  canvasEl.value?.removeEventListener('webglcontextlost', onContextLost)
  const m = mascot
  mascot = null
  if (sharedOwner === token) sharedOwner = null
  try { m?.dispose() } catch { /* 卸载时渲染器可能已经没了 */ }
})

// 供父组件 / 其它模块驱动：跑向某个元素、叫回家、播一个动作、说一句悄悄话
defineExpose({
  visit: el => visit(el, true),
  comeHome,
  play: name => mascot?.play(name),
  say,
  ready
})
</script>

<template>
  <div ref="rootEl" class="m3d-root">
    <!-- 3D 不可用时退回线稿图，占位不变 -->
    <img v-if="!ready" class="m3d-fallback" :src="fallbackSrc" alt="" draggable="false" aria-hidden="true" />

    <Teleport to="body">
      <div class="m3d-layer" :data-hidden="hidden || !ready ? 'true' : 'false'">
        <div
          ref="actorEl"
          class="m3d-actor"
          :style="{ '--m3d-size': actorSize + 'px' }"
        >
          <canvas ref="canvasEl" class="m3d-canvas" aria-hidden="true"></canvas>
          <button
            ref="hitEl"
            type="button"
            class="m3d-hit"
            aria-label="刘看山：点我摸摸头，按住可以拖我走"
            @pointerdown="onHitDown"
            @pointermove="onHitMove"
            @pointerup="onHitUp"
            @pointercancel="onHitUp"
            @mousedown.prevent
            @dragstart.prevent
            @click="onHitClick"
            @dblclick="onHitDblClick"
            @pointerenter="onHitEnter"
            @pointerleave="onHitLeave"
          ></button>
          <span class="m3d-whisper" :data-show="whisperShow ? 'true' : 'false'" role="status">{{ whisperText }}</span>
        </div>
      </div>
    </Teleport>
  </div>
</template>
