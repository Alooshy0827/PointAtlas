<script setup>
// 消息栈：贴在刘看山右上方。
// 栈顶是新消息，后进来的压在上面；超过上限的旧消息从底部掉出去。
// 探索页自己的看山气泡也收进这里，避免两处各说各话。
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { state, dismissMessage } from '../store/home.js'

const pos = ref(null)
const whisper = ref('')
const whisperOpen = ref(false)
const settingsOpen = ref(false)
// 仅看山的悄悄话依赖探索页锚点，表单反馈等全局消息在任何页面都要可见。
const anchored = computed(() => !!pos.value && !settingsOpen.value
  && state.page === 'explore' && state.homeStage !== 'cards')
let observer = null
let moveObserver = null
let moveRaf = 0
let contentObserver = null
let syncRaf = 0
let stopStateWatch = null

// P0 修复：3D 画布（168×168）可见时按画布换算头部右上角，避免锚在 92×92 的 .pip 腰部
function anchor() {
  const pip = document.querySelector('.explore-root .pip')
  if (pip && (pip.getAttribute('data-home') === 'true' || pip.getAttribute('data-inframe') === 'true')) return null
  const cv = document.getElementById('kanshan-3d')
  if (cv) {
    const st = window.getComputedStyle(cv)
    if (st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) >= 0.05) {
      const cr = cv.getBoundingClientRect()
      if (cr.width > 40 && cr.height > 40) {
        return {
          left: cr.left + cr.width * 0.84,
          top: cr.top + cr.height * 0.14
        }
      }
    }
  }
  for (const sel of ['.explore-root .pip', '#kanshan-body', '#avatar']) {
    const el = document.querySelector(sel)
    if (!el) continue
    const style = window.getComputedStyle(el)
    if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) < 0.05) continue
    const r = el.getBoundingClientRect()
    if (r.width > 40 && r.height > 40) {
      return {
        left: r.right + 10,
        top: r.top - 12
      }
    }
  }
  return null
}

function place() {
  const pt = anchor()
  if (!pt) { pos.value = null; return }
  const left = Math.min(pt.left, window.innerWidth - 156)
  pos.value = {
    left: Math.max(8, Math.round(left)) + 'px',
    top: Math.max(58, Math.round(pt.top)) + 'px'
  }
}

function watchSettings() {
  if (observer) return
  const panel = document.getElementById('memory-panel')
  if (!panel) return
  const apply = () => {
    settingsOpen.value = !panel.hidden
    document.querySelector('.explore-root')?.classList.toggle('is-settings-open', settingsOpen.value)
    // 让看山坐下（3D 看山读这个属性）
    const avatar = document.getElementById('avatar')
    if (avatar) avatar.setAttribute('data-sitting', String(settingsOpen.value))
    scheduleSync()
  }
  apply()
  observer = new MutationObserver(apply)
  observer.observe(panel, { attributes: true, attributeFilter: ['hidden'] })
}

// 拖动、跑动时看山每帧都在改 .pip 的 transform：盯着这个属性跟着挪。
// 350ms 的轮询只够兜底（气泡文字、讲稿展开这些状态），跟不上拖动。
function watchMascot() {
  if (moveObserver) return
  const pip = document.querySelector('.explore-root .pip')
  if (!pip) return
  moveObserver = new MutationObserver(() => {
    if (moveRaf) return
    moveRaf = requestAnimationFrame(() => { moveRaf = 0; place() })
  })
  moveObserver.observe(pip, { attributes: true, attributeFilter: ['style'] })
}

// 探索页先异步挂载 DOM，再不断改气泡文字与状态属性。盯真实 DOM 变化并合批到一帧，
// 替代原先常驻的 350ms 轮询：静止时不跑布局，变化时也不会漏掉。
function scheduleSync() {
  if (syncRaf) return
  syncRaf = requestAnimationFrame(() => {
    syncRaf = 0
    sync()
  })
}

function watchContent() {
  if (contentObserver) return
  const root = document.querySelector('.home')
  if (!root) return
  contentObserver = new MutationObserver(scheduleSync)
  contentObserver.observe(root, {
    subtree: true,
    childList: true,
    characterData: true,
    attributes: true,
    attributeFilter: ['data-state', 'data-busy', 'data-whisper-open']
  })
}


function sync() {
  if (!observer) watchSettings()
  if (!moveObserver) watchMascot()
  const el = document.getElementById('kanshan-whisper')
  const pip = document.querySelector('.explore-root .pip')
  whisper.value = el ? (el.textContent || '').trim() : ''
  whisperOpen.value = !!pip && pip.getAttribute('data-whisper-open') === 'true'
  place()
}

onMounted(() => {
  sync()
  watchSettings()
  watchMascot()
  watchContent()
  stopStateWatch = watch(
    () => [state.page, state.homeStage],
    scheduleSync
  )
  scheduleSync()
  window.addEventListener('resize', place)
})

onBeforeUnmount(() => {
  observer?.disconnect()
  moveObserver?.disconnect()
  contentObserver?.disconnect()
  cancelAnimationFrame(moveRaf)
  cancelAnimationFrame(syncRaf)
  stopStateWatch?.()
  window.removeEventListener('resize', place)
})

</script>

<template>
  <div
    v-if="anchored || state.messages.length"
    class="msg-stack"
    :class="{ 'is-floating': !anchored }"
    :style="anchored ? pos : undefined"
    role="status"
    aria-live="polite"
  >
    <!-- 栈顶：最新进来的消息 -->
    <div v-for="m in state.messages" :key="m.id" class="msg-item">
      <span>{{ m.text }}</span>
      <button type="button" aria-label="知道了" @click="dismissMessage(m.id)">×</button>
    </div>

    <p v-if="anchored && whisperOpen && whisper" class="msg-whisper">{{ whisper }}</p>
  </div>
</template>
