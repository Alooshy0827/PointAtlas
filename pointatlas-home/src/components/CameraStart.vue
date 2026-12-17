<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { cameraPoint } from '../lib/sample-point.js'
import { openPage, state, toast, toggleUserMode } from '../store/home.js'
import { requestTutorial } from '../lib/onboarding.js'
import TutorialIcon from './TutorialIcon.vue'
import { EXPLORE_ASSET_BASE } from '../config.js'
import StartKanshan from './StartKanshan.vue'
import StartupNotice from './StartupNotice.vue'

const props = defineProps({
  stream: Object,
  safety: Boolean,
  issue: String,
  checking: Boolean,
  canPlay: Boolean,
  controls: { type: Object, required: true }
})
const emit = defineEmits(['samples', 'flip', 'confirm', 'example', 'check', 'video-error'])
const dismissed = ref(false)
const video = ref(null)
const pending = ref(false)

async function point(event) {
  const view = video.value
  if (!view || pending.value || !props.stream) return
  const pos = cameraPoint(event, view.getBoundingClientRect(), view.videoWidth, view.videoHeight)
  if (!pos) return
  pending.value = true
  try {
    await props.controls.pointCamera(pos)
  } catch {
    toast('没有拍清楚，再点一次试试。')
  } finally {
    pending.value = false
  }
}
function album() {
  document.getElementById('btn-album')?.click()
}
// 全屏相机盖着常规顶栏，沿用同一套分模式教程。
function openTutorial() {
  requestTutorial(state.userMode === 'parent' ? 'parent' : 'child')
}
// 相机页导航也保留「探索」这一项（当前正在选的页面），和顶栏三个页面保持一致。
function openExplore() {
  if (state.page === 'explore') {
    window.location.reload()
    return
  }
  openPage('explore')
}
function escape(event) {
  if (event.key === 'Escape' && !event.defaultPrevented && !state.settings && !state.parentGate
    && !state.restReminder && !state.modeSwitch && state.userMode === 'parent') emit('samples')
}
onMounted(() => window.addEventListener('keydown', escape))
onBeforeUnmount(() => window.removeEventListener('keydown', escape))
</script>

<template>
  <main class="camera-start" aria-label="全屏相机" :class="{ 'cs-permission': !stream }">
    <button v-if="stream" class="cs-view" aria-label="点一下实景里好奇的地方" type="button"
      :disabled="pending" @click="point">
      <video ref="video" :srcObject.prop="stream" autoplay muted playsinline
        aria-hidden="true" @error="emit('video-error')"></video>
    </button>
    <nav class="cs-nav" aria-label="相机快捷导航">
      <button type="button" aria-current="page" @click="openExplore" title="探索" aria-label="探索">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4.6c4.3 0 7.8 2.9 7.8 6.4s-3.5 6.4-7.8 6.4c-.8 0-1.5-.1-2.2-.3l-3.6 1.9.7-3.2C5.2 14.9 4.2 13.1 4.2 11c0-3.5 3.5-6.4 7.8-6.4z"/></svg>
        <span>探索</span>
      </button>
      <button v-if="state.userMode === 'parent'" type="button" @click="emit('samples')" title="看示例图" aria-label="看示例图">
        <img class="cs-thumb" :src="EXPLORE_ASSET_BASE + 'sample-eaves.jpg'" alt="" />
        <span>示例图</span>
      </button>
      <button type="button" @click="openPage('journal')" title="手记" aria-label="手记">
        <svg viewBox="0 0 24 24"><rect x="4" y="3" width="16" height="18" rx="3"/><path d="M8 3v18m4-12h5m-5 5h3"/></svg>
        <span>手记</span>
      </button>
      <button type="button" @click="openPage('map')" title="藏宝图" aria-label="藏宝图">
        <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9.2"/><path d="m16.8 7.2-3 6.6-6.6 3 3-6.6Z"/></svg>
        <span>藏宝图</span>
      </button>
      <button type="button" class="cs-tutorial" aria-label="教程" title="教程" @click="openTutorial">
        <TutorialIcon />
        <span>教程</span>
      </button>
      <button type="button" class="cs-mode" @click="toggleUserMode"
        :aria-label="state.userMode === 'child' ? '儿童模式，切换家长模式' : '家长模式，切换儿童模式'">
        <img :src="EXPLORE_ASSET_BASE + 'kanshan-line-front.png'" alt="" />
        <span>{{ state.userMode === 'child' ? '儿童' : '家长' }}</span>
        <svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>
      </button>
      <button v-if="state.userMode === 'parent'" type="button" aria-label="设置" title="设置" @click="state.settings = true">
        <svg viewBox="0 0 24 24"><path d="M4 6h7m5 0h4M4 12h2m5 0h9M4 18h9m5 0h2"/><circle cx="13.5" cy="6" r="2.2"/><circle cx="8.5" cy="12" r="2.2"/><circle cx="15.5" cy="18" r="2.2"/></svg>
      </button>
    </nav>
    <div v-if="!stream" class="cs-wait" aria-live="polite">
      <div class="cs-guide">
        <StartKanshan :controls="controls" />
        <div>
          <strong>{{ safety ? '准备好再开相机' : '请和大人一起确认相机权限' }}</strong>
          <p>先停下来，在安全的地方站稳。</p>
          <p>只拍物品，避开人脸、姓名和住址。</p>
        </div>
      </div>
      <small>请和大人一起决定。点画面才会拍下并上传这一张照片，<wbr>不会开启麦克风。</small>
      <StartupNotice v-if="state.userMode === 'parent' && issue" :show-action="false" :issue="issue" :checking="checking" :can-play="canPlay"
        @show="emit(canPlay ? 'example' : 'samples')" @check="emit('check')" />
      <div class="cs-options">
        <button v-if="safety" class="cs-skip cs-ready" type="button" @click="emit('confirm')">我站稳了，打开相机</button>
        <button class="cs-skip" type="button" @click="emit(issue && canPlay ? 'example' : 'samples')">先看示例图</button>
        <button class="cs-skip" type="button" @click="emit('samples'); album()">选照片</button>
      </div>
    </div>
    <StartupNotice v-else-if="state.userMode === 'parent' && issue && !dismissed" live :issue="issue" :checking="checking" :can-play="canPlay"
      @show="emit(canPlay ? 'example' : 'samples')" @check="emit('check')" @close="dismissed = true" />
    <StartKanshan v-if="stream" class="cs-partner" :controls="controls" pose="point" />
    <span v-if="stream" class="cs-reminder">先站稳，只拍物品，避开人脸和住址</span>
    <div v-if="stream" class="cs-tools">
      <button type="button" @click="album" aria-label="从相册选照片" title="选照片">
        <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m3 17 5-4 4 3 5-6 4 5"/></svg>
      </button>
      <p>好奇哪儿？指给我看！</p>
      <button type="button" @click="emit('flip')" aria-label="切换镜头" title="切换镜头">
        <svg viewBox="0 0 24 24"><path d="M3 11a9 9 0 0 1 15-6l2 3m0-5v5h-5M21 13a9 9 0 0 1-15 6l-2-3m0 5v-5h5"/><circle cx="12" cy="12" r="2"/></svg>
      </button>
    </div>
  </main>
