// Shared by the Vue home page and the independent explorer. A page key is
// never an API bearer. Only a reload can redeem it, once.
const RELOAD_MS = 60_000
const PUBLIC_MS = 90_000
const DIALOGUE_MS = 300_000

function read(key, maxAge) {
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(key))
    if (!Number.isFinite(saved?.at)) return null
    const age = Date.now() - saved.at
    if (age >= 0 && age < maxAge) return saved
  } catch { /* Storage may be unavailable or corrupted. */ }
  return null
}

function save(key, value, at = Date.now(), dialogue) {
  try {
    window.sessionStorage.setItem(key, JSON.stringify({ at, value, dialogue }))
    return true
  } catch { /* A refresh will fetch the data again. */ }
}

function remove(key) {
  try { window.sessionStorage.removeItem(key) } catch {}
}

export function pageSession(entry, base) {
  const name = 'pointatlas.reload.v1.' + entry
  let previous, view
  try {
    if (window.performance.getEntriesByType('navigation')[0]?.type === 'reload') {
      const saved = read(name, DIALOGUE_MS)
      if (typeof saved?.value === 'string' && /^[a-f0-9]{64}$/.test(saved.value)) {
        if (validDialogue(saved.dialogue)) view = saved.dialogue
        else delete saved.dialogue
        if (view || Date.now() - saved.at < RELOAD_MS) previous = saved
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
    const id = previous?.dialogue?.answer?.dialogue
    if (previous && Date.now() - previous.at < (id ? DIALOGUE_MS : RELOAD_MS)) {
      body.resume_key = previous.value
      if (id) body.dialogue = id
    }
    return body
  }
  // Only keep the last completed view in this document. Write it at pagehide
  // so a duplicated tab cannot copy the active document's continuation key.
  const dialogue = {
    read: () => view,
    remember(next) { view = validDialogue(next) ? next : undefined },
    clear(archive = false) {
      // Switching to another subject should still archive the prior photo
      // through switch_subject. A memory reset must discard both.
      if (previous && !archive) delete previous.dialogue
      view = undefined
      remove(name)
    }
  }
  function accepted(continued) {
    previous = undefined
    if (!continued) view = undefined
    return view?.answer.dialogue
  }
  function forget() { current = undefined }
  function leave(token, reloadable = true) {
    const key = current
    forget()
    // A reload can also retire an in-flight start whose release was lost.
    let id
    if (key && reloadable) {
      if (view && save(name, key, previous?.at ?? Date.now(), view)) id = view.answer.dialogue
      else save(name, key)
    } else if (previous && reloadable) {
      // Passive reloads must not renew the original expiry time.
      save(name, previous.value, previous.at, view)
    }
    if (reloadable || token) previous = view = undefined
    sendRelease(base, token, key, id)
  }
  return { begin, leave, forget, dialogue, accepted }
}

function validDialogue(view) {
  const answer = view?.answer
  return typeof answer?.dialogue === 'string' && /^[a-f0-9]{32}$/.test(answer.dialogue)
    && answer.status === 'ok' && typeof answer.text === 'string' && typeof answer.detail === 'string'
    && [answer.version, answer.selection].every(n => Number.isSafeInteger(n) && n > 0)
    && [view.point?.x, view.point?.y].every(n => Number.isFinite(n) && n >= 0 && n <= 1)
    && Array.isArray(view.history) && view.history.length > 0 && view.history.length <= 16
    && view.history.every(t => typeof t?.detail === 'string' && typeof t.text === 'string'
      && typeof t.message === 'string')
    && Array.isArray(view.notes) && view.notes.length <= 6
    && view.notes.every(t => typeof t?.detail === 'string' && Number.isFinite(t.x) && Number.isFinite(t.y))
    && (view.inspiration ? typeof view.inspiration === 'string' && view.inspiration.length <= 38
      : typeof view.photo === 'string' && /^data:image\/jpeg;base64,[A-Za-z0-9+/]+=*$/.test(view.photo))
}

export function sendRelease(base, token, key, dialogue) {
  if (!token && !key) return
  // The page may be destroyed after the server has allocated its slot,
  // but before fetch() has even received the response headers.
  const json = JSON.stringify(token ? { token, dialogue } : { page_key: key, dialogue })
  try {
    const blob = new Blob([json], { type: 'application/json' })
    if (navigator.sendBeacon(base + '/session/release', blob)) return
  } catch {}
  const removeSession = token && !dialogue
  const options = removeSession
    ? { method: 'DELETE', headers: { Authorization: 'Bearer ' + token } }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: json }
  try {
    fetch(base + (removeSession ? '/session' : '/session/release'), { ...options, keepalive: true }).catch(() => {})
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
