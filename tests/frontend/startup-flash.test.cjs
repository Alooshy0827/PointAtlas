const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const exploreStage = fs.readFileSync(
  path.join(root, "pointatlas-home/src/components/ExploreStage.vue"),
  "utf8"
);
const homeCss = fs.readFileSync(
  path.join(root, "pointatlas-home/src/styles/home.css"),
  "utf8"
);
const html = fs.readFileSync(path.join(root, "frontend/explore.html"), "utf8");

test("探索页先备齐样式并注入 head，再挂载原始 DOM", () => {
  const styleAt = exploreStage.indexOf("document.head.appendChild(styleEl)");
  const mountAt = exploreStage.indexOf("host.value.appendChild(document.importNode(call, true))");
  assert.ok(styleAt > 0, "必须先注入作用域样式");
  assert.ok(mountAt > 0, "必须挂载探索页 DOM");
  assert.ok(styleAt < mountAt, "CSS 注入必须早于 DOM 挂载，避免无样式闪现");
  assert.match(exploreStage, /scopeCss\(css, '\.explore-root', \{ dropFontFace: true \}\)/);
  // 主页里丢掉 explore.css 那份重复的 @font-face（KuaiLe 字体由 tokens.css 提供，否则会下载两遍）
  assert.match(exploreStage, /dropFontFace: true/);
  assert.ok(
    exploreStage.indexOf("fetchText(EXPLORE_HTML_URL)") < mountAt,
    "HTML 必须先取回再挂载"
  );
  assert.ok(
    exploreStage.indexOf("fetchText(EXPLORE_ASSET_BASE + 'explore.css')") < mountAt,
    "explore.css 必须与 HTML 一起在挂载前取回"
  );
});

test("首屏加载态使用统一图鉴底色遮住未初始化内容，装饰 SVG 不画成黑块", () => {
  const tokens = fs.readFileSync(path.join(root, "pointatlas-home/src/styles/tokens.css"), "utf8");
  assert.match(tokens, /--atlas-page:\s*#eaf4ff/i);
  assert.match(
    homeCss,
    /\.home\[data-page="explore"\]\s*\{[^}]*background-color:\s*var\(--atlas-page\)/
  );
  assert.match(
    homeCss,
    /\.explore-root\[data-status="loading"\]\s*\{[^}]*visibility:\s*hidden/
  );
  assert.match(
    html,
    /<svg class="scrapbook-doodle is-sprout" width="1" height="1"[^>]*fill="none"/
  );
});
