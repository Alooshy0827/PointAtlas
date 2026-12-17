// 两个入口共用超时与复核判定。旧后端缺字段、网络异常和未知值均不放开儿童探索。
export function moderationReady(data) {
  return data?.app === 'ok' && data.moderation === 'ready' && data.moderation_reason === 'qwen'
}

export async function probeHealth(signal, base = '/api/explore') {
  if (signal?.aborted) return null
  const controller = new AbortController()
  let cancel
  const stopped = new Promise(resolve => {
    cancel = () => { resolve(null); controller.abort() }
  })
  const timer = setTimeout(cancel, 3500)
  signal?.addEventListener('abort', cancel, { once: true })
  try {
    const response = fetch(base + '/health', { method: 'GET', cache: 'no-store', signal: controller.signal })
      .then(res => res.ok ? res.json() : null)
    return await Promise.race([response, stopped])
  } catch {
    return null
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', cancel)
  }
}

// 只在可见页面复检。切到后台、离线后作废旧请求，避免迟到的成功结果解锁。
export function watchHealth(inspect, { active, onUnavailable }) {
  const listeners = new AbortController()
  let timer
  const schedule = () => {
    clearTimeout(timer)
    if (!document.hidden && active()) timer = setTimeout(refresh, 30000)
  }
  function refresh() {
    if (!document.hidden) inspect()
    schedule()
  }
  const options = { signal: listeners.signal }
  window.addEventListener('online', refresh, options)
  window.addEventListener('offline', () => {
    onUnavailable()
    schedule()
  }, options)
  document.addEventListener('visibilitychange', refresh, options)
  window.addEventListener('pageshow', e => { if (e.persisted) refresh() }, options)
  schedule()
  return {
    schedule,
    stop() { clearTimeout(timer); listeners.abort() }
  }
}

export function publishHealth(data) {
  window.dispatchEvent(new CustomEvent('pointatlas:health', { detail: { ok: data?.app === 'ok' } }))
}
