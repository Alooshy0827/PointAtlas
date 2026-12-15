const test = require('node:test')
const assert = require('node:assert/strict')

const lib = '../../pointatlas-home/src/lib/'
let bridge, memory, api, points
test.before(async () => {
  bridge = await import(lib + 'memory-treasure.js')
  memory = await import(lib + 'memory.js')
  api = await import(lib + 'api.js')
  points = (await import('../../pointatlas-home/src/data/treasure-fallback.js')).FALLBACK_TREASURES
})

const photo = {
  summary: '一起观察了叶片。', scene: '池塘', items: ['叶片'],
  questions: ['为什么？', '莲叶为什么不沾水？', '再多讲一点吧']
}

test('推荐按别名直连真实问题，稳定平分，过滤进度和已点亮足迹', () => {
  const state = { long_term: [photo] }
  const rec = bridge.recommendTreasure(points, {}, state)
  assert.equal(rec.item.target, '荷叶')
  assert.match(rec.reason, /莲叶为什么不沾水/)
  assert.doesNotMatch(rec.reason, /知乎/)
  assert.equal(rec.score, 92)
  assert.deepEqual(rec, bridge.recommendTreasure(points, {}, state))
  const next = bridge.applyLocalTreasureMemory(state, rec.item)
  assert.notEqual(bridge.recommendTreasure(points, {}, next).item.id, rec.item.id)
  assert.equal(bridge.recommendTreasure(points, new Set(points.map(p => p.id)), state), null)
  assert.equal(bridge.recommendTreasure([], {}, null), null)
  assert.equal(bridge.recommendTreasure(points, {}, null).item, points[0])
})

test('推荐能兼顾路线收尾、难度、性格、印章和兴趣画像', () => {
  const progress = Object.fromEntries(points.slice(0, 3).map(t => [t.id, { foundAt: 1 }]))
  const state = { persona: { content_style: 'story', prompt_pace: 'active' } }
  const close = bridge.recommendTreasure(points, progress, state)
  assert.equal(close.item, points[3])
  assert.match(close.reason, /宝箱/)
  assert.equal(bridge.recommendTreasure(points, {}, state).item, points[4])
  assert.equal(bridge.recommendTreasure(points, {}, null, [{ label: '导盲砖' }]).item, points[1])
  const interest = { interest_profile: { interest_domains: { 'micro-nature': 12 } } }
  assert.equal(bridge.recommendTreasure(points, {}, interest).item, points[12])
})

test('离线成长不改入参、节奏和问答次数，重试和足迹滚动都不会重复奖励', () => {
  const start = { persona: { tap_turns: 5, total_turns: 5, prompt_pace: 'quiet' }, active_quest: points[1] }
  let state = bridge.applyLocalTreasureMemory(start, points[0])
  assert.equal(state.active_quest.id, points[1].id)
  assert.equal(start.persona.science_score, undefined)
  for (const point of points.slice(1)) state = bridge.applyLocalTreasureMemory(state, point)
  assert.equal(state.active_quest, null)
  assert.equal(state.persona.treasures_found, 16)
  assert.equal(state.persona.tap_turns, 5)
  assert.equal(state.persona.total_turns, 5)
  assert.equal(state.persona.prompt_pace, 'quiet')
  assert.equal(state.persona.science_score, 8)
  assert.equal(state.persona.story_score, 8)
  assert.equal(state.treasure_history.length, 12)
  assert.equal(state.interest_profile.top_route, 'micro-nature')
  assert.deepEqual(bridge.applyLocalTreasureMemory(state, points[0]), state)
  assert.equal(bridge.recommendTreasure(points, {}, state), null)
})

test('路线优先于星球，近期风格会漂移且可显式覆盖', () => {
  assert.equal(bridge.personaGrowthMeta('city-engineering', 'build').style, 'science')
  assert.equal(bridge.personaGrowthMeta('old-eaves', 'life').style, 'story')
  assert.equal(bridge.personaGrowthMeta('custom', 'plant').style, 'science')
  assert.equal(bridge.personaGrowthMeta('custom', 'animal').style, 'story')
  assert.equal(bridge.personaGrowthMeta('custom', 'unknown').delta, 0)
  let m = { persona: { science_score: 999 } }
  for (const item of points.slice(4, 8)) m = bridge.applyLocalTreasureMemory(m, item)
  assert.equal(m.persona.content_style, 'story')
  assert.equal(m.persona.recent_bias, 'story')
  m.persona.override_style = 'balanced'
  assert.equal(bridge.applyLocalTreasureMemory(m, points[12]).persona.content_style, 'balanced')
})

