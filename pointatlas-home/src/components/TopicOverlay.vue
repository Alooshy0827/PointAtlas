<script setup>
import { computed } from 'vue'
import { state, closeOverlay, openTopic, snap } from '../store/home.js'
import { useEscape } from '../lib/useEscape.js'

useEscape(closeOverlay)

const sources = computed(() => state.explain?.sources || [])
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <div class="h-sheet paper-sheet" role="dialog" aria-modal="true" aria-labelledby="topic-title">
      <div class="h-sheet-head">
        <span class="tag">{{ state.activeTopic?.originLabel || '精选灵感' }}</span>
        <h2 id="topic-title">{{ state.activeTopic?.title }}</h2>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body">
        <section class="panel" aria-live="polite" :aria-busy="state.explainBusy">
          <p v-if="state.explainBusy" class="talk">看山正在知乎找能解答这个问题的原文…</p>
          <template v-else-if="state.explainError">
            <p class="talk">{{ state.explainError }}</p>
            <button type="button" class="h-chip" @click="openTopic({ topic: state.activeTopic })">再试一次</button>
          </template>
          <p v-else-if="state.explain?.status === 'expired'" class="talk">灵感卡更新了，刷新页面后再选一个问题吧。</p>
          <p v-else-if="state.explain?.status === 'no_match'" class="talk">还没找到能回答这个问题的知乎原文。可以换个问题，或拍件实物给看山瞧瞧。</p>
          <template v-else-if="state.explain?.status === 'ok'">
            <p v-if="state.explain.mode === 'companion'" class="panel-label">看山小百科 · 第三方 AI 补充</p>
            <p v-else class="panel-label">{{ state.explain.narration === 'excerpt' ? '知乎原文节选' : '看山根据知乎原文转述' }}</p>
            <p class="talk">{{ state.explain.text }}</p>
            <p v-if="state.explain.guide" class="talk">{{ state.explain.guide }}</p>
            <p v-if="state.explain.mode === 'companion'" class="note-fallback">这次没有找到可引用的知乎原文。</p>
          </template>
        </section>

        <section v-if="sources.length" class="panel">
          <p class="panel-label">讲解出处</p>
          <div v-for="s in sources" :key="s.url" class="source">
            <span class="byline">{{ s.author }} · {{ s.title }}</span>
            <p v-if="s.excerpt" class="excerpt">{{ s.excerpt }}</p>
            <a class="h-pill" data-parent-only :href="s.url" target="_blank" rel="noopener noreferrer">看知乎原文 ↗</a>
          </div>
        </section>
      </div>

      <div class="h-sheet-foot">
        <button type="button" class="cta" @click="snap">去拍实物</button>
      </div>
    </div>
  </div>
</template>
