const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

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

test("家长门禁需要连续按住三秒，再解一道方程", () => {
  assert.match(gate, /const HOLD_MS = 3000/);
  assert.match(gate, /step\.value = 'quiz'/);
  assert.match(gate, /emit\('unlock'\)/);
  assert.match(gate, /emit\('cancel'\)/);
  assert.match(app, /<ParentGate v-if="state\.parentGate"/);
  assert.match(app, /:data-user-mode="state\.userMode"/);
  assert.match(gate, /repeat\(2, minmax\(0, 1fr\)\)/);
  assert.doesNotMatch(gate, /quiz\.answer|data-(?:correct|answer)|一道加法/);
});

const setup = text => text.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .+$/gm, "");
const ref = value => ({value});
const computed = read => ({get value() { return read(); }});

test("两个入口的随机方程都有四个不同选项，且只有一个整数解", () => {
  const standalone = exploreJs.match(/function makeSoloQuiz\(previous\) \{[\s\S]+?\n    \}/)[0];
  for (const name of ["makeQuiz", "makeSoloQuiz"]) {
    const code = name === "makeQuiz" ? gate.match(/function makeQuiz\(previous\) \{[\s\S]+?\n\}/)[0] : standalone;
    const math = Object.create(Math);
    const generate = vm.runInNewContext(code + "\n" + name, {Math: math});
    let previous;
    for (let i = 0; i < 300; i++) {
      math.random = i < 2 ? () => 0 : Math.random;
      const q = generate(previous);
      assert.notEqual(q.b, previous?.b);
      assert.equal(new Set(q.options).size, 4);
      assert.notEqual(q.a, q.c);
      const solution = (q.d - q.b) / (q.a - q.c);
      assert.ok(Number.isInteger(solution));
      assert.equal(q.options.filter(n => n === solution).length, 1);
      assert.equal("answer" in q, false);
      previous = q;
    }
  }
});

test("提前松手清零，答错更换题面，取消不解锁，答对只放行一次", () => {
  const events = [];
  let escape;
  const open = () => vm.runInNewContext(setup(gate) + "\n;({step, quiz, hint, progress, startHold, stopHold, tick, choose})", {
    ref, computed, defineEmits: () => name => events.push(name), useEscape: fn => { escape = fn; },
    onMounted() {}, onBeforeUnmount() {}, performance: {now: () => 0},
    requestAnimationFrame: () => 1, cancelAnimationFrame() {}
  });
  const solve = q => (q.d - q.b) / (q.a - q.c);
  let active = open();
  active.choose(solve(active.quiz.value));
  active.startHold();
  active.tick(2999);
  active.stopHold();
  assert.equal(active.progress.value, 0);
  assert.equal(active.step.value, "hold");
  escape();
  assert.deepEqual(events, ["cancel"]);
  active = open();
  active.startHold();
  active.tick(3000);
  assert.equal(active.step.value, "quiz");
  const old = active.quiz.value;
  active.choose(old.options.find(n => n !== solve(old)));
  assert.notEqual(active.quiz.value.b, old.b);
  assert.match(active.hint.value, /已换/);
  assert.deepEqual(events, ["cancel"]);
  active.choose(solve(active.quiz.value));
  active.choose(solve(active.quiz.value));
  assert.deepEqual(events, ["cancel", "unlock"]);
});

function openModeOverlay(fetch, reduced = false) {
  const component = read("pointatlas-home/src/components/ModeSwitchOverlay.vue");
  const events = [], timers = new Map();
  let id = 0;
  const overlay = vm.runInNewContext(setup(component) + "\n;({checks, steps, phase, finish, source, reducedMotion})", {
    ref, computed, FormData, AbortController, fetch, defineProps: () => ({visible: true, target: "parent"}),
    defineEmits: () => name => events.push(name), onBeforeUnmount() {}, nextTick: fn => fn(),
    window: {matchMedia: () => ({matches: reduced})}, watch: (read, fn) => fn(read()),
    setTimeout(fn, ms) { timers.set(++id, {fn, ms}); return id; },
    clearTimeout(i) { timers.delete(i); }
  });
  const advance = ms => {
    for (const [i, timer] of timers) {
      if (timer.ms <= ms) { timers.delete(i); timer.fn(); }
    }
  };
  return {overlay, events, advance};
}

test("四步说明依次高亮，按两次实际判定展示结果，到时只切换一次", async () => {
  const tested = [];
  const {overlay, events, advance} = openModeOverlay(async (url, request) => {
    if (url === "/api/safety/rules") {
      return {ok: true, json: async () => ({categories: [{}, {}, {}], age_range: [6, 11]})};
    }
    tested.push([url, request.method, request.body.get("text"), request.body.get("stage"), request.body.get("age")]);
    return {ok: true, json: async () => ({action: "privacy", hits: [{term: "不可显示"}]})};
  });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(overlay.steps.value.length, 4);
  assert.match(overlay.steps.value[0].note, /3 类/);
  assert.match(overlay.steps.value[1].note, /6–11/);
  assert.deepEqual(tested, [
    ["/api/safety/check", "POST", "大灰狼把小羊吃掉了", "output", "8"],
    ["/api/safety/check", "POST", "今天在公园看到一只小猫", "output", "8"]
  ]);
  assert.ok(overlay.checks.value.every(item => item.action === "privacy" && item.source === "real"));
  assert.doesNotMatch(JSON.stringify(overlay.checks.value), /不可显示/);
  for (let i = 0; i < 4; i++) {
    advance(i * 1400);
    assert.equal(overlay.phase.value, i);
    assert.deepEqual(events, []);
  }
  advance(5600);
  overlay.finish();
  assert.deepEqual(events, ["done"]);
});

test("减少动态效果时展示四步静态摘要，单条判定失败只标记该条为示意", async () => {
  const {overlay, events, advance} = openModeOverlay(async (_url, request) => {
    if (request.body?.get("text").includes("小猫")) return {ok: true, json: async () => ({action: "pass"})};
    throw new TypeError("offline");
  }, true);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(overlay.reducedMotion.value, true);
  assert.equal(overlay.source.value, "demo");
  assert.equal(overlay.checks.value[0].source, "demo");
  assert.equal(overlay.checks.value[1].source, "real");
  advance(3000);
  assert.equal(overlay.phase.value, 0);
  advance(3200);
  assert.deepEqual(events, ["done"]);
});

test("跳过切换立即取消请求，过期结果不改写界面", async () => {
  const requests = [];
  const {overlay, events, advance} = openModeOverlay((_url, {signal}) =>
    new Promise(resolve => requests.push({resolve, signal})));
  overlay.finish();
  for (const {resolve, signal} of requests) {
    assert.ok(signal.aborted);
    resolve({ok: true, json: async () => ({action: "pass"})});
  }
  await new Promise(resolve => setImmediate(resolve));
  advance(10000);
  assert.deepEqual(events, ["done"]);
  assert.ok(overlay.checks.value.every(row => row.source === "loading"));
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
