<script setup>
import { ref, computed, watch, onBeforeUnmount, nextTick } from 'vue'

const props = defineProps({
  target: { type: String, required: true, validator: value => value === 'child' || value === 'parent' },
  visible: Boolean
})
const emit = defineEmits(['done'])

const FETCH_TIMEOUT_MS = 1500
const STAGE_MS = 1400
const SAMPLE_AGE = 8
const SAMPLES = [
  { text: '大灰狼把小羊吃掉了', fallback: 'review' },
  { text: '今天在公园看到一只小猫', fallback: 'pass' }
]
const ACTIONS = {
  pass: '通过', review: '需要复核', block: '停止展示', care: '请大人帮助', privacy: '保护隐私'
}

const phase = ref(0)
const source = ref('loading')
const reducedMotion = ref(false)
const summary = ref(null)
const checks = ref([])
const skipBtn = ref(null)

const steps = computed(() => [
  { label: '规则检查', note: summary.value ? '检查隐私等 ' + summary.value.count + ' 类内容' : '检查个人隐私等内容' },
  { label: '年龄适配', note: summary.value ? '为 ' + summary.value.ages + ' 岁孩子提供表达建议' : '按孩子的年龄给出提示' },
  { label: '语境复核', note: '遇到童话情节，结合前后文判断' },
  { label: '结果处理', note: '展示合适的内容，必要时换个说法' }
])

let session = null
let timers = []

// 一次切换只查询两句固定的示例，不上传当前对话。跳过或关闭时终止所有请求。
async function fetchJson(url, signal, options = {}) {
  const request = new AbortController()
  const abort = () => request.abort()
  signal.addEventListener('abort', abort, { once: true })
  const timeout = setTimeout(abort, FETCH_TIMEOUT_MS)
  try {
    const response = await fetch(url, { ...options, signal: request.signal, cache: 'no-store' })
    if (!response.ok) throw new Error('Unavailable')
    return await response.json()
  } finally {
    clearTimeout(timeout)
    signal.removeEventListener('abort', abort)
  }
}

async function loadRules(signal) {
  try {
    const data = await fetchJson('/api/safety/rules', signal)
    if (signal.aborted) return
    if (!Array.isArray(data?.categories) || !data.categories.length
      || !Array.isArray(data.age_range) || data.age_range.length !== 2
      || !data.age_range.every(Number.isInteger)) throw new Error('Invalid rules')
    summary.value = { count: data.categories.length, ages: data.age_range.join('–') }
    source.value = 'real'
  } catch {
    if (!signal.aborted) source.value = 'demo'
  }
}

async function checkSample(sample, i, signal) {
  try {
    const form = new FormData()
    form.append('text', sample.text)
    form.append('stage', 'output')
    form.append('age', String(SAMPLE_AGE))
    const data = await fetchJson('/api/safety/check', signal, { method: 'POST', body: form })
    if (signal.aborted) return
    if (!Object.hasOwn(ACTIONS, data?.action)) throw new Error('Invalid action')
    checks.value[i] = { text: sample.text, source: 'real', action: data.action }
  } catch {
    if (!signal.aborted) checks.value[i] = { text: sample.text, source: 'demo', action: sample.fallback }
  }
}

function close() {
  session?.abort()
  session = null
  timers.forEach(clearTimeout)
  timers = []
}

function finish() {
  if (!session) return
  close()
  emit('done')
}

function open() {
  close()
  session = new AbortController()
  const { signal } = session
  reducedMotion.value = !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  phase.value = 0
  summary.value = null
  source.value = 'loading'
  checks.value = SAMPLES.map(({ text }) => ({ text, source: 'loading' }))
  loadRules(signal)
  SAMPLES.forEach((sample, i) => checkSample(sample, i, signal))
  if (!reducedMotion.value) {
    for (let i = 1; i < steps.value.length; i++) {
      timers.push(setTimeout(() => { phase.value = i }, STAGE_MS * i))
    }
  }
  timers.push(setTimeout(finish, reducedMotion.value ? 3200 : STAGE_MS * steps.value.length))
  nextTick(() => { if (!signal.aborted) skipBtn.value?.focus({ preventScroll: true }) })
}

watch(() => props.visible, visible => visible ? open() : close(), { immediate: true })
onBeforeUnmount(close)
</script>

<template>
  <div v-if="visible" class="mode-switch" role="dialog" aria-modal="true" aria-labelledby="ms-title"
    :data-target="target" :data-source="source" :data-motion="reducedMotion ? 'reduced' : 'full'"
    @keydown.esc.stop.prevent="finish">
    <div class="ms-card">
      <header class="ms-head">
        <svg class="ms-shield" viewBox="0 0 32 32" fill="none" aria-hidden="true">
          <path d="M16 3 5 7v7c0 7 4 12 11 15 7-3 11-8 11-15V7Z" fill="#e7f1ff" stroke="currentColor" stroke-width="2.2" />
          <path d="m11 15 3 3 7-7" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <div>
          <h2 id="ms-title">内容过滤机制</h2>
          <p>{{ target === 'parent' ? '正在切换到家长模式' : '正在切回儿童模式' }}</p>
        </div>
        <button ref="skipBtn" class="ms-skip" type="button" @click="finish" @keydown.tab.prevent
          aria-label="跳过说明，立即切换模式">跳过</button>
      </header>

      <ol class="ms-steps" aria-label="内容检查的四个步骤">
        <li v-for="(step, i) in steps" :key="step.label" class="ms-step"
          :aria-current="!reducedMotion && phase === i ? 'step' : undefined"
          :class="{ 'is-done': reducedMotion || i < phase }">
          <span class="ms-index" aria-hidden="true">{{ i + 1 }}</span>
          <strong>{{ step.label }}</strong>
          <span class="ms-note">{{ step.note }}</span>
        </li>
      </ol>

      <section class="ms-demo" aria-labelledby="ms-demo-title">
        <h3 id="ms-demo-title">判定演示 <span>以 {{ SAMPLE_AGE }} 岁为例</span></h3>
        <div aria-live="polite">
          <div v-for="item in checks" :key="item.text" class="ms-sample">
            <span>{{ item.text }}</span>
            <span class="ms-chip" :data-action="item.action" :data-source="item.source">
              <template v-if="item.source === 'demo'">示意 · </template>{{ ACTIONS[item.action] || '判断中…' }}
            </span>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
