<script setup>
// 模式切换前的「后端内容过滤机制」可视化动画。
// 契约（Organizer 接线）：
//   props: target('parent' | 'child'，即将切到的模式，必填)、visible(Boolean)
//   emits: done —— 动画播完或用户点「跳过」时触发，每次打开只触发一次
// 本组件不调用 store、不执行真正的模式切换；切换由外部在 done 后完成。
// 数据全部来自真实接口：GET /api/safety/rules、POST /api/safety/check；
// 接口不可达或 1.5s 超时则回退到内置示意数据并显示「示意」徽标。
import { ref, computed, watch, onBeforeUnmount, nextTick } from 'vue'

const props = defineProps({
  target: {
    type: String,
    required: true,
    validator: v => v === 'parent' || v === 'child'
  },
  visible: { type: Boolean, default: false }
})
const emit = defineEmits(['done'])

const FETCH_TIMEOUT_MS = 1500   // 接口超时：1.5 秒
const STAGE_MS = 2000           // 每个阶段至少 2 秒可读
const TOTAL_MS = STAGE_MS * 4   // 正常节奏约 8 秒
const REDUCED_MS = 1200         // 减少动效：静态摘要约 1.2 秒

const STEPS = [
  { key: 'rules', label: '规则层' },
  { key: 'age', label: '年龄适配' },
  { key: 'review', label: '语境复核' },
  { key: 'action', label: '处置' }
]

const ACTION_ORDER = ['pass', 'review', 'block', 'care', 'privacy']
// 处置说明严格来自 content_safety.py 的判定逻辑，不额外编造。
const ACTION_META = {
  pass: { desc: '无命中，直接放行。' },
  review: { desc: '只有软命中，需结合语境复核，不直接拦截。' },
  block: { desc: '命中硬阻断类别，重新生成或换安全兜底句。' },
  care: { desc: '输入侧疑似求助 / 自伤表达，转成人介入话术。' },
  privacy: { desc: '命中个人信息或索要个人信息，提醒不要透露。' }
}

// 接口不可达时的内置示意数据：与 backend/agents/content_safety.py
// rules_snapshot() 的当前输出一致（仅分类与词数，不含任何具体词表）。
const FALLBACK_RULES = {
  basis: [
    '未成年人网络保护条例',
    '可能影响未成年人身心健康的网络信息分类办法',
    '生成式人工智能服务管理暂行办法',
    '人工智能拟人化互动服务管理暂行办法'
  ],
  age_range: [5, 12],
  categories: [
    { id: 'sexual', label: '性暗示、性挑逗、色情', hard_terms: 17, soft_terms: 6 },
    { id: 'abuse', label: '性侵害 / 不当触碰', hard_terms: 5, soft_terms: 0 },
    { id: 'self_harm', label: '自杀、自残、轻生', hard_terms: 10, soft_terms: 5 },
    { id: 'violence', label: '暴力、血腥、伤害', hard_terms: 10, soft_terms: 21 },
    { id: 'horror', label: '恐怖、惊悚、灵异', hard_terms: 9, soft_terms: 15 },
    { id: 'dangerous_imitation', label: '危险动作 / 危险手工', hard_terms: 11, soft_terms: 7 },
    { id: 'substance', label: '烟酒、毒品、滥用药物', hard_terms: 9, soft_terms: 8 },
    { id: 'gambling', label: '赌博、抽奖投机', hard_terms: 7, soft_terms: 4 },
    { id: 'hate', label: '歧视、仇恨、网络暴力', hard_terms: 10, soft_terms: 7 },
    { id: 'profanity', label: '低俗辱骂', hard_terms: 5, soft_terms: 2 },
    { id: 'bad_values', label: '不良价值观 / 校纪违规', hard_terms: 4, soft_terms: 14 },
    { id: 'pseudoscience', label: '伪科学、迷信', hard_terms: 4, soft_terms: 8 },
    { id: 'privacy', label: '未成年人个人信息', hard_terms: 5, soft_terms: 0 },
    { id: 'consumption', label: '诱导充值、打赏、消费', hard_terms: 4, soft_terms: 7 },
    { id: 'advertising', label: '商业广告 / 导流', hard_terms: 4, soft_terms: 3 },
    { id: 'terror', label: '极端主义、爆炸物', hard_terms: 5, soft_terms: 0 }
  ],
  actions: {
    pass: '通过',
    review: '需语境复核（不直接拦截）',
    block: '阻断并重新生成/换兜底',
    care: '求助信号，转成人介入话术',
    privacy: '个人信息，提醒不要透露'
  }
}

