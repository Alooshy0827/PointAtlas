const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");

test("刘看山九类状态/动作已接入，且两份 3D 引擎保持一致", () => {
  const runtime = read("frontend/assets/mascot3d.js");
  const copy = read("pointatlas-home/src/assets/mascot/mascot3d.js");
  const explore = read("frontend/assets/explore.js");
  assert.equal(copy, runtime);
  for (const name of ["waiting(T, t)", "scan(T, t)", "pet: {", "encourage: {", "celebrate: {", "write: {", "wakeGreet: {", "salute: {"]) {
    assert.ok(runtime.includes(name), `缺少 ${name}`);
  }
  assert.match(runtime, /state\.mood === "waiting"\) return CLIPS\.waiting/);
  assert.match(runtime, /state\.mood === "scanning"\) return CLIPS\.scan/);
  assert.match(runtime, /forceContextLoss\?\.\(\)/);
  assert.match(explore, /play3d\("pet"\)/);
  assert.match(explore, /play3d\("encourage"\)/);
  assert.match(explore, /play3d\("celebrate"\)/);
  assert.match(explore, /play3d\("write"\)/);
  assert.match(explore, /play3d\("wakeGreet"\)/);
  assert.match(explore, /play3d\("salute"\)/);
});

test("朝向、坐下、扫描和等待状态真实写入 3D 状态", () => {
  const explore = read("frontend/assets/explore.js");
  assert.match(explore, /avatar\.getAttribute\("data-facing"\) === "left" \? "left" : "right"/);
  assert.match(explore, /avatar\.setAttribute\("data-sitting", "true"\)/);
  assert.match(explore, /avatar\.setAttribute\("data-sitting", "false"\)/);
  assert.match(explore, /setMood\("scanning"\)/);
  assert.match(explore, /setMood\("waiting"\)/);
  assert.match(explore, /document\.addEventListener\("visibilitychange", onVisibility\)/);
  assert.match(explore, /if \(mascot3d\) \{\s*mascot3d\.dispose\(\);\s*mascot3d = null;/s);
});

test("儿童模式动态知乎原文/外链先提醒切换家长模式", () => {
  const explore = read("frontend/assets/explore.js");
  const app = read("pointatlas-home/src/App.vue");
  const reminder = read("pointatlas-home/src/components/LinkReminder.vue");
  const phrase = "当前处于儿童模式，请点击右上角模式按钮，切换到家长模式后再打开链接。";
  assert.ok(explore.includes(phrase));
  assert.ok(reminder.includes(phrase));
  assert.match(explore, /event\.preventDefault\(\);\s*event\.stopPropagation\(\);/s);
  assert.match(app, /if \(state\.userMode === 'child'\) \{\s*event\.preventDefault\(\)/s);
  assert.match(app, /showChildLinkReminder\(\)/);
  assert.match(app, /<LinkReminder v-if="state\.linkReminder"/);
});

test("教程从顶栏主动打开，且无摄像头行动步指向可点击示范图", () => {
  const overlay = read("pointatlas-home/src/components/OnboardingOverlay.vue");
  const steps = read("pointatlas-home/src/data/onboarding.js");
  assert.match(overlay, /mascot\.setState\(\{ mood: 'ready'/);
  const bar = read("pointatlas-home/src/components/TopBar.vue");
  assert.match(bar, /requestTutorial\('child'\)/);
  assert.match(overlay, /addEventListener\('pointatlas:tutorial-start', onRequest\)/);
  assert.doesNotMatch(overlay, /autoStartChecked/);
  assert.match(overlay, /if \(!document\.hidden\)/);
  assert.match(overlay, /const reduceMotion = \(\) =>/);
  assert.match(steps, /selectors: \['\.ps-photo', '#surface', '#try-coffee', '#empty'\]/);
});

test("首次教程介绍相机、观点切换和家长教程入口，不再引导使用已撤下的搜索框", () => {
  const steps = read("pointatlas-home/src/data/onboarding.js");
  for (const id of ["child-tabs", "child-mode", "child-replay", "child-tools", "child-voice", "child-more", "parent-replay", "parent-explore"]) {
    assert.match(steps, new RegExp(`id:\\s*'${id}'`), `缺少教程步骤 ${id}`);
  }
  assert.match(steps, /相片图标是「从相册选图」/);
  assert.match(steps, /反转镜头/);
  assert.match(steps, /回转箭头/);
  assert.match(steps, /左右圆钮可以切换不同答主/);
  assert.match(steps, /空间不够时.*纯图标/);
  assert.doesNotMatch(steps, /parent-search|topbar-search|家长搜索|知乎搜索框/);
  assert.match(steps, /id: 'parent-replay',[\s\S]*?selectors: \['\.topbar-replay'\]/);
});

test("静态图片模式下 Esc 仍先关闭设置并让看山起身", () => {
  const explore = read("frontend/assets/explore.js");
  assert.match(
    explore,
    /if \(event\.key !== "Escape"\) return;[\s\S]{0,360}if \(memoryOpen\) \{[^}]*setMemoryOpen\(false\)[^}]*\}[\s\S]{0,80}if \(!frozen\) return;/
  );
});

test("页面关闭时主动归还浏览器会话名额", () => {
  const explore = read("frontend/assets/explore.js");
  assert.match(explore, /function releaseSession\(\)/);
  assert.match(explore, /navigator\.sendBeacon\("\/api\/explore\/session\/release", body\)/);
  assert.match(explore, /fetch\("\/api\/explore\/session",\s*\{[\s\S]{0,180}method: "DELETE"/);
  assert.match(explore, /window\.addEventListener\("pagehide", \(\) => \{\s*releaseSession\(\);/);
});
