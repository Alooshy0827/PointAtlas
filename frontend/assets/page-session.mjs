// Shared by the Vue home page and the independent explorer. A page key is
// never an API bearer. Only a reload can redeem it, once.
const RELOAD_MS = 60_000
const PUBLIC_MS = 90_000

function read(key, maxAge) {
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(key))
    if (!Number.isFinite(saved?.at)) return null
    const age = Date.now() - saved.at
    if (age >= 0 && age < maxAge) return saved
  } catch { /* Storage may be unavailable or corrupted. */ }
  return null
}

function save(key, value, at = Date.now()) {
  try {
    window.sessionStorage.setItem(key, JSON.stringify({ at, value }))
    return true
  } catch { /* A refresh will fetch the data again. */ }
}

function remove(key) {
  try { window.sessionStorage.removeItem(key) } catch {}
}

export function pageSession(entry, base) {
  const name = 'pointatlas.reload.v1.' + entry
  // 刷新只沿用一次性限流标识。旧版存过的照片、问答和 dialogue 一律丢弃。
  let previous
  try {
    if (window.performance.getEntriesByType('navigation')[0]?.type === 'reload') {
      const saved = read(name, RELOAD_MS)
      if (typeof saved?.value === 'string' && /^[a-f0-9]{64}$/.test(saved.value)) {
        previous = { value: saved.value, at: saved.at }
      }
    }
  } catch {}
  // A still-open page must never leave a reusable key for a duplicated tab.
  remove(name)
  let current
  function begin() {
    try {
      const bytes = window.crypto.getRandomValues(new Uint8Array(32))
      current = Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('')
    } catch { return {} }
    const body = { page_key: current }
    if (previous && Date.now() - previous.at < RELOAD_MS) body.resume_key = previous.value
    return body
  }
  function accepted() { previous = undefined }
  function forget() { current = undefined }
  function leave(token, reloadable = true) {
    const key = current
    forget()
    // A reload can also retire an in-flight start whose release was lost.
    if (key && reloadable) {
      save(name, key)
    } else if (previous && reloadable) {
      // Passive reloads must not renew the original expiry time.
      save(name, previous.value, previous.at)
    }
    if (reloadable || token) previous = undefined
    sendRelease(base, token, key)
  }
  return { begin, leave, forget, accepted }
}

export function sendRelease(base, token, key) {
  if (!token && !key) return
  // The page may be destroyed after the server has allocated its slot,
  // but before fetch() has even received the response headers.
  const json = JSON.stringify(token ? { token } : { page_key: key })
  try {
    const blob = new Blob([json], { type: 'application/json' })
    if (navigator.sendBeacon(base + '/session/release', blob)) return
  } catch {}
  const options = token
    ? { method: 'DELETE', headers: { Authorization: 'Bearer ' + token } }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: json }
  try {
    fetch(base + (token ? '/session' : '/session/release'), { ...options, keepalive: true }).catch(() => {})
  } catch {}
}

// Only these three anonymous responses may cross a reload. Login, health,
// user memory, photos, dialogue, and errors always stay out of this cache.
const usable = {
  inspirations: data => Array.isArray(data?.items) && data.items.length && data.items.every(i => i?.title),
  planets: data => Array.isArray(data?.planets) && data.planets.length,
  'treasure-map': data => Array.isArray(data?.routes) && data.routes.length && data.routes.every(r => r?.id)
    && Array.isArray(data?.items) && data.items.length && data.items.every(i => i?.id && i.target)
}

export async function publicData(name, fetchData, refresh = false) {
  if (!Object.hasOwn(usable, name)) return fetchData()
  const key = 'pointatlas.public.v1.' + name
  if (!refresh) {
    const cached = read(key, PUBLIC_MS)?.value
    if (usable[name](cached)) return cached
  }
  const data = await fetchData()
  if (usable[name](data)) save(key, data)
  return data
}
