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

test("顶栏保留图标+短文字页面入口与设置，两种模式都能看教程", () => {
  assert.match(topbar, /<span class="tab-label">\{\{ tab\.name \}\}<\/span>/);
  assert.match(topbar, /class="topbar-settings"/);
  assert.doesNotMatch(topbar, /topbar-search|搜一搜知乎|zhihu_search|openZhihuSearch/);
  const tutorial = topbar.match(/<button[^>]*class="topbar-replay [^>]+>/)[0];
  assert.doesNotMatch(tutorial, /data-child-only|v-if=/);
  assert.match(tutorial, /@click="replayTutorial"/);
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

test("桌面与手机统一移除搜索，教程按模式或当前页面打开", () => {
  const source = topbar.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const state = {page: "explore", userMode: "parent"};
  const requests = [];
  const ctx = vm.createContext({
    state, EXPLORE_ASSET_BASE: "/assets/",
    computed: fn => ({get value() { return fn(); }}), ref: value => ({value}),
    watch() {}, onMounted() {}, onBeforeUnmount() {},
    requestTutorial(variant) { requests.push(variant); }
  });
  vm.runInContext(source, ctx);
  for (const mode of ["parent", "child"]) {
    state.userMode = mode;
    for (const page of ["explore", "journal", "map"]) {
      state.page = page;
      vm.runInContext("replayTutorial()", ctx);
    }
  }
  assert.deepEqual(requests, ["parent", "child-journal", "child-map", "child", "child-journal", "child-map"]);
  assert.doesNotMatch(homeCss, /topbar-search/);
  const camera = fs.readFileSync(path.join(root, "pointatlas-home/src/components/CameraStart.vue"), "utf8");
  assert.match(camera, /<nav class="cs-nav"[\s\S]*?class="cs-tutorial"[^>]+@click="openTutorial"[\s\S]*?<\/nav>/);
  assert.match(camera, /requestTutorial\(state.userMode === 'parent' \? 'parent' : 'child'\)/);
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
