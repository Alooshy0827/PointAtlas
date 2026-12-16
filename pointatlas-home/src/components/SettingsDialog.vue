<script setup>
// 设置：全站唯一入口（顶栏齿轮，三个页面都在）。分组：家长与模式 / 新手教程 / 声音与讲解 / 隐私与数据 / 关于。
// 看山自己那张设置卡（讲解风格、提问频次、镜头方向、图鉴）仍由探索页脚本管，这里给一个入口过去。
import { ref, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { state, clearAll, toggleUserMode, openPage, restPrefs, updateRestPrefs, usageToday } from '../store/home.js'
import { requestTutorial } from '../lib/onboarding.js'
import { writeJSON } from '../lib/storage.js'
import { useEscape } from '../lib/useEscape.js'
import { KEYS } from '../config.js'

const build = __HOME_BUILD__
const dialog = ref(null)
const opener = document.activeElement
const background = []

// 开关项会动态增减或禁用。每次按 Tab 只在当前可用的控件中循环。
function loopTab(event) {
  const buttons = [...dialog.value.querySelectorAll('button:not(:disabled)')]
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

function watch(variant) {
  state.settings = false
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
  const trigger = opener?.matches?.('.topbar-settings') ? opener : document.querySelector('.topbar-settings')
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
    <div ref="dialog" class="h-sheet paper-sheet" @keydown.tab="loopTab" role="dialog" aria-modal="true" aria-labelledby="settings-title">
      <div class="h-sheet-head">
        <h2 id="settings-title">设置</h2>
        <button type="button" class="x" aria-label="关闭" @click="state.settings = false">×</button>
      </div>

      <div class="h-sheet-body">
        <!-- 1 家长与模式 -->
        <section class="panel">
          <p class="panel-label">家长与模式</p>
          <div class="row">
            <span>当前：{{ state.userMode === 'parent' ? '家长模式' : '儿童模式' }}</span>
            <button type="button" class="h-chip" @click="switchMode">
              {{ state.userMode === 'parent' ? '切回儿童模式' : '切到家长模式' }}
            </button>
          </div>
          <p class="note-fallback">
            儿童模式下，知乎外链、发问、分享、周报、埋宝和清空数据都收起来了；切到家长模式要长按三秒再答一道加法。
          </p>

          <!-- 护眼与时长提醒：家长可调；儿童态不渲染整张设置弹窗，无入口可改 -->
          <div class="row">
            <span>护眼与时长提醒</span>
            <button
              type="button"
              class="h-chip"
              :aria-pressed="rest.enabled"
              @click="setRest({ enabled: !rest.enabled })"
            >
              {{ rest.enabled ? '已开启' : '已关闭' }}
            </button>
          </div>
          <div class="row">
            <span>护眼提醒间隔</span>
            <span class="rest-opts">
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
            <span class="rest-opts">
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
          <p class="note-fallback">
            只提醒、不锁定：到点弹一张提醒卡，儿童点「知道了」就能继续用；儿童态没有任何入口能改这些设置。
            默认每 20 分钟护眼提醒、每日累计 20 分钟提醒。今天已用约 {{ usedMin }} 分钟。
          </p>
        </section>

        <!-- 2 新手教程（家长专属） -->
        <section class="panel" data-parent-only>
          <p class="panel-label">新手教程</p>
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
          <p v-if="saved" class="note-fallback" role="status">{{ saved }}</p>
        </section>

        <!-- 4 隐私与数据 -->
        <section class="panel">
          <p class="panel-label">隐私与数据</p>
          <div class="row">
            <span>本机记忆与印章</span>
            <span v-if="!confirmClear">
              <button type="button" class="h-chip" data-ask-clear data-parent-only @click="askClear">清空…</button>
            </span>
            <span v-else>
              <button type="button" class="h-chip" data-cancel-clear @click="cancelClear">取消</button>
              <button type="button" class="h-chip is-danger" @click="doClear">确认清空</button>
            </span>
          </div>
          <p class="note-fallback">
            指间万象不需要登录，也没有服务端账号。图鉴与陪伴记忆只存在这台设备的浏览器里，
            换设备不会自动同步；照片不会长期保存。清空后无法恢复。
          </p>
        </section>

        <!-- 5 关于 -->
        <section class="panel">
          <p class="panel-label">关于</p>
          <p class="note-fallback">首页构建 {{ build.commit }}{{ build.dirty ? '（有本地改动）' : '' }} · {{ new Date(build.build_time).toLocaleString('zh-CN') }}</p>
          <p class="note-fallback">
            讲解里的知乎内容会标明答主与原文出处；第三方 AI 补充会单独标注。发问与分享都要家长确认，不会自动发帖。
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
