// 陪伴记忆读写。键与结构与探索页保持一致：
//   pointatlas.companion.memory.v1 → { long_term: [{scene, items, questions, summary}], persona: {...} }
// 主页只读不改写内容，避免与探索页的记忆写入互相覆盖。

import { KEYS } from '../config.js'
import { readJSON, writeJSON } from './storage.js'

export function readMemory() {
  const stored = readJSON(KEYS.memory, null)
  if (!stored || typeof stored !== 'object') return null
  return {
    long_term: Array.isArray(stored.long_term) ? stored.long_term : [],
    persona: stored.persona && typeof stored.persona === 'object' ? stored.persona : {}
  }
}

export function writeMemory(memory) {
  if (!memory) return false
  return writeJSON(KEYS.memory, {
    long_term: Array.isArray(memory.long_term) ? memory.long_term : [],
    persona: memory.persona || {}
  })
}

export function clearMemory() {
  writeJSON(KEYS.memory, { long_term: [], persona: {} })
}

// 最近一次探索：用于「记忆开场」
export function lastVisit(memory) {
  const list = memory?.long_term
  if (!Array.isArray(list) || !list.length) return null
  const last = list[0]
  const items = Array.isArray(last.items) ? last.items.filter(Boolean) : []
  const questions = Array.isArray(last.questions) ? last.questions.filter(Boolean) : []
  return {
    scene: String(last.scene || ''),
    items,
    questions,
    summary: String(last.summary || ''),
    // 上次没聊完的问题优先作为开场话题
    openQuestion: questions.length ? questions[questions.length - 1] : ''
  }
}
