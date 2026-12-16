// 探索服务客户端。约定与探索页 explore.js 一致：
//   POST /session  → { token }        每标签页独立短期会话
//   GET  /memory   → { memory, welcome }
//   POST /memory   → { memory, welcome }  用本机存储的记忆注水
//   GET  /inspirations → { items: [{title, hint, tag, url}] }
//   POST /asr      → { text, emotion }   16kHz 单声道 WAV
// 主页新增需求「不依赖图片的讲解接口」当前后端尚未提供，
// explainTopic() 会先尝试该接口，不可用时降级为本地示例文案（不虚构答主）。

import { API_BASE } from '../config.js'
import { readMemory } from './memory.js'

let sessionPromise = null
let inspirations = null
let activeToken = ''
let hidden = false

function release(token) {
  if (!token) return
  try {
    const body = new Blob([JSON.stringify({ token })], { type: 'application/json' })
    if (navigator.sendBeacon(API_BASE + '/session/release', body)) return
  } catch { /* 无 Beacon 或浏览器拒绝时改用带凭证的 DELETE */ }
  fetch(API_BASE + '/session', {
    method: 'DELETE', headers: { Authorization: 'Bearer ' + token }, keepalive: true
  }).catch(() => {})
}

if (typeof window !== 'undefined') {
  window.addEventListener?.('pagehide', () => {
    hidden = true
    resetSession()
  })
  // 从浏览器的前进后退缓存恢复时按需重建，不能复用已还给服务器的会话。
  window.addEventListener?.('pageshow', () => { hidden = false })
}

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || '探索服务暂时没有回应。')
    this.status = status
  }
}

async function readJson(res) {
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, data.detail)
  return data
}

async function call(path, { method = 'POST', body, token, signal } = {}) {
  const headers = {}
  if (token) headers.Authorization = 'Bearer ' + token
  let payload = body
  if (body && !(typeof FormData === 'function' && body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(API_BASE + path, { method, body: payload, headers, signal, cache: 'no-store' })
  return readJson(res)
}

// 主页和同页探索脚本都等待这一份初始化。每个新会话只恢复一次记忆，
// 避免旧快照晚于照片、任务或寻宝事件到达，覆盖刚发生的探索。
export function getSession() {
  if (hidden) return Promise.reject(new ApiError(0, '页面已关闭。'))
  if (!sessionPromise) {
    const stored = readMemory()
    const pending = call('/session', { body: {} })
      .then(async ({ token }) => {
        if (!token) throw new ApiError(0, '未能开启探索，请再试一次。')
        if (sessionPromise !== pending) {
          release(token)
          throw new ApiError(0, '会话已更新。')
        }
        activeToken = token
        const snapshot = stored
          ? await call('/memory', { body: memoryBody(stored), token }).catch(() => null)
          : null
        if (sessionPromise !== pending) throw new ApiError(0, '会话已更新。')
        return { token, memory: snapshot?.memory, welcome: snapshot?.welcome }
      })
      .catch(err => {
        if (sessionPromise === pending) resetSession()
        throw err
      })
    sessionPromise = pending
  }
  return sessionPromise
}

export async function sessionToken() {
  return (await getSession()).token
}

export function invalidateSession(token) {
  if (token !== activeToken) return
  activeToken = ''
  sessionPromise = null
}

export function resetSession() {
  const token = activeToken
  invalidateSession(token)
  release(token)
}

// 仅当服务端在处理前拒绝旧会话时重试一次，并发请求共享续期结果。
async function authenticated(path, options) {
  const token = await sessionToken()
  try {
    return await call(path, { ...options, token })
  } catch (err) {
    if (err.status !== 401 || options.signal?.aborted || hidden) throw err
    invalidateSession(token)
    return call(path, { ...options, token: await sessionToken() })
  }
}

// 读取服务端记忆（会话内）。首次调用前应先注水本机记忆。
export async function getMemory() {
  return authenticated('/memory', { method: 'GET' })
}

// 用本机存储的记忆注水服务端会话。MemorySync 为严格字段校验，只发它认识的字段。
function memoryBody(stored) {
  const body = {}
  if (Array.isArray(stored?.long_term)) body.long_term = stored.long_term
  if (Array.isArray(stored?.treasure_history)) body.treasure_history = stored.treasure_history
  for (const key of ['persona', 'active_quest', 'treasure_event']) {
    const value = stored?.[key]
    if (value && typeof value === 'object' && !Array.isArray(value)) body[key] = value
  }
  for (const key of ['clear_active_quest', 'reset']) {
    if (typeof stored?.[key] === 'boolean') body[key] = stored[key]
  }
  if (['auto', 'science', 'story', 'balanced'].includes(stored?.override_style)) body.override_style = stored.override_style
  if (['auto', 'active', 'gentle', 'quiet'].includes(stored?.override_pace)) body.override_pace = stored.override_pace
  return body
}

export async function syncMemory(stored) {
  return authenticated('/memory', { body: memoryBody(stored) })
}

// 两个首屏入口挂载时间不同。复用本页的热榜结果，不把凭证或数据写入全局。
export function getInspirations() {
  if (!inspirations) {
    inspirations = call('/inspirations', { method: 'GET' }).catch(err => {
      inspirations = null
      throw err
    })
  }
  return inspirations
}

export async function transcribe(wavBlob, signal) {
  const form = new FormData()
  form.append('audio', wavBlob, 'question.wav')
  return authenticated('/asr', { body: form, signal })
}

// 讲解接口（后端待新增）。返回结构沿用探索结果的 sources：
//   { text, guide, sources: [{ author, title, url, excerpt }] }
export async function explainTopic(topic, signal) {
  return authenticated('/topic/explain', { body: { title: topic.title, url: topic.url || '' }, signal })
}

// 星球定义以服务端为准
export async function getPlanets() {
  return call('/planets', { method: 'GET' })
}

// 印章归入哪个星球。返回 { planets: { label: { planet, source } } }
export async function classifyLabels(labels) {
  return authenticated('/topic/classify', { body: { labels } })
}

export function getTreasureMap({ refresh = false } = {}) {
  if (refresh) return authenticated('/treasure-map?refresh=1', { method: 'GET' })
  return call('/treasure-map', { method: 'GET' })
}

export async function discoverTreasure({ query, scene = '' }) {
  return authenticated('/treasure-map/discover', { body: { query, scene } })
}

export async function getRelatedPosts({ label, exclude_url = '', question = '' }) {
  return authenticated('/journal/related', { body: { label, exclude_url, question } })
}

export async function isOnline() {
  try {
    await sessionToken()
    return true
  } catch {
    return false
  }
}
