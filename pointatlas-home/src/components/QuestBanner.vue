<script setup>
// 探索页顶部轻量寻宝任务条 & 自动打卡点亮庆祝条：不挡镜头主画面，支持一键回藏宝图或给答主写回执。
import { computed } from 'vue'
import {
  state,
  openPage,
  openTreasure,
  startQuest,
  cancelQuest,
  dismissCelebration
} from '../store/home.js'

const visible = computed(() => state.page === 'explore' && state.homeStage !== 'cards')
const celebration = computed(() => (visible.value ? state.questCelebration : null))
const quest = computed(() => (visible.value && !celebration.value ? state.activeQuest : null))

function openReceipt() {
  const item = celebration.value?.item
  dismissCelebration()
  if (item) {
    openPage('map')
    openTreasure(item)
  }
}

function goNextQuest() {
  const next = celebration.value?.nextItem
  dismissCelebration()
  if (next) startQuest(next)
  else openPage('map')
}
</script>

<template>
  <!-- 刚点亮坐标的庆祝条 -->
  <div v-if="celebration" class="quest-banner is-celebrate" role="status" aria-live="polite">
    <span class="quest-dot" aria-hidden="true">✓</span>
    <span class="quest-copy">
      <strong>藏宝图点亮「{{ celebration.item.target }}」！</strong>
      <small v-if="celebration.growth?.label && state.userMode !== 'child'" class="quest-growth-pill">
        看山记下了 · {{ celebration.growth.label }}
      </small>
      <small v-else-if="celebration.item.zhihu_author">来自 @{{ celebration.item.zhihu_author }} 的线索</small>
    </span>
    <button type="button" class="quest-btn is-solid" data-parent-only @click="openReceipt">给答主回执</button>
    <button type="button" class="quest-btn" @click="goNextQuest">
      {{ celebration.nextItem ? `下一站：${celebration.nextItem.target}` : '回藏宝图' }}
    </button>
    <button type="button" class="quest-close" aria-label="关闭提示" @click="dismissCelebration">×</button>
  </div>

  <!-- 出门寻找中的轻量任务胶囊 -->
  <div v-else-if="quest" class="quest-banner" role="region" aria-label="当前寻宝任务">
    <span class="quest-dot is-pulse" aria-hidden="true"></span>
    <span class="quest-copy">
      <strong>寻宝：{{ quest.target }}</strong>
      <small class="quest-where">{{ quest.where_to_find }}</small>
    </span>
    <button type="button" class="quest-btn" @click="openTreasure(quest)">线索</button>
    <button type="button" class="quest-close" aria-label="取消任务" title="取消当前寻宝任务" @click="cancelQuest">×</button>
  </div>
</template>
