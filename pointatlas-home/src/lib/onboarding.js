// 新手引导的进度：只存本机浏览器，不上传。
// 两套教程（儿童 / 家长）各存一份 { done, step }；中途退出记下 step，下次从那一步接着看。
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

// 设置里的「重看教程」：清掉进度，再广播一声让教程层重新开播
export function resetTutorial(variant) {
  const map = raw()
  map[variant] = { ...EMPTY }
  writeJSON(KEYS.tutorial, map)
}

export function requestTutorial(variant) {
  if (typeof window === 'undefined' || typeof window.dispatchEvent !== 'function') return
  resetTutorial(variant)
  window.dispatchEvent(new CustomEvent('pointatlas:tutorial-start', { detail: { variant } }))
}

// 老用户：旧版 16 条散点提示已经看过，就不再自动播放新教程（想看可去设置里重看）
export function isLegacyDone() {
  const seen = readJSON(KEYS.onboarding, {})
  return !!seen && typeof seen === 'object' && Object.keys(seen).length > 0
}
