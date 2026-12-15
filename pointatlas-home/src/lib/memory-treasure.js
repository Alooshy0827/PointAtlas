// Pure offline counterpart to CompanionMemory. No clock, storage or fetch.
import { safeText } from './memory-safety.js'
import { matchTreasure } from '../data/treasure-fallback.js'

const domains = {
  'city-engineering': { label: '工程机关', style: 'science', words: /井盖|盲道|导盲砖|道钉|路钉|反光|路标|伸缩缝|桥梁|天桥|桥面|机械|齿轮|滑轮|杠杆|轴承|自行车|螺丝|发动机|电梯|工程/ },
  'old-eaves': { label: '古建人文', style: 'story', words: /屋脊|脊兽|走兽|斗拱|斗栱|榫卯|亭子|牌楼|古建|古亭|老街|屋檐|飞檐|抱鼓石|门墩|门枕石|日晷|太阳钟|古代|寺庙|博物馆|历史/ },
  'plant-mechanisms': { label: '植物生态', style: 'science', words: /植物|银杏|叶脉|叶片|树叶|叶子|荷叶|荷花|莲叶|水珠|梧桐|果球|悬铃木|苔藓|青苔|地衣|种子|花瓣|向日葵|松果|发芽|光合|花粉|树根/ },
  'micro-nature': { label: '微观察自然', style: 'story', words: /树皮|皮孔|虫子|昆虫|蝉蜕|蝉壳|知了|蜘蛛|蛛网|蜗牛|田螺|蝴蝶|蚂蚁|甲虫|蜜蜂|瓢虫|蜻蜓|毛毛虫|蜕壳|动物/ },
}
const planets = {"life": "city-engineering", "build": "old-eaves", "plant": "plant-mechanisms", "animal": "micro-nature", "nature": "micro-nature", "space": "city-engineering"}
const generic = /^(?:请|能不能|可以|那|你能|再)*(?:为啥|为什么|为何|然后|还有|怎么了|还有什么|继续|再来|(?:多|再|继续)*(?:说|讲|聊|解释)(?:说|讲|讲看|一讲|一下|一点点?|一些|更多)?|(?:它|这|这个)?(?:是什么|为什么会这样|为什么长这样|怎么回事|有什么用|以前是什么样的)|有人讲过它的故事|谁说的|出处|原文|好|嗯|知道了|谢谢)[吗呀啊哦呢吧啦]*$/u
const question = /为何|为啥|为什么|怎么|如何|怎样|什么|谁|哪里|哪儿|哪种|能否|能不能|会不会|是不是|多少|多久|多大|几|吗|呢|[?？]|区别|原理|用途|作用|关系|结构|故事/u

const list = value => Array.isArray(value) ? value : []
const normalize = s => s.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')
const number = (n, max = 999) => Math.min(max, Math.max(0, Math.trunc(Number(n)) || 0))
const validId = id => typeof id === 'string' && /^[a-zA-Z0-9_-]{1,64}$/.test(id) && safeText(id)
const safeList = (data, count, size) => list(data).slice(0, count).map(v => safeText(v, size)).filter(Boolean)
const known = (table, key) => typeof key === 'string' && Object.hasOwn(table, key)

export function personaGrowthMeta(routeId, planet) {
  const route = known(domains, routeId) ? routeId : known(planets, planet) ? planets[planet] : ''
  const style = domains[route]?.style || ''
  return {
    route_id: route, domain: domains[route]?.label || '', style,
    scoreKey: style ? style + '_score' : '', delta: style ? 1 : 0,
    label: style === 'science' ? '科普 +1' : style === 'story' ? '故事 +1' : '寻宝足迹'
  }
}

function treasure(value, quest = false) {
  const id = validId(value?.id)
  const target = safeText(value?.target, 32)
  if (!id || !target) return null
  const item = {
    id, target,
    route_id: known(domains, value.route_id) ? value.route_id : 'custom',
    planet: known(planets, value.planet) ? value.planet : 'unknown',
    difficulty: number(value.difficulty, 3) || 1
  }
  if (quest) {
    item.aliases = safeList(value.aliases, 8, 32)
    const author = safeText(value.zhihu_author, 64)
    if (author && author === value.zhihu_author) item.zhihu_author = author
  }
  return item
}

