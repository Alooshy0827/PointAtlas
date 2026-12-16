<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { state, openPage, treasureStats, toggleUserMode } from '../store/home.js'
import { requestTutorial } from '../lib/onboarding.js'
import { EXPLORE_ASSET_BASE } from '../config.js'

// 三个独立页面：探索是默认页，放在最左边；手记与藏宝图各自一页。
// 图标走微信那套语言：平时细线描边，选中整枚实心填色，不带文字（title / aria-label 说明）。
const TABS = [
  { id: 'explore', name: '探索' },
  { id: 'journal', name: '手记' },
  { id: 'map', name: '藏宝图' }
]
const active = computed(() => state.page)
const mapFound = computed(() => treasureStats().found)
const hasQuest = computed(() => !!state.activeQuest)
const isParent = computed(() => state.userMode === 'parent')
const modeLabel = computed(() => (isParent.value ? '家长' : '儿童'))
const modeTitle = computed(() => (isParent.value
  ? '家长模式：点一下切回儿童模式'
  : '儿童模式：点这里由家长解锁'))
const kanshanImgUrl = EXPLORE_ASSET_BASE + 'kanshan-line-front.png'
const barEl = ref(null)
const searchInputEl = ref(null)
const searchQuery = ref('')
const searchOpen = ref(false)
const compact = ref(false)
let fitFrame = 0
let barObserver = null

// 只有用户重复点当前的「探索」才刷新。设置、任务等内部跳转仍用 openPage。
function selectTab(page) {
  if (page === 'explore' && state.page === 'explore') {
    window.location.reload()
    return
  }
  openPage(page)
}

// 顶栏实际高度会随儿童/家长模式与字号变化（儿童态按钮 48px，家长态 40px）。
// 把实测内容高度写回 --topbar-h，探索页顶部安全距离、手记/藏宝图页起点才能始终对齐。
function syncTopbarHeight() {
  if (typeof window === 'undefined') return
  const el = barEl.value
  if (!el) return
  const host = el.closest?.('.home')
  if (!host?.style) return
  const box = el.getBoundingClientRect?.()
  const height = box && box.height > 0 ? box.height : Number(el.offsetHeight) || 0
  const style = typeof window.getComputedStyle === 'function' ? window.getComputedStyle(el) : null
  const paddingTop = style ? parseFloat(style.paddingTop) || 0 : 0
  // CSS 的 top 计算会再加一次 env(safe-area-inset-top)，这里扣掉它，避免刘海屏重复计算。
  const safeTop = Math.max(0, paddingTop - 6)
  const baseHeight = height - safeTop
  if (baseHeight > 0) host.style.setProperty('--topbar-h', Math.round(baseHeight) + 'px')
}

// 顶栏带文字说明的按钮（页签、新手教程、模式）在空间不足时统一下沉为纯图标，
// aria-label / title 仍保留含义；搜索框在窄屏另有搜索图标入口。
function fitTopbar() {
  if (typeof window === 'undefined') return
  syncTopbarHeight()
  cancelAnimationFrame(fitFrame)
  compact.value = false
  fitFrame = requestAnimationFrame(() => {
    const el = barEl.value
    if (!el) return
    syncTopbarHeight()
    const overflow = el.scrollWidth > el.clientWidth + 1
    if (overflow) compact.value = true
  })
}

function openZhihuSearch() {
  const q = searchQuery.value.trim()
  if (!q) {
    searchInputEl.value?.focus?.()
    return
  }
  const url = 'https://www.zhihu.com/search?type=content&q=' + encodeURIComponent(q)
  try {
    window.open(url, '_blank', 'noopener,noreferrer')
  } catch {}
  searchQuery.value = ''
  searchOpen.value = false
}

function expandMobileSearch() {
  searchOpen.value = true
  nextTick(() => searchInputEl.value?.focus?.())
}

function collapseMobileSearch() {
  searchOpen.value = false
}

watch(isParent, parent => {
  if (!parent) searchOpen.value = false
})
watch(
  [isParent, active, mapFound, hasQuest, () => state.journal.length],
  () => nextTick(fitTopbar)
)

