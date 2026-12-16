<script setup>
// 家长轻门禁：长按 3 秒 + 一道一元一次方程，两步都过了才放行。
// 不收集任何信息、不强制登录；中途松手就从头再来，孩子连点也过不去。
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useEscape } from '../lib/useEscape.js'
import { state } from '../store/home.js'

const emit = defineEmits(['unlock', 'cancel'])
const cancelButton = ref(null)
let opener

const HOLD_MS = 3000
const RADIUS = 26
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

const step = ref('hold')      // hold → quiz
const progress = ref(0)       // 0..1
const hint = ref('')
const quiz = ref(makeQuiz())

let raf = 0
let holdStart = 0
let holding = false

function makeQuiz(previous) {
  const pick = limit => Math.floor(Math.random() * limit)
  const pool = Array.from({ length: 12 }, (_, i) => i + 3)
  const options = Array.from({ length: 4 }, () => pool.splice(pick(pool.length), 1)[0]).sort((a, b) => a - b)
  const c = 2 + pick(3)
  const a = c + 2 + pick(4)
  let b = 3 + pick(10)
  if (b === previous?.b) b = b === 12 ? 3 : b + 1
  // a > c 保证唯一解。题面仅保留系数和候选项，提交时直接代入验证。
  const d = (a - c) * options[pick(options.length)] + b
  return { a, b, c, d, options }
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

function startHold(event) {
  if (step.value !== 'hold' || holding || event?.repeat || event?.button > 0) return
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
  hint.value = '请连续按住 3 秒。'
}

function choose(value) {
  if (step.value !== 'quiz') return
  const { a, b, c, d } = quiz.value
  if (a * value + b === c * value + d) {
    step.value = 'done'
    emit('unlock')
    return
  }
  hint.value = '答案不对，已换一道新题。'
  quiz.value = makeQuiz(quiz.value)
}

onMounted(() => {
  opener = document.activeElement
  cancelButton.value?.focus({ preventScroll: true })
  window.addEventListener('pointerup', stopHold)
  window.addEventListener('pointercancel', stopHold)
  window.addEventListener('blur', stopHold)
})

onBeforeUnmount(() => {
  opener?.focus?.({ preventScroll: true })
  cancelAnimationFrame(raf)
  window.removeEventListener('pointerup', stopHold)
  window.removeEventListener('pointercancel', stopHold)
  window.removeEventListener('blur', stopHold)
})

useEscape(() => emit('cancel'))
</script>

<template>
  <div class="gate" role="dialog" aria-modal="true" aria-label="家长确认"
    :aria-describedby="state.parentGateHelp && step === 'hold' ? 'gate-reason' : undefined">
    <div class="gate-card">
      <button ref="cancelButton" type="button" class="gate-x" aria-label="取消" @click="emit('cancel')">×</button>

      <template v-if="step === 'hold'">
        <strong class="gate-title">{{ state.parentGateHelp ? '请家长来帮忙' : '家长确认' }}</strong>
        <p v-if="state.parentGateHelp" id="gate-reason">{{ state.parentGateHelp }}<br>请把设备交给家长。</p>
        <p class="gate-note">请家长按住圆圈 3 秒，再解一道方程。</p>
        <button
          type="button"
          class="gate-hold"
          aria-label="按住三秒"
          @pointerdown.prevent="startHold"
          @pointerleave="stopHold"
          @keydown.space.prevent="startHold"
          @keyup.space.prevent="stopHold"
          @keydown.enter.prevent="startHold"
          @keyup.enter.prevent="stopHold"
          @blur="stopHold"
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
        <strong class="gate-title">请选择 x 的值</strong>
        <p id="parent-equation" class="gate-quiz" aria-live="polite">{{ quiz.a }}x + {{ quiz.b }} = {{ quiz.c }}x + {{ quiz.d }}</p>
        <div class="gate-options" role="group" aria-labelledby="parent-equation">
          <button
            v-for="value in quiz.options"
            :key="value"
            type="button"
            class="gate-option"
            @click="choose(value)"
          >x = {{ value }}</button>
        </div>
      </template>

      <p v-if="hint" class="gate-hint" role="status">{{ hint }}</p>
      <button type="button" class="gate-cancel" @click="emit('cancel')">先不用，返回儿童模式</button>
    </div>
  </div>
</template>

<style scoped>
.gate { overflow: auto; padding: 18px 14px; }
.gate .gate-card { width: min(368px, 100%); min-width: 0; }
.gate .gate-title { padding-inline: 26px; }
.gate #gate-reason { margin: 14px 0 0; font: 600 16px/1.6 var(--body); color: #254669; text-wrap: balance; }
.gate .gate-quiz {
  margin-block: 18px;
  font: 700 clamp(19px, 6.3vw, 26px)/1.3 system-ui, sans-serif;
  letter-spacing: normal;
  font-variant-numeric: tabular-nums;
}
.gate .gate-options { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 12px; }
.gate .gate-option { min-width: 0; font: 650 19px/1.25 system-ui, sans-serif; }
.gate .gate-option:focus-visible, .gate .gate-hold:focus-visible { outline: 3px solid #1769dc; outline-offset: 3px; }
@media (max-height: 390px) {
  .gate { align-items: start; }
  .gate .gate-quiz { margin-block: 10px; }
  .gate .gate-option { min-height: 44px; }
}
</style>
