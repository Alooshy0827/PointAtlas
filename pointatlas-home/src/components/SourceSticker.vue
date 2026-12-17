<script setup>
// 出处贴纸：知乎答主 + 原文标题 + 摘录 + 证据边界，统一一处。
// 儿童模式只显示本地化的作者与摘要（外链那一条标了 data-parent-only，会被收掉）。
import { computed } from 'vue'
import { zhihuPostUrl } from '../lib/api.js'

const props = defineProps({
  title: { type: String, default: '' },
  author: { type: String, default: '' },
  url: { type: String, default: '' },
  excerpt: { type: String, default: '' },
  evidence: { type: String, default: '' },
  label: { type: String, default: '知乎出处' }
})

const authorLine = computed(() => (props.author ? `知乎答主 @${props.author}` : '知乎社区'))
const postUrl = computed(() => zhihuPostUrl(props.url))
</script>

<template>
  <section class="source-sticker">
    <p class="panel-label"><i>知</i> {{ label }}</p>
    <div class="source-sticker-body">
      <span class="source-sticker-badge" aria-hidden="true">知</span>
      <div class="source-sticker-copy">
        <strong class="source-sticker-title">{{ title || '知乎原文' }}</strong>
        <small class="source-sticker-author">{{ authorLine }}</small>
        <p v-if="excerpt" class="source-sticker-excerpt">“{{ excerpt }}”</p>
        <p v-if="evidence" class="source-sticker-evidence">依据：{{ evidence }}</p>
      </div>
    </div>
    <a
      v-if="postUrl"
      class="source-sticker-link"
      data-parent-only
      :href="postUrl"
      target="_blank"
      rel="noopener noreferrer"
    >查看原文 ↗</a>
    <small v-else>原文链接未核实</small>
    <p class="source-sticker-note">内容来自知乎社区，观点属于答主本人；看山只做转述，不替答主下结论。</p>
  </section>
</template>