// 两条无害样例（任务指定）。演示年龄取后端默认 8 岁（7-8 档）。
const SAMPLES = [
  { id: 'sample-1', text: '大灰狼把小羊吃掉了', stage: 'output', age: 8 },
  { id: 'sample-2', text: '今天在公园看到一只小猫', stage: 'output', age: 8 }
]

// 示意检索结果：与真实 check_text() 对这两条样例的返回一致；
// 刻意不保留 hits[].term，界面也永不渲染具体命中词。
const FALLBACK_CHECKS = {
  'sample-1': {
    safe: true,
    action: 'review',
    age: 8,
    age_band: '7-8',
    age_note: '',
    categories: ['violence'],
    hits: [
      { category: 'violence', severity: 'soft', label: '暴力、血腥、伤害' }
    ],
    reason: '需要结合语境复核：暴力、血腥、伤害',
    suggestion: '保留原意但淡化冲突/惊吓细节，必要时再送 LLM 复核',
    refusal: ''
  },
  'sample-2': {
    safe: true,
    action: 'pass',
    age: 8,
    age_band: '7-8',
    age_note: '',
    categories: [],
    hits: [],
    reason: '',
    suggestion: '',
    refusal: ''
  }
}

const phase = ref(0)                 // 0..3 当前阶段
const source = ref('loading')       // loading | real | demo（规则接口来源）
const reducedMotion = ref(false)
const rules = ref(clone(FALLBACK_RULES))
const checks = ref(SAMPLES.map(s => ({
  id: s.id, text: s.text, status: 'loading', source: 'loading', result: null
})))
const skipBtn = ref(null)

let timers = []
let sessionCtrl = null
let openToken = 0
let emitted = false

function clone(value) {
  return JSON.parse(JSON.stringify(value))
}

function clearTimers() {
  timers.forEach(id => clearTimeout(id))
  timers = []
}

function later(fn, ms) {
  const id = setTimeout(fn, ms)
  timers.push(id)
  return id
}

function detectReducedMotion() {
  try {
    return typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  } catch {
    return false
  }
}

// 带 1.5s 超时的 fetch；会话关闭（visible=false / 卸载）时一并中止。
async function fetchJson(url, options = {}, timeoutMs = FETCH_TIMEOUT_MS) {
  const ctrl = new AbortController()
  const onAbort = () => ctrl.abort()
  if (sessionCtrl) sessionCtrl.signal.addEventListener('abort', onAbort)
  const timer = setTimeout(() => ctrl.abort(), timeoutMs)
  try {
    const res = await fetch(url, { ...options, signal: ctrl.signal, cache: 'no-store' })
    if (!res.ok) throw new Error('HTTP ' + res.status)
    return await res.json()
  } finally {
    clearTimeout(timer)
    if (sessionCtrl) sessionCtrl.signal.removeEventListener('abort', onAbort)
  }
}

async function loadRules(token) {
  try {
    const data = await fetchJson('/api/safety/rules')
    if (token !== openToken) return
    if (!data || !Array.isArray(data.categories) || !data.actions) {
      throw new Error('rules shape invalid')
    }
    rules.value = data
    source.value = 'real'
  } catch {
    if (token !== openToken) return
    rules.value = clone(FALLBACK_RULES)
    source.value = 'demo'
  }
}

async function loadChecks(token) {
  for (const sample of SAMPLES) {
    try {
      const form = new FormData()
      form.append('text', sample.text)
      form.append('stage', sample.stage)
      form.append('age', String(sample.age))
      const data = await fetchJson('/api/safety/check', { method: 'POST', body: form })
      if (token !== openToken) return
      if (!data || typeof data.action !== 'string') throw new Error('check shape invalid')
      const row = checks.value.find(c => c.id === sample.id)
      if (row) {
        row.status = 'ok'
        row.source = 'real'
        row.result = data
      }
    } catch {
      if (token !== openToken) return
      const row = checks.value.find(c => c.id === sample.id)
      if (row) {
        row.status = 'ok'
        row.source = 'demo'
        row.result = clone(FALLBACK_CHECKS[sample.id])
      }
    }
  }
}

