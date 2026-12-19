const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

// 沿用探索页的 DOM、可控响应与真实脚本加载逻辑，不重复注册其测试。
const filename = path.join(__dirname, "explore.test.cjs");
const harness = vm.compileFunction(
  fs.readFileSync(filename, "utf8") + "\nreturn {openDemo, flush, photo, deferred, jsonResponse, createElementStub};",
  ["require", "__dirname"], {filename}
);
const {openDemo, flush, photo, deferred, jsonResponse, createElementStub} = harness(
  id => id === "node:test" ? () => {} : require(id), __dirname
);

async function openStart(globals = {}, createElement = createElementStub) {
  const controls = {};
  const visible = [];
  const previews = [];
  const homeClient = {
    controls,
    showStart(value, stream) { visible.push(value); previews.push(stream); },
    getSession: async () => ({token: "private-test-session"}),
    getInspirations: async () => ({items: []})
  };
  return {homeClient, controls, visible, previews, ...await openDemo({upload: false, homeClient, globals, createElement, hotspots: () => ({hotspots: []})})};
}

const bounds = {left: 100, top: 50, width: 400, height: 200};
const fallback = {x: 0.37, y: 0.68};

async function openIssueStage() {
  const issues = [];
  const listeners = new Map();
  const window = {
    addEventListener(type, fn) { listeners.set(type, fn); },
    dispatchEvent(event) {
      if (event.type === "pointatlas:service-issue") issues.push({...event.detail});
      listeners.get(event.type)?.(event);
    }
  };
  const stage = await openStart({
    window, CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } }
  });
  function switchMode(mode) {
    window.dispatchEvent({type: "pointatlas:mode-changed", detail: {mode}});
  }
  return {...stage, issues, switchMode};
}

test("儿童仅在识图或检索功能异常时请家长帮忙，事件不含图片、技术原因或问题", async () => {
  const {homeClient, controls, get, points, issues, switchMode} = await openIssueStage();
  homeClient.openOffline = () => assert.fail("儿童不能经故障入口打开示例");
  for (const [result, kind] of [
    [{status: "unclear", photo_quality: "dark", text: "光线太暗。"}, null],
    [{status: "no_match", detail: "茶杯", text: "没有匹配的原文。"}, null],
    [{status: "unclear", vision_unavailable: true, text: "请填名。"}, "vision"],
    [{status: "unavailable", text: "这次识别等得有点久。请再试一次。"}, null],
    [{status: "unavailable", detail: "茶杯", text: "我认出了「茶杯」，但讲解还没准备好。"}, null],
    [{status: "unavailable", detail: "茶杯", text: "我暂时连不上知乎。"}, "zhihu"],
    [{status: "unavailable", search_access_unavailable: true, detail: "茶杯", text: "fixture-private"}, "zhihu"]
  ]) {
    const pending = controls.pointSample("sample-coffee.png", fallback);
    await flush();
    points.at(-1).resolve(result);
    await pending;
    assert.deepEqual(issues.splice(0), kind ? [{kind}] : []);
    assert.equal(get("demo-video").hidden, true, "儿童不挂载家长演示入口");
    assert.equal(get("offline-discovery").hidden, true);
    assert.equal(get("offline-hint").hidden, true);
    get("offline-discovery").fire("click");
    assert.doesNotMatch(get("reply-heading").textContent + get("reply").textContent, /示例|授权|fixture-private/);
  }
  switchMode("parent");
  assert.equal(get("offline-discovery").hidden, false);
  assert.match(get("reply").textContent, /知乎搜索授权/);
  assert.equal(get("offline-hint").hidden, false, "授权异常仍保留示例说明");
  switchMode("child");
  assert.equal(get("offline-discovery").hidden, true);
  assert.doesNotMatch(get("reply-heading").textContent + get("reply").textContent, /示例|授权/);
  assert.deepEqual(issues, []);
});

test("儿童改名未识别时保留文字输入，不触发识图故障", async () => {
  const {controls, get, points, issues} = await openIssueStage();
  const first = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  points[0].resolve({status: "no_match", detail: "茶杯"});
  await first;
  get("question").value = "666";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[1].body.rename, true);
  points[1].resolve({status: "unclear", text: "换个名称试试。"});
  await flush();
  assert.deepEqual(issues, []);
  assert.equal(get("question").disabled, false);
  assert.equal(get("offline-discovery").hidden, true);
});

