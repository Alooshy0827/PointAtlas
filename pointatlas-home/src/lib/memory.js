// v1 snapshots contain durable, screened fields only. The server reconstructs
// interest_profile from persona and history, including legacy snapshots.
import { KEYS } from '../config.js'
import { readJSON, writeJSON } from './storage.js'
import { cleanMemory } from './memory-treasure.js'

export function readMemory() {
  const stored = readJSON(KEYS.memory, null)
  return stored && typeof stored === 'object' && !Array.isArray(stored) ? cleanMemory(stored) : null
}

export function writeMemory(memory) {
  if (!memory) return false
  // Older explore.js posts this exact JSON as a MemorySync body. Persist
  // the profile inside persona and restore the derived view on read.
  const { long_term, persona, active_quest, treasure_history } = cleanMemory(memory)
  return writeJSON(KEYS.memory, { long_term, persona, active_quest, treasure_history })
}

export function clearMemory() {
  return writeMemory({})
}

export function lastVisit(memory) {
  const snapshot = cleanMemory(memory)
  const last = snapshot.long_term[0]
  const lastTreasure = snapshot.treasure_history[0] || null
  if (!last && !lastTreasure) return null
  const curiosityQuestions = last?.curiosity_questions || []
  return {
    scene: last?.scene || '',
    items: last?.items || [],
    questions: last?.questions || [],
    summary: last?.summary || '',
    openQuestion: curiosityQuestions.at(-1) || '',
    curiosityQuestions,
    lastTreasure
  }
}
