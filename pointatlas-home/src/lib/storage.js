// 本机存储的安全读写封装：隐私底线要求零登录、数据只存浏览器本机，
// 因此所有读写都必须容错（隐私模式、配额满、JSON 损坏都不能让主页白屏）。

export function hasStorage() {
  try {
    return typeof window !== 'undefined'
      && !!window.localStorage
      && typeof window.localStorage.getItem === 'function'
  } catch {
    return false
  }
}

export function readJSON(key, fallback) {
  if (!hasStorage()) return fallback
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return fallback
    const parsed = JSON.parse(raw)
    return parsed === null || parsed === undefined ? fallback : parsed
  } catch {
    return fallback
  }
}

export function writeJSON(key, value) {
  if (!hasStorage()) return false
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
    return true
  } catch {
    return false
  }
}

export function removeKey(key) {
  if (!hasStorage()) return
  try {
    window.localStorage.removeItem(key)
  } catch {}
}

// 事件记录：只保留最近 N 条，避免单个 localStorage 对象无限膨胀
export function appendEvent(key, event, limit = 40) {
  const list = readJSON(key, [])
  const next = [{ ...event, ts: Date.now() }, ...(Array.isArray(list) ? list : [])].slice(0, limit)
  writeJSON(key, next)
  return next
}