test("确认细节只展示有效候选词，选择时沿用照片和触点，下一轮不重复提交", async () => {
  const {controls, get, points, issues} = await openIssueStage();
  const result = controls.pointSample("sample-ticket.png", fallback);
  await flush();
  points[0].resolve({status: "clarify", options: ["小孔", "", null, "数字", "小孔"], text: "指的是哪儿？"});
  await result;
  const box = get("confirm-targets");
  assert.equal(box.hidden, false);
  assert.deepEqual(Array.from(box.children, button => button.textContent), ["小孔", "数字"]);
  const old = box.children[1];
  old.fire("click");
  await flush();
  assert.equal(points.length, 2);
  assert.equal(points[1].body.question, "数字");
  for (const key of ["version", "x", "y"]) assert.equal(points[1].body[key], points[0].body[key]);
  assert.ok(!points[1].body.rename);
  points[1].resolve({status: "ok", mode: "science", detail: "数字", text: "车票上的数字。"});
  await flush();
  old.fire("click");
  await flush();
  assert.equal(box.hidden, true);
  assert.equal(points.length, 2);
  assert.deepEqual(issues, []);
});

test("上传限流或超时支持原图重试，家长可看演示，限流提示遵守 Retry-After", async () => {
  const {controls, get, homeClient, issues, switchMode} = await openIssueStage();
  for (const status of [429, 408, 504, 422]) {
    homeClient.getSession = async () => { throw Object.assign(new Error("fixture-only"), {status, retryAfter: "3"}); };
    await controls.pointSample("sample-coffee.png", fallback);
    assert.equal(get("demo-video").hidden, true);
    switchMode("parent");
    assert.equal(get("demo-video").hidden, false);
    assert.match(get("demo-video").href, /demo\/pointatlas\.mp4$/);
    switchMode("child");
    assert.equal(get("demo-video").hidden, true);
    if (status === 429) assert.match(get("reply").textContent, /3 秒/);
    if (status !== 422) assert.doesNotMatch(get("reply").textContent, /fixture-only/);
    assert.deepEqual(issues, []);
  }
});

test("儿童准备照片时区分服务故障与失效点位、格式错误、暂时限流", async () => {
  const {homeClient, controls, issues} = await openIssueStage();
  for (const status of [409, 422, 429, 503]) {
    homeClient.getSession = async () => { throw Object.assign(new Error("fixture-private"), {status}); };
    await controls.pointSample("sample-coffee.png", fallback);
    assert.deepEqual(issues.splice(0), status === 503 ? [{kind: "unreachable"}] : []);
  }
});

test("儿童切图后忽略旧网络错误，当前点选连接中断才请家长帮忙", async () => {
  const {controls, get, points, issues, clickPoint} = await openIssueStage();
  const pending = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  controls.choose(photo("new.png"));
  await flush();
  points[0].fail();
  await pending;
  assert.deepEqual(issues, []);
  clickPoint(80, 20);
  await flush();
  points[1].fail();
  await flush();
  assert.deepEqual(issues, [{kind: "unreachable"}]);
  assert.equal(get("retry").hidden, false);
  assert.equal(get("offline-discovery").hidden, true);
});

test("家长在识图或搜索服务异常时可选离线示例，退出保留原照片与重试，成功后撤掉入口", async () => {
  const {homeClient, controls, get, uploads, points, issues, switchMode} = await openIssueStage();
  switchMode("parent");
  let opened = 0;
  homeClient.openOffline = () => { controls.pauseCamera(); opened++; };
  const pending = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  assert.equal(get("offline-discovery").hidden, true);
  points[0].resolve({status: "unclear", vision_unavailable: true, text: "暂时不能识图。"});
  await pending;
  assert.equal(get("guide-actions").hidden, false);
  assert.equal(get("offline-discovery").hidden, false);
  assert.equal(get("offline-hint").hidden, true, "命名卡不再额外展示多行示例说明");
  get("offline-discovery").fire("click");
  assert.equal(opened, 1);
  assert.equal(points.length, 1);
  get("question").value = "茶杯";
  get("question-form").fire("submit");
  await flush();
  points[1].resolve({status: "unavailable", search_access_unavailable: true, detail: "茶杯", text: "知乎搜索暂时无法使用。"});
  await flush();
  assert.match(get("reply").textContent, /知乎搜索授权/);
  assert.equal(get("offline-discovery").hidden, false);
  get("offline-discovery").fire("click");
  assert.equal(opened, 2);
  assert.equal(points.length, 2);
  get("retry").fire("click");
  await flush();
  assert.equal(points[2].body.question, "茶杯");
  assert.equal(get("offline-discovery").hidden, true);
  points[2].resolve({status: "ok", detail: "茶杯", text: "这是茶杯。"});
  await flush();
  assert.equal(get("offline-hint").hidden, true);
  assert.equal(get("offline-discovery").hidden, true);
  assert.deepEqual(uploads, [1]);
  assert.deepEqual(issues, []);
});

