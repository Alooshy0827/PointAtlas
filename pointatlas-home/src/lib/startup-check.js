import { API_BASE } from '../config.js'

async function readHealth(signal) {
  const response = await fetch(API_BASE + '/health', { method: 'GET', cache: 'no-store', signal })
  if (!response.ok) return 'unreachable'
  const data = await response.json()
  if (data?.app !== 'ok' || !['ready', 'configured', 'degraded'].includes(data.vision)) return 'unreachable'

  // 新版会区分“已配置”和“本机检查无法确认”。旧服务只有通道名。
  const status = data.zhihu_status
  if (status === undefined) {
    if (!['cli', 'api', 'none'].includes(data.zhihu)) return 'unreachable'
  } else if (!['configured', 'unknown', 'unavailable'].includes(status)) return 'unreachable'

  const visionIssue = data.vision === 'degraded'
  if (status === 'unknown') return visionIssue ? 'vision-uncertain' : 'uncertain'
  const zhihuIssue = status === undefined ? data.zhihu === 'none' : status === 'unavailable'
  if (visionIssue && zhihuIssue) return 'both'
  if (visionIssue) return 'vision'
  if (zhihuIssue) return 'zhihu'
  return 'ok'
}

export async function checkStartup(signal) {
  if (signal?.aborted) return ''
  const controller = new AbortController()
  // 超时覆盖响应体解析，即使请求实现没有及时响应 abort，也不会卡住首页。
  let cancel
  const stopped = new Promise(resolve => {
    cancel = () => {
      resolve(signal?.aborted ? '' : 'unreachable')
      controller.abort()
    }
  })
  const timer = setTimeout(cancel, 3500)
  signal?.addEventListener('abort', cancel, { once: true })
  try {
    return await Promise.race([readHealth(controller.signal), stopped])
  } catch {
    return signal?.aborted ? '' : 'unreachable'
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', cancel)
  }
}
