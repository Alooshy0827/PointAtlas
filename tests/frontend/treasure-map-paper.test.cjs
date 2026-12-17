const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const css = read("pointatlas-home/src/styles/treasure-duo.css");
const vue = read("pointatlas-home/src/components/TreasureMapPage.vue");
const side = read("pointatlas-home/src/components/TreasureSidePanel.vue");

test("三页蓝白图鉴共用雾蓝底、白卡片与浅色点阵，藏宝路线保留高亮任务", () => {
  const tokens = read("pointatlas-home/src/styles/tokens.css");
  const main = read("pointatlas-home/src/main.js");
  const map = read("pointatlas-home/src/styles/atlas-map.css");
  const journal = read("pointatlas-home/src/styles/atlas-journal.css");
  const result = read("pointatlas-home/src/styles/point-result.css");
  assert.match(tokens, /--atlas-page:\s*#eaf4ff/i);
  assert.match(tokens, /--atlas-grid:\s*radial-gradient/);
  assert.match(main, /import ['"]\.\/styles\/atlas-map\.css/);
  assert.match(main, /import ['"]\.\/styles\/atlas-journal\.css/);
  assert.match(map, /\.page\[data-page="map"\]\s*\{\s*background:\s*var\(--atlas-grid\), var\(--atlas-page\)/);
  assert.match(map, /\.tmd-road:not\(\.is-lit\) \.tmd-road-bed/);
  assert.match(journal, /\.jnl-cover[\s\S]{0,250}background:\s*(?:#fff|white)/);
  assert.match(result, /--result-page:\s*var\(--atlas-page\)/);
  assert.match(result, /--result-paper:\s*#fff;/);
});

test("新样式只用 tmd- 前缀，不再引用旧的 duo- 规则", () => {
  assert.ok(!/\.duo-/.test(css), "新样式表里不应再出现 duo- 规则");
  assert.ok(!/class="duo-/.test(vue), "模板里不应再出现 duo- class");
  assert.ok(!/class="duo-/.test(side), "侧栏里不应再出现 duo- class");
});

test("循环动效尊重「减少动态效果」", () => {
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)/);
});

test("文案保持孩子能懂的说法：不再出现埋宝 / 挖宝 / 迷雾悬赏", () => {
  for (const word of ["埋宝", "挖宝", "迷雾悬赏", "埋点", "埋新宝藏"]) {
    assert.ok(!vue.includes(word), `藏宝图里还留着「${word}」`);
    assert.ok(!side.includes(word), `侧栏里还留着「${word}」`);
  }
  assert.match(side, /添加目标/);
  assert.match(vue, /待发现/);
  assert.match(side, /探索目标 →/);
});

test("结构契约：路径、节点、宝箱、看山卡、侧栏与移动端入口都还在", () => {
  assert.match(vue, /class="tmd-nodes"/);
  assert.match(vue, /class="tmd-stone"/);
  assert.match(vue, /class="tmd-chest"/);
  assert.match(vue, /class="tmd-guide"/);
  assert.match(side, /class="tmd-side"/);
  assert.match(side, /class="tmd-mobile-bar"/);
});