</template>

<style scoped>
.camera-start {
  position: fixed; inset: 0; z-index: 116;
  background: #142132; color: white; isolation: isolate;
}
.camera-start button { color: inherit; border: 0; cursor: pointer; touch-action: manipulation; }
.cs-view, .cs-view video { position: absolute; inset: 0; height: 100%; width: 100%; object-fit: cover; padding: 0; background: transparent; }
.cs-view video { pointer-events: none; }
.camera-start::after {
  content: ""; position: absolute; inset: 0; pointer-events: none;
  background: linear-gradient(#07122035, transparent 18%, transparent 70%, #06111e66);
}
.cs-nav, .cs-tools button, .cs-tools p {
  background: #102035ac; backdrop-filter: blur(12px);
  display: flex; place-items: center; justify-content: center;
  font: 400 17px/1.2 var(--hand); border-radius: 32px; min-height: 48px;
}
.cs-nav {
  position: absolute; z-index: 1; top: calc(16px + env(safe-area-inset-top)); left: max(14px, env(safe-area-inset-left));
  padding: 4px; border: 1px solid #ffffff3b; gap: 2px; font-size: 16px;
}
.cs-permission .cs-nav { background: white; border-color: var(--atlas-rule); box-shadow: var(--atlas-lift); }
.cs-nav button {
  display: inline-flex; align-items: center; justify-content: center;
  gap: 6px; padding: 0 12px; border-radius: 24px; min-height: 44px; min-width: 44px;
}
.cs-nav button:has(.cs-thumb) { padding-left: 5px; }
.cs-nav button[aria-current="page"] { color: #0963cb; }
.camera-start:not(.cs-permission) .cs-nav button[aria-current="page"] { color: #ffda66; }
.camera-start:not(.cs-permission) .cs-tutorial { --tutorial-accent: #ffda66; }
.cs-nav button:hover, .cs-nav .cs-mode { background: #ffffff24; }
.cs-permission .cs-nav button:hover, .cs-permission .cs-nav .cs-mode { background: #e9f2ff; color: #1364ce; }
.cs-nav .cs-mode { padding: 0 8px; gap: 4px; }
.cs-nav .cs-mode svg { width: 15px; }
.cs-mode img { width: 30px; height: 30px; object-fit: contain; background: #fff; border-radius: 50%; }
.cs-thumb { width: 40px; height: 32px; object-fit: cover; border: 2px solid white; border-radius: 12px; }
.cs-options { display: flex; justify-content: center; flex-wrap: wrap; gap: 14px; }
.cs-options:empty { display: none; }
.cs-tools {
  position: absolute; z-index: 1; inset: auto 0 calc(24px + env(safe-area-inset-bottom));
  display: flex; align-items: center; justify-content: center; gap: clamp(10px, 3vw, 28px);
  pointer-events: none;
}
.cs-tools button { width: 50px; height: 50px; pointer-events: auto; }
.cs-tools p { margin: 0; padding: 0 clamp(10px, 3vw, 24px); font-size: clamp(16px, 4vw, 21px); }
.camera-start svg { width: 25px; height: 25px; fill: none; stroke: currentColor; stroke-linecap: round; stroke-linejoin: round; stroke-width: 1.8; }
.cs-reminder {
  position: absolute; z-index: 1; right: 16px; top: calc(19px + env(safe-area-inset-top));
  padding: 10px 16px; font: 400 16px/1.4 var(--hand); background: #102035b8;
  border-radius: 22px; pointer-events: none;
}
.cs-permission {
  background: var(--atlas-grid), var(--atlas-page);
  color: #183659;
  overflow-y: auto;
}
.cs-permission::after { display: none; }
.cs-wait {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: clamp(16px, 3.4dvh, 30px); min-height: 100%; padding: min(21dvh, 180px) 18px max(26px, env(safe-area-inset-bottom));
}
.cs-guide { display: flex; align-items: center; gap: clamp(18px, 4vw, 50px); }
.cs-guide .start-kanshan { --fox-size: clamp(100px, 22dvh, 184px); }
.cs-partner {
  position: absolute; z-index: 1; --fox-size: clamp(96px, 18dvh, 158px);
  bottom: calc(26px + env(safe-area-inset-bottom)); left: max(4vw, env(safe-area-inset-left));
  filter: drop-shadow(0 4px 7px #06111e65);
}
.cs-guide strong { display: block; margin-bottom: .56em; color: #1466d4; font: 400 clamp(22px, 3.2vw, 42px)/1.28 var(--hand); text-wrap: balance; }
.cs-guide p { margin: 0; line-height: 1.75; font-size: clamp(16px, 1.8vw, 22px); }
.cs-wait small { font: 400 15px/1.65 system-ui, sans-serif; color: #53677a; text-align: center; text-wrap: balance; }
.cs-wait .cs-skip {
  background: white; color: #234c74; font: 400 18px/1.3 var(--hand);
  border: 1px solid #bed5f1; border-radius: 18px; box-shadow: var(--atlas-lift); min-height: 50px; padding: 0 24px;
}
.cs-wait .cs-skip:hover { background: #ebf5ff; }
.cs-wait .cs-ready { background: var(--atlas-blue); color: #fff; border-color: transparent; box-shadow: 0 4px 12px #0066f522; }
.cs-wait .cs-ready:hover { background: #0b55bf; }
.cs-permission:has(.cs-ready) .cs-wait { padding-top: calc(90px + env(safe-area-inset-top)); }
@media (max-width: 800px) {
  .cs-nav { font-size: 15px; }
  .cs-nav button { padding: 0 9px; }
  .cs-reminder { top: auto; bottom: calc(86px + env(safe-area-inset-bottom)); right: 50%; transform: translateX(50%); white-space: nowrap; font-size: 14px; }
}
@media (max-width: 600px) {
  .cs-nav { left: 50%; transform: translateX(-50%); max-width: 98vw; gap: 0; }
  .cs-nav button { flex-direction: column; font-size: 12px; line-height: 1; gap: 2px; min-width: 53px; padding: 3px 6px; }
  .cs-nav .cs-mode { flex-direction: row; padding-inline: 6px; }
  .cs-nav .cs-mode img { width: 26px; height: 26px; }
  .cs-thumb { width: 32px; height: 24px; border-width: 1px; border-radius: 7px; }
  .cs-nav button svg { width: 23px; height: 23px; }
  .cs-wait { padding-top: 26dvh; }
  .cs-guide { flex-direction: column; text-align: center; }
  .cs-guide .start-kanshan { --fox-size: min(112px, 15dvh); }
  .cs-partner { --fox-size: clamp(84px, 13dvh, 122px); bottom: calc(150px + env(safe-area-inset-bottom)); }
  .cs-wait small { max-width: 22em; font-size: 14px; }
  .cs-options { flex-direction: column; }
}
@media (max-width: 435px) {
  .cs-nav button { min-width: clamp(43px, 13vw, 53px); padding-inline: 3px; white-space: nowrap; }
  .cs-nav .cs-mode { flex-direction: column; padding-inline: 3px; }
  .cs-nav .cs-mode svg { display: none; }
  .cs-nav .cs-mode img { width: 23px; height: 23px; }
}
@media (max-height: 480px) {
  .cs-guide .start-kanshan { --fox-size: 80px; }
  .cs-wait { padding-top: 12px; gap: 10px; }
}
@media (min-width: 1700px) {
  .cs-guide strong { font-size: clamp(36px, 3.6vw, 64px); }
  .cs-guide p { font-size: clamp(22px, 2vw, 32px); }
  .cs-wait small { font-size: 18px; }
  .cs-wait .cs-skip { font-size: 24px; min-height: 64px; padding: 0 32px; }
  .cs-guide .start-kanshan { --fox-size: clamp(140px, 23dvh, 240px); }
}
</style>
