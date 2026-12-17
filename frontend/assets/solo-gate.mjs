import { moderationReady, probeHealth, publishHealth, watchHealth } from './explore-health.mjs'

// 独立页沿用已有的家长验证和切换动画。验证期间后台复检仍生效，
// 只延后显示拦截窗，避免覆盖家长题目或在切换动画中短暂放开设备。
export function mountSoloGate({ call, nav, dialog, pending, openSoloGate, setExploreRestricted }) {
  let checking = true
  let ready = false
  let suspended = false
  let request
  const isChild = () => call.getAttribute('data-user-mode') !== 'parent'

  function render() {
    const restricted = isChild() && !ready
    const blocked = suspended || (isChild() && checking) || restricted
    call.inert = nav.inert = blocked
    pending.hidden = suspended || !restricted || !checking
    setExploreRestricted(restricted)
    if (!suspended && restricted && !checking) {
      if (!dialog.open) dialog.showModal()
    } else if (dialog.open) {
      dialog.close()
    }
  }

  function apply(data) {
    checking = false
    ready = moderationReady(data)
    publishHealth(data)
    render()
  }

  async function inspect() {
    request?.abort()
    const current = new AbortController()
    request = current
    const data = await probeHealth(current.signal)
    if (!current.signal.aborted) apply(data)
  }

  dialog.addEventListener('cancel', event => event.preventDefault())
  dialog.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
    }
  })
  dialog.querySelector('#solo-review-parent').addEventListener('click', openSoloGate)

  // 从后台或往返缓存回到页面时，只临时禁用旧画面的操作。离线窗、
  // 正在进行的家长验证和已选照片都留在原处，等待本次复核结果。
  function pauseForRefresh() {
    request?.abort()
    if (isChild() && ready) {
      checking = true
      render()
    }
  }
  document.addEventListener('visibilitychange', pauseForRefresh)
  window.addEventListener('pageshow', event => { if (event.persisted) pauseForRefresh() })
  const watcher = watchHealth(inspect, {
    active: isChild,
    onUnavailable() {
      request?.abort()
      apply(null)
    }
  })
  function enterMode() {
    suspended = false
    ready = false
    checking = true
    render()
    inspect()
    watcher.schedule()
  }
  window.addEventListener('pointatlas:mode-changed', enterMode)
  enterMode()
  return {
    suspend() { suspended = true; render() },
    resume() { suspended = false; render() }
  }
}
