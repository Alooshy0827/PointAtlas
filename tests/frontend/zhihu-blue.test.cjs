const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const tokens = read("pointatlas-home/src/styles/tokens.css");
const homeCss = read("pointatlas-home/src/styles/home.css");
const exploreCss = read("frontend/assets/explore.css");

// 去掉注释再查色值：注释里允许写「原 #6f7fa8」这类说明
const stripComments = css => css.replace(/\/\*[\s\S]*?\*\//g, "");

test("三页按同一组断点分档，正文、辅助信息和标题均应用实际字号", () => {
  const reading = read("pointatlas-home/src/styles/atlas-reading.css");
  for (const page of ["explore", "journal", "map"]) {
    const pageCss = reading.split(`.home[data-page="${page}"]`)[1].split("\n}")[0];
    for (const role of ["text", "meta", "title"]) assert.ok(pageCss.includes(`font-size: var(--atlas-${role}-size)`));
  }
  for (const [width, text, meta, title] of [[0,16,14,22],[1200,17,14,24],[1680,19,16,28],[2240,22,18,32]]) {
    const css = width ? tokens.split(`@media (min-width: ${width}px)`)[1].split("}")[0] : tokens.split("@media")[0];
    assert.ok(css.includes(`--atlas-text-size: ${text}px`));
    if (width !== 1200) assert.ok(css.includes(`--atlas-meta-size: ${meta}px`));
    assert.ok(css.includes(`--atlas-title-size: ${title}px`));
  }
});

test("知乎蓝体系有语义令牌，--blue 走深蓝（白字与小字过 AA）", () => {
  assert.match(tokens, /--zhihu-blue:\s*#1772f6/i);
  assert.match(tokens, /--zhihu-blue-deep:\s*#0f5fd6/i);
  assert.match(tokens, /--zhihu-blue-press:\s*#0b4bb0/i);
  assert.match(tokens, /--zhihu-blue-soft:\s*#a9c8fa/i);
  assert.match(tokens, /--zhihu-blue-wash:\s*#eaf2ff/i);
  assert.match(tokens, /--blue:\s*var\(--zhihu-blue-deep\)/);
  assert.match(tokens, /--blue-deep:\s*var\(--zhihu-blue-press\)/);
});

test("探索页自己也定义同一套令牌（独立页与主页共用一份样式）", () => {
  const css = stripComments(exploreCss);
  assert.match(css, /--zhihu-blue:\s*#1772f6/i);
  assert.match(css, /--zhihu-blue-deep:\s*#0f5fd6/i);
  assert.match(css, /--mark:\s*#0f5fd6/i);
  assert.match(css, /--select-bg:\s*#0f5fd6/i);
});

test("旧灰蓝已全部收敛：两端样式里不再出现", () => {
  const old = ["#3f6aa8", "#3b6cb0", "#315b97", "#294b7c", "#4f7cab", "#6f7fa8", "#356099", "#8fb0d8"];
  for (const [name, css] of [["home.css", homeCss], ["explore.css", exploreCss]]) {
    const body = stripComments(css).toLowerCase();
    for (const hex of old) {
      assert.ok(!body.includes(hex), `${name} 还留着 ${hex}`);
    }
  }
});

test("小字号兜底：12px 以下的字号一律写成 max(12px, 原值)", () => {
  for (const [name, css] of [["home.css", homeCss], ["explore.css", exploreCss]]) {
    const body = stripComments(css);
    const bad = [];
    for (const m of body.matchAll(/font-size:\s*([^;}]+)/g)) {
      const value = m[1].trim();
      if (value.startsWith("max(")) continue;
      const size = value.match(/^([0-9.]+)(rem|px)$/);
      if (!size) continue;
      const px = size[2] === "rem" ? Number(size[1]) * 16 : Number(size[1]);
      if (px < 12) bad.push(value);
    }
    assert.deepEqual(bad, [], `${name} 还有没兜底的小字号`);
  }
});

test("儿童态可读性：关键正文放大、按钮不小于 44px", () => {
  assert.match(homeCss, /\.home\[data-user-mode="child"\] \.jnl-book-summary[\s\S]{0,200}max\(16px, 1rem\)/);
  assert.match(homeCss, /\.home\[data-user-mode="child"\] \.h-chip[\s\S]{0,200}min-height: 44px/);
  assert.match(exploreCss, /\.call\[data-user-mode="child"\] \.reply[\s\S]{0,200}max\(16px, 1\.05rem\)/);
  assert.match(exploreCss, /\.call\[data-user-mode="child"\] \.dock \.controls > \.icon-btn[\s\S]{0,200}min-height: 44px/);
});

test("纸底上的次要文字加深到过 AA", () => {
  assert.match(tokens, /--muted:\s*#5b6b80/i);
  assert.match(tokens, /--faint:\s*#66768b/i);
});
