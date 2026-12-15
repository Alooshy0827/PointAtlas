const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const topbar = fs.readFileSync(path.join(root, "pointatlas-home/src/components/TopBar.vue"), "utf8");
const homeCss = fs.readFileSync(path.join(root, "pointatlas-home/src/styles/home.css"), "utf8");
const html = fs.readFileSync(path.join(root, "frontend/explore.html"), "utf8");
const exploreJs = fs.readFileSync(path.join(root, "frontend/assets/explore.js"), "utf8");

test("桌面顶栏只保留图标+短文字页面入口与设置", () => {
  assert.match(topbar, /<span class="tab-label">\{\{ tab\.name \}\}<\/span>/);
  assert.match(topbar, /class="topbar-settings"/);
  assert.ok(!topbar.includes("topbar-search"), "搜索框已从顶栏删除");
  assert.ok(!topbar.includes("topbar-today"), "今天有什么已从顶栏删除");
});

test("手机端单行只留页面图标和设置，不再出现搜索与今日入口", () => {
  assert.match(homeCss, /\.home \.topbar \.topbar-today\s*\{\s*display:\s*none !important/);
  assert.ok(!topbar.includes("openMobileSearch"));
  assert.ok(!topbar.includes("topbar-search-mobile-toggle"));
});

test("翻转镜头设置持久化且底栏不放相机切换，快捷按钮位于画面区左下角", () => {
  const controls = html.slice(html.indexOf('<nav class="controls"'), html.indexOf("</nav>", html.indexOf('<nav class="controls"')));
  assert.match(html, /id="pref-camera-environment"/);
  assert.match(html, /id="pref-camera-user"/);
  assert.match(exploreJs, /CAMERA_FACING_KEY = "pointatlas\.camera\.facing\.v1"/);
  assert.match(exploreJs, /function setCameraFacing\(nextFacing\)/);
  assert.match(exploreJs, /el\("pref-camera-" \+ option\)\?\.addEventListener\("click"/);
  assert.ok(!controls.includes('id="btn-flip"'), "底栏不放相机切换按钮");
  assert.match(html, /id="stage-tools"[\s\S]*?id="btn-flip"/);
});
