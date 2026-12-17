<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { state, openCards } from '../store/home.js'

// 探索脚本仍负责每轮的选项、点位和权限。只移动已绑定的节点，避免把换点误发成文字。
const panel = ref(null)
const choices = ref(null)
const open = ref(false)
const listeners = new AbortController()
let observer
let input, form, island
const positions = []

function close() {
  open.value = false
}

function show() {
  if (input.disabled || input.value || form.dataset.editingName === 'true' || island.dataset.state !== 'sheet') return
  open.value = true
}

function outside(event) {
  if (!form.contains(event.target) && !panel.value.contains(event.target)) close()
}

function keys(event) {
  if (event.isComposing || event.keyCode === 229) return
  if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    input.focus({ preventScroll: true })
    close()
  } else if (event.key === 'ArrowDown' && event.target === input && !input.value) {
    show()
    if (!open.value) return
    event.preventDefault()
    requestAnimationFrame(() => {
      if (!open.value) return
      const items = panel.value.querySelectorAll('button:not(:disabled), a[href]')
      Array.from(items).find(item => item.getClientRects().length)?.focus()
    })
  }
}

onMounted(() => {
  input = document.getElementById('question')
  form = input.form
  island = document.getElementById('island')
  for (const id of ['options', 'zhihu-question', 'ask-zhihu-trigger', 'trail-bar']) {
    const item = document.getElementById(id)
    if (!item) continue
    positions.push([item, item.parentNode, item.nextSibling])
    if (id === 'ask-zhihu-trigger') document.getElementById('zhihu-ask-card').before(item)
    else choices.value.append(item)
  }
  const opts = { signal: listeners.signal }
  input.addEventListener('focus', show, opts)
  input.addEventListener('click', show, opts)
  for (const event of ['input', 'compositionstart']) input.addEventListener(event, close, opts)
  form.addEventListener('submit', close, opts)
  document.addEventListener('pointerdown', outside, opts)
  document.addEventListener('focusin', outside, opts)
  document.getElementById('dock').addEventListener('keydown', keys, opts)
  observer = new MutationObserver(() => {
    if (input.disabled || form.dataset.editingName === 'true' || island.dataset.state !== 'sheet') close()
  })
  for (const [node, key] of [[input, 'disabled'], [form, 'data-editing-name'], [island, 'data-state']]) {
    observer.observe(node, { attributes: true, attributeFilter: [key] })
  }
})

watch(() => [state.page, state.homeStage, state.settings], close)
onBeforeUnmount(() => {
  listeners.abort()
  observer?.disconnect()
  for (const [node, parent, next] of positions.reverse()) parent.insertBefore(node, next)
})
</script>

<template>
  <Teleport to="#question-form">
    <button class="ideas-toggle" type="button" aria-controls="question-ideas" :aria-expanded="open"
      :aria-label="open ? '收起提问建议' : '看看可以问什么'" title="提问建议" @click="open ? close() : show()">
      <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor" stroke-width="1.9"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="M9 17c0-3-4-4-4-8a7 7 0 0 1 14 0c0 4-4 5-4 8zM10 21h4M12 17v-6m-2-2 2 2 2-2" />
      </svg>
    </button>
  </Teleport>
  <Teleport to="#dock">
    <section v-show="open" id="question-ideas" ref="panel" aria-label="提问建议"
      @click="($event.target.closest('button, a') && close())">
      <div ref="choices" class="ideas-list"></div>
      <button type="button" class="ideas-today" @click="openCards">今天有什么<span aria-hidden="true">›</span></button>
    </section>
  </Teleport>
</template>