test("完整示例经过原会话上传、对话和追问，退出只恢复原图和草稿", async () => {
  const {homeClient, controls, get, points, uploads, requests, clickPoint} = await openStart();
  let entry;
  homeClient.openExampleJournal = value => { entry = value; };
  const first = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  points[0].resolve({status: "unclear", vision_unavailable: true, text: "暂时不能识图。"});
  await first;
  get("question").value = "我的茶杯";
  await controls.startExample();
  await flush();
  assert.ok(requests.some(url => url.endsWith("/image?example=eaves")));
  assert.ok(requests.some(url => url.endsWith("/hotspots")));
  assert.equal(get("exit-example").hidden, false);
  clickPoint(155, 54);
  await flush();
  const result = {example: "eaves", status: "ok", mode: "science", detail: "屋脊兽", text: "这是脊兽。",
    followups: ["它有什么用？"], sources: [{example: "eaves", author: "筑思想", title: "标题", excerpt: "资料。", url: ""}]};
  points[1].resolve(result);
  await flush();
  get("options").children[0].fire("click");
  await flush();
  assert.equal(points[2].body.question, "它有什么用？");
  assert.equal(points[2].body.version, points[1].body.version);
  points[2].resolve({...result, text: "保护木栓和铁钉。"});
  await flush();
  assert.equal(get("example-journal").hidden, false);
  get("example-journal").fire("click");
  assert.equal(entry.question, "它有什么用？");
  assert.equal(entry.summary, "保护木栓和铁钉。");
  get("exit-example").fire("click");
  await flush();
  assert.equal(get("exit-example").hidden, true);
  assert.equal(get("question").value, "我的茶杯");
  assert.equal(get("file-name").textContent, "sample-coffee.png");
  assert.deepEqual(uploads, [1, 2]);
});

test("首页按照片边界裁定越界点，键盘激活采用当前示例的推荐位置", async () => {
  const {samplePoint} = await import("../../pointatlas-home/src/lib/sample-point.js");
  assert.deepEqual(samplePoint({detail: 1, clientX: 90, clientY: 300}, bounds, fallback), {x: 0, y: 1});
  assert.deepEqual(samplePoint({detail: 1, clientX: 510, clientY: 20}, bounds, fallback), {x: 1, y: 0});
  assert.deepEqual(samplePoint({detail: 0, clientX: 0, clientY: 0}, bounds, fallback), fallback);
});

test("竖屏铺满横向视频，点预览左右边缘对应原帧中间可见部分", async () => {
  const {cameraPoint} = await import("../../pointatlas-home/src/lib/sample-point.js");
  const portrait = {left: 40, top: 70, width: 300, height: 600};
  const point = clientX => cameraPoint({detail: 1, clientX, clientY: 220}, portrait, 1200, 600);
  assert.deepEqual(point(40), {x: 0.375, y: 0.25});
  assert.deepEqual(point(340), {x: 0.625, y: 0.25});
});

test("横屏铺满竖向视频还原上下裁切，键盘点中心，未解码时不发点", async () => {
  const {cameraPoint} = await import("../../pointatlas-home/src/lib/sample-point.js");
  const event = {detail: 1, clientX: 400, clientY: 50};
  assert.deepEqual(cameraPoint(event, bounds, 400, 800), {x: 0.75, y: 0.375});
  assert.deepEqual(cameraPoint({...event, clientY: 250}, bounds, 400, 800), {x: 0.75, y: 0.625});
  assert.deepEqual(cameraPoint({detail: 0}, bounds, 400, 800), {x: 0.5, y: 0.5});
  assert.equal(cameraPoint(event, bounds, 0, 0), null);
  assert.equal(cameraPoint(event, {...bounds, width: 0}, 400, 800), null);
});

