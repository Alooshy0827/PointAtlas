<script setup>
// 卡片悬浮窗：把之前主页的卡片唤进主界面。探索页的镜头仍然露在上面。
import { state, closeCards } from '../store/home.js'
import CardDeck from './CardDeck.vue'
</script>

<template>
  <div v-if="state.homeStage === 'cards'" class="card-sheet" role="dialog" aria-label="看山递出的卡片">
    <div class="h-sheet-head">
      <h2>看山递出的卡片</h2>
      <button type="button" class="x" aria-label="收起" @click="closeCards">×</button>
    </div>
    <div class="h-sheet-body">
      <CardDeck />
    </div>
    <div class="h-sheet-foot">
      <button type="button" class="h-pill small" data-parent-only @click="state.settings = true">设置</button>
      <button type="button" class="h-pill small solid" @click="closeCards">收起</button>
    </div>
  </div>
</template>
