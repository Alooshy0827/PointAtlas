// 主页用到的日期格式化

const DAY = 86400000

export function formatAgo(ts) {
  if (!ts) return '刚刚'
  const days = Math.floor((Date.now() - ts) / DAY)
  if (days <= 0) return '今天'
  if (days === 1) return '昨天'
  return `${days} 天前`
}

export function formatDay(ts) {
  if (!ts) return ''
  const d = new Date(ts)
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日`
}

// 距离下次回访还有几天；已到期返回 0
export function daysUntil(ts) {
  if (!ts) return 0
  return Math.max(0, Math.ceil((ts - Date.now()) / DAY))
}
