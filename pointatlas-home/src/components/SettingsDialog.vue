<script setup>
// 设置：全站唯一入口（顶栏齿轮，三个页面都在）。分组：家长与模式 / 教程 / 声音与讲解 / 隐私与数据 / 素材与署名 / 关于。
// 看山自己那张设置卡（讲解风格、提问频次、镜头方向、图鉴）仍由探索页脚本管，这里给一个入口过去。
import { ref, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { state, clearAll, toggleUserMode, openPage, restPrefs, updateRestPrefs, usageToday } from '../store/home.js'
import { requestTutorial, resetTutorial } from '../lib/onboarding.js'
import { writeJSON } from '../lib/storage.js'
import { useEscape } from '../lib/useEscape.js'
import { KEYS } from '../config.js'
import MaterialCredits from './MaterialCredits.vue'

const build = __HOME_BUILD__
const dialog = ref(null)
const opener = document.activeElement
const background = []

// 开关项会动态增减或禁用。每次按 Tab 只在当前可用的控件中循环。
function loopTab(event) {
  const buttons = [...dialog.value.querySelectorAll('button:not(:disabled),a[href]')]
    .filter(button => button.getClientRects().length)
  const first = buttons[0]
  const last = buttons.at(-1)
  if (event.shiftKey ? event.target === first : event.target === last) {
    event.preventDefault()
    const destination = event.shiftKey ? last : first
    destination?.focus()
  }
}
const confirmClear = ref(false)
const saved = ref('')
const speechOn = ref(true)
const speechAvailable = ref(true)

// 护眼与时长提醒：家长在这里调阈值；儿童态整张设置弹窗都不渲染，没有入口可改。
const EYE_OPTIONS = [
  { v: 10, label: '10 分钟' },
  { v: 20, label: '20 分钟' },
  { v: 30, label: '30 分钟' },
  { v: 0, label: '不提醒' }
]
const DAILY_OPTIONS = [
  { v: 10, label: '10 分钟' },
  { v: 20, label: '20 分钟' },
  { v: 30, label: '30 分钟' },
  { v: 60, label: '60 分钟' },
  { v: 0, label: '不提醒' }
]
const rest = ref(restPrefs())
const usedMin = ref(0)

function refreshRest() {
  rest.value = restPrefs()
  usedMin.value = Math.round(usageToday().seconds / 60)
}

function setRest(patch) {
  rest.value = updateRestPrefs(patch)
  flashSaved('已保存')
}

function readSpeech() {
  const btn = document.getElementById('read-aloud')
  if (!btn) return speechOn.value
  speechAvailable.value = !btn.disabled
  return btn.getAttribute('aria-pressed') === 'true'
}

function flashSaved(text) {
  saved.value = text
  setTimeout(() => { if (saved.value === text) saved.value = '' }, 2200)
}

function toggleSpeech() {
  const btn = document.getElementById('read-aloud')
  if (!btn || btn.disabled) return
  btn.click()                       // 探索页脚本自己负责开合与停止朗读
  speechOn.value = readSpeech()
  state.prefs = { ...(state.prefs || {}), speech: speechOn.value }
  writeJSON(KEYS.prefs, state.prefs)
  flashSaved('已保存')
}

function switchMode() {
  state.settings = false            // 门禁弹窗单独开，别和设置叠着
  toggleUserMode()
}

async function showHome(view) {
  state.settings = false
  openPage('explore')
  await nextTick()
  window.dispatchEvent(new CustomEvent('pointatlas:show-home', { detail: { view } }))
}

function watch(variant) {
  state.settings = false
  resetTutorial(variant)
  requestTutorial(variant)
}

function openExploreSettings() {
  state.settings = false
  openPage('explore')
  setTimeout(() => {
    window.dispatchEvent(new CustomEvent('pointatlas:open-explore-settings'))
  }, 80)
}

function askClear() {
  confirmClear.value = true
  nextTick(() => dialog.value?.querySelector('[data-cancel-clear]')?.focus())
}

function doClear() {
  cancelClear()
  clearAll()
}

function cancelClear() {
  confirmClear.value = false
  nextTick(() => dialog.value?.querySelector('[data-ask-clear]')?.focus())
}

onMounted(() => {
  speechOn.value = readSpeech()
  refreshRest()
  if (!dialog.value) return
  const overlay = dialog.value.parentElement
  for (const sibling of overlay.parentElement.children) {
    if (sibling !== overlay && !sibling.inert) {
      sibling.inert = true
      background.push(sibling)
    }
  }
  dialog.value.querySelector('.x').focus({ preventScroll: true })
})

onBeforeUnmount(() => {
  for (const sibling of background) sibling.inert = false
  const trigger = opener?.isConnected && opener.matches?.('.topbar-settings, .cs-nav [aria-label="设置"]')
    ? opener : document.querySelector('.topbar-settings')
  trigger?.focus({ preventScroll: true })
})

useEscape(() => {
  if (confirmClear.value) cancelClear()
  else state.settings = false
})
</script>

<template>
  <!-- 儿童态不暴露任何功能开关：整张设置弹窗只在家长态渲染（顶栏齿轮与卡片窗的「设置」也已标成家长专属）。 -->
  <template v-if="state.userMode === 'parent'">
  <div class="overlay" @click.self="state.settings = false">
    <div ref="dialog" class="h-sheet settings-sheet" @keydown.tab="loopTab" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div class="h-sheet-head">
        <h2 id="settings-title">设置</h2>
        <span class="saved" role="status">{{ saved }}</span>
        <button type="button" class="x" aria-label="关闭" @click="state.settings = false">×</button>
      </div>

      <div class="h-sheet-body">
        <!-- 1 家长与模式 -->
        <section class="panel">
          <p class="panel-label">家长与模式</p>
          <div class="row">
            <span>当前为家长模式</span>
            <button type="button" class="h-chip" aria-describedby="settings-mode-help" @click="switchMode">
              {{ state.userMode === 'parent' ? '切回儿童模式' : '切到家长模式' }}
            </button>
          </div>
          <p id="settings-mode-help" class="note-fallback">
            儿童模式会隐藏知乎外链、发问、分享、周报、添加目标和清空数据。切回家长模式时，长按 3 秒，再解一道方程。
          </p>

          <div class="row demo-home" role="group" aria-labelledby="demo-home-title" aria-describedby="settings-home-help" data-parent-only>
            <span id="demo-home-title">演示首页</span>
            <span class="demo-actions">
              <button type="button" class="h-chip" @click="showHome('sample')">打开示例首页</button>
              <button type="button" class="h-chip" @click="showHome('camera')">全屏相机</button>
              <button type="button" class="h-chip" @click="showHome('offline')">体验完整示例</button>
            </span>
          </div>
          <p id="settings-home-help" class="note-fallback">仅本次生效。刷新后恢复默认首页，浏览器权限不变。</p>

          <!-- 护眼与时长提醒：家长可调；儿童态不渲染整张设置弹窗，无入口可改 -->
          <div class="row">
            <span>护眼与时长提醒</span>
            <button
              type="button"
              class="h-chip"
              :aria-pressed="rest.enabled"
              aria-describedby="settings-rest-help"
              @click="setRest({ enabled: !rest.enabled })"
            >
              {{ rest.enabled ? '已开启' : '已关闭' }}
            </button>
          </div>
          <p id="settings-rest-help" class="note-fallback">两项提醒默认均为 20 分钟。孩子点「知道了」就能继续使用。</p>
          <div class="row">
            <span>护眼提醒间隔</span>
            <span class="rest-opts" role="group" aria-label="护眼提醒间隔">
              <button
                v-for="opt in EYE_OPTIONS"
                :key="opt.v"
                type="button"
                class="h-chip"
                :aria-pressed="rest.eyeMin === opt.v"
                :disabled="!rest.enabled"
                @click="setRest({ eyeMin: opt.v })"
              >{{ opt.label }}</button>
            </span>
          </div>
          <div class="row">
            <span>每日时长提醒</span>
            <span class="rest-opts" role="group" aria-label="每日时长提醒" aria-describedby="settings-usage">
              <button
                v-for="opt in DAILY_OPTIONS"
                :key="opt.v"
                type="button"
                class="h-chip"
                :aria-pressed="rest.dailyMin === opt.v"
                :disabled="!rest.enabled"
                @click="setRest({ dailyMin: opt.v })"
              >{{ opt.label }}</button>
            </span>
          </div>
          <p id="settings-usage" class="note-fallback">今天已用约 {{ usedMin }} 分钟。</p>
        </section>

        <!-- 2 教程（家长专属） -->
        <section class="panel" data-parent-only>
          <p class="panel-label">教程</p>
          <div class="row">
            <span>随时重看</span>
            <span>
              <button type="button" class="h-chip" @click="watch('child')">重看儿童版</button>
              <button type="button" class="h-chip" @click="watch('parent')">看家长版</button>
            </span>
          </div>
        </section>

        <!-- 3 声音与讲解 -->
        <section class="panel">
          <p class="panel-label">声音与讲解</p>
          <div class="row">
            <span>自动朗读</span>
            <button
              type="button"
              class="h-chip"
              :aria-pressed="speechOn"
              :disabled="!speechAvailable"
              @click="toggleSpeech"
            >
              {{ !speechAvailable ? '此设备暂不支持' : speechOn ? '已开启' : '已关闭' }}
            </button>
          </div>
          <div class="row">
            <span>讲解风格、提问频次、镜头方向</span>
            <button type="button" class="h-chip" @click="openExploreSettings">去调整</button>
          </div>
        </section>

        <!-- 4 隐私与数据 -->
        <section class="panel">
          <p class="panel-label">隐私与数据</p>
          <div class="row">
            <span>本机记忆与印章</span>
            <span v-if="!confirmClear">
              <button type="button" class="h-chip" aria-describedby="settings-data-help" data-ask-clear data-parent-only @click="askClear">清空…</button>
            </span>
            <span v-else>
              <button type="button" class="h-chip" data-cancel-clear @click="cancelClear">取消</button>
              <button type="button" class="h-chip is-danger" @click="doClear">确认清空</button>
            </span>
          </div>
          <p id="settings-data-help" class="note-fallback">
            无需登录。图鉴与陪伴记忆保存在本机浏览器里，换设备不会自动同步。清空后无法恢复。
          </p>
        </section>

        <MaterialCredits :allow-links="state.userMode === 'parent'" />
        <!-- 关于 -->
        <section class="panel">
          <p class="panel-label">关于</p>
          <p class="note-fallback">首页构建 {{ build.commit }}{{ build.dirty ? '（有本地改动）' : '' }} · {{ new Date(build.build_time).toLocaleString('zh-CN') }}</p>
          <p class="note-fallback">
            讲解会标明知乎答主与原文出处，第三方 AI 补充会另作标注。发问与分享都需家长确认，不会自动发帖。
          </p>
        </section>
      </div>

      <div class="h-sheet-foot">
        <button type="button" class="h-pill solid" @click="state.settings = false">好了</button>
      </div>
    </div>
  </div>
  </template>
</template>

<style scoped>
/* 设置只用一层纸面。头、滚动区、页脚各占一行，滚动时不互相覆盖。 */
.overlay {
  align-items: center;
  padding: max(12px, env(safe-area-inset-top)) max(10px, env(safe-area-inset-right))
    max(12px, env(safe-area-inset-bottom)) max(10px, env(safe-area-inset-left));
}
.h-sheet.settings-sheet {
  --pad: clamp(16px, 4vw, 30px);
  --choice: #1163d1;
  --muted-ink: #52677d;
  container: settings / inline-size;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr) auto;
  width: min(100%, 692px);
  height: min(90dvh, 880px);
  max-height: 100%;
  overflow: hidden;
  border: 0;
  border-radius: 28px;
  background: #fffdf8;
  color: #183659;
  box-shadow: 0 16px 52px #102d4d33;
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
.settings-sheet .h-sheet-head, .settings-sheet .h-sheet-foot {
  margin: 0;
  padding: 12px var(--pad);
  border: 0;
  box-shadow: none;
}
.settings-sheet .h-sheet-head { border-bottom: 1px solid #e5e9ec; }
.settings-sheet .h-sheet-head h2 { font: 400 26px/1.3 var(--hand); }
.saved { color: var(--choice); font: 600 14px/1.4 var(--body); }
.settings-sheet .h-sheet-foot {
  padding-bottom: 16px;
  border-top: 1px solid #e5e9ec;
}
.settings-sheet .h-sheet-body {
  min-height: 0;
  padding: 20px var(--pad) 24px;
  gap: 24px;
  overflow-y: auto;
  overscroll-behavior: contain;
  scroll-padding-block: 14px;
  scrollbar-width: thin;
  scrollbar-color: #c4d2df transparent;
}
.settings-sheet .panel {
  --row-space: 17px;
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
  padding: 0;
  border-radius: 0;
  background: transparent;
  box-shadow: none;
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
.settings-sheet .panel + .panel {
  padding-top: 22px;
  border-top: 1px solid #bed0df;
}
.settings-sheet .panel-label {
  display: flex;
  align-items: center;
  gap: 9px;
  margin: 0 0 5px;
  color: #173958;
  font: 400 20px/1.4 var(--hand);
}
.settings-sheet .panel-label::before {
  content: "";
  width: 5px;
  height: 18px;
  border-radius: 4px;
  background: #ffd365;
}
.settings-sheet .row {
  margin: 0;
  flex-wrap: wrap;
  gap: 10px 16px;
  font: 500 16px/1.5 var(--body);
}
.settings-sheet .row > span + span {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.settings-sheet .note-fallback {
  margin: 0;
  overflow-wrap: anywhere;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--muted-ink);
  font: 400 14px/1.65 var(--body);
}
/* 分隔线属于下一行。上一行有说明时，说明紧跟自己的控件。 */
.settings-sheet .row + .row,
.settings-sheet .note-fallback + .row {
  border-top: 1px solid #d5dfe8;
  margin-top: calc(var(--row-space) - 7px);
  padding-top: var(--row-space);
}

/* 真实触控高度不小于 44px，不需要把伪元素的点击区延伸到相邻行。 */
.settings-sheet button::after { content: none; }
.settings-sheet .h-chip, .settings-sheet .h-pill, .settings-sheet .x {
  min-height: 44px;
  justify-content: center;
  border: 0;
  border-radius: 999px;
  background: #eaf2fd;
  color: #18579f;
  padding: 8px 16px;
  box-shadow: none;
  font: 600 15px/1.35 var(--body);
  -webkit-backdrop-filter: none;
  backdrop-filter: none;
}
.settings-sheet .x { width: 44px; padding: 0; font-size: 24px; color: #435b74; background: #eff2f4; }
.settings-sheet .rest-opts .h-chip { padding-inline: 12px; font-size: 14px; background: #eef1f4; color: #354f6b; }
.settings-sheet .h-chip:hover:enabled, .settings-sheet .x:hover { background: #dceafe; }
.settings-sheet .h-chip[aria-pressed="true"], .settings-sheet .h-pill.solid {
  color: white;
  background: var(--choice);
}
.settings-sheet .h-pill.solid { min-width: 122px; font-size: 16px; }
.settings-sheet .h-chip[aria-pressed="true"]:hover:enabled, .settings-sheet .h-pill.solid:hover { background: #0956b9; }
.settings-sheet .h-chip.is-danger { color: #a12f27; background: #ffe9e5; }
.settings-sheet .h-chip.is-danger:hover:enabled { background: #ffd8cf; }
.settings-sheet .h-chip:disabled { cursor: not-allowed; opacity: .56; }
.settings-sheet button:focus-visible { outline: 3px solid #206ed1; outline-offset: 3px; }

@container settings (max-width: 590px) {
  .settings-sheet .panel { --row-space: 14px; }
  .settings-sheet .row:has(.rest-opts, .demo-actions) { flex-direction: column; align-items: stretch; }
  .settings-sheet .row .rest-opts { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .settings-sheet .row .rest-opts:has(:nth-child(5)) { grid-template-columns: repeat(5, minmax(0, 1fr)); }
  .settings-sheet .rest-opts .h-chip { padding-inline: 3px; }
  .demo-actions .h-chip { flex: 1 0 auto; }
  .settings-sheet .h-pill.solid { width: 100%; }
}
@container settings (max-width: 390px) {
  .settings-sheet .row .rest-opts:has(:nth-child(5)) { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .settings-sheet .h-chip { padding-inline: 12px; font-size: 14px; }
  .settings-sheet .row { font-size: 15px; gap: 8px; }
}
@media (max-height: 550px) {
  .h-sheet.settings-sheet { height: 100%; border-radius: 20px; }
  .settings-sheet .h-sheet-head, .settings-sheet .h-sheet-foot { padding-block: 6px; }
  .settings-sheet .h-sheet-body { padding-block: 14px; }
}
</style>
