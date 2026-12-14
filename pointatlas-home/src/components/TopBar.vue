<script setup>
import { computed } from 'vue'
import { state, openPage } from '../store/home.js'

// 三个独立页面：探索是默认页，放在最左边；印章与星球各自一页。
// 图标走微信那套语言：平时细线描边，选中整枚实心填色，不带文字（title / aria-label 说明）。
const TABS = [
  { id: 'explore', name: '探索' },
  { id: 'stamps', name: '印章' },
  { id: 'planets', name: '星球' }
]
const active = computed(() => state.page)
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
          <!-- 印章：立方体（攒起来的收藏） -->
          <g v-else-if="tab.id === 'stamps'">
            <path class="ico-body" d="M12 3.4 19.6 7.6v8.8L12 20.6 4.4 16.4V7.6z"/>
            <path class="ico-cut" d="M4.4 7.6 12 11.8l7.6-4.2M12 11.8v8.8"/>
          </g>
          <!-- 星球：指南针 -->
          <g v-else>
            <circle class="ico-body" cx="12" cy="12" r="8.4"/>
            <path class="ico-cut" d="M15.4 8.6 13.3 13.3 8.6 15.4l2.1-4.7z"/>
          </g>
        </svg>
        <span v-if="tab.id === 'stamps' && state.atlas.length" class="count" :aria-label="`印章 ${state.atlas.length} 枚`">{{ state.atlas.length }}</span>
      </button>
    </div>

    <!-- 设置：只在探索页出现——它开的是探索页那张设置卡（在 #call 里），换到印章 / 星球页时那张卡被页面盖住 -->
    <button
      v-if="state.page === 'explore'"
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
  </header>

  <!-- 项目名放在底部，顶栏只留入口 -->
  <span class="brand-bottom">指间万象</span>
</template>
