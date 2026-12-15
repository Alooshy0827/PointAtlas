const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const topbar = read("pointatlas-home/src/components/TopBar.vue");
const store = read("pointatlas-home/src/store/home.js");
const app = read("pointatlas-home/src/App.vue");
const gate = read("pointatlas-home/src/components/ParentGate.vue");
const homeCss = read("pointatlas-home/src/styles/home.css");
const html = read("frontend/explore.html");
const exploreCss = read("frontend/assets/explore.css");
const exploreJs = read("frontend/assets/explore.js");

test("顶栏右侧有模式开关，且不会被探索页当成设置按钮", () => {
  assert.match(topbar, /class="topbar-mode"/);
  assert.match(topbar, /:data-mode="state\.userMode"/);
  assert.ok(!/class="topbar-mode"[\s\S]{0,200}data-settings-trigger/.test(topbar), "模式按钮不能带 data-settings-trigger");
  assert.match(topbar, /class="topbar-settings"/, "设置按钮仍在");
  // 设置是全站唯一入口：三页都显示，且不再触发探索页自己那张设置卡
  assert.ok(!/topbar-settings[\s\S]{0,120}data-settings-trigger/.test(topbar), "顶栏设置不再带 data-settings-trigger");
  assert.ok(!/v-show="state\.page === 'explore'"/.test(topbar), "模式开关与设置三个页面都要在");
});

test("模式状态只存在一份：state.userMode + state.prefs.mode，默认儿童", () => {
  assert.match(store, /userMode:\s*'child'/);
  assert.match(store, /parentGate:\s*false/);
  assert.match(store, /state\.userMode = normalizeMode\(state\.prefs\.mode\)/);
  assert.match(store, /writeJSON\(KEYS\.prefs, state\.prefs\)/);
  assert.match(store, /pointatlas:mode-changed/);
  assert.match(store, /data-user-mode/);
  assert.ok(!/state\.mode = .*(child|parent)/.test(store), "不要覆盖 cold/review/memory 那套 state.mode");
});

test("家长门禁：长按三秒 + 一道加法，两步都过才放行", () => {
  assert.match(gate, /const HOLD_MS = 3000/);
  assert.match(gate, /step\.value = 'quiz'/);
  assert.match(gate, /emit\('unlock'\)/);
  assert.match(gate, /emit\('cancel'\)/);
  assert.match(app, /<ParentGate v-if="state\.parentGate"/);
  assert.match(app, /:data-user-mode="state\.userMode"/);
});

test("儿童态靠 data-parent-only 收口，样式两端都有", () => {
  assert.match(homeCss, /\.home\[data-user-mode="child"\] \[data-parent-only\]\s*\{\s*display:\s*none !important/);
  assert.match(exploreCss, /\.call\[data-user-mode="child"\] \[data-parent-only\]\s*\{\s*display:\s*none !important/);
});

test("探索页的知乎外链 / 发问 / 分享 / 清空记忆都标成家长专属", () => {
  ["zhihu-ask-card", "share-zhihu", "zhihu-oauth-card", "memory-clear", "ask-zhihu-trigger", "zhihu-login-pill"]
    .forEach(id => {
      const line = html.split("\n").find(l => l.includes(`id="${id}"`));
      assert.ok(line, `找不到 ${id}`);
      assert.match(line, /data-parent-only/, `${id} 应标成家长专属`);
    });
});

test("探索页脚本只读同一份偏好并听切换事件，不改探索流程", () => {
  assert.match(exploreJs, /USER_MODE_PREFS_KEY = "pointatlas\.home\.prefs\.v1"/);
  assert.match(exploreJs, /addEventListener\("pointatlas:mode-changed"/);
  assert.match(exploreJs, /setAttribute\("data-user-mode"/);
});

test("手记 / 藏宝图 / 设置里的家长专属入口已标记", () => {
  const journal = read("pointatlas-home/src/components/JournalPage.vue");
  const map = read("pointatlas-home/src/components/TreasureMapPage.vue");
  const mapSide = read("pointatlas-home/src/components/TreasureSidePanel.vue");
  const detail = read("pointatlas-home/src/components/JournalDetail.vue");
  const sheet = read("pointatlas-home/src/components/TreasureSheet.vue");
  const settings = read("pointatlas-home/src/components/SettingsDialog.vue");
  assert.match(journal, /jnl-weekly-btn[\s\S]{0,120}data-parent-only/);
  assert.match(mapSide, /tmd-bury"[\s\S]{0,40}data-parent-only/);
  assert.match(detail, /class="panel tsheet-receipt" data-parent-only/);
  assert.match(sheet, /class="panel tsheet-receipt" data-parent-only/);
  // 清空要两步：先点「清空…」出确认，再点「确认清空」才真清
  assert.match(settings, /data-parent-only @click="askClear"/);
  assert.match(settings, /class="h-chip is-danger" @click="doClear"/);
});
