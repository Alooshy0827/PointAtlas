const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

const root = path.join(__dirname, '../..')
const src = file => fs.readFileSync(path.join(root, 'pointatlas-home/src', file), 'utf8')

test('Settings is the only place to show artwork credits, with external links gated', () => {
  const panel = src('components/MaterialCredits.vue')
  assert.match(src('components/SettingsDialog.vue'), /<MaterialCredits :allow-links="state.userMode === 'parent'"/)
  assert.match(panel, /work.url && allowLinks/)
  assert.match(panel, /Jan Bockaert/)
  assert.match(panel, /Object\.entries\(STAMP_CREDITS\)/)
  assert.doesNotMatch(fs.readFileSync(path.join(root, 'frontend/explore.html'), 'utf8'), /Jan Bockaert|CC BY-SA/)
  for (const file of ['PointStart', 'JournalPage', 'JournalSample', 'JournalDetail', 'StampDetail']) {
    assert.doesNotMatch(src('components/' + file + '.vue'), /Jan Bockaert|CC BY-SA|stampCredit\(|stampCreditFor\(|<MaterialCredits/, file)
  }
})

test('The 36 credited stamps have local thumbnails and traceable records', () => {
  const data = src('data/stamp-credits.js').split('export const STAMP_CREDITS = ')[1].split('export function')[0]
  const credits = vm.runInNewContext('(' + data + ')')
  const library = src('data/stamp-library.js')
  assert.equal(Object.keys(credits).length, 36)
  for (const [id, work] of Object.entries(credits)) {
    assert.ok(library.includes("id: '" + id + "'"), id)
    assert.ok(fs.existsSync(path.join(root, 'pointatlas-home/public/stamps/paper', id + '.png')), id)
    if (['photo', 'nasa'].includes(work.kind)) {
      assert.ok(work.author && work.license && new URL(work.url).protocol === 'https:', id)
    } else {
      assert.ok(['ai', 'drawn'].includes(work.kind) && work.generator, id)
    }
  }
})
