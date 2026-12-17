import { API_BASE } from '../config.js'
import { probeHealth } from '../../../frontend/assets/explore-health.mjs'

function serviceStatus(data) {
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

// 一次探测同时为相机、知乎检索和儿童安全复核提供状态。
export async function checkStartup(signal, onHealth) {
  const data = await probeHealth(signal, API_BASE)
  if (signal?.aborted) return ''
  onHealth?.(data)
  return serviceStatus(data)
}
