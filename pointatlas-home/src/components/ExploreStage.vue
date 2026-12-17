<script setup>
// 探索流程：把探索页的 DOM、样式与脚本原样装进主页。
// 同一份文档、同一个 localStorage，不再有页面跳转；点镜头直接开始识别。
//
// - DOM：从探索页 HTML 里取 #call 注入；
// - 样式：拉回来后按 .explore-root 作用域化，避免和主页的类名互相污染；
// - 脚本：探索页的 explore.js 是自启动的 IIFE，DOM 就位后再加载即可。
//
// 首次加载时先备齐 HTML 与 CSS，注入作用域样式后再挂载 DOM。
// 否则装饰 SVG、看山图片和对话卡会以浏览器默认样式闪现一帧。
import { ref, shallowRef, watch, onMounted, onBeforeUnmount } from 'vue'
import { scopeCss } from '../lib/scopeCss.js'
import { getInspirations, getSession, invalidateSession, dialogue } from '../lib/api.js'
import { checkStartup } from '../lib/startup-check.js'
import { EXPLORE_HTML_URL, EXPLORE_ASSET_BASE } from '../config.js'
import { state, applyUserMode, applySpeechPref, toast, openExampleJournal } from '../store/home.js'
import PointStart from './PointStart.vue'
import QuestionSuggestions from './QuestionSuggestions.vue'
import CameraStart from './CameraStart.vue'
import fallbackPhoto from '../assets/sample-cat.png'

const host = ref(null)
const showStart = ref(false)
const controls = {}
const cameraStream = shallowRef(null)
const opening = ref(false)
const demo = ref(false)
const safety = ref(false)
const serviceIssue = ref('')
const cameraIssue = ref('')
const checking = ref(false)
const previewOnly = ref(false)
const checkController = new AbortController()
const issueText = {
  vision: '暂时不能自动识图。',
  zhihu: '暂时无法搜索知乎资料。',
  both: '自动识图和知乎搜索暂时不可用。',
  uncertain: '暂时无法确认知乎搜索是否可用。',
  'vision-uncertain': '暂时不能自动识图，知乎搜索状态尚未确认。',
  unreachable: '暂时无法确认探索服务的状态。'
}
const helpText = {
  ...issueText,
  camera: '相机暂时没能打开。',
  load: '探索画面还没能打开。',
  photo: '照片暂时没能打开。'
}
// 启动自检和点选可能报告同一问题。仅记住本次页面里已提醒过的功能。
const notified = new Set()
function askForHelp(kind) {
  if (disposed || state.userMode !== 'child' || state.page !== 'explore' || document.hidden
    || state.modeSwitch || typeof kind !== 'string' || !Object.hasOwn(helpText, kind)) return
  const keys = ({
    both: ['vision', 'zhihu'], 'vision-uncertain': ['vision', 'zhihu'],
    uncertain: ['zhihu'], load: ['unreachable']
  })[kind] || [kind]
  if (keys.every(key => notified.has(key))) return
  keys.forEach(key => notified.add(key))
  if (state.parentGate) return
  state.parentGateHelp = helpText[kind]
  state.parentGate = true
}
function stageIssue(event) {
  askForHelp(event.detail?.kind)
}
let resolveSafety
let attempt = 0
let firstView = ''

// 与探索舞台并行准备，检查结果只能更新提示，不切页、不触发设备权限。
async function inspectServices() {
  if (checking.value || disposed) return
  checking.value = true
  try {
    const result = await checkStartup(checkController.signal)
    if (disposed) return
    serviceIssue.value = issueText[result] ? result : ''
    askForHelp(serviceIssue.value)
  } finally {
    checking.value = false
  }
}

function cameraUnavailable(reason) {
  cameraIssue.value = ({
    NotAllowedError: '未获得相机权限。',
    NotFoundError: '没有找到摄像头。',
    NotReadableError: '摄像头可能正被其他应用占用。',
    NotSupportedError: '当前浏览器不支持实时取景。'
  })[reason] || '相机暂时无法打开。'
  askForHelp('camera')
}

function videoUnavailable() {
  if (state.userMode === 'child') cameraUnavailable('NotReadableError')
  samples()
}

function beforeCamera() {
  if (state.page !== 'explore' || document.hidden || disposed) return false
  if (state.userMode === 'parent') return true
  if (resolveSafety) return false
  safety.value = true
  return new Promise(resolve => { resolveSafety = resolve })
}

function answerSafety(allowed) {
  if (allowed && (state.parentGate || document.hidden || state.page !== 'explore' || disposed)) return
  const resolve = resolveSafety
  resolveSafety = null
  safety.value = false
  resolve?.(allowed)
}

function samples() {
  answerSafety(false)
  attempt++
  opening.value = false
  cameraStream.value = null
  controls.useSamples?.()
  demo.value = true
}

