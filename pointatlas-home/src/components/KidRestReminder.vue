<script setup>
// 护眼 / 每日时长提醒：只提醒、不锁定。
// 儿童态没有任何入口能改阈值或关掉它；家长在设置里调（默认每 20 分钟护眼、每日累计 20 分钟）。
// 两个按钮都只是把提醒收起来，功能照旧可用。
import { computed } from 'vue'
import { state, dismissRestReminder } from '../store/home.js'
import { useEscape } from '../lib/useEscape.js'

const kind = computed(() => state.restReminder?.kind === 'daily' ? 'daily' : 'eye')
const minutes = computed(() => Number(state.restReminder?.minutes) || 20)
const tag = computed(() => (kind.value === 'daily' ? '今日时长提醒' : '护眼提醒'))
const title = computed(() => (kind.value === 'daily'
  ? `今天已经用了 ${minutes.value} 分钟啦`
  : `已经看了 ${minutes.value} 分钟屏幕啦`))
const copy = computed(() => (kind.value === 'daily'
  ? '看山提醒你：该休息一下啦。关掉屏幕，去看看远处、动一动，明天再来找我玩。'
  : '看山提醒你：看看 6 米外的地方，眨眨眼，让眼睛歇 20 秒吧。'))

useEscape(dismissRestReminder)
</script>

<template>
  <div class="rest-mask" role="dialog" aria-modal="true" aria-labelledby="rest-title">
    <div class="rest-card">
      <p class="rest-tag">{{ tag }}</p>
      <strong id="rest-title" class="rest-title">{{ title }}</strong>
      <p class="rest-copy">{{ copy }}</p>
      <div class="rest-actions">
        <button type="button" class="rest-btn" @click="dismissRestReminder">知道了</button>
        <button type="button" class="rest-btn is-primary" @click="dismissRestReminder">我去休息一下</button>
      </div>
      <p class="rest-note">提醒只是提醒，不会锁住任何功能。想改时间，请家长在设置里调整。</p>
    </div>
  </div>
</template>
