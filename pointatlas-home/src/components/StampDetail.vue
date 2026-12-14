<script setup>
import { computed } from 'vue'
import { state, closeOverlay, visitStamp, planetOf } from '../store/home.js'
import { STAGES, STAGE_LABEL } from '../config.js'
import { formatAgo, formatDay, daysUntil } from '../lib/format.js'
import { stampFact } from '../data/stamp-library.js'
import { stampCredit } from '../data/flower-library.js'
import StampArt from './StampArt.vue'

const item = computed(() => state.activeStamp)
const planet = computed(() => (item.value ? planetOf(item.value.label) : null))
const fact = computed(() => (item.value ? stampFact(item.value.label) : ''))
const credit = computed(() => (item.value ? stampCredit(item.value.label) : null))
const stageIndex = computed(() => (item.value ? STAGES.indexOf(item.value.stage) : 0))
const nextReview = computed(() => {
  if (!item.value) return ''
  if (item.value.due) return '现在就可以回访'
  const days = daysUntil(item.value.due_at)
  return days <= 1 ? '明天再回访' : `${days} 天后回访`
})
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <div v-if="item" class="h-sheet" role="dialog" aria-modal="true" aria-labelledby="stamp-title">
      <div class="h-sheet-head">
        <h2 id="stamp-title">{{ item.label }}</h2>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body">
        <div class="stamp-hero">
          <StampArt :label="item.label" :planet="planet?.id || ''" :thumb="item.thumb" />
          <div class="stamp-hero-text">
            <span v-if="planet" class="tag">{{ planet.name }}</span>
            <p class="stage-line">
              <span class="stage-dot" aria-hidden="true">
                <i v-for="(s, i) in STAGES" :key="s" :class="{ on: i <= stageIndex }"></i>
              </span>
              {{ STAGE_LABEL[item.stage] }}
            </p>
            <p class="muted">上次探索：{{ formatAgo(item.ts) }} · {{ nextReview }}</p>
          </div>
        </div>

        <section class="panel">
          <p class="panel-label">成长轨迹</p>
          <ol class="track">
            <li v-for="(s, i) in STAGES" :key="s" :data-on="i <= stageIndex">
              <b>{{ STAGE_LABEL[s] }}</b>
              <small>
                {{ i < stageIndex ? '已达成' : i === stageIndex ? '当前阶段' : '还没到' }}
              </small>
            </li>
          </ol>
          <p class="muted">
            已回访 {{ item.reviews }} 次
            <template v-if="item.due_at"> · 下次回访：{{ formatDay(item.due_at) }}</template>
          </p>
        </section>

        <section v-if="fact" class="panel fact-panel">
          <p class="panel-label">常识小注</p>
          <p class="fact-line">{{ fact }}</p>
        </section>

        <section v-if="credit" class="panel">
          <p class="panel-label">图片来源</p>
          <div class="source">
            <span class="byline">
              {{ credit.species }}
              <template v-if="credit.author"> · {{ credit.author }}</template>
            </span>
            <p class="excerpt">
              许可：<a :href="credit.licenseUrl" target="_blank" rel="noopener noreferrer">{{ credit.license }}</a>
              · <a :href="credit.url" target="_blank" rel="noopener noreferrer">查看原图出处</a>
            </p>
            <p v-if="credit.note" class="excerpt muted">{{ credit.note }}</p>
          </div>
        </section>

        <section class="panel">
          <p class="panel-label">这枚印章的出处</p>
          <div class="source">
            <span class="byline">
              {{ item.author || '还没有记录知乎答主' }}
              <template v-if="item.title"> · {{ item.title }}</template>
            </span>
            <p v-if="item.url" class="excerpt">
              <a :href="item.url" target="_blank" rel="noopener noreferrer">看知乎原文</a>
            </p>
            <p v-else class="excerpt muted">这枚印章还没有关联知乎原文。</p>
          </div>
        </section>
      </div>

      <div class="h-sheet-foot">
        <button type="button" class="h-pill" @click="closeOverlay">收起</button>
        <!-- 展开层里唯一的暖黄主操作 -->
        <button type="button" class="cta" @click="visitStamp(item)">
          {{ item.due ? '去回访' : '再拍一次' }}
        </button>
      </div>
    </div>
  </div>
</template>