test("首页不预上传，点击后原样传递真实落点，示例不标记为相机拍摄", async () => {
  const {samplePoint} = await import("../../pointatlas-home/src/lib/sample-point.js");
  const {controls, visible, files, uploads, points} = await openStart();
  assert.equal(visible.at(-1), true);
  assert.deepEqual(uploads, []);
  const position = samplePoint({detail: 1, clientX: 200, clientY: 200}, bounds, fallback);
  const pending = controls.pointSample("sample-eaves.jpg", position);
  await flush();
  assert.deepEqual(uploads, [1]);
  assert.equal(files[0].name, "sample-eaves.jpg");
  assert.equal(visible.at(-1), false);
  assert.equal(points.length, 1);
  const {x, y, version, selection, interaction, live_capture} = points[0].body;
  assert.deepEqual({x, y, version, selection}, {x: 0.25, y: 0.75, version: 1, selection: 1});
  assert.equal(interaction, "direct");
  assert.equal(live_capture, undefined);
  points[0].resolve({status: "no_match", text: "换一个细节看看。"});
  await pending;
});

test("示例还在下载时拖入自己的图片，迟到的示例不会覆盖新图或自动发点", async () => {
  const download = deferred();
  const files = [];
  const points = [];
  const {controls} = await openStart({fetch: async (url, options) => {
    if (url === "/assets/sample-eaves.jpg") return download.promise;
    if (url.endsWith("/image")) {
      files.push(options.body.get("file").name);
      return jsonResponse({version: Number(options.body.get("version")), width: 200, height: 100});
    }
    if (url.endsWith("/point")) points.push(JSON.parse(options.body));
    return jsonResponse({});
  }});
  const pending = controls.pointSample("sample-eaves.jpg", fallback);
  controls.choose(photo("new.png"));
  await flush();
  download.resolve({ok: true, blob: async () => photo()});
  await pending;
  assert.deepEqual(files, ["new.png"]);
  assert.deepEqual(points, []);
});

test("示例点选中途换图会中止旧请求，迟到的回答不干扰新图首次点选", async () => {
  const {controls, points, get, uploads, clickPoint} = await openStart();
  const pending = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  controls.choose(photo("new.png"));
  await flush();
  assert.equal(points[0].signal.aborted, true);
  points[0].resolve({status: "ok", detail: "旧咖啡杯", text: "这是旧照片。"});
  await pending;
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(get("marker").hidden, true);
  assert.equal(get("reply-label").textContent, "准备好了");
  clickPoint(80, 20);
  await flush();
  assert.equal(points.length, 2);
  const {x, y, version, selection} = points[1].body;
  assert.deepEqual({x, y, version, selection}, {x: 0.4, y: 0.2, version: 2, selection: 1});
  points[1].resolve({status: "no_match", text: "换一个细节看看。"});
  await flush();
});

async function openCameraStart(permission) {
  const calls = [];
  const frames = [];
  let stopped = false;
  const makeStream = () => ({getTracks: () => [{stop() { stopped = true; }}]});
  const stream = makeStream();
  const navigator = {mediaDevices: {getUserMedia: async constraints => {
    calls.push(constraints);
    if (permission) await permission;
    return calls.length === 1 ? stream : makeStream();
  }}};
  const start = await openStart({navigator, File}, tag => {
    const node = createElementStub(tag);
    if (tag === "canvas") {
      node.getContext = () => ({drawImage(source) { frames.push(source); }});
      node.toBlob = (done, type) => done(new Blob(["frame"], {type}));
    }
    return node;
  });
  Object.assign(start.get("cam"), {videoWidth: 200, videoHeight: 100});
  return {...start, calls, frames, stream, stopped: () => stopped};
}

