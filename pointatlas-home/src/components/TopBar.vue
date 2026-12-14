<script setup>
import { computed } from 'vue'
import { state, openPage, openCards, closeCards, treasureStats } from '../store/home.js'

// 三个独立页面：探索是默认页，放在最左边；手记与藏宝图各自一页。
// 图标走微信那套语言：平时细线描边，选中整枚实心填色，不带文字（title / aria-label 说明）。
const TABS = [
  { id: 'explore', name: '探索' },
  { id: 'journal', name: '手记' },
  { id: 'map', name: '藏宝图' }
]
const active = computed(() => state.page)
const cardsOpen = computed(() => state.homeStage === 'cards')
const dueCount = computed(() => state.atlas.filter(i => i.due).length)
const mapFound = computed(() => treasureStats().found)
const hasQuest = computed(() => !!state.activeQuest)
function toggleToday() {
  if (cardsOpen.value) closeCards()
  else openCards()
}
</script>

<template>
  <header class="topbar">
    <div class="switcher" role="tablist" aria-label="页面切换">
      <button
        v-for="tab in TABS"
        :key="tab.id"
        type="button"
        role="tab"
        class="switcher-tab"
        :aria-selected="active === tab.id"
        :aria-label="tab.name"
        :title="tab.name"
        @click="openPage(tab.id)"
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
        <span v-if="tab.id === 'journal' && state.journal.length" class="count" :aria-label="`手记 ${state.journal.length} 篇`">{{ state.journal.length }}</span>
        <span v-else-if="tab.id === 'map' && hasQuest" class="quest-pip" aria-label="有进行中的寻宝任务"></span>
        <span v-else-if="tab.id === 'map' && mapFound" class="count" :aria-label="`已点亮 ${mapFound} 处宝藏`">{{ mapFound }}</span>
      </button>
    </div>

    <!-- 右侧操作组：探索页随时可打开「今天有什么」与「设置」。
         设置按钮用 v-show 而不是 v-if：切去印章/星球再切回探索时 DOM 不销毁，explore.js 的绑定不会失效。 -->
    <div v-show="state.page === 'explore'" class="topbar-actions">
      <button
        type="button"
        class="topbar-today"
        :aria-pressed="cardsOpen"
        title="查看今日知乎好奇灵感与待回访印章"
        @click="toggleToday"
      >
        <span>今天有什么</span>
        <i v-if="dueCount" class="today-dot" aria-hidden="true"></i>
      </button>
      <button
        type="button"
        class="topbar-settings"
        data-settings-trigger
        aria-pressed="false"
        aria-expanded="false"
        aria-label="设置"
        title="设置：声音、手记与养成记忆"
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
