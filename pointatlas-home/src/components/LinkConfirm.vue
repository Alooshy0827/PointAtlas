<script setup>
// 离开应用去知乎前的确认：家长模式点外链时弹出，确认后才在新标签打开。
import { state, cancelExternal, confirmExternal } from '../store/home.js'
import { useEscape } from '../lib/useEscape.js'

useEscape(cancelExternal)
</script>

<template>
  <div class="gate" role="dialog" aria-modal="true" aria-label="即将离开指间万象">
    <div class="gate-card">
      <strong class="gate-title">要去知乎看原文吗？</strong>
      <p class="gate-note">这会在新标签页打开知乎社区，内容由答主发布，指间万象无法替它把关。</p>
      <p class="link-confirm-url">{{ state.linkConfirm }}</p>
      <div class="link-confirm-actions">
        <button type="button" class="gate-cancel" @click="cancelExternal">先不去</button>
        <button type="button" class="onb-ok" @click="confirmExternal">去知乎</button>
      </div>
    </div>
  </div>
</template>