// 接入 ExploreStage 的真实提醒逻辑，只模拟 Vue 生命周期与视频设备。
async function openChildCamera(permission) {
  const start = await openCameraStart(permission);
  const vue = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components/ExploreStage.vue"), "utf8");
  const script = vue.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const ref = value => ({value});
  const state = {userMode: "child", page: "explore", moderation: "ready"};
  const watchers = [];
  function navigate(page) {
    const old = watchers.map(([read]) => read());
    state.page = page;
    watchers.forEach(([read, update], i) => { if (read() !== old[i]) update(read()); });
  }
  const document = {
    hidden: false, createElement: createElementStub,
    head: {appendChild(el) {
      const client = el.pointAtlasClient;
      Object.assign(client.controls, start.controls);
      start.homeClient.beforeCamera = client.beforeCamera;
      const observe = start.homeClient.showStart;
      start.homeClient.showStart = (...args) => { observe(...args); client.showStart(...args); };
      client.showStart(start.visible.at(-1), start.previews.at(-1));
      el.onload();
    }}
  };
  const gate = vm.runInNewContext(script + "\n;({loadScript, answerSafety, safety, samples, cameraStream, visibility})", {
    state, document, AbortController, ref, shallowRef: ref, defineExpose(api) { state.stage = api; }, watch(read, update) { watchers.push([read, update]); },
    onMounted() {}, onBeforeUnmount() {},
    getInspirations() {}, getSession() {}, invalidateSession() {}, checkStartup: async () => "ok"
  });
  await gate.loadScript("explore.js");
  return {...start, gate, state, document, navigate};
}

test("安全提醒确认前不调设备，选择示例后迟到的确认也不能开相机", async () => {
  const {controls, calls, gate, previews, frames, uploads, points} = await openChildCamera();
  const pending = controls.openCamera();
  await flush();
  assert.equal(gate.safety.value, true);
  assert.equal(calls.length, 0);
  gate.samples();
  gate.answerSafety(true);
  assert.equal(await pending, false);
  await controls.pointCamera(fallback);
  assert.equal(gate.safety.value, false);
  assert.equal(calls.length, 0);
  assert.equal(previews.some(Boolean), false);
  assert.deepEqual([frames, uploads, points], [[], [], []]);
});

test("儿童首次和再次打开相机分别确认，已获得的设备权限不能跳过第二次提醒", async () => {
  const {controls, calls, gate, visible, previews, uploads} = await openChildCamera();
  for (let index = 0; index < 2; index++) {
    const pending = controls.openCamera();
    await flush();
    assert.equal(gate.safety.value, true);
    assert.equal(calls.length, index);
    gate.answerSafety(true);
    assert.equal(await pending, true);
    assert.equal(calls.length, index + 1);
    assert.equal(calls[index].audio, false);
    assert.equal(visible.at(-1), true);
    assert.ok(previews.at(-1));
    gate.samples();
  }
  assert.deepEqual(uploads, []);
});

test("冻结帧回到实时也要先确认，恢复相机模式复用视频流，不重复上传", async () => {
  const {controls, calls, gate, get, uploads, points, frames, previews, stream, visible} = await openChildCamera();
  const opening = controls.openCamera();
  gate.answerSafety(true);
  await opening;
  const pending = controls.pointCamera(fallback);
  await flush();
  points[0].resolve({status: "no_match", text: "换一个细节看看。"});
  await pending;
  get("resume-live").fire("click");
  await flush();
  assert.equal(gate.safety.value, true);
  assert.equal(get("call")["data-frozen"], "true");
  assert.equal(visible.at(-1), false);
  assert.equal(gate.cameraStream.value, null);
  gate.answerSafety(true);
  await flush();
  assert.equal(get("call")["data-mode"], "camera");
  assert.equal(get("call")["data-frozen"], "false");
  assert.equal(get("photo")["data-show"], "cam");
  assert.equal(visible.at(-1), true);
  assert.equal(previews.at(-1), stream);
  assert.equal(gate.cameraStream.value, stream);
  assert.equal(calls.length, 1);
  assert.equal(frames.length, 1);
  assert.deepEqual(uploads, [1]);
});

test("首页安全提醒未开流时切换标签再回来仍显示，后台不会接受确认或自动开机", async () => {
  const {controls, calls, gate, document} = await openChildCamera();
  const pending = controls.openCamera();
  document.hidden = true;
  gate.visibility();
  gate.answerSafety(true);
  await flush();
  assert.equal(calls.length, 0);
  document.hidden = false;
  gate.visibility();
  gate.answerSafety(true);
  assert.equal(calls.length, 0, "复检返回前不能确认开机");
  await flush();
  assert.equal(gate.safety.value, true);
  assert.equal(calls.length, 0);
  gate.answerSafety(true);
  assert.equal(await pending, true);
  assert.equal(calls.length, 1);
});

