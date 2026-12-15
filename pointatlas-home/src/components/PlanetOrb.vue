<script setup>
// 星球球体：彩色水位在下，雕刻表面线纹常显，纹章随收集进度从下往上显现。
import { computed } from 'vue'
import { planetArt } from '../data/planet-art.js'
import { planetCrestSvg, planetSurfaceSvg } from '../lib/engraving.js'

const props = defineProps({
  id: { type: String, default: 'unknown' },
  ratio: { type: Number, default: 0 },
  lit: { type: Boolean, default: false },
  color: { type: String, default: '' }
})

const art = computed(() => planetArt(props.id))
const unknown = computed(() => art.value.id === 'unknown')
const ratio = computed(() => {
  if (unknown.value) return 1
  return Math.max(0, Math.min(1, Number(props.ratio) || 0))
})
const surface = computed(() => planetSurfaceSvg(props.id))
const crest = computed(() => planetCrestSvg(props.id))
const style = computed(() => ({
  '--planet': props.color || art.value.color,
  '--planet-accent': art.value.accent,
  '--ratio': ratio.value
}))
</script>

<template>
  <span
    class="orb"
    :class="{ 'is-unknown': unknown }"
    :data-lit="lit ? 'true' : undefined"
    :style="style"
    aria-hidden="true"
  >
    <i v-if="!unknown" :style="{ height: Math.round(ratio * 100) + '%' }"></i>
    <span class="orb-surface" v-html="surface"></span>
    <span class="orb-crest" v-html="crest"></span>
  </span>
</template>
