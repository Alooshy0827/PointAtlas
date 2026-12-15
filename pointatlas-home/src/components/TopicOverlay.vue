<script setup>
import { computed } from 'vue'
import { state, closeOverlay, ask, snap } from '../store/home.js'
import { useEscape } from '../lib/useEscape.js'

useEscape(closeOverlay)

const asks = computed(() => {
  const list = state.explain?.asks
  if (Array.isArray(list) && list.length) return list.slice(0, 3)
  return ['能再讲得简单一点吗？', '这个在生活里哪里能看到？']
})

// 只有带署名或摘录的条目才当作原文展示；没有就明确说明来源边界
const sources = computed(() => (state.explain?.sources || []).filter(s => s.author || s.excerpt))
const originalUrl = computed(() => state.activeTopic?.url || '')
</script>

<template>
  <div class="overlay" @click.self="closeOverlay">
    <div class="h-sheet paper-sheet" role="dialog" aria-modal="true" aria-labelledby="topic-title">
      <div class="h-sheet-head">
        <span class="tag">知乎</span>
        <h2 id="topic-title">{{ state.activeTopic?.title }}</h2>
        <button type="button" class="x" aria-label="关闭" @click="closeOverlay">×</button>
      </div>

      <div class="h-sheet-body">
        <section class="panel">
          <p class="panel-label">看山讲解 · 可以追问</p>
          <p v-if="state.explainBusy" class="talk">看山正在想怎么讲…</p>
          <template v-else-if="state.explain">
            <p class="talk">{{ state.explain.text }}</p>
            <p v-if="state.explain.guide" class="talk">{{ state.explain.guide }}</p>
            <div class="asks">
              <button v-for="q in asks" :key="q" type="button" class="h-chip" @click="ask(q)">
                追问：{{ q }}
              </button>
            </div>
          </template>
        </section>

        <section class="panel">
          <p class="panel-label">知乎原文摘录</p>
          <div v-for="(s, i) in sources" :key="i" class="source">
            <span class="byline">
              {{ s.author || '知乎答主' }} · {{ s.title }}<span class="h-cite">[{{ i + 1 }}]</span>
            </span>
            <p class="excerpt">{{ s.excerpt }}</p>
          </div>
          <p v-if="!sources.length && !state.explainBusy" class="note-fallback">
            这道题的答主与原文要等讲解接口接上才会显示。主页不会编造答主署名。
          </p>
        </section>

        <p v-if="state.explain?.fallback" class="note-fallback">
          讲解接口尚未接入：上面是看山的本地示例文案，问题与链接来自实时知乎热榜。
        </p>
      </div>

      <div class="h-sheet-foot">
        <a
          v-if="originalUrl"
          class="h-pill"
          data-parent-only
          :href="originalUrl"
          target="_blank"
          rel="noopener noreferrer"
        >看知乎原文</a>
        <button type="button" class="cta" @click="snap">去拍实物</button>
      </div>
    </div>
  </div>
</template>
