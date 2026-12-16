<script setup>
// 新手教程：遮罩、挖孔、卡片、看山全程常驻，步骤之间只做补间，不销毁重建。
// 儿童版首启自动播放；家长版从设置里主动重看。中途暂停会记下进度，下次接着看。
import { ref, computed, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { state, openPage } from '../store/home.js'
import { EXPLORE_ASSET_BASE } from '../config.js'
import { TUTORIALS } from '../data/onboarding.js'
import { readTutorial, saveProgress, markDone, isLegacyDone } from '../lib/onboarding.js'

const GAP = 10
const ACTION_TIMEOUT_MS = 8000
const mascotImg = EXPLORE_ASSET_BASE + 'kanshan-line-front.png'

const open = ref(false)
const suspended = ref(false)      // 授权框 / 别的弹窗开着：先让路，不丢进度
const variant = ref('child')
const index = ref(0)
const resumed = ref(false)        // 这次是从上次暂停处接着看的
const skipReady = ref(false)      // 行动步超时后给「跳过这步」
const fullDim = ref(false)
const hole = ref({ left: 0, top: 0, width: 0, height: 0 })
const cardPos = ref({ left: 12, top: 12, width: 300, place: 'center' })
const mascot3d = ref(false)
const canvasEl = ref(null)
const cardEl = ref(null)

const steps = computed(() => TUTORIALS[variant.value] || [])
const step = computed(() => steps.value[index.value] || null)
const isLast = computed(() => index.value >= steps.value.length - 1)
const progressText = computed(() => `${index.value + 1} / ${steps.value.length}`)
const okLabel = computed(() => {
  if (step.value?.kind === 'action') return '跳过这步'
  return step.value?.button || (isLast.value ? '完成' : '下一步')
})

let target = null
let mascot = null
let raf = 0
let pollTimer = 0
let actionTimer = 0
let lastTs = 0
let armed = null      // 当前行动步监听的事件名
let stopBootWatch = null
let autoStartChecked = false

function isShown(el) {
  if (!el) return false   // 紧凑布局会显式显示带 hidden 属性的「对话」按钮，按实际尺寸判断。
  const cs = window.getComputedStyle(el)
  if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) return false
  const r = el.getBoundingClientRect()
  return r.width > 0 && r.height > 0
}

// 这些时候先让路：页面不可见、授权框、别的弹窗、设置面板、看山正忙
function blocked() {
  if (typeof document === 'undefined') return true
  if (document.hidden) return true
  if (state.overlayShown || state.settings || state.homeStage === 'cards') return true
  if (isShown(document.getElementById('media-gate'))) return true
  const guide = document.getElementById('guide')
  if (guide && guide.getAttribute('data-busy') === 'true') return true
  return false
}

function findTarget(item) {
  for (const sel of item.selectors || []) {
    let el = null
    try {
      el = document.querySelector(sel)
    } catch {
      continue
    }
    if (!el || el.disabled) continue
    if (!isShown(el)) continue
    const r = el.getBoundingClientRect()
    if (r.width < 12 || r.height < 12) continue
    return el
  }
  return null
}

function measure() {
  if (!open.value) return
  const vw = window.innerWidth
  const vh = window.innerHeight
  const el = target
  let r = el ? el.getBoundingClientRect() : null
  // 实时取景占满手机屏幕时，突出可点选的中央区域，避免居中气泡挡住它。
  if (el?.id === 'surface' && step.value?.kind === 'action' && r && r.height > vh / 2) {
    const w = Math.min(120, r.width)
    const h = Math.min(90, r.height)
    const left = r.left + (r.width - w) / 2
    const top = r.top + (r.height - h) / 2
    r = { left, top, bottom: top + h, width: w, height: h }
  }

  // 目标几乎占满全屏（比如整个拍摄画面）：挖洞等于没挖，改成整屏压暗
  const big = !r || (r.width * r.height) / Math.max(1, vw * vh) >= 0.72
  fullDim.value = big
  if (r && !big) {
    const left = Math.max(6, r.left - GAP)
    const top = Math.max(6, r.top - GAP)
    hole.value = {
      left,
      top,
      width: Math.max(24, Math.min(vw - left - 6, r.width + GAP * 2)),
      height: Math.max(24, Math.min(vh - top - 6, r.height + GAP * 2))
    }
  }

  const bw = Math.min(340, vw - 24)
  const bh = cardEl.value ? cardEl.value.offsetHeight : 190
  let place = 'below'
  let top2 = r ? r.bottom + 18 : Math.round((vh - bh) / 2)
  if (big) {
    place = 'center'
    top2 = Math.round((vh - bh) / 2)
  } else if (top2 + bh > vh - 12) {
    const above = r.top - 18 - bh
    if (above >= 12) {
      place = 'above'
      top2 = above
    } else {
      place = 'center'
      top2 = Math.max(12, Math.round((vh - bh) / 2))
    }
  }
  // 横屏上下空间不够时，把气泡移到侧面，避免盖住操作目标和答案。
  if (!big && place === 'center') {
    const left = r.left - 30
    const right = vw - (r.left + r.width) - 30
    const width = Math.min(bw, Math.max(left, right))
    if (width >= (step.value?.kind === 'action' ? 200 : 300)) {
      cardPos.value = {
        left: Math.round(left > right ? 12 : vw - width - 12),
        top: top2, width, place: 'side'
      }
      return
    }
  }
  const left2 = big || !r
    ? (vw - bw) / 2
    : Math.max(12, Math.min(vw - bw - 12, r.left + r.width / 2 - bw / 2))
  cardPos.value = { left: Math.round(left2), top: Math.round(top2), width: bw, place }
}