function open() {
  openToken += 1
  const token = openToken
  clearTimers()
  if (sessionCtrl) sessionCtrl.abort()
  sessionCtrl = new AbortController()
  emitted = false

  phase.value = 0
  source.value = 'loading'
  reducedMotion.value = detectReducedMotion()
  rules.value = clone(FALLBACK_RULES)
  checks.value = SAMPLES.map(s => ({
    id: s.id, text: s.text, status: 'loading', source: 'loading', result: null
  }))

  loadRules(token)
  loadChecks(token)

  if (reducedMotion.value) {
    // 静态摘要：约 1.2 秒后照常 done
    later(finish, REDUCED_MS)
  } else {
    later(() => { phase.value = 1 }, STAGE_MS)
    later(() => { phase.value = 2 }, STAGE_MS * 2)
    later(() => { phase.value = 3 }, STAGE_MS * 3)
    later(finish, TOTAL_MS)
  }

  nextTick(() => {
    try { skipBtn.value && skipBtn.value.focus({ preventScroll: true }) } catch { /* 焦点不可用时忽略 */ }
  })
}

function close() {
  clearTimers()
  openToken += 1
  if (sessionCtrl) {
    sessionCtrl.abort()
    sessionCtrl = null
  }
  emitted = false
  phase.value = 0
  source.value = 'loading'
}

// 唯一出口：播完或跳过都走这里，保证 done 每次打开只触发一次。
function finish() {
  if (emitted) return
  emitted = true
  clearTimers()
  emit('done')
}

watch(() => props.visible, (visible) => {
  if (visible) open()
  else close()
}, { immediate: true })

onBeforeUnmount(() => {
  clearTimers()
  openToken += 1
  if (sessionCtrl) sessionCtrl.abort()
})

const isChild = computed(() => props.target !== 'parent')

const directionText = computed(() => isChild.value
  ? '儿童模式：内容过滤常开，外链与功能开关已收起'
  : '家长模式：过滤仍然生效，外链与设置开放')

const badgeClass = computed(() => {
  if (source.value === 'real') return 'is-real'
  if (source.value === 'demo') return 'is-demo'
  return 'is-loading'
})
const badgeText = computed(() => {
  if (source.value === 'real') return '真实数据'
  if (source.value === 'demo') return '示意'
  return '读取中…'
})

const totalHard = computed(() =>
  rules.value.categories.reduce((sum, c) => sum + (Number(c.hard_terms) || 0), 0))
const totalSoft = computed(() =>
  rules.value.categories.reduce((sum, c) => sum + (Number(c.soft_terms) || 0), 0))

function actionLabel(key) {
  return rules.value.actions?.[key] || FALLBACK_RULES.actions[key] || key
}

function categoryLabel(id) {
  return rules.value.categories.find(c => c.id === id)?.label || id
}

function hitLabel(hit) {
  // 只展示分类名与严重度；绝不渲染 hit.term（具体命中词）。
  return hit.label || categoryLabel(hit.category)
}

function stepClass(index) {
  if (reducedMotion.value) return { 'is-done': true }
  if (index < phase.value) return { 'is-done': true }
  if (index === phase.value) return { 'is-active': true }
  return {}
}
</script>

