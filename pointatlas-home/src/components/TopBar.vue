<script setup>
import { state, openCollection } from '../store/home.js'
</script>

<template>
  <header class="topbar">
    <button
      type="button"
      class="h-chip"
      :aria-pressed="state.overlay === 'collection'"
      @click="openCollection()"
    >
      我的收藏
      <span class="count" aria-label="印章数量">{{ state.atlas.length }}</span>
    </button>
  </header>

  <!-- 项目名放在底部，顶栏只留入口 -->
  <span class="brand-bottom">指间万象</span>
</template>