function twoFrames() {
  return new Promise(resolve => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()))
  })
}

function clearAction() {
  if (armed) {
    window.removeEventListener(armed, onActionEvent)
    armed = null
  }
  clearTimeout(actionTimer)
  skipReady.value = false
}

function onActionEvent() {
  next()
}

function armAction(item) {
  if (item.wait) {
    armed = item.wait
    window.addEventListener(armed, onActionEvent)
  }
  actionTimer = setTimeout(() => { skipReady.value = true }, ACTION_TIMEOUT_MS)
}

async function place() {
  clearAction()
  const item = step.value
  if (!item) return
  if (item.page && state.page !== item.page) {
    openPage(item.page)
    await nextTick()
    await twoFrames()
  }
  target = item.selectors?.length ? findTarget(item) : null
  if (target) {
    const r = target.getBoundingClientRect()
    if (r.top < 60 || r.bottom > window.innerHeight - 60) {
      try { target.scrollIntoView({ block: 'center', behavior: 'smooth' }) } catch {}
    }
  }
  await nextTick()
  measure()
  if (item.kind === 'action') {
    armAction(item)
    if (!target) skipReady.value = true
  }
  playMascot(item)
}

function playMascot(item) {
  if (!mascot) return
  mascot.setState({ mood: 'ready', speaking: true, facing: 'right' })
  if (item?.play) mascot.play(item.play)
  setTimeout(() => { if (mascot) mascot.setState({ speaking: false }) }, 3200)
}

async function startMascot() {
  const canvas = canvasEl.value
  if (!canvas || mascot) return
  try {
    const mod = await import(/* @vite-ignore */ `${EXPLORE_ASSET_BASE}mascot3d.js`)
    if (!open.value || mascot) return
    const m = mod.createMascot(canvas, { size: 84 })
    if (!m) return
    mascot = m
    mascot3d.value = true
    lastTs = performance.now()
    const reduceMotion = () => typeof window.matchMedia === 'function'
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const loop = now => {
      if (!open.value || !mascot) return
      const dt = Math.min(0.05, Math.max(0, (now - lastTs) / 1000))
      lastTs = now
      if (!document.hidden) {
        m.step(reduceMotion() ? 0 : dt)
        m.render()
      }
      raf = requestAnimationFrame(loop)
    }
    raf = requestAnimationFrame(loop)
  } catch {
    mascot3d.value = false   // 没有 WebGL：退回线稿图，教程照常走
  }
}

function stopMascot() {
  cancelAnimationFrame(raf)
  if (mascot) {
    try { mascot.dispose() } catch {}
    mascot = null
  }
  mascot3d.value = false
}

async function start(nextVariant, from = 0, isResume = false) {
  variant.value = nextVariant === 'parent' ? 'parent' : 'child'
  index.value = Math.min(Math.max(0, from), Math.max(0, (TUTORIALS[variant.value] || []).length - 1))
  resumed.value = isResume
  open.value = true
  suspended.value = blocked()
  await nextTick()
  startMascot()
  await place()
}

function close() {
  clearAction()
  open.value = false
  suspended.value = false
  target = null
  stopMascot()
}

function next() {
  if (!step.value) return
  if (isLast.value) {
    finish()
    return
  }
  index.value += 1
  saveProgress(variant.value, index.value)
  place()
}

function finish() {
  markDone(variant.value)
  close()
}

function pause() {
  saveProgress(variant.value, index.value)
  close()
}

function restart() {
  index.value = 0
  resumed.value = false
  saveProgress(variant.value, 0)
  place()
}