<style>
.home .explore-root #call #island #dock {
  position: relative;
  overflow: visible;
  & .ideas-toggle {
    flex: none;
    display: grid;
    place-items: center;
    width: 44px;
    height: 44px;
    border-radius: 50%;
    color: #506f91;
    background: transparent;
    border: 0;
    cursor: pointer;
  }
  & .ideas-toggle:is(:hover, [aria-expanded="true"]) { background: #fff2c6; color: #855000; }
  & #question-form:has(#question:disabled, #question:not(:placeholder-shown)) .ideas-toggle,
  & #question-form[data-editing-name="true"] .ideas-toggle { display: none; }
  & #question-ideas {
    position: absolute;
    z-index: 5;
    inset: auto 0 calc(100% + 8px);
    max-height: min(315px, 42dvh);
    overflow-y: auto;
    overscroll-behavior: contain;
    scrollbar-width: thin;
    scrollbar-color: #bccddd transparent;
    border-radius: 21px;
    padding: 8px;
    background: white;
    box-shadow: 0 8px 35px #142e5324, 0 1px 4px #142e5314;
    border: 1px solid #d5e3f1;
    font: 500 15px/1.5 var(--body);
    & #options, & #trail-set {
      display: grid;
      grid-template-columns: minmax(0, 1fr);
      gap: 3px;
      margin: 0;
      padding: 0;
    }
    & :is(button, #zhihu-question) {
      width: 100%;
      min-width: 0;
      height: auto;
      min-height: 44px;
      padding: 10px 12px;
      background: transparent;
      color: #254665;
      border: 0;
      border-radius: 13px;
      font: inherit;
      text-align: left;
      white-space: normal;
      overflow-wrap: anywhere;
      box-shadow: none;
      text-shadow: none;
      transform: none;
      animation: none;
    }
    & button:not([hidden]) { display: flex; align-items: center; justify-content: space-between; }
    & #options button::after {
      content: "↗";
      position: static;
      color: #5985b5;
      margin-left: 10px;
    }
    & #zhihu-question .zhihu-q-text { white-space: normal; }
    & #trail-bar {
      max-width: 100%;
      width: 100%;
      background: transparent;
      border: 0;
      padding: 0;
      box-shadow: none;
    }
    & #trail-list { mask: none; }
    & #trail-track { animation: none; width: 100%; }
    & #trail-track [data-ghost="true"] { display: none; }
    & #trail-set { width: 100%; }
    & #trail-set button { max-width: none; }
    & #trail-set button::before { content: "回看"; font-size: 13px; color: #607c99; }
    & .ideas-today { color: #155da9; }
    & .ideas-today span { font: 24px/1 var(--body); }
    & button:is(:hover, :focus-visible), & #zhihu-question:has(a:hover) {
      background: #eaf3ff;
      color: #0d59ae;
    }
  }
}
.home .explore-root #island:not([data-state="sheet"]) #dock .ideas-toggle { display: none; }
/* 需要确认的候选与发问入口属于当前结果，避免用户在输入框里猜操作。 */
.home .explore-root #call #guide-text {
  & #confirm-targets:not([hidden]) {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 10px;
  }
  & #confirm-targets button, & #ask-zhihu-trigger {
    color: #0a57ae;
    background: white;
    border: 1px solid #b8d8fb;
    border-radius: 14px;
    box-shadow: none;
    font: 600 16px/1.4 var(--body);
    min-height: 44px;
    max-width: 100%;
    white-space: normal;
    overflow-wrap: anywhere;
    padding: 8px 15px;
  }
  & #confirm-targets button:hover, & #ask-zhihu-trigger:hover { background: #edf6ff; }
  & #ask-zhihu-trigger { align-self: flex-start; margin-top: 10px; font-size: 15px; }
  & #ask-zhihu-trigger::before { content: none; }
  & #ask-zhihu-trigger[data-highlight="true"] { background: #eaf4ff; }
  & #zhihu-ask-card {
    border: 1px solid var(--atlas-rule);
    border-radius: 18px;
    background: white;
    box-shadow: none;
    padding: 14px;
    margin: 10px 0;
    color: var(--atlas-ink);
  }
  & #zhihu-ask-card .zhihu-ask-note { color: var(--atlas-body); font: 400 15px/1.55 var(--body); }
  & #zhihu-ask-card .zhihu-ask-draft { border: 1px solid var(--atlas-rule); background: var(--atlas-wash); color: var(--atlas-ink); }
  & #zhihu-ask-card :is(button, a) { min-height: 44px; box-shadow: none; border-radius: 12px; }
}
</style>