function curiosities(values) {
  const seen = new Set()
  return safeList(values, 8, 80).filter(q => {
    const key = normalize(q)
    if (key.length < 3 || seen.has(key) || generic.test(key) || !question.test(q)) return false
    seen.add(key)
    return true
  }).slice(-3)
}

function photo(row) {
  const summary = safeText(row?.summary, 120)
  const scene = safeText(row?.scene, 16)
  const items = safeList(row?.items, 5, 24)
  const questions = safeList(row?.questions, 3, 80)
  const selected = curiosities(row?.curiosity_questions ?? questions)
  const text = [scene, ...items, ...selected].join(' ')
  return {
    summary, scene, items, questions, curiosity_questions: selected,
    domains: Object.keys(domains).filter(route => domains[route].words.test(text))
  }
}

function insights(scores, recent) {
  const top = Object.keys(domains).filter(r => scores[r]).sort((a, b) => scores[b] - scores[a])[0] || ''
  const weight = recent.reduce((sum, signal, i) => sum + signal * (i + 1), 0)
  const threshold = Math.floor(recent.length * (recent.length + 1) / 4)
  const bias = recent.length < 3 || Math.abs(weight) <= threshold ? 'balanced' : weight > 0 ? 'science' : 'story'
  return { interest_domains: scores, top_interest: domains[top]?.label || '', top_route: top, recent_bias: bias }
}

function styleOf(p) {
  if (['science', 'story', 'balanced'].includes(p.override_style)) return p.override_style
  if (p.recent_bias && (p.recent_bias !== 'balanced' || list(p.recent).length >= 6)) return p.recent_bias
  const diff = number(p.science_score) - number(p.story_score)
  return diff >= 3 ? 'science' : diff <= -3 ? 'story' : 'balanced'
}

function updatePersona(p) {
  p.content_style = styleOf(p)
  const style = p.content_style
  const pace = p.prompt_pace || 'gentle'
  const index = pace === 'active' ? 0 : pace === 'quiet' ? 1 : 2
  const titles = {
    science: ['小百科探索家', '冷静小百科', '理性小百科'],
    story: ['暖心故事家', '温柔陪听狐', '暖心故事伴'],
    balanced: ['爱追问的搭子', '安静陪看伙伴', '全能探索伙伴']
  }
  p.title = number(p.total_turns) + p.treasures_found < 2 && (p.override_style || 'auto') === 'auto'
    && (p.override_pace || 'auto') === 'auto' ? '成长中的看山' : titles[style][index]
  const note = { science: '更偏爱清晰理性的原理与用途讲解', story: '更偏爱温暖有画面感的真实经历与共情互动', balanced: '理性知识与温暖故事均衡搭配' }
  p.trait_note = note[style] + '，' + ['会多抛几个发散小问题陪你深挖', '话不多，轻声陪你慢慢看图', '会用轻松适中的节奏引导你观察'][index] + '。'
  const ratio = p.science_score * 100 / (p.science_score + p.story_score)
  // Python round() uses ties to even.
  p.science_ratio = Number.isNaN(ratio) ? 50 : ratio % 1 === .5 ? 2 * Math.round(Math.floor(ratio) / 2) : Math.round(ratio)
}

