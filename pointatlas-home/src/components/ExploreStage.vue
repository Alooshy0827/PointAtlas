<script setup>
// 探索流程：把探索页的 DOM、样式与脚本原样装进主页。
// 同一份文档、同一个 localStorage，不再有页面跳转；点镜头直接开始识别。
//
// - DOM：从探索页 HTML 里取 #call 注入；
// - 样式：拉回来后按 .explore-root 作用域化，避免和主页的类名互相污染；
// - 脚本：探索页的 explore.js 是自启动的 IIFE，DOM 就位后再加载即可。
//
// 首次加载时先备齐 HTML 与 CSS，注入作用域样式后再挂载 DOM。
// 否则装饰 SVG、看山图片和对话卡会以浏览器默认样式闪现一帧。
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { scopeCss } from '../lib/scopeCss.js'
import { getInspirations, getSession, invalidateSession } from '../lib/api.js'
import { EXPLORE_HTML_URL, EXPLORE_ASSET_BASE } from '../config.js'
import { applyUserMode, applySpeechPref } from '../store/home.js'

const host = ref(null)
const status = ref('loading')   // loading | ready | failed
let styleEl = null
let highlightStyleEl = null
let scriptEl = null
let disposed = false
const slow = ref(false)
let loadingTimer

async function fetchText(url, { optional = false } = {}) {
  const response = await fetch(url, { cache: url === EXPLORE_HTML_URL ? 'no-store' : 'default' })
  if (!response.ok) {
    if (optional) return ''
    throw new Error(`explore asset failed: ${url}`)
  }
  return response.text()
}

function loadScript(src) {
  return new Promise((resolve, reject) => {
    const el = document.createElement('script')
    el.src = src
    // 只传给这次挂载的脚本，不在 window 或持久化存储中暴露令牌。
    el.pointAtlasClient = { getInspirations, getSession, invalidateSession }
    el.onload = () => { delete el.pointAtlasClient; resolve() }
    el.onerror = () => { delete el.pointAtlasClient; reject(new Error('explore script failed')) }
    document.head.appendChild(el)
    scriptEl = el
  })
}

onMounted(async () => {
  loadingTimer = setTimeout(() => { slow.value = true }, 8000)
  try {
    const [html, css, hlCss] = await Promise.all([
      fetchText(EXPLORE_HTML_URL),
      fetchText(EXPLORE_ASSET_BASE + 'explore.css'),
      fetchText(EXPLORE_ASSET_BASE + 'object-highlight.css', { optional: true }).catch(() => '')
    ])
    if (disposed) return

    const doc = new DOMParser().parseFromString(html, 'text/html')
    const call = doc.getElementById('call')
    if (!call) throw new Error('explore markup not found')

    // 先把作用域样式挂进 head，再插入原始 DOM，避免无样式内容闪出。
    styleEl = document.createElement('style')
    // dropFontFace：全站共享 /assets/kuai-le.css，跳过旧版探索页的重复字体声明
    styleEl.textContent = scopeCss(css, '.explore-root', { dropFontFace: true })
    document.head.appendChild(styleEl)

    // 同步注入 Apple 风格暖金流光浮起动效样式（.object-highlight 命名空间独立，与主页零冲突）
    if (hlCss) {
      highlightStyleEl = document.createElement('style')
      highlightStyleEl.textContent = hlCss
      document.head.appendChild(highlightStyleEl)
    }

    host.value.appendChild(document.importNode(call, true))

    await loadScript(EXPLORE_ASSET_BASE + 'explore.js')
    if (disposed) return
    // 探索页 DOM 是后挂进来的：挂完再把模式属性补写到 #call 上，并按偏好对齐朗读开关
    applyUserMode()
    applySpeechPref()
    status.value = 'ready'
  } catch (err) {
    if (disposed) return
    status.value = 'failed'
  } finally {
    clearTimeout(loadingTimer)
  }
})

onBeforeUnmount(() => {
  disposed = true
  clearTimeout(loadingTimer)
  styleEl?.remove()
  highlightStyleEl?.remove()
  scriptEl?.remove()
})
</script>

<template>
  <div ref="host" class="explore-root" :data-status="status"></div>
  <div v-if="status !== 'ready'" role="status" class="explore-loading">
    <strong>{{ status === 'failed' ? '探索画面加载失败' : slow ? '探索画面加载有点慢' : '正在准备探索画面…' }}</strong>
    <p v-if="status === 'failed' || slow">
      请检查网络，再<a href="">重新加载</a>，或<a href="/">打开独立探索页</a>。
    </p>
  </div>
</template>

<style scoped>
.explore-loading {
  position: fixed; inset: 38% 16px auto; text-align: center; line-height: 1.8;
  color: #345672; font-size: 17px;
}
.home:not([data-page="explore"]) .explore-loading { display: none; }
</style>