onMounted(() => {
  fitTopbar()
  window.addEventListener('resize', fitTopbar)
  if (typeof ResizeObserver === 'function' && barEl.value) {
    barObserver = new ResizeObserver(() => fitTopbar())
    barObserver.observe(barEl.value)
  }
  if (typeof document !== 'undefined' && document.fonts?.ready?.then) {
    document.fonts.ready.then(() => fitTopbar()).catch(() => {})
  }
})

onBeforeUnmount(() => {
  cancelAnimationFrame(fitFrame)
  window.removeEventListener('resize', fitTopbar)
  barObserver?.disconnect?.()
  barObserver = null
})

// 儿童态右上角只留「新手教程」和模式开关：齿轮是家长入口，儿童态由样式收掉。
// 每次主动打开都从儿童版第一步开始。
function replayTutorial() {
  requestTutorial('child')
}
</script>

<template>
  <header ref="barEl" class="topbar" :data-compact="compact ? 'true' : 'false'">
    <span class="start-brand">指间万象</span>
    <div class="switcher" role="tablist" aria-label="页面切换">
      <button
        v-for="tab in TABS"
        :key="tab.id"
        type="button"
        role="tab"
        class="switcher-tab"
        :aria-selected="active === tab.id"
        :aria-label="tab.name"
        :title="tab.id === 'explore' && active === tab.id ? '刷新探索页' : tab.name"
        @click="selectTab(tab.id)"
      >
        <svg class="tab-ico" viewBox="0 0 24 24" aria-hidden="true">
          <!-- 探索：聊天气泡（问看山） -->
          <g v-if="tab.id === 'explore'">
            <path class="ico-body" d="M12 4.6c4.3 0 7.8 2.9 7.8 6.4s-3.5 6.4-7.8 6.4c-.8 0-1.5-.1-2.2-.3l-3.6 1.9.7-3.2C5.2 14.9 4.2 13.1 4.2 11c0-3.5 3.5-6.4 7.8-6.4z"/>
          </g>
          <!-- 手记：线装手记本 -->
          <g v-else-if="tab.id === 'journal'">
            <rect class="ico-body" x="5.2" y="3.8" width="13.6" height="16.4" rx="2.4"/>
            <path class="ico-cut" d="M8.6 3.8v16.4M11.4 8.8h4.6M11.4 12.6h4.6M11.4 16.2h3.1"/>
          </g>
          <!-- 藏宝图：指南针 -->
          <g v-else>
            <circle class="ico-body" cx="12" cy="12" r="8.4"/>
            <path class="ico-cut" d="M15.4 8.6 13.3 13.3 8.6 15.4l2.1-4.7z"/>
          </g>
        </svg>
        <span class="tab-label">{{ tab.name }}</span>
        <span v-if="tab.id === 'journal' && state.journal.length" class="count" :aria-label="`手记 ${state.journal.length} 篇`">{{ state.journal.length }}</span>
        <span v-else-if="tab.id === 'map' && hasQuest" class="quest-pip" aria-label="有进行中的寻宝任务"></span>
        <span v-else-if="tab.id === 'map' && mapFound" class="count" :aria-label="`已点亮 ${mapFound} 处宝藏`">{{ mapFound }}</span>
      </button>
    </div>

    <!-- 家长专属：知乎搜索框。儿童态不出现，窄屏先收成搜索图标，点开再展开。 -->
    <form
      v-if="isParent"
      class="topbar-search"
      role="search"
      :data-open="searchOpen ? 'true' : 'false'"
      @submit.prevent="openZhihuSearch"
    >
      <button type="submit" class="topbar-search-submit" aria-label="搜索知乎" title="搜索知乎">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <circle cx="11" cy="11" r="6.4"/>
          <path d="m16 16 4.2 4.2"/>
        </svg>
      </button>
      <input
        ref="searchInputEl"
        v-model="searchQuery"
        type="search"
        name="zhihu_search"
        aria-label="搜索知乎内容"
        placeholder="搜一搜知乎 · 家长可用"
        autocomplete="off"
        enterkeyhint="search"
      />
      <button
        type="button"
        class="topbar-search-close"
        aria-label="收起搜索"
        title="收起搜索"
        @click="collapseMobileSearch"
      >×</button>
    </form>
    <button
      v-if="isParent"
      type="button"
      class="topbar-search-mobile-toggle"
      aria-label="打开知乎搜索"
      title="搜索知乎"
      @click="expandMobileSearch"
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="11" cy="11" r="6.4"/>
        <path d="m16 16 4.2 4.2"/>
      </svg>
    </button>

    <!-- 右侧操作组：模式开关与设置三个页面都在。
         设置是全站唯一入口，打开的是 Vue 的设置弹窗；不再带 data-settings-trigger，
         免得探索页脚本把它当成自己那张设置卡的开关（看山设置卡改从弹窗里的「去调整」进）。 -->
    <div class="topbar-actions">
      <button
        type="button"
        class="topbar-replay"
        data-child-only
        aria-label="新手教程"
        title="新手教程"
        @click="replayTutorial"
      >
        <svg class="tab-ico" viewBox="0 0 24 24" aria-hidden="true">
          <!-- 重看：回转箭头 -->
          <path class="ico-body" d="M12 4.2a7.8 7.8 0 1 1-7.4 5.3l2.1.7A5.6 5.6 0 1 0 12 6.4c-1.5 0-2.9.6-3.9 1.6L10 9.9H4.2V4.1l2.5 2.5A7.8 7.8 0 0 1 12 4.2z"/>
        </svg>
        <!-- 儿童看不懂纯图标：按钮上直接写「新手教程」四个字 -->
        <span class="replay-label">新手教程</span>
      </button>
      <button
        type="button"
        class="topbar-mode"
        :data-mode="state.userMode"
        :aria-label="modeTitle"
        :title="modeTitle"
        @click="toggleUserMode"
      >
        <img v-if="!isParent" class="mode-avatar" :src="kanshanImgUrl" alt="" aria-hidden="true" />
        <span class="mode-dot" aria-hidden="true"></span>
        <span class="mode-label">{{ modeLabel }}</span>
      </button>
      <button
        type="button"
        class="topbar-settings"
        data-parent-only
        :aria-expanded="state.settings ? 'true' : 'false'"
        aria-label="设置"
        title="设置：模式、教程、声音与数据"
        @click="state.settings = true"
      >
        <svg class="tab-ico" viewBox="0 0 24 24" aria-hidden="true">
          <path class="ico-body" d="M10.69 4.92L10.68 2.59A9.5 9.5 0 0 1 13.32 2.59L13.31 4.92A7.2 7.2 0 0 1 16.08 6.07L17.72 4.41A9.5 9.5 0 0 1 19.59 6.28L17.93 7.92A7.2 7.2 0 0 1 19.08 10.69L21.41 10.68A9.5 9.5 0 0 1 21.41 13.32L19.08 13.31A7.2 7.2 0 0 1 17.93 16.08L19.59 17.72A9.5 9.5 0 0 1 17.72 19.59L16.08 17.93A7.2 7.2 0 0 1 13.31 19.08L13.32 21.41A9.5 9.5 0 0 1 10.68 21.41L10.69 19.08A7.2 7.2 0 0 1 7.92 17.93L6.28 19.59A9.5 9.5 0 0 1 4.41 17.72L6.07 16.08A7.2 7.2 0 0 1 4.92 13.31L2.59 13.32A9.5 9.5 0 0 1 2.59 10.68L4.92 10.69A7.2 7.2 0 0 1 6.07 7.92L4.41 6.28A9.5 9.5 0 0 1 6.28 4.41L7.92 6.07A7.2 7.2 0 0 1 10.69 4.92Z"/>
          <circle class="ico-hole" cx="12" cy="12" r="3.1"/>
        </svg>
      </button>
    </div>
  </header>

  <!-- 项目名放在底部，顶栏只留入口 -->
  <span class="brand-bottom">指间万象</span>
</template>
