<script setup>
// 家长轻门禁：长按 3 秒 + 一道简单加法，两步都过了才放行。
// 不收集任何信息、不强制登录；中途松手就从头再来，孩子连点也过不去。
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useEscape } from '../lib/useEscape.js'

const emit = defineEmits(['unlock', 'cancel'])

const HOLD_MS = 3000
const RADIUS = 26
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

const step = ref('hold')      // hold → quiz
const progress = ref(0)       // 0..1
const hint = ref('')
const quiz = ref(makeQuiz())
const wrong = ref(false)

let raf = 0
let holdStart = 0
let holding = false

function makeQuiz() {
  const a = 6 + Math.floor(Math.random() * 4)   // 6..9
  const b = 5 + Math.floor(Math.random() * 5)   // 5..9
  const answer = a + b
  const options = new Set([answer])
  while (options.size < 3) {
    const delta = [1, -1, 2, -2, 3][Math.floor(Math.random() * 5)]
    const candidate = answer + delta
    if (candidate > 0) options.add(candidate)
  }
  const list = [...options].sort((x, y) => x - y)
  return { a, b, answer, options: list }
}

const dashOffset = computed(() => CIRCUMFERENCE * (1 - progress.value))

function tick(now) {
  if (!holding) return
  progress.value = Math.min(1, (now - holdStart) / HOLD_MS)
  if (progress.value >= 1) {
    holding = false
    progress.value = 1
    step.value = 'quiz'
    hint.value = ''
    return
  }
  raf = requestAnimationFrame(tick)
}

function startHold() {
  if (step.value !== 'hold' || holding) return
  holding = true
  holdStart = performance.now()
  hint.value = ''
  raf = requestAnimationFrame(tick)
}

function stopHold() {
  if (!holding) return
  holding = false
  cancelAnimationFrame(raf)
  progress.value = 0
  hint.value = '要按住不放，数到三哦'
}

function choose(value) {
  if (value === quiz.value.answer) {
    emit('unlock')
    return
  }
  wrong.value = true
  hint.value = '再算一下～'
  quiz.value = makeQuiz()   // 答错换一道，不给反复试同一道的机会
  setTimeout(() => { wrong.value = false }, 400)
}

onMounted(() => {
  window.addEventListener('pointerup', stopHold)
  window.addEventListener('pointercancel', stopHold)
})

onBeforeUnmount(() => {
  cancelAnimationFrame(raf)
  window.removeEventListener('pointerup', stopHold)
  window.removeEventListener('pointercancel', stopHold)
})

useEscape(() => emit('cancel'))
</script>

<template>
  <div class="gate" role="dialog" aria-modal="true" aria-label="家长确认">
    <div class="gate-card">
      <button type="button" class="gate-x" aria-label="取消" @click="emit('cancel')">×</button>

      <template v-if="step === 'hold'">
        <strong class="gate-title">家长确认</strong>
        <p class="gate-note">这一步是给家长准备的：按住下面的圆圈三秒，再回答一道加法。</p>
        <button
          type="button"
          class="gate-hold"
          aria-label="按住三秒"
          @pointerdown.prevent="startHold"
          @pointerleave="stopHold"
          @contextmenu.prevent
        >
          <svg class="gate-ring" viewBox="0 0 64 64" aria-hidden="true">
            <circle class="gate-ring-track" cx="32" cy="32" :r="RADIUS" />
            <circle
              class="gate-ring-fill"
              cx="32"
              cy="32"
              :r="RADIUS"
              :stroke-dasharray="CIRCUMFERENCE"
              :stroke-dashoffset="dashOffset"
            />
          </svg>
          <span class="gate-hold-label">按住</span>
        </button>
      </template>

      <template v-else>
        <strong class="gate-title">再答一道题</strong>
        <p class="gate-quiz">{{ quiz.a }} + {{ quiz.b }} = ?</p>
        <div class="gate-options">
          <button
            v-for="value in quiz.options"
            :key="value"
            type="button"
            class="gate-option"
            :data-wrong="wrong"
            @click="choose(value)"
          >{{ value }}</button>
        </div>
      </template>

      <p v-if="hint" class="gate-hint" role="status">{{ hint }}</p>
      <button type="button" class="gate-cancel" @click="emit('cancel')">先不用，返回儿童模式</button>
    </div>
  </div>
</template>
