const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const vue = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components/JournalPage.vue"), "utf8");
const css = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/styles/home.css"), "utf8");

test("邮票收集册卡片叠放三枚封面，并挂载全屏 StampAtlasStage 舞台", () => {
  assert.match(vue, /import StampAtlasStage from ['"]\.\/StampAtlasStage\.vue['"]/);
  assert.match(vue, /stackStamps/);
  assert.match(vue, /<StampAtlasStage[\s\S]*?:open=/);
  assert.ok(fs.existsSync(path.join(__dirname, "../../pointatlas-home/src/components/StampAtlasStage.vue")));
});

test("邮票叠放与舞台展开动效具备关键样式定义", () => {
  assert.match(css, /@keyframes stamp-tile-fan/);
  assert.match(css, /animation-delay:\s*calc\(var\(--i,\s*0\)\s*\*\s*24ms\)/);
});

test("叠放和展开动画在减少动态效果模式下关闭动画", () => {
  const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)", css.indexOf(".jnl-stampbook")));
  assert.match(reduced, /\.stamp-stage-enter-active/);
  assert.match(reduced, /\.jnl-stamp-grid\[data-stage\] > li\s*\{\s*animation:\s*none !important/);
});