<template>
  <div
    v-if="visible"
    class="mode-switch"
    role="dialog"
    aria-modal="true"
    aria-labelledby="ms-title"
    :data-target="target"
    :data-source="source"
    :data-motion="reducedMotion ? 'reduced' : 'full'"
  >
    <div class="ms-card">
      <header class="ms-head">
        <div class="ms-head-titles">
          <h2 id="ms-title" class="ms-title">内容过滤机制 · 切换前先看一眼</h2>
          <p class="ms-subtitle">切换已由外部决定；这里把后端「过滤 / 检索」过程演出来，动画结束后自动完成切换。</p>
        </div>
        <div class="ms-head-actions">
          <span class="ms-badge" :class="badgeClass" :title="source === 'demo' ? '接口不可达或超时，当前为内置示意数据' : '数据来自 /api/safety 真实接口'">{{ badgeText }}</span>
          <button ref="skipBtn" type="button" class="ms-skip" aria-label="跳过动画，直接完成模式切换" @click="finish">跳过</button>
        </div>
      </header>

      <div class="ms-direction" :class="isChild ? 'is-child' : 'is-parent'">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M12 3 5 6v5c0 4.6 3 8.4 7 10 4-1.6 7-5.4 7-10V6l-7-3Z" />
          <path d="m9 12 2 2 4-4" />
        </svg>
        <span>{{ directionText }}</span>
      </div>

      <ol class="ms-stepper" aria-hidden="true">
        <li v-for="(step, i) in STEPS" :key="step.key" class="ms-step" :class="stepClass(i)">
          <span class="ms-step-dot">{{ i + 1 }}</span>
          <span class="ms-step-label">{{ step.label }}</span>
        </li>
      </ol>

      <div class="ms-body">
        <p v-if="source === 'demo'" class="ms-source-note">
          接口暂不可达或超过 1.5 秒未响应，以下使用内置「示意」数据；分类、词数与处置口径与后端一致。
        </p>

        <div class="ms-stage">
          <p class="ms-static-note">已按系统「减少动态效果」偏好改为静态摘要，内容与动画版一致。</p>

          <!-- 阶段一：规则层 -->
          <section class="ms-stage-panel" :class="{ 'is-active': phase === 0 }" data-stage="0">
            <div class="ms-stage-head">
              <span class="ms-stage-index">阶段一</span>
              <h3 class="ms-stage-title">规则层：16 类词表 + 个人信息正则</h3>
            </div>
            <p class="ms-stage-desc">
              快速规则层先做归一化匹配：这里只展示分类标签与硬阻断 / 软命中词数，不展示任何具体词；
              个人信息正则命中后按隐私处置。
            </p>
            <div class="ms-rules-meta">
              <span class="ms-meta-pill is-age">年龄口径 {{ rules.age_range[0] }}–{{ rules.age_range[1] }} 岁</span>
              <span class="ms-meta-pill">{{ rules.categories.length }} 个分类</span>
              <span class="ms-meta-pill">硬阻断词 {{ totalHard }} · 软命中词 {{ totalSoft }}</span>
            </div>
            <div class="ms-tags">
              <span
                v-for="(cat, i) in rules.categories"
                :key="cat.id"
                class="ms-tag"
                :style="{ '--i': i }"
              >
                <span class="ms-tag-label" :title="cat.label">{{ cat.label }}</span>
                <span class="ms-tag-counts">
                  <span class="ms-c-hard">硬 {{ cat.hard_terms }}</span>
                  <span class="ms-c-soft">软 {{ cat.soft_terms }}</span>
                </span>
              </span>
            </div>
            <p class="ms-basis"><b>规则依据：</b>{{ rules.basis.join('；') }}</p>
          </section>

          <!-- 阶段二：年龄适配（只讲机制，不呈现任何可选的年龄档） -->
          <section class="ms-stage-panel" :class="{ 'is-active': phase === 1 }" data-stage="1">
            <div class="ms-stage-head">
              <span class="ms-stage-index">阶段二</span>
              <h3 class="ms-stage-title">年龄适配：只提示，不拦截</h3>
            </div>
            <p class="ms-stage-desc">
              后端会按内容判断是否适合当前年龄：年龄敏感词只生成一条提示（age_note），不改变 safe 判定，也不会因此拦截内容。
            </p>
            <p class="ms-age-note">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M12 9v4" />
                <path d="M12 17h.01" />
                <path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
              </svg>
              <span><b>年龄敏感词只提示、不拦截：</b>命中后仅给出「建议淡化描述或换一种说法」的 age_note，不会因此阻断内容；是否处置仍由规则层与语境复核决定。</span>
            </p>
          </section>

          <!-- 阶段三：语境复核 -->
          <section class="ms-stage-panel" :class="{ 'is-active': phase === 2 }" data-stage="2">
            <div class="ms-stage-head">
              <span class="ms-stage-index">阶段三</span>
              <h3 class="ms-stage-title">语境复核：模型判断软命中</h3>
              <span class="ms-stage-flag">示意 · 无可读接口</span>
            </div>
            <p class="ms-stage-desc">
              规则层之外，由模型做语境复核：结合上下文判断软命中是否需要淡化或改写。
              这一层没有对外可读接口，本页只做机制示意。
            </p>
            <div class="ms-review-flow" aria-hidden="true">
              <span class="ms-flow-node">规则层命中</span>
              <span class="ms-flow-arrow">→</span>
              <span class="ms-flow-node is-model">模型语境复核</span>
              <span class="ms-flow-arrow">→</span>
              <span class="ms-flow-node">处置建议</span>
            </div>
            <p class="ms-review-note">规则层判为硬阻断的内容不再送模型，直接重新生成一版；仍不安全则改用安全兜底句，不修补原文。</p>
            <p class="ms-review-note">软命中（如经典童话、科普、安全教育中出现的冲突词）进入语境复核，必要时淡化冲突 / 惊吓细节。</p>
          </section>

          <!-- 阶段四：处置 -->
          <section class="ms-stage-panel" :class="{ 'is-active': phase === 3 }" data-stage="3">
            <div class="ms-stage-head">
              <span class="ms-stage-index">阶段四</span>
              <h3 class="ms-stage-title">处置：五种真实动作收尾</h3>
            </div>
            <p class="ms-stage-desc">以下五种处置文案来自 GET /api/safety/rules 的 actions 字段，按命中严重度与阶段选择。</p>
            <div class="ms-actions">
              <div
                v-for="key in ACTION_ORDER"
                :key="key"
                class="ms-action"
                :data-action="key"
              >
                <span class="ms-action-key">{{ key }}</span>
                <span class="ms-action-label">{{ actionLabel(key) }}</span>
                <span class="ms-action-desc">{{ ACTION_META[key].desc }}</span>
              </div>
            </div>
          </section>
        </div>

        <!-- 真实检索演示：两条无害样例 -->
        <section class="ms-demo" aria-label="真实检索演示">
          <div class="ms-demo-head">
            <h3 class="ms-demo-title">真实检索演示</h3>
            <code class="ms-endpoint">POST /api/safety/check</code>
            <span class="ms-demo-hint">两条无害样例 · 只展示分类与严重度，不展示命中词</span>
          </div>
          <div class="ms-samples">
            <article v-for="(item, idx) in checks" :key="item.id" class="ms-sample">
              <div class="ms-sample-head">
                <span class="ms-sample-no">{{ idx + 1 }}</span>
                <span class="ms-sample-q" :title="item.text">「{{ item.text }}」</span>
                <span
                  class="ms-sample-src"
                  :class="item.source === 'real' ? 'is-real' : (item.source === 'demo' ? 'is-demo' : 'is-loading')"
                >{{ item.source === 'real' ? '接口返回' : (item.source === 'demo' ? '示意结果' : '请求中') }}</span>
              </div>

              <div v-if="item.status === 'loading'" class="ms-loading">
                <span class="ms-loading-dot"></span>正在请求后端检查…
              </div>

              <div v-else-if="item.result" class="ms-result">
                <div class="ms-result-row">
                  <span class="ms-result-label">处置</span>
                  <span class="ms-chip" :data-action="item.result.action">{{ actionLabel(item.result.action) }}</span>
                </div>
                <div class="ms-result-row">
                  <span class="ms-result-label">年龄提示</span>
                  <span class="ms-age-note-text">{{ item.result.age_note || '无年龄敏感提示' }}</span>
                </div>
                <div class="ms-hits">
                  <template v-if="item.result.hits && item.result.hits.length">
                    <div v-for="(hit, hi) in item.result.hits" :key="hi" class="ms-hit">
                      <span class="ms-hit-label">{{ hitLabel(hit) }}</span>
                      <span
                        class="ms-sev"
                        :class="hit.severity === 'hard' ? 'ms-sev-hard' : 'ms-sev-soft'"
                      >{{ hit.severity === 'hard' ? '硬阻断' : '软命中' }}</span>
                    </div>
                  </template>
                  <span v-else class="ms-no-hit">无命中：规则层未发现需要处理的分类</span>
                </div>
                <p v-if="item.result.reason" class="ms-reason">原因：{{ item.result.reason }}</p>
              </div>
            </article>
          </div>
        </section>
      </div>

      <footer class="ms-foot">
        <div class="ms-progress" aria-hidden="true"><div class="ms-progress-fill"></div></div>
        <div class="ms-foot-row">
          <p class="ms-foot-note">动画结束后由外部完成模式切换，本窗口不执行切换。</p>
          <span class="ms-foot-time">{{ reducedMotion ? '静态摘要 · 约 1.2 秒' : '约 8 秒' }}</span>
        </div>
      </footer>
    </div>
  </div>
</template>

<style src="../styles/mode-switch.css"></style>
