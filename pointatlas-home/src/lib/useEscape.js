// 统一弹层 Escape：在 window 捕获阶段消费，避免先冒泡到探索页的 document 监听而清掉探索状态。
import { onMounted, onBeforeUnmount } from 'vue'

export function useEscape(handler, { enabled = () => true } = {}) {
  function onKey(event) {
    if (event.key !== 'Escape' || event.defaultPrevented || !enabled()) return
    event.preventDefault()
    event.stopPropagation()
    handler(event)
  }
  onMounted(() => window.addEventListener('keydown', onKey, true))
  onBeforeUnmount(() => window.removeEventListener('keydown', onKey, true))
}
