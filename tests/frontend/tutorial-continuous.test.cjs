const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const overlay = read("pointatlas-home/src/components/OnboardingOverlay.vue");
const scripts = read("pointatlas-home/src/data/onboarding.js");
const lib = read("pointatlas-home/src/lib/onboarding.js");
const config = read("pointatlas-home/src/config.js");
const homeCss = read("pointatlas-home/src/styles/home.css");
const settings = read("pointatlas-home/src/components/SettingsDialog.vue");

test("教程遮罩常驻挂载：根节点不随步骤销毁，挖孔只有一枚且靠补间移动", () => {
  assert.ok(!/v-if="active"/.test(overlay), "不能再用 v-if 把整个遮罩随步骤销毁");
  assert.match(overlay, /class="onb"[\s\S]{0,200}'is-open': open && !suspended/);
  assert.ok(!/v-if="fullDim"/.test(overlay), "mask 与 hole 不能 v-if 互换");
  assert.ok(!/v-else-if="hole"/.test(overlay));
  assert.match(overlay, /class="onb-hole"/);
  assert.match(homeCss, /\.onb-hole\s*\{[\s\S]*?420ms cubic-bezier\(\.22, 1, \.36, 1\)/);
});

test("步骤间没有冷却空窗：不再轮询 16 条散点提示", () => {
  assert.ok(!/lastShownAt/.test(overlay), "去掉 1600ms 冷却");
  assert.ok(!/ONBOARDING_FEATURES/.test(overlay), "教程层不再扫 16 条旧提示");
  assert.match(scripts, /export const TUTORIALS = \{/);
  assert.match(scripts, /child: \[[\s\S]*parent: \[/);
});

test("看山只创建一次，步骤之间只换动作", () => {
  assert.match(overlay, /if \(!canvas \|\| mascot\) return/);
  assert.match(overlay, /function playMascot\(item\)/);
  assert.match(overlay, /mascot\.play\(item\.play\)/);
  assert.match(overlay, /import mascotImg from '\.\.\/assets\/kanshan-line-front\.png'/);
  assert.match(overlay, /<canvas v-if="open" v-show="mascot3d"/);
  assert.match(overlay, /@webglcontextlost="stopMascot"/);
  assert.match(overlay, /m\.render\(\)\s+mascot3d\.value = true/);
  assert.match(overlay, /<img v-show="!mascot3d"[^>]*:src="mascotImg"/);
  const png = fs.readFileSync(path.join(root, "pointatlas-home/src/assets/kanshan-line-front.png"));
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
});

test("行动步：监听事件或点目标自动前进，随时可「跳过这步」", () => {
  assert.doesNotMatch(overlay, /ACTION_TIMEOUT_MS|skipReady/);
  assert.match(overlay, /v-if="step"\s+type="button"\s+class="onb-ok"/);
  assert.match(overlay, /kind === 'action'\) return '跳过这步'/);
  assert.match(overlay, /step\.value\?\.kind === 'action' && step\.value\?\.click/);
  assert.match(overlay, /okLabel/);
});

test("儿童教程点咖啡只探索这张内置示例，紧凑布局有可见的对话入口兜底", async () => {
  const { TUTORIALS } = await import("../../pointatlas-home/src/data/onboarding.js");
  const index = TUTORIALS.child.findIndex(step => step.id === "child-tap");
  assert.ok(index >= 0 && TUTORIALS.child[index].selectors.includes("#try-coffee"));
  for (const step of TUTORIALS.child.slice(index + 1, index + 4)) {
    assert.ok(step.selectors.includes("#chat-toggle"), step.id);
  }
  assert.doesNotMatch(overlay, /等它出现/);
  assert.match(overlay, /if \(target.id === 'try-coffee'\) event.pointatlasExploreSample = true/);
  const explore = read("frontend/assets/explore.js");
  assert.match(explore, /tryBuiltInSample\("sample-coffee.png", event.pointatlasExploreSample === true\)/);
  assert.match(explore, /!clock.current\(before\) \|\| attempt !== cameraAttempt/);
  assert.match(explore, /isLive\(\) \|\| currentFile !== blob/);
});

test("遮罩不吞点击：根节点 pointer-events none，卡片可点，其余区域在捕获阶段拦下", () => {
  assert.match(homeCss, /\.onb\s*\{[\s\S]*?pointer-events:\s*none/);
  assert.match(homeCss, /\.onb-bubble\s*\{[\s\S]*?pointer-events:\s*auto/);
  assert.match(overlay, /document\.addEventListener\('click', onCaptureClick, true\)/);
  assert.match(overlay, /event\.preventDefault\(\)/);
});

test("两套教程末页都只提供再看一遍和退出教程，正常步骤可退出或跳过", async () => {
  const { TUTORIALS } = await import("../../pointatlas-home/src/data/onboarding.js");
  assert.equal(TUTORIALS.child.length, 11);
  assert.doesNotMatch(overlay + scripts, /从头再看|继续探索|再答一道加法/);
  assert.match(overlay, /v-if="isLast"[^>]+@click="restart">再看一遍/);
  assert.match(overlay, /v-else[^>]+@click="pause">退出教程/);
  assert.match(overlay, /if \(isLast\.value\) return '退出教程'/);
  assert.match(overlay, /class="onb-count"/);
  for (const variant of ["child", "parent"]) {
    const events = [];
    const state = { page: "explore" };
    const progress = { child: 0, parent: 0 };
    const saved = [];
    const setup = overlay.split("<script setup>")[1].split("</script>")[0].replace(/^import .*$/gm, "");
    const ui = vm.runInNewContext(setup + "\n;({open,index,okLabel,step,next,onRequest,onCaptureClick,restart,pause,onKey})", {
      ref: value => ({value}), computed: get => ({get value() {return get();}}),
      state, TUTORIALS, CustomEvent,
      nextTick: () => Promise.resolve(), onMounted() {}, onBeforeUnmount() {},
      requestAnimationFrame: fn => fn(), cancelAnimationFrame() {}, clearTimeout() {},
      setInterval: () => 1, clearInterval() {}, openPage: page => {state.page = page;},
      readProgress: name => ({done: false, step: progress[name] || 0}),
      saveProgress: (name, step) => { progress[name] = step; saved.push([name, step]); },
      markDone: name => { events.push(name); progress[name] = 0; },
      document: { getElementById() {}, querySelector() {} },
      window: {innerWidth: 320, innerHeight: 480, dispatchEvent: event => events.push(event.type)}
    });
    const start = () => ui.onRequest({detail: {variant}});
    const advance = () => {
      for (let i = 1; i < TUTORIALS[variant].length; i++) {
        if (ui.step.value.kind === "action") assert.equal(ui.okLabel.value, "跳过这步");
        ui.next();
      }
      assert.equal(ui.okLabel.value, "退出教程");
    };
    start();
    advance();
    ui.restart();
    assert.equal(ui.index.value, 0);
    assert.equal(ui.open.value, true);
    advance();
    ui.next();
    assert.equal(ui.open.value, false);
    assert.deepEqual(events, variant === "child" ? [variant, "pointatlas:tutorial-finish"] : [variant]);
    start();
    assert.equal(ui.index.value, 0);
    ui.next();
    assert.equal(ui.index.value, 1);
    let stopped = false;
    ui.onCaptureClick({
      target: {closest: selector => selector === ".topbar-replay"},
      preventDefault() {}, stopPropagation() {stopped = true;}
    });
    assert.equal(stopped, true, "同一击不能重新启动教程");
    assert.equal(ui.open.value, false);
    assert.deepEqual(saved.at(-1), [variant, 1], "退出教程时保存当前步骤");
    start();
    assert.equal(ui.index.value, 1, "默认再次打开从暂停的步骤继续");
    advance();
    ui.onKey({key: "Escape"});
    assert.equal(ui.open.value, false);
    start();
    assert.equal(ui.index.value, 0);
    ui.pause();
    progress[variant] = 999;
    start();
    assert.equal(ui.index.value, TUTORIALS[variant].length - 1, "保存步骤越界时停在末页");
  }
});

test("教程进度单独存储，首次进入与回访都只响应主动打开", () => {
  assert.match(config, /tutorial: 'pointatlas\.tutorial\.v2'/);
  assert.match(lib, /export function readTutorial/);
  assert.match(lib, /export function saveProgress/);
  assert.match(lib, /export function markDone/);
  assert.match(lib, /export function requestTutorial/);
  assert.doesNotMatch(overlay, /state\.booted|start\('child'|stopBootWatch/);
  assert.match(overlay, /onRequest\(event\)[\s\S]*?start\(v\)/);
  assert.match(overlay, /import \{ readProgress, saveProgress, markDone \} from '\.\.\/lib\/onboarding\.js'/);
  assert.match(overlay, /index\.value = Math\.min\(readProgress\(variant\.value\)\.step \|\| 0, Math\.max\(0, steps\.value\.length - 1\)\)/);
  assert.match(overlay, /function pause\(\) \{[\s\S]*?saveProgress\(variant\.value, index\.value\)/);
  assert.match(lib, /export function requestTutorial\(variant, \{ restart = false \} = \{\}\)/);
  assert.match(lib, /if \(restart\) resetTutorial\(variant\)/);
  assert.match(overlay, /closest\?\.\('\.topbar'\)[\s\S]*?pause\(\)[\s\S]*?return/);
});

test("家长版教程只从设置进入，设置里两套都能重看且从第一步开始", () => {
  assert.match(settings, /import \{ requestTutorial, resetTutorial \} from '\.\.\/lib\/onboarding\.js'/);
  assert.match(settings, /function watch\(variant\) \{\s*state\.settings = false\s*resetTutorial\(variant\)\s*requestTutorial\(variant\)\s*\}/);
  assert.match(settings, /watch\('child'\)/);
  assert.match(settings, /watch\('parent'\)/);
  assert.match(overlay, /pointatlas:tutorial-start/);
  assert.match(settings, /data-parent-only[\s\S]{0,300}重看儿童版/);
});

test("减少动效时只留透明度过渡", () => {
  assert.match(homeCss, /@media \(prefers-reduced-motion: reduce\)[\s\S]*?\.onb-hole, \.onb-bubble \{ transition: opacity 200ms ease; \}/);
});

test("默认打开保留进度续看，显式重看或看完才回到第一步，两套进度互不覆盖", async t => {
  const tutorial = await import("../../pointatlas-home/src/lib/onboarding.js");
  const store = new Map();
  const events = [];
  const win = global.window;
  t.after(() => { if (win === undefined) delete global.window; else global.window = win; });
  global.window = {
    localStorage: { getItem: k => store.get(k), setItem: (k, v) => store.set(k, v) },
    dispatchEvent: e => events.push([e.type, e.detail.variant])
  };
  tutorial.saveProgress("child", 10);
  tutorial.saveProgress("parent", 3);
  tutorial.requestTutorial("child");
  assert.deepEqual(tutorial.readProgress("child"), { done: false, step: 10 });
  assert.deepEqual(tutorial.readProgress("parent"), { done: false, step: 3 });
  tutorial.saveProgress("child", 4);
  tutorial.requestTutorial("child");
  assert.deepEqual(tutorial.readProgress("child"), { done: false, step: 4 });
  tutorial.requestTutorial("child", { restart: true });
  assert.deepEqual(tutorial.readProgress("child"), { done: false, step: 0 });
  assert.deepEqual(tutorial.readProgress("parent"), { done: false, step: 3 });
  tutorial.markDone("parent");
  assert.deepEqual(tutorial.readProgress("parent"), { done: true, step: 0 });
  assert.deepEqual(events, [
    ["pointatlas:tutorial-start", "child"],
    ["pointatlas:tutorial-start", "child"],
    ["pointatlas:tutorial-start", "child"]
  ]);
});

test("地图空提交的消息可脱离探索页锚点，悄悄话仍只在看山旁边显示", () => {
  const stack = read("pointatlas-home/src/components/MessageStack.vue");
  const side = read("pointatlas-home/src/components/TreasureSidePanel.vue");
  assert.match(side, /if \(!q && !chosenScene\)\s*{\s*toast\([\s\S]*?\)\s*return/);
  assert.match(stack, /v-if="anchored \|\| state.messages.length"/);
  assert.match(stack, /role="status"/);
  assert.match(stack, /v-if="anchored && whisperOpen && whisper"/);
  assert.match(homeCss, /\.msg-stack\.is-floating\s*\{[\s\S]*?--topbar-h/);
});
