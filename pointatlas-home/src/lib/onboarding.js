// 新手引导的进度：只存本机浏览器，不上传。
// 两套教程（儿童 / 家长）各存一份 { done, step }。重新打开时只重置本套教程。
import { KEYS } from '../config.js'
import { readJSON, writeJSON } from './storage.js'

const EMPTY = { done: false, step: 0 }

function raw() {
  const value = readJSON(KEYS.tutorial, {})
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
}

function entry(variant) {
  const item = raw()[variant]
  if (!item || typeof item !== 'object') return { ...EMPTY }
  return {
    done: !!item.done,
    step: Number.isFinite(item.step) ? Math.max(0, Math.floor(item.step)) : 0
  }
}

export function readTutorial() {
  return { child: entry('child'), parent: entry('parent') }
}

export function readProgress(variant) {
  return entry(variant)
}

export function saveProgress(variant, step) {
  const map = raw()
  map[variant] = { ...entry(variant), step: Math.max(0, Math.floor(step || 0)) }
  writeJSON(KEYS.tutorial, map)
}

export function markDone(variant) {
  const map = raw()
  map[variant] = { done: true, step: 0 }
  writeJSON(KEYS.tutorial, map)
}

// 顶栏与设置共用同一套重播逻辑，旧版本记下的末页步骤也会被清除。
export function resetTutorial(variant) {
  const map = raw()
  map[variant] = { ...EMPTY }
  writeJSON(KEYS.tutorial, map)
}

export function requestTutorial(variant, { restart = false } = {}) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return
  if (restart) resetTutorial(variant)
  window.dispatchEvent(new CustomEvent('pointatlas:tutorial-start', { detail: { variant } }))
}
