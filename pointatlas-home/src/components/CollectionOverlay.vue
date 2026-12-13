<script setup>
// 我的收藏：印章与星球合并成一个浮层，用标签切换。
import { state, closeOverlay } from '../store/home.js'
import StampLibrary from './StampLibrary.vue'
import PlanetLibrary from './PlanetLibrary.vue'
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <div class="h-sheet" role="dialog" aria-modal="true" aria-labelledby="collection-title">
      <div class="h-sheet-head">
        <h2 id="collection-title">我的收藏</h2>
        <div class="tabs" role="tablist" aria-label="收藏视图">
          <button
            type="button"
            class="tab"
            :aria-pressed="state.collectionTab === 'stamps'"
            @click="state.collectionTab = 'stamps'"
          >印章</button>
          <button
            type="button"
            class="tab"
            :aria-pressed="state.collectionTab === 'planets'"
            @click="state.collectionTab = 'planets'"
          >星球</button>
        </div>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body">
        <StampLibrary v-if="state.collectionTab === 'stamps'" />
        <PlanetLibrary v-else />
      </div>
    </div>
  </div>
</template>
