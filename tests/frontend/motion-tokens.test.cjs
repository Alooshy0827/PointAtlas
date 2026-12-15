const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const css = fs.readFileSync(path.join(root, "pointatlas-home/src/styles/home.css"), "utf8");

test("动效统一：三档时长与标准/退出曲线有令牌", () => {
  assert.match(css, /--dur-fast:\s*150ms/);
  assert.match(css, /--dur-normal:\s*260ms/);
  assert.match(css, /--dur-slow:\s*420ms/);
  assert.match(css, /--ease-standard:\s*cubic-bezier\(\.2, 0, 0, 1\)/);
  assert.match(css, /--ease-exit:\s*cubic-bezier\(\.4, 0, 1, 1\)/);
});

test("减少动效时全局收敛：动画与过渡几乎瞬时，不做位移", () => {
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)[\s\S]{0,400}animation-duration: \.01ms !important/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)[\s\S]{0,400}transition-duration: \.01ms !important/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)[\s\S]{0,400}scroll-behavior: auto !important/);
});
