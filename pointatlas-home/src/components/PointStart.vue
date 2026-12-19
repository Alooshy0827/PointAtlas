<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { EXPLORE_ASSET_BASE } from '../config.js'
import { state, openCards, toast } from '../store/home.js'
import { samplePoint } from '../lib/sample-point.js'
import StartKanshan from './StartKanshan.vue'
import StartupNotice from './StartupNotice.vue'

const props = defineProps({
  controls: { type: Object, required: true },
  issue: String, cameraIssue: String, checking: Boolean, canPlay: Boolean
})
const emit = defineEmits(['camera', 'check', 'example', 'photo-error'])
const pictures = [
  { file: 'sample-eaves.jpg', alt: '故宫屋檐上的两只小兽', x: .78, y: .54 },
  { file: 'sample-cat.png', alt: '小猫', x: .58, y: .79 },
  { file: 'sample-astronaut.png', alt: '宇航员', x: .33, y: .68 },
  { file: 'sample-coffee.png', alt: '咖啡杯', x: .37, y: .68 },
  { file: 'sample-ticket.png', alt: '旧车票', x: .17, y: .18 }
]
const index = ref(0)
const photo = computed(() => pictures[index.value])
const busy = ref(false)
const failed = ref(false)
const loaded = ref(false)
const dragging = ref(false)
const cameraHint = ref('打开相机，点一下画面才会拍下这一帧')
let permission
let disposed = false
function syncCameraHint() {
  cameraHint.value = {
    granted: '已允许使用摄像头，点一下画面才会拍下这一帧',
    prompt: '点击后仅申请摄像头权限，不开启麦克风',
    denied: '当前浏览器未允许使用摄像头，可从网站设置中开启'
  }[permission?.state] || '打开相机，点一下画面才会拍下这一帧'
}
onMounted(async () => {
  if (!navigator.mediaDevices?.getUserMedia) {
    cameraHint.value = '当前浏览器不支持实时取景，点击后可从设备拍摄或选图'
    return
  }
  try {
    permission = await navigator.permissions?.query({ name: 'camera' })
    if (disposed) return
    syncCameraHint()
    permission?.addEventListener?.('change', syncCameraHint)
  } catch { /* 部分移动浏览器可打开相机，但不提供权限状态。 */ }
})
onBeforeUnmount(() => {
  disposed = true
  permission?.removeEventListener?.('change', syncCameraHint)
})

function changePhoto(next = (index.value + 1) % pictures.length) {
  if (busy.value) return
  if (next === index.value && !failed.value) return
  failed.value = loaded.value = false
  index.value = next
}
watch(() => state.requestedDemo, id => {
  if (!id) return
  const next = pictures.findIndex(item => item.file === 'sample-' + id + '.png')
  if (next >= 0) changePhoto(next)
  state.requestedDemo = ''
}, { immediate: true })
async function point(event) {
  if (busy.value || !loaded.value) return
  const { x, y, file } = photo.value
  const position = samplePoint(event, event.currentTarget.getBoundingClientRect(), { x, y })
  busy.value = true
  try {
    await props.controls.pointSample(file, position)
  } catch {
    if (state.userMode === 'child') emit('photo-error')
    else toast('示例照片没能打开，换一张再试试吧。')
  } finally {
    busy.value = false
  }
}
function dropPhoto(event) {
  dragging.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) props.controls.choose(file)
}
function openMedia(id) {
  document.getElementById(id)?.click()
}
</script>

<template>
  <main class="point-start"
    :class="{ 'is-dragging': dragging }" @dragover.prevent="dragging = true"
    @dragleave.self="dragging = false" @drop.prevent.stop="dropPhoto">
    <div class="ps-layout">
      <section class="ps-greeting">
        <div class="ps-bear" aria-hidden="true">
          <StartKanshan :controls="controls" pose="point" />
          <svg viewBox="0 0 38 40"><path d="M4 22 10 6M14 27 29 15M19 36 34 34" /></svg>
        </div>
        <div>
          <h1>好奇哪儿？<br><em>指给我看！</em></h1>
          <StartupNotice v-if="state.userMode === 'parent' && issue" on-photo :issue="(cameraIssue || '') + issue" :can-play="canPlay"
            :checking="checking" @show="emit('example')" @check="emit('check')" />
          <p v-else-if="cameraIssue" role="status">{{ cameraIssue }}可以看示例，或从相册选一张。</p>
          <p v-else-if="issue">选一处你想了解的细节。</p>
          <p v-else>点一下照片，<span>和刘看山去知乎找答案。</span></p>
        </div>
      </section>
      <figure class="ps-print">
        <div class="ps-mount">
          <button v-if="!failed" class="ps-photo" type="button" @click="point" :disabled="busy || !loaded"
            :aria-label="'点一点照片里好奇的地方，' + photo.alt" :aria-busy="busy">
            <img :key="photo.file" :alt="photo.alt" :src="EXPLORE_ASSET_BASE + photo.file"
              draggable="false" @load="loaded = true" @error="failed = true; emit('photo-error')" />
            <span v-if="loaded" class="ps-cue" aria-hidden="true"
              :style="{ left: photo.x * 100 + '%', top: photo.y * 100 + '%' }">
              <svg viewBox="0 0 64 76" fill="#fffdf4" stroke="#1d3652" stroke-width="3.2" stroke-linejoin="round" stroke-linecap="round">
                <path d="M17 44 6 17Q3 8 9 6Q15 4 18 11L26 29Q26 21 34 24L37 28Q39 20 46 25L48 28Q54 24 57 31L60 44Q60 51 54 60L31 68Q22 65 13 59L4 52Q-1 47 4 43Q7 40 17 44Z"/>
                <path d="M25 63 55 54 59 65 30 74Z" fill="#438bfa"/>
              </svg>
            </span>
          </button>
          <button v-else type="button" class="ps-missing" @click="changePhoto()">照片没打开，换一张试试</button>
        </div>
        <figcaption>
          <button type="button" @click="changePhoto()" :disabled="busy">
            <svg viewBox="0 0 24 24"><path d="M4 10a8 8 0 0 1 14-4l2 3m0-5v5h-5M20 14a8 8 0 0 1-14 4l-2-3m0 5v-5h5"/></svg>换张图
          </button>
          <button type="button" @click="openCards">
            <svg viewBox="0 0 24 24"><path d="M9 17c0-3-4-3-4-8a7 7 0 1 1 14 0c0 5-4 5-4 8zM10 21h4"/></svg>更多灵感
          </button>
        </figcaption>
      </figure>
      <div class="ps-media">
        <button v-if="cameraIssue && canPlay && !(state.userMode === 'parent' && issue)" type="button"
          class="ps-demo" @click="emit('example')">查看示例图</button>
        <button type="button" :title="cameraHint" @click="emit('camera')">
          <svg viewBox="0 0 24 24"><path d="M4 6.5h3L9 4h6l2 2.5h3a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8.5a2 2 0 0 1 2-2Z"/><circle cx="12" cy="13" r="3.8"/></svg>拍一张
        </button>
        <button type="button" @click="openMedia('btn-album')">
          <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m3 17 5-4 4 3 5-6 4 5"/></svg>选照片
        </button>
      </div>
    </div>
    <div v-if="dragging" class="ps-drop">松开手，换上你的照片</div>
  </main>
</template>