async function camera({ flip = false, automatic = false } = {}) {
  if (opening.value) return
  if (!navigator.mediaDevices?.getUserMedia && !automatic) {
    if (await beforeCamera()) {
      const input = document.getElementById('camera')
      if (input) input.click()
      else cameraUnavailable('NotSupportedError')
    }
    return
  }
  const ticket = ++attempt
  cameraIssue.value = ''
  opening.value = true
  try {
    const ok = await controls.openCamera?.(flip)
    if (!ok && !automatic && !cameraIssue.value && ticket === attempt && showStart.value) {
      if (state.userMode === 'child') cameraUnavailable()
      else toast('相机没有打开。可以查看相机权限，或继续点示例图。')
    }
  } catch (error) {
    if (ticket === attempt) { cameraUnavailable(error?.name); samples() }
  } finally {
    if (ticket === attempt) opening.value = false
  }
}

async function openOffline() {
  if (state.page !== 'explore' || disposed) return
  if (status.value !== 'ready') { firstView = 'offline'; return }
  answerSafety(false)
  leaveCamera()
  try {
    await controls.startExample()
  } catch {
    if (state.userMode === 'child') askForHelp('photo')
    else toast('示例照片暂时打不开，请稍后重试。')
  }
}

function present(event) {
  const view = event.detail?.view
  if (view === 'offline') return openOffline()
  if (!['camera', 'sample'].includes(view)) return
  if (status.value !== 'ready') { firstView = view; return }
  samples()
  if (view === 'camera') camera()
}
function leaveCamera() {
  // 首页仅显示提醒、尚未请求视频。回来后仍需本人确认，不能自动开机。
  if (!disposed && safety.value && showStart.value && !cameraStream.value) return
  answerSafety(false)
  attempt++
  opening.value = false
  cameraStream.value = null
  // 冻结探索时 Vue 不显示视频，探索脚本仍可能持有设备。
  controls.pauseCamera?.()
}
function visibility() {
  if (document.hidden) leaveCamera()
  else remindIfNeeded()
}
function remindIfNeeded() {
  if (status.value === 'failed' || (status.value === 'loading' && slow.value)) askForHelp('load')
  else askForHelp(serviceIssue.value)
}
watch(() => state.page, page => {
  if (page !== 'explore') { leaveCamera(); demo.value = false }
  else remindIfNeeded()
})
watch(() => state.activeQuest, quest => { if (quest) demo.value = false })
const status = ref('loading')   // loading | ready | failed
let styleEl = null
let highlightStyleEl = null
let scriptEl = null
let disposed = false
const slow = ref(false)
let loadingTimer

async function fetchText(url, { optional = false } = {}) {
  const response = await fetch(url, { cache: url === EXPLORE_HTML_URL ? 'no-store' : 'default' })
  if (!response.ok) {
    if (optional) return ''
    throw new Error(`explore asset failed: ${url}`)
  }
  return response.text()
}

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const el = document.createElement('script')
    el.src = src
    // 只传给这次挂载的脚本，不在 window 或持久化存储中暴露令牌。
    el.pointAtlasClient = {
      getInspirations, getSession, invalidateSession, dialogue, beforeCamera, openOffline,
      cameraUnavailable,
      canStartExample: () => !disposed && state.page === 'explore',
      openExampleJournal: entry => openExampleJournal(entry),
      showStart: (visible, stream) => {
        showStart.value = visible
        cameraStream.value = stream || null
        if (!visible) { opening.value = false; attempt++ }
      },
      controls
    }
    el.onload = () => { delete el.pointAtlasClient; resolve() }
    el.onerror = () => { delete el.pointAtlasClient; reject(new Error('explore script failed')) }
    document.head.appendChild(el)
    scriptEl = el
  })
}

