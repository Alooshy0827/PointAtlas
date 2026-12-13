<script setup>
// 消息栈：贴在刘看山右上方。
// 栈顶是新消息，后进来的压在上面；超过上限的旧消息从底部掉出去。
// 探索页自己的看山气泡也收进这里，避免两处各说各话。
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { state, openCards, dismissMessage, toast } from '../store/home.js'

const pos = ref(null)
const whisper = ref('')
const whisperOpen = ref(false)
const settingsOpen = ref(false)
const exploring = ref(false)
let timer = 0
let observer = null

// P0 修复：3D 画布（168×168）可见时按画布换算头部右上角，避免锚在 92×92 的 .pip 腰部
function anchor() {
  const pip = document.querySelector('.explore-root .pip')
  if (pip && pip.getAttribute('data-home') === 'true') return null
  const cv = document.getElementById('kanshan-3d')
  if (cv) {
    const st = window.getComputedStyle(cv)
    if (st.display !== 'none' && st.visibility !== 'hidden' && Number(st.opacity) >= 0.05) {
      const cr = cv.getBoundingClientRect()
      if (cr.width > 40 && cr.height > 40) {
        return {
          left: cr.left + cr.width * 0.66,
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
  }
  apply()
  observer = new MutationObserver(apply)
  observer.observe(panel, { attributes: true, attributeFilter: ['hidden'] })
}

function sync() {
  if (!observer) watchSettings()
  const el = document.getElementById('kanshan-whisper')
  const pip = document.querySelector('.explore-root .pip')
  const island = document.getElementById('island')
  const islandState = island ? island.getAttribute('data-state') || '' : ''
  whisper.value = el ? (el.textContent || '').trim() : ''
  whisperOpen.value = !!pip && pip.getAttribute('data-whisper-open') === 'true'
  // 正在识别或讲稿卡展开时，收起「今天有什么 / 找宝藏点」待机按钮，避免压在主体与讲稿上
  exploring.value = islandState === 'busy' || islandState === 'sheet'
  place()
}

onMounted(() => {
  sync()
  watchSettings()
  timer = setInterval(sync, 350)
  window.addEventListener('resize', place)
})

onBeforeUnmount(() => {
  clearInterval(timer)
  observer?.disconnect()
  window.removeEventListener('resize', place)
})

// 找宝藏点是探索页自己的能力：这里只是替孩子按下那个按钮
function scanTreasure() {
  const btn = document.getElementById('radar-btn')
  if (!btn || btn.hidden) return toast('先拍一张或选一张图，看山才能找宝藏点')
  btn.click()
}
</script>

<template>
  <div
    v-if="pos && !settingsOpen && !state.overlay && state.homeStage !== 'cards'"
    class="msg-stack"
    :style="pos"
  >
    <!-- 栈顶：最新进来的消息 -->
    <div v-for="m in state.messages" :key="m.id" class="msg-item">
      <span>{{ m.text }}</span>
      <button type="button" aria-label="知道了" @click="dismissMessage(m.id)">×</button>
    </div>

    <p v-if="whisperOpen && whisper" class="msg-whisper">{{ whisper }}</p>

    <button v-if="!exploring" type="button" class="h-chip" @click="openCards">今天有什么</button>
    <button v-if="!exploring" type="button" class="h-chip" @click="scanTreasure">找宝藏点</button>
  </div>
</template>