function onKey(event) {
  if (!open.value || suspended.value) return
  if (event.key === 'Escape') pause()
}

// 教程开着时，点卡片和点高亮目标都放行；点别处一律拦下，免得误触
function onCaptureClick(event) {
  if (!open.value || suspended.value || blocked()) return
  const node = event.target
  if (cardEl.value && cardEl.value.contains(node)) return
  if (target && target.contains(node)) {
    if (step.value?.kind === 'action' && step.value?.click) {
      // 只给本次用户点击的内置示例打标。相册和相机始终等待用户主动点选。
      if (target.id === 'try-coffee') event.pointatlasExploreSample = true
      next()
    }
    return
  }
  event.preventDefault()
  event.stopPropagation()
}

function tick() {
  if (!open.value) return
  const item = step.value
  if (!item) return
  const nowBlocked = blocked()
  if (nowBlocked !== suspended.value) {
    suspended.value = nowBlocked
    if (!nowBlocked) place()
    return
  }
  if (nowBlocked) return
  if (item.selectors?.length) {
    target = findTarget(item)
  }
  measure()
}

function onRequest(event) {
  const v = event?.detail?.variant === 'parent' ? 'parent' : 'child'
  start(v, 0, false)
}

onMounted(() => {
  pollTimer = setInterval(tick, 300)
  window.addEventListener('pointatlas:tutorial-start', onRequest)
  window.addEventListener('resize', measure)
  window.addEventListener('scroll', measure, true)
  window.addEventListener('keydown', onKey)
  document.addEventListener('click', onCaptureClick, true)

  // 子组件 mounted 早于 App 的 boot()：必须等偏好读完后，再决定是否自动开播儿童教程。
  stopBootWatch = watch([() => state.booted, () => state.userMode], () => {
    if (!state.booted || autoStartChecked) return
    autoStartChecked = true
    const params = new URLSearchParams(window.location.search)
    const deepLink = params.has('page') || params.has('overlay')
    const progress = readTutorial()
    if (!deepLink && state.userMode === 'child' && !progress.child.done && !isLegacyDone()) {
      start('child', progress.child.step, progress.child.step > 0)
    }
  }, { immediate: true })
})

onBeforeUnmount(() => {
  clearInterval(pollTimer)
  clearAction()
  stopMascot()
  window.removeEventListener('pointatlas:tutorial-start', onRequest)
  window.removeEventListener('resize', measure)
  window.removeEventListener('scroll', measure, true)
  window.removeEventListener('keydown', onKey)
  document.removeEventListener('click', onCaptureClick, true)
  stopBootWatch?.()
})
</script>

<template>
  <div
    class="onb"
    :class="{ 'is-open': open && !suspended, 'is-child': variant === 'child' }"
    :data-dim="fullDim ? 'full' : 'hole'"
    role="dialog"
    aria-modal="true"
    :aria-hidden="!(open && !suspended)"
    :aria-label="step?.title || '新手教程'"
  >
    <div class="onb-mask"></div>
    <div
      class="onb-hole"
      :style="{ left: hole.left + 'px', top: hole.top + 'px', width: hole.width + 'px', height: hole.height + 'px' }"
    ></div>

    <div
      ref="cardEl"
      class="onb-bubble"
      :data-place="cardPos.place"
      :style="{ left: cardPos.left + 'px', top: cardPos.top + 'px', width: cardPos.width + 'px' }"
    >
      <div class="onb-mascot">
        <canvas ref="canvasEl" class="onb-mascot-3d" width="84" height="84" aria-hidden="true"></canvas>
        <img v-if="!mascot3d" class="onb-mascot-2d" :src="mascotImg" alt="" aria-hidden="true">
      </div>
      <div class="onb-copy">
        <div class="onb-progress">
          <span class="onb-dots" aria-hidden="true">
            <i v-for="(s, i) in steps" :key="s.id" :data-on="i <= index"></i>
          </span>
          <span class="onb-count">{{ progressText }}</span>
        </div>

        <Transition name="onb-text" mode="out-in">
          <div :key="step?.id || 'none'" class="onb-text">
            <strong>{{ step?.title }}</strong>
            <p>{{ step?.text }}</p>
          </div>
        </Transition>

        <div class="onb-actions">
          <span class="onb-side">
            <button type="button" class="onb-skip" @click="pause">暂停，稍后继续</button>
            <button v-if="resumed" type="button" class="onb-skip" @click="restart">从头再看</button>
          </span>
          <button
            v-if="step && (step.kind !== 'action' || skipReady)"
            type="button"
            class="onb-ok"
            @click="next"
          >{{ okLabel }}</button>
        </div>
      </div>
    </div>
  </div>
</template>