// Only long-lived fields cross the storage boundary. Never persist a whole map
// point, image, URL, excerpt, event payload or working transcript.
export function cleanMemory(memory) {
  const long_term = list(memory?.long_term).slice(0, 6).map(photo)
  const history = new Map()
  for (const row of list(memory?.treasure_history)) {
    const item = treasure(row)
    if (item && !history.has(item.id)) history.set(item.id, item)
    if (history.size === 12) break
  }
  const p = memory?.persona || {}
  const persona = {}
  for (const key of ['science_score', 'story_score', 'tap_turns', 'followup_turns', 'total_turns',
    'why_count', 'compare_count', 'story_q_count', 'total_photos', 'science_ratio']) {
    if (p[key] != null) persona[key] = number(p[key])
  }
  for (const key of ['override_style', 'override_pace', 'content_style', 'prompt_pace', 'question_style',
    'title', 'trait_note', 'last_activity']) {
    if (p[key] != null) persona[key] = safeText(p[key], 120)
  }
  const ids = [...new Set([...history.keys(), ...list(p.found_ids).slice(0, 999).filter(validId)])].slice(0, 999)
  if (ids.length || p.treasures_found != null) {
    persona.found_ids = ids
    persona.treasures_found = Math.max(ids.length, number(p.treasures_found))
  }
  const recent = list(p.recent).slice(-8).filter(n => Number.isInteger(n) && Math.abs(n) <= 2)
  const scores = {}
  for (const route of Object.keys(domains)) {
    const n = number((p.interest_domains ?? memory?.interest_profile?.interest_domains)?.[route], 40)
    if (n) scores[route] = n
  }
  if (!Object.keys(scores).length && !recent.length) {
    for (const row of [...long_term].reverse()) {
      for (const route of row.domains) scores[route] = (scores[route] || 0) + 4
    }
    for (const item of history.values()) {
      const route = personaGrowthMeta(item.route_id, item.planet).route_id
      if (route) scores[route] = (scores[route] || 0) + 1
    }
  }
  const profile = insights(scores, recent)
  if (recent.length || Object.keys(scores).length || p.recent) Object.assign(persona, profile, { recent })
  return { long_term, persona, interest_profile: profile, treasure_history: [...history.values()],
    active_quest: treasure(memory?.active_quest, true) }
}

export function applyLocalTreasureMemory(memory, event) {
  const next = cleanMemory(memory)
  const item = treasure(event)
  if (!item) return next
  if (next.active_quest?.id === item.id) next.active_quest = null
  const p = next.persona
  if (p.found_ids?.includes(item.id)) return next
  next.treasure_history = [item, ...next.treasure_history.slice(0, 11)]
  p.found_ids = [item.id, ...list(p.found_ids).slice(0, 998)]
  p.treasures_found = number(number(p.treasures_found) + 1)
  p.last_activity = 'treasure'
  const meta = personaGrowthMeta(item.route_id, item.planet)
  p.science_score = number(number(p.science_score) + Number(meta.style === 'science'))
  p.story_score = number(number(p.story_score) + Number(meta.style === 'story'))
  p.recent = [...list(p.recent).slice(-7), meta.style === 'science' ? 1 : meta.style === 'story' ? -1 : 0]
  const scores = {}
  for (const [route, score] of Object.entries(p.interest_domains || {})) {
    if (score >= 2) scores[route] = Math.floor(score * 4 / 5)
  }
  if (meta.route_id) scores[meta.route_id] = (scores[meta.route_id] || 0) + 8
  next.interest_profile = insights(scores, p.recent)
  Object.assign(p, next.interest_profile)
  updatePersona(p)
  return next
}

