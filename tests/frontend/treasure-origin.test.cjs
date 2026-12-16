const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

// 不依赖 Vue 和 import.meta.glob。实际运行 store 的寻宝事件、历史回填和任务转场。
async function setup() {
  const { FALLBACK_TREASURES, matchTreasure } = await import('../../pointatlas-home/src/data/treasure-fallback.js')
  const { applyLocalTreasureMemory, personaGrowthMeta } = await import('../../pointatlas-home/src/lib/memory-treasure.js')
  const source = fs.readFileSync(path.join(__dirname, '../../pointatlas-home/src/store/home.js'), 'utf8')
  const item = FALLBACK_TREASURES[0]
  const state = {
    activeQuest: item, treasureItems: FALLBACK_TREASURES, treasureCustom: [],
    treasureProgress: {}, memory: { active_quest: item }, atlas: []
  }
  const saved = {}
  const noop = () => {}
  const context = vm.createContext({
    state, matchTreasure, applyLocalTreasureMemory, personaGrowthMeta,
    KEYS: { treasureProgress: 'progress', activeQuest: 'quest' },
    writeJSON: (key, value) => { saved[key] = structuredClone(value) },
    readAtlas: () => state.atlas, readJournal: () => [], removeKey: noop, writeMemory: noop,
    upsertJournalEntry: noop, syncGrowth: noop, toast: noop, rebuild: noop
  })
  vm.runInContext(source.slice(source.indexOf('export function treasureList()'),
    source.indexOf('let discoveryRequest')).replace(/^export /gm, ''), context)
  return {
    state, item, saved,
    discover: entry => context.onDiscovered({ detail: { label: item.target, ts: 100, ...entry } }),
    sync: context.syncTreasureHistory
  }
}

test('只读灵感卡不会结束任务、庆祝、写入记忆或经刷新补亮', async () => {
  const { state, item, discover, sync, saved } = await setup()
  const card = { label: item.target, captureKind: 'inspiration', ts: 101 }
  state.atlas = [card]
  discover(card)
  sync()
  assert.equal(state.activeQuest, item)
  assert.equal(state.questCelebration, undefined)
  assert.equal(state.memory.treasure_history, undefined)
  assert.deepEqual(state.treasureProgress, {})
  assert.deepEqual(saved, {})
})

test('历史回填略过灵感和已清空的记录，保留无来源标记的旧照片', async () => {
  const { state, item, sync, saved } = await setup()
  state.prefs = { treasureClearedAt: 100 }
  state.atlas = [
    { label: item.target, captureKind: 'inspiration', ts: 120 },
    { label: item.aliases[0], ts: 110, author: '旧作者' },
    { label: state.treasureItems[1].target, captureKind: 'upload', ts: 99 }
  ]
  sync()
  assert.deepEqual(Object.keys(saved.progress), [item.id])
  assert.equal(saved.progress[item.id].author, '旧作者')
  assert.equal(saved.progress[item.id].captureKind, 'unknown')
  assert.equal(state.questCelebration, undefined)
})

for (const captureKind of ['camera', 'upload', 'sample', 'unknown']) {
  test(captureKind + ' 照片完成任务，后续同名灵感和无出处追问保留原回执', async () => {
    const { state, item, saved, discover } = await setup()
    discover({ captureKind, thumb: '照片', author: '原作者', url: 'https://zhuanlan.zhihu.com/p/123' })
    assert.equal(state.activeQuest, null)
    assert.equal(state.questCelebration.progress.captureKind, captureKind)
    assert.equal(state.questCelebration.nextItem.id, state.treasureItems[1].id)
    const record = saved.progress[item.id]
    state.activeQuest = item
    state.questCelebration = null
    discover({ captureKind: 'inspiration', thumb: '插图', author: '其他作者', ts: 200 })
    assert.equal(state.activeQuest, item)
    assert.equal(state.questCelebration, null)
    assert.deepEqual(saved.progress[item.id], record)
    discover({ captureKind, mode: 'companion', ts: 250 })
    assert.deepEqual(saved.progress[item.id], record)
    assert.equal(state.memory.treasure_history.length, 1)
  })
}

test('回执文字和两种 PNG 不宣称实地到访，灵感不进入导出', async t => {
  const share = await import('../../pointatlas-home/src/lib/treasure-share.js')
  const lines = []
  const ctx = {
    canvas: { toDataURL: () => 'data:image/png;base64,AA==' },
    fillText: text => lines.push(text), measureText: text => ({ width: text.length * 20 })
  }
  for (const name of ['fillRect', 'strokeRect', 'save', 'restore', 'translate', 'rotate', 'beginPath', 'arc', 'stroke']) {
    ctx[name] = () => {}
  }
  global.document = { createElement: () => ({ getContext: () => ctx }) }
  t.after(() => { delete global.document })
  const item = { target: '圆形井盖' }
  const card = { item: { target: '蜘蛛网' }, progress: { captureKind: 'inspiration', author: '灵感作者' } }
  assert.equal(share.buildReceiptText(card.item, card.progress), '')
  assert.equal(await share.renderReceiptCanvas(card.item, card.progress), '')
  for (const captureKind of ['camera', 'upload', 'sample', 'unknown', undefined]) {
    lines.length = 0
    const progress = { captureKind, label: '井盖', author: '照片作者' }
    const entries = [{ item, progress }, card]
    const text = share.buildReceiptText(item, progress)
    const journal = share.buildJournalText('城市观察', entries)
    await share.renderReceiptCanvas(item, progress)
    await share.renderJournalCanvas('城市观察', entries)
    const pngText = lines.join('')
    for (const output of [text, journal, pngText]) {
      assert.match(output, /圆形井盖/)
      assert.match(output, /@照片作者/)
      assert.doesNotMatch(output, /实地|实景|打卡|现场|我拍到|蜘蛛网|灵感作者/)
    }
    if (captureKind === 'sample') {
      assert.match(text, /示例图发现/)
      assert.match(pngText, /示例图发现/)
    }
  }
})
