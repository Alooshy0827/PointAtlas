const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const vue = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components/ExploreStage.vue"), "utf8");
const script = vue.split("<script setup>")[1].split("</script>")[0].replace(/^import .*$/gm, "");
const noop = () => {};

function tab(query, type = "navigate") {
  const location = new URL("https://pointatlas.test/home/?" + query + "#照片");
  const history = {
    state: {navigation: {from: "journal", index: 3}},
    replaceState(state, title, href) {
      this.state = structuredClone(state);
      location.href = new URL(href, location.href).href;
    }
  };
  const performance = {getEntriesByType: kind => kind === "navigation" ? [{type}] : []};
  return Object.assign(new EventTarget(), {location, history, performance});
}

// 刷新时只复用地址和历史记录。每次创建独立的组件实例，走真实挂载回调和儿童提醒。
async function load(window, inspect, checkStartup = async () => "ok", {mode = "child", loadError = false, fetch} = {}) {
  let mount, unmount;
  const actions = [];
  const document = {
    hidden: false, addEventListener: noop, removeEventListener: noop,
    createElement: () => ({remove: noop}), importNode: node => node,
    head: {appendChild(node) {
      const client = node.pointAtlasClient;
      if (!client) return;
      client.showStart(true);
      client.controls.startExample = () => actions.push("offline");
      client.controls.openCamera = () => {
        actions.push("camera");
        return client.beforeCamera();
      };
      node.onload();
    }}
  };
  const ref = value => ({value});
  const ui = vm.runInNewContext(script + "\n;({host, status, state, demo, showStart, safety, serviceIssue, inspectServices, openOffline, checking, answerSafety, cameraUnavailable, cameraIssue})", {
    window, history: window.history, location: window.location, document, navigator: {}, defineExpose: noop,
    checkStartup, AbortController, watchHealth: () => ({stop: noop, schedule: noop}),
    moderationReady: data => data?.moderation === "ready", publishHealth: noop,
    URL, URLSearchParams, setTimeout, clearTimeout, ref, shallowRef: ref, watch: noop,
    onMounted: fn => {mount = fn;}, onBeforeUnmount: fn => {unmount = fn;},
    state: {page: "explore", userMode: mode, moderation: "ready", parentGate: false, parentGateHelp: ""},
    DOMParser: class {parseFromString() {return {getElementById: () => ({})};}},
    fetch: fetch || (async () => ({ok: !loadError, text: async () => ""})),
    EXPLORE_HTML_URL: "/explore-page", EXPLORE_ASSET_BASE: "/assets/", scopeCss: noop,
    getInspirations: noop, getSession: noop, invalidateSession: noop,
    applyUserMode: noop, applySpeechPref: noop, toast: assert.fail
  });
  ui.host.value = {appendChild: noop};
  await mount();
  assert.equal(ui.status.value, loadError ? "failed" : "ready");
  if (inspect) await inspect(ui, actions);
  const view = {actions, sample: ui.demo.value && ui.showStart.value, safety: ui.safety.value};
  unmount();
  return view;
}

test("新版首页只在旧服务缺少探索地址时回退一次，并禁止跟随首页跳转", async () => {
  for (const status of [200, 404, 500]) {
    const templates = [];
    await load(tab(""), null, undefined, {
      loadError: status === 500,
      fetch: async (url, options) => {
        if (url === "/" || url === "/explore-page") templates.push(url);
        if (url === "/") assert.equal(options.redirect, "error");
        const code = url === "/explore-page" ? status : 200;
        return {status: code, ok: code === 200, text: async () => ""};
      }
    });
    assert.deepEqual(templates, status === 404 ? ["/explore-page", "/"] : ["/explore-page"]);
  }
});

const report = (win, kind) => win.dispatchEvent(new CustomEvent("pointatlas:service-issue", {detail: {kind}}));
const dismiss = state => {state.parentGate = false; state.parentGateHelp = "";};

test("仅识图或检索异常不阻塞儿童安全提醒，不自动切模式或打开示例", async () => {
  let checks = 0;
  const win = tab("");
  await load(win, async (ui, actions) => {
    assert.equal(checks, 1);
    assert.equal(ui.serviceIssue.value, "both");
    assert.deepEqual(actions, ["camera"]);
    assert.equal(ui.state.parentGate, false);
    assert.equal(ui.state.parentGateHelp, "");
    assert.equal(ui.state.userMode, "child");
    dismiss(ui.state);
    report(win, "vision");
    report(win, "zhihu");
    assert.equal(ui.state.parentGate, false);
    await ui.openOffline();
    assert.equal(ui.safety.value, false);
    assert.deepEqual(actions, ["camera", "offline"]);
    await ui.inspectServices();
    assert.equal(ui.serviceIssue.value, "");
    assert.equal(checks, 2);
    assert.deepEqual(actions, ["camera", "offline"]);
  }, async () => ++checks === 1 ? "both" : "ok");
});

