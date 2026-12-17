// 家长的回访记录独立保存，不并入讲解出处、寻宝进度、分享文案或会话记忆。
import { readJSON, writeJSON, removeKey } from './storage.js'

const KEY = 'pointatlas.zhihu.threads.v1'

function post(value) {
  if (typeof value !== 'string') return null
  // 先检查原始地址，避免 URL 解析器将反斜线、路径回退或带凭证的地址归一为合法路径。
  const match = /^https:\/\/(?:www\.)?zhihu\.com\/question\/([1-9]\d{0,23})(?:\/answer\/([1-9]\d{0,23}))?\/?(?:[?#][^\s\\<>"\u0000-\u001f]*)?$/.exec(value.trim())
  if (!match) return null
  const question = 'https://www.zhihu.com/question/' + match[1]
  return { question, answer: match[2] ? question + '/answer/' + match[2] : '' }
}

// 即使粘贴的是具体回答，也只保存、查询所属问题，丢弃分享跟踪参数。
export function questionUrl(value) {
  return post(value)?.question || ''
}

function text(value, max) {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, max) : ''
}

function validAnswer(question, data) {
  const link = post(data?.url)
  if (!link?.answer || link.question !== question) return null
  const title = text(data.title, 160)
  const author = text(data.author, 80).replace(/^[@＠]+/, '').trim()
  const excerpt = text(data.excerpt, 160)
  if (!title || !author || !excerpt || /^(匿名|匿名用户|知乎用户|知乎答主|未知|未知作者|unknown|null|none)$/i.test(author)) return null
  return { url: link.answer, title, author, excerpt }
}

export function matchAnswer(question, result) {
  const item = result?.item
  if (result?.bounty || item?.bounty || item?.zhihu_ready !== true) return null
  return validAnswer(question, {
    url: item.zhihu_url, title: item.zhihu_title,
    author: item.zhihu_author, excerpt: item.zhihu_excerpt
  })
}

function records() {
  const saved = readJSON(KEY, {})
  return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {}
}

export function readThread(key) {
  const saved = records()[key]
  const question = questionUrl(saved?.question)
  if (!question) return null
  const answers = []
  if (Array.isArray(saved.answers)) {
    for (const entry of saved.answers) {
      const answer = validAnswer(question, entry)
      if (answer && !answers.some(prev => prev.url === answer.url)) answers.push(answer)
    }
  }
  return { question, answers }
}

// 写入时再读一次，避免其他标签页已解除关联后旧响应重新写入；同一回答只保存一次。
export function saveThread(key, question, candidate = null) {
  if (!question || question !== questionUrl(question)) return false
  const existing = readThread(key)
  if (existing && existing.question !== question) return false
  const answers = existing?.answers || []
  if (candidate) {
    const answer = validAnswer(question, candidate)
    if (!existing || !answer) return false
    if (!answers.some(prev => prev.url === answer.url)) answers.unshift(answer)
  }
  return writeJSON(KEY, { ...records(), [key]: { question, answers } })
}

export function removeThread(key, expectedQuestion) {
  if (expectedQuestion && readThread(key)?.question !== expectedQuestion) return false
  const all = records()
  delete all[key]
  return writeJSON(KEY, all)
}

export function clearThreads() {
  removeKey(KEY)
}
