const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const css = read("pointatlas-home/src/styles/treasure-duo.css");
const vue = read("pointatlas-home/src/components/TreasureMapPage.vue");
const side = read("pointatlas-home/src/components/TreasureSidePanel.vue");

test("桌面端把探险面板贴到最左侧，主路径在右侧区域居中", () => {
  assert.match(css, /@media \(min-width:\s*861px\)\s*\{[\s\S]*?grid-template-columns:\s*320px minmax\(0,\s*1fr\)/);
  // 战绩条已移进单元内部（横幅 → 战绩条 → 看山气泡与路径），外壳网格只剩 side / layout
  assert.match(css, /grid-template-areas:[\s\S]*?"side layout"/);
  assert.ok(!/"side stats"/.test(css), "战绩条不应再占外壳网格的一行");
  assert.match(css, /\.tmd-side\s*\{[\s\S]{0,200}grid-area:\s*side/);
  assert.match(css, /\.tmd-main\s*\{[\s\S]{0,200}max-width:\s*640px/);
  // 战绩条在单元里、位于切换横幅之后、路径之前
  const switchAt = vue.indexOf('class="tmd-switch"');
  const statsAt = vue.indexOf('class="tmd-stats"');
  const pathAt = vue.indexOf('class="tmd-path"');
  assert.ok(switchAt > 0 && statsAt > switchAt && pathAt > statsAt, "顺序应为 横幅 → 战绩条 → 路径");
});

test("移动端隐藏侧栏、显示紧凑顶条与折叠抽屉", () => {
  assert.match(css, /\.tmd-side\s*\{\s*display:\s*none/);
  assert.match(css, /@media \(max-width:\s*860px\)\s*\{[\s\S]{0,200}\.tmd-mobile-bar\s*\{/);
  assert.match(side, /class="tmd-mobile-bar"/);
  assert.match(side, /class="tmd-bury"/);
});

test("模板把侧栏交给 TreasureSidePanel，页面不再重复写一份", () => {
  assert.match(vue, /import TreasureSidePanel from '\.\/TreasureSidePanel\.vue'/);
  assert.match(vue, /<TreasureSidePanel[\s\S]{0,200}:mobile-open="mobileBuryOpen"/);
  assert.ok(!/class="tmd-side"/.test(vue), "页面里不应再出现侧栏本体");
});