test("已打开的探索舞台按故障类型提醒家长，相机拒绝和重复失败不会连弹", async () => {
  const win = tab("view=sample");
  let state;
  await load(win, async ui => {
    state = ui.state;
    report(win, "unknown raw server details");
    assert.equal(state.parentGate, false);
    report(win, "vision");
    assert.equal(state.parentGate, false);
    assert.equal(state.parentGateHelp, "");
    dismiss(state);
    report(win, "vision");
    assert.equal(state.parentGate, false);
    ui.cameraUnavailable("NotAllowedError");
    assert.equal(state.parentGate, true);
    assert.match(state.parentGateHelp, /摄像头/);
    dismiss(state);
    ui.cameraUnavailable("NotReadableError");
    assert.equal(state.parentGate, false);
    assert.equal(state.userMode, "child");
  });
  report(win, "zhihu");
  assert.equal(state.parentGate, false);
});

test("舞台加载失败时，儿童收到家长确认，家长仍使用原加载页", async () => {
  for (const mode of ["child", "parent"]) {
    await load(tab(""), (ui, actions) => {
      assert.equal(ui.state.parentGate, mode === "child");
      assert.equal(ui.state.userMode, mode);
      assert.deepEqual(actions, []);
    }, async () => "ok", {mode, loadError: true});
  }
});

test("家长看到自检和相机提示，舞台事件不会再打开门禁或替家长选示例", async () => {
  const win = tab("view=sample");
  await load(win, (ui, actions) => {
    report(win, "zhihu");
    ui.cameraUnavailable("NotAllowedError");
    assert.equal(ui.state.parentGate, false);
    assert.equal(ui.serviceIssue.value, "uncertain");
    assert.match(ui.cameraIssue.value, /权限/);
    assert.deepEqual(actions, []);
  }, async () => "uncertain", {mode: "parent"});
});

test("故障示例图和服务说明只在家长模式显示，正常相机导航保留主动看图", () => {
  const read = file => fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components/" + file + ".vue"), "utf8");
  const camera = read("CameraStart"), point = read("PointStart");
  for (const notice of (camera + point).matchAll(/<StartupNotice [^>]+/g)) {
    assert.match(notice[0], /state\.userMode === 'parent'/);
  }
  assert.match(vue, /v-if="\(status === 'failed' \|\| slow\) && state\.userMode === 'parent'"/);
  assert.match(point, /v-else-if="cameraIssue" role="status"/);
  assert.match(point, /v-if="cameraIssue && canPlay .*class="ps-demo"/s);
  assert.match(camera, /@click="emit\(issue && canPlay \? 'example' : 'samples'\)">先看示例图/);
  assert.doesNotMatch(camera, /v-if="[^"]*!issue"[^>]*>先看示例图/);
  assert.match(camera, /@click="emit\('samples'\); album\(\)">选照片/);
  assert.match(camera, /class="cs-nav"[\s\S]*?aria-label="探索"/);
  assert.match(camera, /class="cs-nav"[\s\S]*?v-if="state\.userMode === 'parent'"[\s\S]*?aria-label="看示例图"/);
  assert.match(read("ParentGate"), /请家长来帮忙/);
});

test("慢自检不会推迟儿童提醒或重复请求，离开时取消", async () => {
  let checks = 0, signal;
  await load(tab(""), async (ui, actions) => {
    assert.equal(ui.safety.value, true);
    assert.equal(ui.checking.value, true);
    await ui.inspectServices();
    assert.equal(checks, 1);
    assert.deepEqual(actions, ["camera"]);
  }, s => {
    signal = s;
    checks++;
    return new Promise(resolve => s.addEventListener("abort", () => resolve("")));
  });
  assert.equal(signal.aborted, true);
});

for (const view of ["sample", "offline"]) {
  test("view=" + view + " 只打开一次，刷新回到相机的儿童安全提醒", async () => {
    const win = tab("tag=天台&view=" + view + "&tag=a%2Bb&empty=");
    const state = structuredClone(win.history.state);
    const hash = win.location.hash;
    const first = await load(win);
    assert.equal(first.safety, false);
    assert.deepEqual(first.actions, view === "offline" ? ["offline"] : []);
    if (view === "sample") assert.equal(first.sample, true);
    assert.equal(win.location.pathname, "/home/");
    assert.deepEqual([...win.location.searchParams], [["tag", "天台"], ["tag", "a+b"], ["empty", ""]]);
    assert.equal(win.location.hash, hash);
    assert.deepEqual(win.history.state, state);
    win.performance.getEntriesByType = () => [{type: "reload"}];
    const refreshed = await load(win);
    assert.deepEqual(refreshed.actions, ["camera"]);
    assert.equal(refreshed.safety, true);
    assert.equal(refreshed.sample, false);
  });

  test("在旧地址上直接刷新 view=" + view + " 时清理地址并先显示儿童提醒", async () => {
    const win = tab("view=" + view, "reload");
    const expected = new URL(win.location.href);
    expected.search = "";
    const before = structuredClone(win.history.state);
    const result = await load(win);
    assert.deepEqual(result, {actions: ["camera"], sample: false, safety: true});
    assert.equal(win.location.href, expected.href);
    assert.deepEqual(win.history.state, before);
  });
}

test("其他 view 与已有的弹层参数完整保留，不触发示例或抢开相机", async () => {
  const win = tab("view=other&overlay=settings");
  const href = win.location.href;
  const result = await load(win);
  assert.deepEqual(result, {actions: [], sample: false, safety: false});
  assert.equal(win.location.href, href);
});
