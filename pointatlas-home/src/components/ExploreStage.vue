<script setup>
// 探索流程：把探索页的 DOM、样式与脚本原样装进主页。
// 同一份文档、同一个 localStorage，不再有页面跳转；点镜头直接开始识别。
//
// - DOM：从探索页 HTML 里取 #call 注入；
// - 样式：拉回来后按 .explore-root 作用域化，避免和主页的类名互相污染；
// - 脚本：探索页的 explore.js 是自启动的 IIFE，DOM 就位后再加载即可。
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { scopeCss } from '../lib/scopeCss.js'
import { EXPLORE_HTML_URL, EXPLORE_ASSET_BASE } from '../config.js'

const host = ref(null)
const status = ref('loading')   // loading | ready | failed
let styleEl = null
let highlightStyleEl = null
let scriptEl = null

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const el = document.createElement('script')
    el.src = src
    el.onload = () => resolve()
    el.onerror = () => reject(new Error('explore script failed'))
    document.head.appendChild(el)
    scriptEl = el
  })
}

onMounted(async () => {
  try {
    const html = await (await fetch(EXPLORE_HTML_URL, { cache: 'no-store' })).text()
    const doc = new DOMParser().parseFromString(html, 'text/html')
    const call = doc.getElementById('call')
    if (!call) throw new Error('explore markup not found')
    host.value.appendChild(document.importNode(call, true))

    const css = await (await fetch(EXPLORE_ASSET_BASE + 'explore.css', { cache: 'no-store' })).text()
    styleEl = document.createElement('style')
    styleEl.textContent = scopeCss(css, '.explore-root')
    document.head.appendChild(styleEl)

    // 同步注入 Apple 风格暖金流光浮起动效样式（.object-highlight 命名空间独立，与主页零冲突）
    try {
      const hlCss = await (await fetch(EXPLORE_ASSET_BASE + 'object-highlight.css', { cache: 'no-store' })).text()
      if (hlCss) {
        highlightStyleEl = document.createElement('style')
        highlightStyleEl.textContent = hlCss
        document.head.appendChild(highlightStyleEl)
      }
    } catch {}

    await loadScript(EXPLORE_ASSET_BASE + 'explore.js')
    status.value = 'ready'
  } catch (err) {
    status.value = 'failed'
  }
})

onBeforeUnmount(() => {
  styleEl?.remove()
  highlightStyleEl?.remove()
  scriptEl?.remove()
})
</script>

<template>
  <div ref="host" class="explore-root" :data-status="status"></div>
</template>
