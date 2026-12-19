// 在 npm run build 成功后同步 FastAPI 的 /home/。不清空整个目录，避免覆盖额外的部署文件。
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, renameSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const dist = fileURLToPath(new URL('./dist/', import.meta.url))
const home = fileURLToPath(new URL('../frontend/home/', import.meta.url))
const cache = fileURLToPath(new URL('../data/cache/', import.meta.url))

const files = readdirSync(dist)
for (const name of ['assets', 'index.html', 'version.json']) {
  if (!files.includes(name)) throw new Error('主页构建不完整，缺少 ' + name)
}
mkdirSync(home, { recursive: true })
for (const name of [...files.filter(name => name !== 'index.html'), 'index.html']) {
  cpSync(join(dist, name), join(home, name), { recursive: true })
}

// 只备份已知 Vite 输出。印章、未识别的文件和子目录都保留。
const bundle = /^(?:(?:index|JournalDetail|JournalPage|SourceSticker|TopicOverlay|ZhihuQuestion|TreasureMapPage|TreasureSheet|treasure-share)-[\w-]{8}\.(?:js|css)|ZCOOLKuaiLe-Regular-[\w-]{8}\.ttf|sample-(?:cat|astronaut|coffee|ticket)-[\w-]{8}\.png|sample-eaves-[\w-]{8}\.jpg)$/
let archive
for (const entry of readdirSync(join(home, 'assets'), { withFileTypes: true })) {
  if (!entry.isFile() || !bundle.test(entry.name) || existsSync(join(dist, 'assets', entry.name))) continue
  if (!archive) {
    mkdirSync(cache, { recursive: true })
    archive = mkdtempSync(join(cache, 'home-bundles-'))
  }
  renameSync(join(home, 'assets', entry.name), join(archive, entry.name))
}
if (archive) console.log('上一版主页资源已备份到', archive)
