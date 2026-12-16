<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { EXPLORE_ASSET_BASE } from '../config.js'
import StartKanshan from './StartKanshan.vue'

const props = defineProps({ entry: Object })
const cursor = ref(0)
const seat = ref(null)
const ready = ref(false)
let observer

// 直达手记时，探索页的异步脚本可能还没把画布挂到页面。
// 只借用已归位的那一块画布，离开时由 StartKanshan 放回原来的位置。
function findCanvas() {
  if (!document.querySelector('#kanshan-body > #kanshan-3d')) return false
  observer?.disconnect()
  ready.value = true
  return true
}
onMounted(() => {
  if (findCanvas()) return
  const host = document.querySelector('.explore-root')
  if (!host || typeof MutationObserver === 'undefined') return
  observer = new MutationObserver(findCanvas)
  observer.observe(host, { childList: true, subtree: true })
})
onBeforeUnmount(() => observer?.disconnect())

const topics = computed(() => {
  const item = props.entry
  if (!item?.label) return [
    '屋檐上有两只小兽，你先看到了哪一只？',
    '左边那只小兽的角，像不像一根小树枝？',
    '右边的小兽朝哪边看？找找它的鼻尖吧。'
  ]
  const label = Array.from(item.label)
  const name = '「' + (label.length > 12 ? label.slice(0, 12).join('') + '…' : item.label) + '」'
  const question = item.questions?.find(q => typeof q === 'string' && q.trim() && q.length <= 24)
  const lines = [
    item.due ? '又见到' + name + '啦！还记得上次的发现吗？' : '说到' + name + '，你最想把哪个细节讲给我听？',
    '如果给' + name + '起个新名字，你会叫它什么？'
  ]
  if (question) lines.push('还记得你问的这句吗？“' + question + '”')
  if (item.myNote) lines.push('翻开' + name + '的感言，现在你想添哪一句？')
  if (item.author && item.url && item.author.length <= 14) lines.push('读过 @' + item.author + ' 的讲解后，你又想到了什么？')
  return lines
})
watch(() => props.entry?.label, () => { cursor.value = 0 })
const line = computed(() => topics.value[cursor.value % topics.value.length])

function greet(pose) {
  seat.value?.querySelector('#kanshan-3d')?.dispatchEvent(
    new CustomEvent('pointatlas:journal-greet', { detail: { pose } })
  )
}
function nextTopic() {
  cursor.value = (cursor.value + 1) % topics.value.length
  greet(['wave', 'happy', 'salute'][cursor.value % 3])
}
</script>

<template>
  <button ref="seat" type="button" class="journal-friend" @click="nextTopic">
    <span class="friend-line">
      <span class="friend-label">刘看山 <span>换一句
        <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 8a7 7 0 0 1 12-3l2 2m0-5v5h-5M17 12a7 7 0 0 1-12 3l-2-2m0 5v-5h5"/></svg>
      </span></span>
      <span aria-live="polite">{{ line }}</span>
    </span>
    <span class="friend-figure" aria-hidden="true">
      <StartKanshan v-if="ready" :controls="{ greet }" pose="wave" />
      <img v-else :src="EXPLORE_ASSET_BASE + 'kanshan-line-front.png'" alt="" />
    </span>
  </button>
</template>

<style scoped>
.journal-friend {
  --fox-size: clamp(92px, 8vw, 120px);
  display: flex; align-items: center; justify-content: flex-end; gap: 14px;
  min-width: 0; padding: 0; background: transparent; text-align: left;
  color: #203e62; font: 600 .92rem/1.45 var(--body); cursor: pointer;
}
.friend-figure { position: relative; flex: none; }
.friend-figure img { width: calc(var(--fox-size) * .8); height: var(--fox-size); object-fit: contain; }
.friend-figure::before {
  content: ''; position: absolute; bottom: 0; left: 0; right: 0;
  border-radius: 50%; height: 10px; background: #3a669622;
}
.friend-line {
  position: relative; flex: 1; max-width: 315px; min-width: 0; overflow-wrap: anywhere;
  padding: 10px 14px; border: 1.5px solid #81aed7; border-radius: 18px 18px 6px 18px;
  background: #fffef9; box-shadow: 0 3px 0 #b6d1e5;
}
.friend-line::after {
  content: ''; position: absolute; right: -6px; top: 57%; width: 10px; height: 10px;
  transform: rotate(45deg); background: #fffef9; border: solid #81aed7; border-width: 1.5px 1.5px 0 0;
}
.friend-label, .friend-label span { display: flex; align-items: center; gap: 4px; }
.friend-label { justify-content: space-between; color: #095ab8; margin-bottom: 4px; font-size: .8rem; }
.friend-label span { font-size: .75rem; font-weight: 500; }
.friend-label svg { width: 15px; height: 15px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; }
.journal-friend:hover .friend-line { border-color: #1b6dbd; }
.journal-friend:active .friend-line { box-shadow: none; transform: translateY(2px); }
@media (max-width: 620px) {
  .journal-friend { --fox-size: 82px; gap: 11px; font-size: .875rem; }
  .friend-line { max-width: none; padding: 9px 11px; }
}
</style>
