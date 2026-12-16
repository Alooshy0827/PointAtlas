const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const topbar = read("pointatlas-home/src/components/TopBar.vue");
const dialog = read("pointatlas-home/src/components/SettingsDialog.vue");
const store = read("pointatlas-home/src/store/home.js");
const stage = read("pointatlas-home/src/components/ExploreStage.vue");
const exploreJs = read("frontend/assets/explore.js");
const exploreHtml = read("frontend/explore.html");
const exploreCss = read("frontend/assets/explore.css");
const homeCss = read("pointatlas-home/src/styles/home.css");

test("设置只有一个入口：顶栏齿轮三页常驻，打开的是同一个弹窗", () => {
  assert.match(topbar, /class="topbar-settings"/);
  const tpl = topbar.replace(/<!--[\s\S]*?-->/g, "");   // 注释里允许提这个属性名
  assert.ok(!/data-settings-trigger/.test(tpl), "顶栏不再触发探索页自己那张设置卡");
  assert.match(topbar, /@click="state\.settings = true"/);
  assert.match(dialog, /<div class="overlay" @click\.self="state\.settings = false">/);
});

test("设置分五组：家长与模式 / 新手教程 / 声音与讲解 / 隐私与数据 / 关于", () => {
  for (const label of ["家长与模式", "新手教程", "声音与讲解", "隐私与数据", "关于"]) {
    assert.match(dialog, new RegExp(`<p class="panel-label">${label}</p>`), `缺少分组 ${label}`);
  }
});

test("设置弹窗聚焦关闭按钮，Tab 循环，关闭时解除背景禁用并回到入口", () => {
  assert.match(dialog, /@keydown.tab="loopTab"/);
  assert.match(dialog, /querySelector\('\.x'\)\.focus/);
  assert.match(dialog, /sibling\.inert = true/);
  assert.match(dialog, /onBeforeUnmount\([\s\S]*?sibling\.inert = false[\s\S]*?trigger\?\.focus/);
});

test("模式切换与教程重看都在设置里，且儿童态不显示教程入口", () => {
  assert.match(dialog, /@click="switchMode"/);
  assert.match(dialog, /toggleUserMode\(\)/);
  assert.match(dialog, /<section class="panel" data-parent-only>[\s\S]{0,200}新手教程/);
});

test("朗读开关即时生效并写回同一份偏好", () => {
  assert.match(dialog, /getElementById\('read-aloud'\)/);
  assert.match(dialog, /btn\.click\(\)/);
  assert.match(dialog, /writeJSON\(KEYS\.prefs, state\.prefs\)/);
  assert.match(dialog, /flashSaved\('已保存'\)/);
  assert.match(store, /export function applySpeechPref/);
  assert.match(stage, /applySpeechPref\(\)/);
});

test("看山自己那张设置卡仍有入口：从弹窗「去调整」广播过去", () => {
  assert.match(dialog, /@click="openExploreSettings"/);
  assert.match(dialog, /pointatlas:open-explore-settings/);
  assert.match(exploreJs, /addEventListener\("pointatlas:open-explore-settings", \(\) => \{[\s\S]{0,120}setMemoryOpen\(true\)/);
  // 打开看山设置卡时必须先停掉多视角自动播放（主内容框此时是隐藏的）
  assert.match(exploreJs, /pointatlas:open-explore-settings[\s\S]{0,200}cancelPerspectiveAutoplay\(\)/);
});

test("探索页设置统一为视口级模态弹窗，手机与电脑共用同一层", () => {
  assert.match(exploreHtml, /id="memory-panel"[^>]*role="dialog"[^>]*aria-modal="true"/);
  assert.match(exploreCss, /\.island:has\(#memory-panel:not\(\[hidden\]\)\)\s*\{[\s\S]*?position:\s*fixed;[\s\S]*?inset:\s*0;/);
  assert.match(exploreCss, /#memory-island\.sub-island\[data-open="true"\][\s\S]*?width:\s*min\(780px,\s*100%\)/);
  assert.match(homeCss, /\.home \.explore-root\.is-settings-open[\s\S]*?z-index:\s*160/);
});

test("清空数据必须二次确认，危险按钮有专属样式", () => {
  assert.match(dialog, /const confirmClear = ref\(false\)/);
  assert.match(dialog, /@click="askClear"/);
  assert.match(dialog, /@click="doClear"/);
  assert.match(dialog, /clearAll\(\)/);
  assert.match(homeCss, /\.h-chip\.is-danger/);
});
