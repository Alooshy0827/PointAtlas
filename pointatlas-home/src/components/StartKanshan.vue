<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { EXPLORE_ASSET_BASE } from '../config.js'

// 首页借用探索舞台的 WebGL 画布，进入识别时还给原来的小窗。
// 不重复建模，也不会把看山合进相机帧。
const props = defineProps({ controls: Object, pose: { type: String, default: 'wave' } })
const seat = ref(null)
let canvas
let origin
let after
onMounted(() => {
  canvas = document.getElementById('kanshan-3d')
  if (!canvas || !seat.value) return
  origin = canvas.parentElement
  after = canvas.nextSibling
  seat.value.append(canvas)
  canvas.dataset.startPose = props.pose
  props.controls?.greet?.(props.pose)
})
onBeforeUnmount(() => {
  if (!canvas || canvas.parentElement !== seat.value) return
  delete canvas.dataset.startPose
  if (origin) origin.insertBefore(canvas, after?.parentElement === origin ? after : null)
})
</script>

<template>
  <span ref="seat" class="start-kanshan" role="img" aria-label="刘看山">
    <img :src="EXPLORE_ASSET_BASE + 'kanshan-line-front.png'" alt="" />
  </span>
</template>

<style>
.start-kanshan {
  position: relative; display: block; flex: none; height: var(--fox-size, 144px);
  width: calc(var(--fox-size, 144px) * .8); pointer-events: none;
}
.start-kanshan img, .start-kanshan #kanshan-3d {
  display: block; position: absolute; bottom: 0; left: 50%; translate: -50% 0;
  height: 100%; width: 100%; object-fit: contain; pointer-events: none;
}
.start-kanshan #kanshan-3d {
  opacity: 0 !important; width: 126%; height: 126%; bottom: -13%;
  transform: none !important; transition: none !important;
  filter: drop-shadow(0 6px 5px #142b4821);
}
body:has(#avatar[data-mascot="3d"]) .start-kanshan:has(canvas) img { display: none; }
body:has(#avatar[data-mascot="3d"]) .start-kanshan #kanshan-3d { opacity: 1 !important; }
</style>
