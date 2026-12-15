<script setup>
// 离开应用去外部链接前的确认：家长模式点知乎原文/外链时弹出，确认后才在新标签打开。
import { computed } from 'vue'
import { state, cancelExternal, confirmExternal } from '../store/home.js'
import { useEscape } from '../lib/useEscape.js'

const isZhihu = computed(() => {
  try {
    return /(?:^|\.)zhihu\.com$/i.test(new URL(state.linkConfirm).hostname)
  } catch {
    return false
  }
})
const title = computed(() => (isZhihu.value ? '要去知乎看原文吗？' : '要打开这个外部链接吗？'))
const note = computed(() => (isZhihu.value
  ? '这会在新标签页打开知乎社区，内容由答主发布，指间万象无法替它把关。'
  : '这会在新标签页打开外部网站，内容由对方发布，指间万象无法替它把关。'))
const action = computed(() => (isZhihu.value ? '去知乎' : '继续打开'))

useEscape(cancelExternal)
</script>

<template>
  <div class="gate" role="dialog" aria-modal="true" aria-label="即将离开指间万象">
    <div class="gate-card">
      <strong class="gate-title">{{ title }}</strong>
      <p class="gate-note">{{ note }}</p>
      <p class="link-confirm-url">{{ state.linkConfirm }}</p>
      <div class="link-confirm-actions">
        <button type="button" class="gate-cancel" @click="cancelExternal">先不去</button>
        <button type="button" class="onb-ok" @click="confirmExternal">{{ action }}</button>
      </div>
    </div>
  </div>
</template>