test("隐藏或离开探索页时连家长模式也不开相机", async () => {
  const {controls, calls, gate, document, state, navigate} = await openChildCamera();
  state.userMode = "parent";
  document.hidden = true;
  assert.equal(await controls.openCamera(), false);
  document.hidden = false;
  navigate("journal");
  assert.equal(await controls.openCamera(), false);
  assert.equal(calls.length, 0);
  navigate("explore");
  assert.equal(await controls.openCamera(), true);
  assert.equal(gate.safety.value, false);
  assert.equal(calls.length, 1);
});

test("实时预览切后台会停流，回到前台不会自动重新获取视频", async () => {
  const {controls, calls, gate, document, stopped, get, uploads} = await openChildCamera();
  const pending = controls.openCamera();
  gate.answerSafety(true);
  await pending;
  document.hidden = true;
  gate.visibility();
  assert.equal(stopped(), true);
  assert.equal(get("cam").srcObject, null);
  assert.equal(gate.cameraStream.value, null);
  document.hidden = false;
  gate.visibility();
  await flush();
  assert.equal(calls.length, 1);
  assert.deepEqual(uploads, []);
});

test("系统权限还未返回时切到手记，迟到的视频流会立即关闭", async () => {
  const permission = deferred();
  const {controls, calls, gate, navigate, stopped, previews} = await openChildCamera(permission.promise);
  const pending = controls.openCamera();
  gate.answerSafety(true);
  await flush();
  assert.equal(calls.length, 1);
  navigate("journal");
  permission.resolve();
  assert.equal(await pending, false);
  assert.equal(stopped(), true);
  assert.equal(previews.some(Boolean), false);
});

for (const action of ["切到后台", "打开手记"]) {
  test("冻结画面后" + action + "会停流并保留原图和回答，重新开机再次确认", async () => {
    const {controls, calls, gate, document, navigate, stopped, get, points, uploads, stream} = await openChildCamera();
    const opening = controls.openCamera();
    gate.answerSafety(true);
    await opening;
    await controls.pointCamera(fallback);
    await flush();
    points[0].resolve({status: "ok", mode: "story", detail: "咖啡杯", text: "杯沿的故事",
      sources: [{author: "作者", title: "杯沿", url: "https://www.zhihu.com/question/1/answer/2"}]});
    await flush();
    const photoUrl = get("subject").src;
    assert.ok(photoUrl);
    assert.equal(get("source-credit").textContent, "知乎原文 · 作者");
    if (action === "切到后台") {
      document.hidden = true;
      gate.visibility();
      document.hidden = false;
      gate.visibility();
    } else {
      navigate("journal");
      navigate("explore");
    }
    assert.equal(stopped(), true);
    assert.equal(get("cam").srcObject, null);
    await flush(); // 从手记或后台返回后，等待本次复检通过。
    assert.equal(get("subject").src, photoUrl);
    assert.equal(get("call")["data-frozen"], "true");
    assert.equal(get("source-credit").textContent, "知乎原文 · 作者");
    assert.equal(get("resume-live").hidden, false);
    get("resume-live").fire("click");
    await flush();
    assert.equal(gate.safety.value, true);
    assert.equal(calls.length, 1);
    assert.equal(get("source-credit").textContent, "知乎原文 · 作者");
    gate.answerSafety(true);
    await flush();
    assert.equal(calls.length, 2);
    assert.ok(gate.cameraStream.value);
    assert.notEqual(gate.cameraStream.value, stream);
    assert.equal(get("call")["data-frozen"], "false");
    assert.deepEqual(uploads, [1]);
  });
}

test("首页挂载只开视频预览，点选后才冻结上传一帧并按真实位置探索", async () => {
  const {controls, get, calls, stream, visible, previews, frames, uploads, files, points} = await openCameraStart();
  await controls.openCamera();
  assert.equal(calls.length, 1);
  assert.ok(calls[0].video);
  assert.equal(calls[0].audio, false);
  assert.equal(visible.at(-1), true);
  assert.equal(previews.at(-1), stream);
  assert.equal(frames.length, 0);
  assert.deepEqual(uploads, []);
  assert.deepEqual(points, []);
  const pending = controls.pointCamera({x: 0.3, y: 0.4});
  await flush();
  assert.equal(frames.length, 1);
  assert.equal(frames[0], get("cam"));
  assert.deepEqual(uploads, [1]);
  assert.equal(files[0].name, "camera.jpg");
  assert.equal(get("call")["data-frozen"], "true");
  assert.equal(visible.at(-1), false);
  assert.equal(points.length, 1);
  const {x, y, live_capture} = points[0].body;
  assert.deepEqual({x, y, live_capture}, {x: 0.3, y: 0.4, live_capture: true});
  points[0].resolve({status: "no_match", text: "换一个细节看看。"});
  await pending;
});