onMounted(async () => {
  window.addEventListener('pointatlas:show-home', present)
  window.addEventListener('pointatlas:service-issue', stageIssue)
  document.addEventListener('visibilitychange', visibility)
  inspectServices()
  // 演示链接只指定这次打开的画面。清掉临时参数，让刷新和再点探索回到默认入口。
  const url = new URL(window.location.href)
  const params = url.searchParams
  const view = params.get('view')
  if (view === 'sample' || view === 'offline') {
    // 旧版已经打开的页面可能仍带参数，第一次刷新也应走正常开机流程。
    const reloading = window.performance?.getEntriesByType?.('navigation')?.[0]?.type === 'reload'
    if (!reloading) firstView = view
    params.delete('view')
    window.history.replaceState(window.history.state, '', url.pathname + url.search + url.hash)
  }
  loadingTimer = setTimeout(() => { slow.value = true; askForHelp('load') }, 8000)
  try {
    const [html, css, hlCss] = await Promise.all([
      fetchText(EXPLORE_HTML_URL),
      fetchText(EXPLORE_ASSET_BASE + 'explore.css'),
      fetchText(EXPLORE_ASSET_BASE + 'object-highlight.css', { optional: true }).catch(() => '')
    ])
    if (disposed) return

    const doc = new DOMParser().parseFromString(html, 'text/html')
    const call = doc.getElementById('call')
    if (!call) throw new Error('explore markup not found')

    // 先把作用域样式挂进 head，再插入原始 DOM，避免无样式内容闪出。
    styleEl = document.createElement('style')
    // dropFontFace：全站共享 /assets/kuai-le.css，跳过旧版探索页的重复字体声明
    styleEl.textContent = scopeCss(css, '.explore-root', { dropFontFace: true })
    document.head.appendChild(styleEl)

    // 同步注入 Apple 风格暖金流光浮起动效样式（.object-highlight 命名空间独立，与主页零冲突）
    if (hlCss) {
      highlightStyleEl = document.createElement('style')
      highlightStyleEl.textContent = hlCss
      document.head.appendChild(highlightStyleEl)
    }

    host.value.appendChild(document.importNode(call, true))

    await loadScript(EXPLORE_ASSET_BASE + 'explore.js')
    if (disposed) return
    // 探索页 DOM 是后挂进来的：挂完再把模式属性补写到 #call 上，并按偏好对齐朗读开关
    applyUserMode()
    applySpeechPref()
    status.value = 'ready'
    if (firstView) present({ detail: { view: firstView } })
    else if (showStart.value && state.page === 'explore' && !document.hidden && !state.settings
      && !params.has('overlay') && !params.has('stage') && !state.activeQuest) {
      camera({ automatic: true })
    }
  } catch (err) {
    if (disposed) return
    status.value = 'failed'
    askForHelp('load')
  } finally {
    clearTimeout(loadingTimer)
  }
})

onBeforeUnmount(() => {
  disposed = true
  checkController.abort()
  window.removeEventListener('pointatlas:show-home', present)
  window.removeEventListener('pointatlas:service-issue', stageIssue)
  document.removeEventListener('visibilitychange', visibility)
  leaveCamera()
  clearTimeout(loadingTimer)
  styleEl?.remove()
  highlightStyleEl?.remove()
  scriptEl?.remove()
})
</script>

<template>
  <div ref="host" class="explore-root" :data-status="status"></div>
  <QuestionSuggestions v-if="status === 'ready'" />
  <template v-if="status === 'ready' && state.page === 'explore'">
    <CameraStart v-if="safety || opening || cameraStream" :stream="safety ? null : cameraStream" :controls="controls"
      :issue="issueText[serviceIssue]" :checking="checking" :can-play="serviceIssue !== 'unreachable'"
      @check="inspectServices" @example="openOffline" @video-error="videoUnavailable"
      :safety="safety" @confirm="answerSafety(true)" @samples="samples" @flip="camera({ flip: true })" />
    <PointStart v-else-if="showStart && (!state.activeQuest || demo)" :controls="controls" @camera="camera()"
      :camera-issue="cameraIssue" :issue="issueText[serviceIssue]" :checking="checking"
      :can-play="serviceIssue !== 'unreachable'" @check="inspectServices" @example="openOffline" @photo-error="askForHelp('photo')" />
  </template>
  <div v-if="status !== 'ready'" role="status" class="explore-loading">
    <strong>{{ status === 'failed' ? '探索画面加载失败' : slow ? '探索画面加载有点慢' : '正在准备探索画面…' }}</strong>
    <template v-if="(status === 'failed' || slow) && state.userMode === 'parent'">
      <p>探索服务还没连上。可以先看示例图，连接后再点图提问。</p>
      <div class="loading-actions">
        <button type="button" :aria-expanded="previewOnly" @click="previewOnly = !previewOnly">
          {{ previewOnly ? '收起示例图' : '查看示例图' }}
        </button>
        <a href="">重新加载</a>
      </div>
      <img v-if="previewOnly" :src="fallbackPhoto" alt="小猫示例图" />
    </template>
    <a v-else-if="status === 'failed' || slow" href="">重新加载</a>
  </div>
</template>

<style scoped>
.explore-loading {
  position: fixed; inset: calc(var(--topbar-h, 68px) + 14px) 16px 12px;
  display: flex; flex-direction: column; align-items: center; justify-content: safe center;
  text-align: center; line-height: 1.8; overflow-y: auto;
  color: #345672; font-size: 17px;
}
.explore-loading strong { font-size: 23px; }
.loading-actions { display: flex; gap: 20px; align-items: center; }
.loading-actions button {
  border: 0; border-radius: 22px; padding: 0 20px; min-height: 46px;
  background: #1768d3; color: white; font: inherit; cursor: pointer;
}
.explore-loading img { width: min(500px, 92%); margin-top: 16px; border-radius: 18px; }
.home:not([data-page="explore"]) .explore-loading { display: none; }
</style>
