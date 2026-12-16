const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "../..");
const topbar = fs.readFileSync(path.join(root, "pointatlas-home/src/components/TopBar.vue"), "utf8");
const homeCss = fs.readFileSync(path.join(root, "pointatlas-home/src/styles/home.css"), "utf8");
const html = fs.readFileSync(path.join(root, "frontend/explore.html"), "utf8");
const exploreJs = fs.readFileSync(path.join(root, "frontend/assets/explore.js"), "utf8");

test("顶栏保留图标+短文字页面入口与设置，家长模式显示知乎搜索框", () => {
  assert.match(topbar, /<span class="tab-label">\{\{ tab\.name \}\}<\/span>/);
  assert.match(topbar, /class="topbar-settings"/);
  assert.match(topbar, /v-if="isParent"[\s\S]*?class="topbar-search"/, "搜索框只给家长模式");
  assert.match(topbar, /placeholder="搜一搜知乎 · 家长可用"/);
  assert.match(topbar, /https:\/\/www\.zhihu\.com\/search\?type=content&q=/);
  assert.match(topbar, /encodeURIComponent\(q\)/);
  assert.ok(!topbar.includes("topbar-today"), "今天有什么已从顶栏删除");
});

test("再次点当前探索页签等同于浏览器刷新，跨页返回与其他页签仍走原导航", () => {
  const source = topbar.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const handler = topbar.match(/class="switcher-tab"[\s\S]*?@click="([^"]+)"/)[1];
  for (const from of ["journal", "map"]) {
    const state = {page: from};
    const actions = [];
    const ctx = vm.createContext({
      state, tab: {id: "explore"}, EXPLORE_ASSET_BASE: "/assets/",
      computed: fn => ({get value() { return fn(); }}), ref: value => ({value}),
      watch() {}, onMounted() {}, onBeforeUnmount() {},
      openPage(page) { actions.push(page); state.page = page; },
      window: {location: {reload() { actions.push("reload"); }}}
    });
    vm.runInContext(source, ctx);
    vm.runInContext(handler, ctx);
    vm.runInContext(handler, ctx);
    ctx.tab.id = from;
    vm.runInContext(handler, ctx);
    vm.runInContext(handler, ctx);
    assert.deepEqual(actions, ["explore", "reload", from, from]);
  }
});

test("手机端保留页面图标和设置，家长搜索先收成放大镜再原位展开", () => {
  assert.match(homeCss, /\.home \.topbar \.topbar-today\s*\{\s*display:\s*none !important/);
  assert.match(topbar, /class="topbar-search-mobile-toggle"/);
  assert.match(topbar, /class="topbar-search-close"/);
  assert.match(homeCss, /\.home \.topbar \.topbar-search\[data-open="true"\]/);
  assert.match(homeCss, /\.home \.topbar:has\(\.topbar-search\[data-open="true"\]\) \.switcher/);
});

test("顶栏空间不足时图标按钮自动降级为纯图标并保留可访问名称", () => {
  assert.match(topbar, /:data-compact="compact \? 'true' : 'false'"/);
  assert.match(topbar, /el\.scrollWidth > el\.clientWidth \+ 1/);
  assert.match(topbar, /class="switcher-tab"[\s\S]*?:aria-label="tab\.name"/);
  assert.match(homeCss, /\.home \.topbar\[data-compact="true"\] \.tab-label/);
  assert.match(homeCss, /\.home \.topbar\[data-compact="true"\] \.replay-label/);
  assert.match(homeCss, /\.home \.topbar\[data-compact="true"\] \.mode-label/);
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
