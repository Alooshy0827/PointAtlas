<script setup>
// 实体老邮票：图片由 stamp-style-addon 按 stamp-library.js 的 id 生成（300×400，透明齿孔），
// 一律走 public/stamps/paper/ 静态路径，不打进首屏包。
// 未收集显示灰度，收集后恢复彩色。
// 图片缺失（404 / 解码失败 / 查不到条目）时回退到 StampArt 线刻，不留破图。
import { computed, ref, watch } from 'vue'
import { stampEntry } from '../data/stamp-library.js'
import StampArt from './StampArt.vue'

const props = defineProps({
  label: { type: String, required: true },
  collected: { type: Boolean, default: false },
  eager: { type: Boolean, default: false }
})

const entry = computed(() => stampEntry(props.label))
const id = computed(() => entry.value?.id || '')
const planet = computed(() => entry.value?.planet || '')
const src = computed(() => {
  if (!id.value) return ''
  const base = import.meta.env.BASE_URL || './'
  return `${base}stamps/paper/${id.value}.png`
})

// 换了一枚邮票就重新给图片一次机会（同一枚只兜底一次，不反复重试）
const failed = ref(false)
watch(src, () => { failed.value = false })
</script>

<template>
  <img
    v-if="src && !failed"
    class="postal-stamp"
    :class="{ 'is-locked': !collected }"
    :src="src"
    :alt="label"
    width="300"
    height="400"
    :loading="eager ? 'eager' : 'lazy'"
    decoding="async"
    draggable="false"
    @error="failed = true"
  >
  <StampArt
    v-else
    class="postal-stamp-fallback"
    :class="{ 'is-locked': !collected }"
    :label="label"
    :planet="planet"
  />
</template>

<style scoped>
.postal-stamp {
  display: block;
  width: 100%;
  height: auto;
  aspect-ratio: 3 / 4;
  filter: drop-shadow(0 5px 9px rgba(36, 28, 18, .26));
  user-select: none;
}
.postal-stamp.is-locked {
  filter: grayscale(1) contrast(.9) drop-shadow(0 4px 7px rgba(36, 28, 18, .16));
  opacity: .88;
}
/* 缺图兜底：线刻章面按同一张 3:4 纸票占位，灰度规则与图片一致 */
.postal-stamp-fallback {
  display: block;
  width: 100%;
  aspect-ratio: 3 / 4;
  border-radius: 10px;
  filter: drop-shadow(0 5px 9px rgba(36, 28, 18, .26));
  user-select: none;
}
.postal-stamp-fallback.is-locked {
  filter: grayscale(1) contrast(.9) drop-shadow(0 4px 7px rgba(36, 28, 18, .16));
  opacity: .88;
}
</style>