for (const name of ["NotAllowedError", "NotFoundError", "无相机接口"]) {
  test("首页自动开相机遇到 " + name + " 报告原因并保留示例，仍可点图", async () => {
    const navigator = name === "无相机接口" ? {} : {mediaDevices: {getUserMedia: async () => {
      throw Object.assign(new Error(name), {name});
    }}};
    const {homeClient, controls, get, visible, previews, uploads, points} = await openStart({navigator});
    const reasons = [];
    homeClient.cameraUnavailable = reason => reasons.push(reason);
    assert.equal(await controls.openCamera(), false);
    assert.deepEqual(reasons, [name === "无相机接口" ? "NotSupportedError" : name]);
    assert.equal(get("media-gate").hidden, true);
    assert.equal(visible.at(-1), true);
    assert.ok(!previews.at(-1));
    assert.deepEqual(uploads, []);
    const pending = controls.pointSample("sample-coffee.png", fallback);
    await flush();
    assert.equal(points.length, 1);
    assert.equal(points[0].body.live_capture, undefined);
    points[0].resolve({status: "no_match", text: "换一个细节看看。"});
    await pending;
  });
}

test("正在预览的摄像头突然断开才上报，主动关闭后迟到的 ended 不弹窗", async () => {
  for (const closeFirst of [false, true]) {
    const {controls, homeClient, stream, stopped, frames} = await openCameraStart();
    const reasons = [];
    homeClient.cameraUnavailable = reason => reasons.push(reason);
    let ended;
    stream.getVideoTracks = () => [{addEventListener(type, fn) { if (type === "ended") ended = fn; }}];
    await controls.openCamera();
    if (closeFirst) controls.useSamples();
    ended();
    assert.equal(stopped(), true);
    assert.deepEqual(reasons, closeFirst ? [] : ["NotReadableError"]);
    assert.deepEqual(frames, []);
  }
});

test("首页从相机切回示例会关闭视频轨道，期间没有抓帧或上传", async () => {
  const {controls, visible, previews, stopped, frames, uploads} = await openCameraStart();
  await controls.openCamera();
  assert.equal(stopped(), false);
  await controls.useSamples();
  assert.equal(stopped(), true);
  assert.equal(visible.at(-1), true);
  assert.ok(!previews.at(-1));
  assert.deepEqual(frames, []);
  assert.deepEqual(uploads, []);
});

test("还在等权限时切回示例，迟到的视频流会关闭且从未显示", async () => {
  const permission = deferred();
  const {controls, calls, visible, previews, stopped, uploads} = await openCameraStart(permission.promise);
  const pending = controls.openCamera();
  await flush();
  assert.equal(calls.length, 1);
  await controls.useSamples();
  permission.resolve();
  await pending;
  assert.equal(stopped(), true);
  assert.equal(visible.at(-1), true);
  assert.equal(previews.some(Boolean), false);
  assert.deepEqual(uploads, []);
});


test("复核不可用只接受屋脊兽示例，拦住选图、拖放、相机和自由提问", async () => {
  const {controls, get, uploads, requests, clickPoint, points, calls} = await openCameraStart();
  controls.setRestricted(true);
  assert.equal(await controls.openCamera(), false);
  assert.deepEqual(calls, []);
  controls.choose(photo("local.png"));
  get("stage").fire("drop", {dataTransfer: {files: [photo("drag.png")]}, preventDefault() {}});
  await controls.pointSample("sample-coffee.png", fallback);
  await flush();
  assert.deepEqual(uploads, []);
  await controls.startExample();
  await flush();
  assert.ok(requests.some(url => url.endsWith("/image?example=eaves")));
  clickPoint(155, 54);
  await flush();
  assert.equal(points.length, 1);
  points[0].resolve({example: "eaves", status: "ok", mode: "science", detail: "屋脊兽", text: "这是脊兽。",
    sources: [{example: "eaves", author: "筑思想", title: "标题", excerpt: "资料。", url: ""}]});
  await flush();
  assert.equal(get("question").disabled, true);
  assert.equal(get("mic").disabled, true);
  get("question").value = "额外问题";
  get("question-form").fire("submit", {preventDefault() {}});
  controls.choose(photo("another.png"));
  await flush();
  assert.equal(points.length, 1);
  assert.equal(uploads.length, 1);
  assert.equal(get("receipt-toggle").hidden, false);
  get("exit-example").fire("click");
  controls.setRestricted(false);
  controls.choose(photo("parent.png"));
  await flush();
  assert.equal(uploads.length, 2);
});