test('问题优先、代词还原、过滤重复和已有自定义任务，物品可补位', () => {
  const m = { long_term: [
    { ...photo, items: ['松果'], questions: ['为什么', '然后呢', '它怎么传播种子？'] },
    { ...photo, items: ['齿轮'], questions: ['再多讲一点吧'] },
    { ...photo, items: ['松果'], questions: ['松果怎么传播种子？'] }
  ] }
  const quests = bridge.extractMemoryQuests(m, points)
  assert.deepEqual(quests.map(q => q.query), ['松果怎么传播种子？', '齿轮'])
  assert.equal(quests[0].kind, 'question')
  assert.equal(bridge.extractMemoryQuests(m, points, 1).length, 1)
  assert.equal(bridge.extractMemoryQuests(m, points, 0).length, 0)
  const custom = { target: '松果', id: 'custom-pine', custom: true }
  assert.deepEqual(bridge.extractMemoryQuests(m, [custom]).map(q => q.query), ['齿轮'])
})

test('旁白依据风格、当前单元推荐和进度，无出处时不引述答主', () => {
  const rec = { item: points[1] }
  const unit = { id: points[0].route_id }
  const science = bridge.personaMascotVoice(unit, { content_style: 'science' }, points[0], rec)
  assert.match(science, /盲道地砖.*构造/)
  assert.doesNotMatch(science, /知乎|@/)
  const quiet = bridge.personaMascotVoice({ id: 'old-eaves' },
    { content_style: 'story', prompt_pace: 'quiet' }, points[4], rec)
  assert.match(quiet, /屋脊兽.*故事.*慢慢/)
  assert.match(bridge.personaMascotVoice({ done: true }), /找齐/)
})

test('隐私和不宜内容在截断前拦截，历史、任务和候选问题不携带其他字段', () => {
  for (const suffix of ['我叫小明', '电话：１２３４ ５６７８', '恐怖', '赌\u200b博', '我住在公园旁']) {
    const bad = '荷叶'.repeat(90) + suffix
    const item = { ...points[0], aliases: [bad, '井盖'], thumb: bad, zhihu_author: bad }
    const m = bridge.applyLocalTreasureMemory({
      long_term: [{ scene: bad, items: [bad], questions: [bad], summary: bad }],
      active_quest: item, treasure_history: [{ ...item, target: bad }]
    }, { ...item, id: 'unsafe', target: bad })
    assert.equal(m.treasure_history.length, 0)
    assert.deepEqual(m.active_quest.aliases, ['井盖'])
    assert.doesNotMatch(JSON.stringify(m), /荷叶荷叶|thumb|zhihu_author/)
    assert.deepEqual(bridge.extractMemoryQuests(m, []), [])
  }
})

test('v1 离线存储可往返，最近访问兼容仅寻宝，清空全部字段', t => {
  const data = new Map()
  global.window = { localStorage: { setItem: (k, v) => data.set(k, v), getItem: k => data.get(k) } }
  t.after(() => { delete global.window })
  assert.equal(memory.readMemory(), null)
  const m = bridge.applyLocalTreasureMemory({ long_term: [photo], active_quest: points[0] }, points[4])
  assert.equal(memory.writeMemory(m), true)
  const stored = JSON.parse([...data.values()][0])
  assert.deepEqual(Object.keys(stored).sort(), ['active_quest', 'long_term', 'persona', 'treasure_history'])
  const read = memory.readMemory()
  assert.deepEqual(read, m)
  const visit = memory.lastVisit(read)
  assert.equal(visit.lastTreasure.id, points[4].id)
  assert.deepEqual(visit.curiosityQuestions, ['莲叶为什么不沾水？'])
  assert.equal(visit.openQuestion, '莲叶为什么不沾水？')
  assert.equal(memory.lastVisit({ treasure_history: [points[1]] }).lastTreasure.id, points[1].id)
  memory.clearMemory()
  assert.equal(memory.lastVisit(memory.readMemory()), null)
  assert.equal(memory.readMemory().active_quest, null)
  assert.deepEqual(memory.readMemory().persona, {})
})

test('syncMemory 严格透传九个允许字段并支持单独取消', async t => {
  const bodies = []
  t.mock.method(global, 'fetch', async (url, opts) => {
    if (url.endsWith('/session')) return Response.json({ token: 'session' })
    assert.match(url, /\/memory$/)
    bodies.push(JSON.parse(opts.body))
    return Response.json({})
  })
  const allowed = { long_term: [], persona: {}, treasure_history: [], active_quest: points[1],
    clear_active_quest: false, treasure_event: points[0], reset: false, override_style: 'auto', override_pace: 'quiet' }
  await api.syncMemory({ ...allowed, photo_items: [], photo_turns: 5, interest_profile: {}, extra: 1 })
  await api.syncMemory({ clear_active_quest: true, persona: [], active_quest: null, override_style: 'bad' })
  assert.deepEqual(bodies, [allowed, { clear_active_quest: true }])
  api.resetSession()
})
