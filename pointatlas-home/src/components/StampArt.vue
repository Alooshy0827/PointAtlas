<script setup>
// 印章视觉：有照片时保留照片、只叠一层雕刻边框；没有照片时用确定性线刻补位。
// thumb 为空时回落到内容库图片（花信 / 专注花照片，或 36 枚内容库印章图标），其余印章仍是纯线刻。
import { computed } from 'vue'
import { planetArt } from '../data/planet-art.js'
import { stampPhoto } from '../data/flower-library.js'
import { stampIcon } from '../data/stamp-library.js'
import { stampArt } from '../lib/engraving.js'

const props = defineProps({
  label: { type: String, required: true },
  planet: { type: String, default: '' },
  thumb: { type: String, default: '' }
})

const photo = computed(() => props.thumb || stampPhoto(props.label) || stampIcon(props.label))
const palette = computed(() => planetArt(props.planet))
const art = computed(() => stampArt(props.planet, props.label, { photo: !!photo.value }))
const style = computed(() => {
  const next = {
    '--stamp-paper': palette.value.paper,
    '--stamp-ink': palette.value.ink,
    '--stamp-accent': palette.value.accent
  }
  next.backgroundColor = palette.value.paper
  if (photo.value) next.backgroundImage = `url(${photo.value})`
  return next
})
</script>

<template>
  <span
    class="thumb stamp-art"
    :class="{ 'is-photo': !!photo }"
    :style="style"
    aria-hidden="true"
  >
    <span class="stamp-art-svg" v-html="art.svg"></span>
  </span>
</template>