test("使用相机时失去复核能力，关闭现有视频流并阻止重开", async () => {
  const {controls, calls, stopped, homeClient} = await openCameraStart();
  homeClient.beforeCamera = () => true;
  assert.equal(await controls.openCamera(), true);
  controls.setRestricted(true);
  assert.equal(stopped(), true);
  assert.equal(await controls.openCamera(), false);
  assert.equal(calls.length, 1);
});

test("离线后迟到的镜头权限被释放，不恢复预览", async () => {
  const permission = deferred();
  const {controls, stopped, homeClient, previews} = await openCameraStart(permission.promise);
  homeClient.beforeCamera = () => true;
  const pending = controls.openCamera();
  await flush();
  controls.setRestricted(true);
  permission.resolve();
  assert.equal(await pending, false);
  assert.equal(stopped(), true);
  assert.equal(previews.at(-1), null);
});

test("已上传的照片在复核暂停时保留草稿和讲述，恢复不自动再请求", async () => {
  const {controls, get, points, uploads} = await openStart();
  const first = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  points[0].resolve({status: "ok", mode: "science", detail: "杯柄", text: "这是杯柄。"});
  await first;
  const reply = get("reply").textContent;
  get("question").value = "为什么要弯起来？";
  controls.setRestricted(true);
  assert.equal(controls.hasPhoto(), true);
  assert.equal(get("question").disabled, true);
  get("question-form").fire("submit", {preventDefault() {}});
  await flush();
  controls.setRestricted(false);
  assert.equal(get("reply").textContent, reply);
  assert.equal(get("question").value, "为什么要弯起来？");
  assert.equal(points.length, 1);
  get("question-form").fire("submit", {preventDefault() {}});
  await flush();
  assert.equal(points[1].body.version, points[0].body.version);
  assert.equal(points[1].body.question, "为什么要弯起来？");
  assert.deepEqual(uploads, [1]);
  points[1].resolve({status: "ok", mode: "science", detail: "杯柄", text: "弯起来更方便握住。"});
  await flush();
});

test("识别途中暂停会屏蔽迟到结果，恢复后只允许用户主动重试", async () => {
  const {controls, get, points, uploads} = await openStart();
  const first = controls.pointSample("sample-coffee.png", fallback);
  await flush();
  controls.setRestricted(true);
  points[0].resolve({status: "ok", mode: "science", detail: "错误结果", text: "这是迟到的旧讲述。"});
  await first;
  assert.doesNotMatch(get("reply").textContent, /迟到/);
  controls.setRestricted(false);
  await flush();
  assert.equal(points.length, 1);
  assert.equal(get("retry").hidden, false);
  get("retry").fire("click");
  await flush();
  assert.equal(points[1].body.version, points[0].body.version);
  assert.equal(points[1].body.x, points[0].body.x);
  assert.equal(points[1].body.y, points[0].body.y);
  assert.deepEqual(uploads, [1]);
  points[1].resolve({status: "ok", mode: "science", detail: "杯柄", text: "这是杯柄。"});
  await flush();
});

test("首页只有屋檐，示例图加载失败后在原位重试，不触发家长验证", async () => {
  const {DEMO_SAMPLE} = await import("../../pointatlas-home/src/data/seed.js");
  assert.equal(DEMO_SAMPLE.file, "sample-eaves.jpg");
  const start = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components/PointStart.vue"), "utf8");
  assert.doesNotMatch(start, /换张图|changePhoto|photo-error|sample-.*\.png/);
  assert.match(start, /@error="failed = true"/);
  assert.match(start, /@click="retryPhoto"/);
  const context = vm.createContext({loaded: {value: true}, failed: {value: true}});
  vm.runInContext(start.slice(start.indexOf("function retryPhoto()"), start.indexOf("async function point(")) + "retryPhoto()", context);
  assert.equal(context.failed.value, false);
  assert.equal(context.loaded.value, false);
});