export function recommendTreasure(treasures, progress, memory, atlas = []) {
  const { persona: p, long_term, treasure_history } = cleanMemory(memory)
  const found = new Set(p.found_ids)
  const counts = new Map()
  const points = list(treasures).filter(t => t?.id && t.target)
  for (const t of points) {
    if (progress instanceof Set ? progress.has(t.id) : Array.isArray(progress) ? progress.includes(t.id)
      : progress && Object.hasOwn(progress, t.id) && progress[t.id]) found.add(t.id)
    const unit = counts.get(t.route_id) || { total: 0, done: 0 }
    unit.total++
    if (found.has(t.id)) unit.done++
    counts.set(t.route_id, unit)
  }
  const clues = []
  long_term.forEach((row, age) => {
    for (const q of row.curiosity_questions) clues.push([normalize(q), 90 - 5 * age, '问过'])
    for (const name of row.items) clues.push([normalize(name), 76 - 5 * age, '看过'])
  })
  for (const stamp of list(atlas).slice(0, 24)) clues.push([normalize(safeText(stamp?.label, 40)), 45, '看过'])
  const level = Math.min(3, (treasure_history[0]?.difficulty || 1) + Number(p.prompt_pace === 'active'))
  const style = p.content_style || styleOf(p)
  let best = null
  for (const item of points) {
    if (found.has(item.id)) continue
    const target = safeText(item.target, 32)
    if (!target) continue
    const names = [target, ...safeList(item.aliases, 8, 32)].map(normalize)
    let link = 0
    let reason = ''
    for (const [text, weight, verb] of clues) {
      if (weight > link && names.some(name => name.length >= 2 && text.includes(name))) {
        link = weight
        reason = '还记得你' + verb + '「' + [...text].slice(0, 30).join('') + '」，这次去找找「' + target + '」吧！'
      }
    }
    const unit = counts.get(item.route_id)
    const close = unit.done > 0 && unit.total - unit.done === 1
    const meta = personaGrowthMeta(item.route_id, item.planet)
    const affinity = p.interest_domains?.[meta.route_id] || 0
    const aligned = !!meta.style && style === meta.style
    const gap = Math.abs((number(item.difficulty, 3) || 1) - level)
    const score = link + Math.min(24, affinity * 2) + 10 * aligned + 30 * close + 3 * Math.min(3, unit.done) - 6 * gap
    if (!reason) {
      if (close) reason = '这个单元只差「' + target + '」了，找齐就能打开宝箱！'
      else if (affinity) reason = '最近你对' + meta.domain + '很感兴趣，一起去看看「' + target + '」吧！'
      else if (aligned) reason = '我们一起去探探「' + target + '」' + (style === 'story' ? '背后的故事' : '里的小原理') + '吧！'
      else reason = '和家长一起找找「' + target + '」，拍下你最先注意到的细节吧！'
    }
    if (!best || score > best.score) best = { item, score, reason }
  }
  return best
}

export function extractMemoryQuests(memory, treasures, limit = 3) {
  const rows = cleanMemory(memory).long_term
  const results = new Map()
  function add(query, scene, item, kind) {
    const key = normalize(item || query)
    if (!key || results.has(key)) return
    const existing = list(treasures).find(t => matchTreasure(t, query))
      || (item && list(treasures).find(t => matchTreasure(t, item)))
    if (existing?.custom || (existing && kind === 'item')) return
    results.set(key, { query, scene, item, kind, treasureId: existing?.id || '' })
  }
  for (const row of rows) {
    for (const q of [...row.curiosity_questions].reverse()) {
      const named = row.items.find(name => q.includes(name))
      const item = named || (row.items.length === 1 ? row.items[0] : '')
      const query = item && !named && /^(它|这个|它们)/.test(q) ? q.replace(/^(它们?|这个)/, item) : q
      if (safeText(query)) add(query, row.scene, item, 'question')
    }
  }
  for (const row of rows) {
    for (const name of row.items) add(name, row.scene, name, 'item')
  }
  return [...results.values()].slice(0, number(limit, 18))
}

export function personaMascotVoice(unit, persona, leadItem, recommendation) {
  if (unit?.done) return '这一单元的宝藏找齐啦，去翻翻我们的寻宝手账吧！'
  const recommended = recommendation?.item
  const lead = recommended && recommended.route_id === unit?.id ? recommended : leadItem
  const name = safeText(lead?.target, 32)
  if (!name) return '找一处你好奇的细节，指给我看看吧！'
  const author = lead.zhihu_ready === true && !lead.bounty && lead.zhihu_title &&
    /^https:\/\/(?:[a-z0-9-]+\.)*zhihu\.com\/(?:question\/\d+(?:\/answer\/\d+)?|answer\/\d+|p\/\d+)\/?(?:[?#].*)?$/i.test(lead.zhihu_url)
    && safeText(lead.zhihu_author, 64)
  const intro = author && author === lead.zhihu_author ? '带上知乎答主 @' + author + ' 的原帖，' : ''
  const style = persona?.content_style || styleOf(persona || {})
  const angle = style === 'science' ? '观察它的构造' : style === 'story' ? '聊聊它的故事' : '看看它的细节'
  const invite = persona?.prompt_pace === 'quiet' ? '。慢慢来。' : persona?.prompt_pace === 'active' ? '。你想先问什么？' : '吧！'
  return intro + '一起找「' + name + '」，' + angle + invite
}
