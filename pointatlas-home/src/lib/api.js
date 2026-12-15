// 探索服务客户端。约定与探索页 explore.js 一致：
//   POST /session  → { token }        每标签页独立短期会话
//   GET  /memory   → { memory, welcome }
//   POST /memory   → { memory, welcome }  用本机存储的记忆注水
//   GET  /inspirations → { items: [{title, hint, tag, url}] }
//   POST /asr      → { text, emotion }   16kHz 单声道 WAV
// 主页新增需求「不依赖图片的讲解接口」当前后端尚未提供，
// explainTopic() 会先尝试该接口，不可用时降级为本地示例文案（不虚构答主）。

import { API_BASE } from '../config.js'

let tokenPromise = null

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

export function sessionToken() {
  if (!tokenPromise) {
    tokenPromise = call('/session', { body: {} })
      .then(data => {
        if (!data.token) throw new ApiError(0, '未能开启探索，请再试一次。')
        return data.token
      })
      .catch(err => {
        tokenPromise = null
        throw err
      })
  }
  return tokenPromise
}

export function resetSession() {
  tokenPromise = null
}

// 读取服务端记忆（会话内）。首次调用前应先注水本机记忆。
export async function getMemory() {
  const token = await sessionToken()
  return call('/memory', { method: 'GET', token })
}

// 用本机存储的记忆注水服务端会话。MemorySync 为严格字段校验，只发它认识的字段。
export async function syncMemory(stored) {
  const token = await sessionToken()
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
  return call('/memory', { body, token })
}

export async function getInspirations() {
  return call('/inspirations', { method: 'GET' })
}

export async function transcribe(wavBlob, signal) {
  const token = await sessionToken()
  const form = new FormData()
  form.append('audio', wavBlob, 'question.wav')
  return call('/asr', { body: form, token, signal })
}

// 讲解接口（后端待新增）。返回结构沿用探索结果的 sources：
//   { text, guide, sources: [{ author, title, url, excerpt }] }
export async function explainTopic(topic, signal) {
  const token = await sessionToken()
  return call('/topic/explain', { body: { title: topic.title, url: topic.url || '' }, token, signal })
}

// 星球定义以服务端为准
export async function getPlanets() {
  return call('/planets', { method: 'GET' })
}

// 印章归入哪个星球。返回 { planets: { label: { planet, source } } }
export async function classifyLabels(labels) {
  const token = await sessionToken()
  return call('/topic/classify', { body: { labels }, token })
}

export function getTreasureMap({ refresh = false } = {}) {
  return call('/treasure-map' + (refresh ? '?refresh=1' : ''), { method: 'GET' })
}

export async function discoverTreasure({ query, scene = '' }) {
  const token = await sessionToken()
  return call('/treasure-map/discover', { body: { query, scene }, token })
}

export async function getRelatedPosts({ label, exclude_url = '', question = '' }) {
  const token = await sessionToken()
  return call('/journal/related', { body: { label, exclude_url, question }, token })
}

export async function isOnline() {
  try {
    await sessionToken()
    return true
  } catch {
    return false
  }
}
