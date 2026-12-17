// 统一弹层 Escape：在 window 捕获阶段消费，避免先冒泡到探索页的 document 监听而清掉探索状态。
import { onMounted, onBeforeUnmount } from 'vue'

// 外链确认、家长验证等可以叠在手记或话题上。一次只交给最上面的可用弹层。
const layers = []

function onKey(event) {
  if (event.key !== 'Escape' || event.defaultPrevented) return
  const layer = layers.findLast(item => item.enabled())
  if (!layer) return
  event.preventDefault()
  event.stopImmediatePropagation()
  layer.handler(event)
}

export function useEscape(handler, { enabled = () => true } = {}) {
  const layer = { handler, enabled }
  onMounted(() => {
    if (!layers.length) window.addEventListener('keydown', onKey, true)
    layers.push(layer)
  })
  onBeforeUnmount(() => {
    const index = layers.indexOf(layer)
    if (index !== -1) layers.splice(index, 1)
    if (!layers.length) window.removeEventListener('keydown', onKey, true)
  })
}
