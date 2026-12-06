const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const scriptPath = path.join(__dirname, "../../frontend/assets/explore.js");
const {imageArea, imagePoint, safeSourceUrl, imageError, makeClock, parseSseEvents} = require(scriptPath);

test("触屏缩放、滚动后的原图坐标与上下左右留白", () => {
  const box = {left: 20, top: -40, width: 300, height: 300};
  const landscape = imageArea(box, 1200, 600);
  assert.deepEqual(landscape, {left: 20, top: 35, width: 300, height: 150});
  assert.deepEqual(imagePoint(landscape, 95, 110), {x: 0.25, y: 0.5});
  assert.equal(imagePoint(landscape, 50, 0), null);
  const portrait = imageArea(box, 600, 1200);
  assert.equal(imagePoint(portrait, 80, 110), null);
  assert.deepEqual(imagePoint(portrait, 245, 260), {x: 1, y: 1});
  assert.equal(imageArea(box, 0, 0), null);
});

test("换图、换点、停止均能使过时结果失效", () => {
  const clock = makeClock();
  const view = clock.image();
  const a = clock.point();
  const b = clock.point();
  assert.equal(clock.current(view), false);
  assert.equal(clock.current(a), false);
  assert.equal(clock.current(b), true);
  const next = clock.image();
  clock.point();
  assert.equal(clock.current(b), false);
  assert.equal(clock.current(next), false);
  assert.deepEqual(clock.snapshot(), {version: 2, selection: 1});
});

test("来源链接必须是知乎原站 HTTPS，文件大小与服务端上传限制一致", () => {
  const real = "https://www.zhihu.com/question/123/answer/456";
  assert.equal(safeSourceUrl(real), real);
  assert.equal(safeSourceUrl("https://zhuanlan.zhihu.com/p/42"), "https://zhuanlan.zhihu.com/p/42");
  for (const url of ["https://zhihu.com.example.org/a", "http://zhihu.com/p", "javascript:alert(1)", "https://x@zhihu.com/q", ""]) {
    assert.equal(safeSourceUrl(url), "");
  }
  assert.equal(imageError({type: "image/jpeg", size: 8 * 1024 * 1024}), "");
  assert.ok(imageError({type: "image/png", size: 8 * 1024 * 1024 + 1}));
  assert.ok(imageError({type: "image/svg+xml", size: 1024}));
});

function element() {
  const listeners = new Map();
  return {
    value: "", textContent: "", hidden: false, disabled: false, children: [],
    style: {setProperty() {}}, naturalWidth: 200, naturalHeight: 100,
    append(child) { this.children.push(child); },
    querySelector() { return this.children[0] ||= element(); },
    replaceChildren() { this.children = []; },
    setAttribute(name, value) { this[name] = value; },
    getAttribute(name) { return this[name]; },
    focus() {},
    addEventListener(name, handler) { listeners.set(name, handler); },
    fire(type, attrs = {}) {
      listeners.get(type)?.({type, target: this, preventDefault() {}, ...attrs});
    },
    getBoundingClientRect() { return {left: 0, top: 0, width: 200, height: 100}; }
  };
}

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}

const flush = () => new Promise(done => setImmediate(done));
const jsonResponse = (data, status = 200) => ({ok: status < 300, status, json: async () => data});

async function openDemo({stream, customSpeech, Audio, createElement = element, globals = {}} = {}) {
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const points = [];
  const uploads = [];
  const files = [];
  const requests = [];
  const stops = [];
  const speech = {current: null, getVoices: () => [], cancel() { this.current = null; }, speak(u) { this.current = u; }};
  if (customSpeech) get("read-aloud").setAttribute("data-remote-tts", "true");
  const fetch = async (url, options = {}) => {
    requests.push(url);
    if (/^\/assets\/sample-(ticket|cat|coffee|astronaut)\.png$/.test(url)) {
      return {ok: true, blob: async () => new Blob([url], {type: "image/png"})};
    }
    if (url.endsWith("/session")) return jsonResponse({token: "private-test-session", version: 0});
    assert.equal(options.headers.Authorization, "Bearer private-test-session");
    if (url.endsWith("/image")) {
      const version = Number(options.body.get("version"));
      uploads.push(version);
      files.push(options.body.get("file"));
      return jsonResponse({version, width: 200, height: 100});
    }
    const body = JSON.parse(options.body);
    if (customSpeech && url.endsWith("/speech")) return customSpeech(body, options);
    if (stream && url.endsWith("/point/stream")) return stream(body, options);
    if (url.endsWith("/stop")) { stops.push(body); return jsonResponse({ok: true}); }
    assert.ok(url.endsWith("/point"));
    // Deliberately finish late, even after fetch was aborted.
    const pending = deferred();
    points.push({body, signal: options.signal, expire: () => pending.resolve(jsonResponse({detail: "请重新开始探索。"}, 401)), resolve: result => pending.resolve(jsonResponse({...body, ...result})), fail: () => pending.resolve(Promise.reject(new TypeError("disconnected")))});
    return pending.promise;
  };
  vm.runInNewContext(fs.readFileSync(scriptPath, "utf8"), {
    document: {getElementById: get, createElement},
    window: {Audio, speechSynthesis: speech, SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } }, addEventListener() {}},
    ResizeObserver: class { observe() {} }, fetch, FormData, Blob, URL, AbortController, TypeError,
    ...(stream ? {TextDecoder, ReadableStream} : {}), ...globals
  });
  await flush();
  const clickPoint = (x, y) => get("surface").fire("click", {detail: 1, clientX: x, clientY: y});
  return {get, points, uploads, stops, clickPoint, speech, files, requests};
}

test("定制语音失败时读当前讲解，换点后忽略迟到的语音", async () => {
  const attempts = [];
  const players = [];
  class Audio {
    constructor() { players.push(this); }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  }
  const {get, clickPoint, points, speech} = await openDemo({Audio, customSpeech(body, options) {
    const pending = deferred();
    attempts.push({body, signal: options.signal, respond: pending.resolve});
    return pending.promise;
  }});
  get("read-aloud").fire("click");
  async function answer(x, text) {
    clickPoint(x, 40);
    await flush();
    points.at(-1).resolve({status: "ok", detail: "杯子", mode: "science", text, sources: []});
    await flush();
  }
  await answer(60, "第一段讲解。");
  assert.deepEqual(Object.keys(attempts[0].body).sort(), ["selection", "version"]);
  attempts[0].respond(jsonResponse({}, 503));
  await flush();
  assert.equal(speech.current.text, "第一段讲解。");

  await answer(80, "第二段讲解。");
  await answer(100, "第三段讲解。");
  assert.equal(attempts[1].signal.aborted, true);
  const success = {ok: true, blob: async () => new Blob(["voice"], {type: "audio/wav"})};
  attempts[1].respond(success);
  await flush();
  assert.equal(players.length, 0);
  attempts[2].respond(success);
  await flush();
  assert.equal(players.length, 1);
  assert.equal(players[0].playing, true);
  get("stop").fire("click");
  await flush();
  assert.equal(players[0].playing, false);
});

test("点一下直接讲述，保留追问、朗读与原文出处", async () => {
  const {get, clickPoint, points, speech} = await openDemo();
  assert.equal(get("surface").disabled, false);
  get("read-aloud").fire("click");
  clickPoint(60, 40);
  await flush();
  assert.equal(points[0].body.x, 0.3);
  assert.equal(points[0].body.question, "");
  assert.equal(points[0].body.interaction, "direct");
  points[0].resolve({status: "ok", detail: "票孔", mode: "story", narration: "zhida", query: "纸票 检票", text: "作者讲起旧车票。", sources: [
    {url: "https://www.zhihu.com/question/1/answer/2", title: "旧车票", author: "作者", evidence: "手里的纸票"},
    {url: "https://outside.invalid/p/2", title: "另一个站"}
  ]});
  await flush();
  assert.equal(get("reply-label").textContent, "知乎 · 亲历故事");
  assert.equal(get("reply-heading").textContent, "票孔");
  assert.equal(get("name-detail").hidden, false);
  assert.deepEqual(get("options").children.map(b => b.textContent), ["它有什么用？"]);
  assert.equal(points.length, 1);
  const rows = get("sources").children;
  assert.equal(get("source-credit").textContent, "知乎原文 · 作者");
  assert.equal(get("source-heading").textContent, "旧车票");
  assert.equal(rows.length, 5);
  assert.equal(rows[1].rel, "noopener noreferrer");
  assert.equal(rows[2].textContent, "作者 · 作者");
  assert.equal(rows[3].textContent, "原文线索 · 手里的纸票");
  assert.equal(rows[4].textContent, "这段讲述由知乎直答根据原文生成。");
  assert.equal(speech.current.text, "作者讲起旧车票。");
  get("stop").fire("click");
  await flush();
  assert.equal(speech.current, null);
  assert.equal(get("source-box").hidden, false);
  get("options").children[0].fire("click");
  await flush();
  assert.equal(points[1].body.interaction, "direct");
  assert.equal(points[1].body.question, "它有什么用？");
  assert.equal(points[1].body.rename, undefined);
});

test("切图时取消追问、清掉标记和语音，迟到的响应不能覆盖新图", async () => {
  const {get, points, uploads, clickPoint, speech} = await openDemo();
  clickPoint(40, 30);
  await flush();
  points[0].resolve({status: "no_match", text: "换一个细节看看。"});
  await flush();
  get("question").value = "以前是怎么用的？";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[1].body.question, "以前是怎么用的？");
  get("read-aloud").fire("click");
  const file = new Blob(["user image"], {type: "image/png"});
  file.name = "new.png";
  get("upload").files = [file];
  get("upload").fire("change");
  await flush();
  assert.equal(points[1].signal.aborted, true);
  points[1].resolve({status: "ok", text: "这是旧画面的回答。"});
  await flush();
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(get("marker").hidden, true);
  assert.equal(get("question").disabled, true);
  assert.equal(speech.current, null);
  assert.equal(get("reply-label").textContent, "准备好了");
});

test("丢包重试复用请求标识，停止后旧结果不再生效", async () => {
  const {get, clickPoint, points, stops} = await openDemo();
  clickPoint(40, 40);
  await flush();
  points[0].fail();
  await flush();
  assert.equal(get("retry").hidden, false);
  get("retry").fire("click");
  await flush();
  assert.deepEqual(points[0].body, points[1].body);
  get("stop").fire("click");
  await flush();
  assert.ok(stops[0].selection > points[1].body.selection);
  points[1].resolve({status: "ok", text: "迟到的回答。"});
  await flush();
  assert.equal(get("reply-label").textContent, "已停止");
  assert.equal(get("source-box").hidden, true);
  get("question").value = "杯子";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[2].body.rename, true);
});

test("看不清时可放大改指、回到整图或在同一处补充名称", async () => {
  const {get, points, uploads} = await openDemo();
  // Some browser-generated pointer activations have zero click count.
  get("surface").fire("click", {detail: 0, clientX: 150, clientY: 30});
  await flush();
  assert.equal(points[0].body.x, .75);
  points[0].resolve({status: "unclear", options: [], text: "这里还没看清。"});
  await flush();
  assert.equal(get("zoom-detail").hidden, false);
  assert.equal(get("name-detail").hidden, false);
  assert.equal(get("question").disabled, false);
  get("surface").focus = () => {};
  get("zoom-detail").fire("click");
  assert.equal(get("full-view").hidden, false);
  assert.equal(get("subject").style.transformOrigin, "75% 30%");
  get("subject").getBoundingClientRect = () => ({left: -225, top: -45, width: 500, height: 250});
  get("surface").fire("click", {detail: 1, clientX: 125, clientY: 55});
  await flush();
  assert.equal(points[1].body.x, .7);
  assert.equal(points[1].body.y, .4);
  points[1].resolve({status: "unclear", options: [], text: "这里还没看清。"});
  await flush();
  get("full-view").fire("click");
  assert.equal(get("subject").style.transform, "");
  let focused = false;
  get("question").focus = () => { focused = true; };
  get("name-detail").fire("click");
  assert.equal(focused, true);
  get("question").value = "猫的胡须";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[2].body.question, "猫的胡须");
  assert.equal(points[2].body.x, points[1].body.x);
  assert.equal(points[2].body.rename, true);
  assert.deepEqual(uploads, [1]);
});

test("旧标签页会话过期后，自动恢复当前图片和原始点位", async () => {
  const {get, points, uploads, clickPoint} = await openDemo();
  clickPoint(150, 30);
  await flush();
  points[0].expire();
  await flush();
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(points[1].body.x, .75);
  assert.equal(points[1].body.y, .3);
  assert.equal(points[1].body.version, 2);
  points[1].resolve({status: "ok", detail: "胡须", text: "猫的胡须很敏感。", mode: "science"});
  await flush();
  assert.equal(get("reply-label").textContent, "知乎 · 知识发现");
  assert.equal(get("reply-heading").textContent, "胡须");
});

test("无匹配后可以改名，断线重试保留改名意图，追问恢复仍使用新名称", async () => {
  const {get, points, uploads, clickPoint} = await openDemo();
  clickPoint(100, 70);
  await flush();
  points[0].resolve({status: "no_match", detail: "头盔", text: "还没有合适的文章。", query: "头盔"});
  await flush();
  assert.equal(get("source-credit").textContent, "");
  assert.equal(get("source-heading").textContent, "查看本次检索词");
  get("name-detail").fire("click");
  assert.equal(get("ask")["aria-label"], "按这个名称探索");
  get("question").value = "胸章";
  get("question-form").fire("submit");
  await flush();
  const correction = points[1].body;
  assert.equal(correction.rename, true);
  assert.equal(correction.question, "胸章");
  assert.equal(correction.x, .5);
  points[1].fail();
  await flush();
  get("retry").fire("click");
  await flush();
  assert.deepEqual(points[2].body, correction);
  points[2].resolve({status: "ok", detail: "胸章", text: "一段关于胸章的讲述。", mode: "science"});
  await flush();
  get("question").value = "它以前有什么用？";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[3].body.rename, undefined);
  points[3].expire();
  await flush();
  assert.equal(points[4].body.rename, true);
  assert.equal(points[4].body.question, "胸章");
  assert.deepEqual(uploads, [1, 2]);
  points[4].resolve({status: "ok", detail: "胸章", text: "一段关于胸章的讲述。", mode: "science"});
  await flush();
  assert.equal(points.length, 5);
  assert.equal(get("question").value, "它以前有什么用？");
  assert.equal(get("ask")["aria-label"], "发送问题");
});

test("刘看山姿态随状态切换，并记录可回访的探索足迹与区域高亮", async () => {
  const {get, points, clickPoint} = await openDemo();
  assert.equal(get("guide")["data-mood"], "ready");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-front.png");
  clickPoint(50, 45);
  await flush();
  assert.equal(get("guide")["data-mood"], "looking");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-profile.png");
  points[0].resolve({
    status: "ok", detail: "北京站", mode: "story", narration: "zhida",
    region: [0.15, 0.35, 0.25, 0.2], text: "作者讲起老站台。", sources: []
  });
  await flush();
  assert.equal(get("guide")["data-mood"], "story");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-front.png");
  assert.equal(get("region-box").hidden, false);
  assert.equal(get("region-tag").textContent, "北京站");
  assert.equal(get("trail-list").children.length, 1);
  assert.equal(get("trail-list").children[0].textContent, "北京站");
  clickPoint(170, 60);
  await flush();
  points[1].resolve({status: "unclear", detail: "", text: "这里还没看清。"});
  await flush();
  assert.equal(get("guide")["data-mood"], "curious");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-side.png");
  assert.equal(get("region-box").hidden, true);
  // Click the recorded footprint chip to jump back to "北京站"
  get("trail-list").children[0].fire("click");
  await flush();
  assert.equal(points[2].body.x, 0.25);
  assert.equal(points[2].body.y, 0.45);
});

function controlledStreams() {
  const calls = [];
  const stream = (body, options) => {
    let writer;
    const response = new ReadableStream({start(controller) { writer = controller; }});
    const emit = (event, data) => writer.enqueue(Buffer.from("event: " + event + "\ndata: " + JSON.stringify(data) + "\n\n"));
    calls.push({body, signal: options.signal, emit, bytes: value => writer.enqueue(value), close: () => writer.close()});
    return {ok: true, headers: new Headers({"Content-Type": "text/event-stream; charset=utf-8"}), body: response};
  };
  return {stream, calls};
}

function finding(detail, text = detail + "的讲述", author = "作者甲") {
  return {status: "ok", detail, text, mode: "story",
    sources: [{author, title: "谈" + detail, url: "https://www.zhihu.com/question/1/answer/2"}]};
}

test("SSE 解析保留残帧，支持 CRLF、多个事件、多行 JSON 和心跳", () => {
  const tail = 'event: matched\r\ndata: {"title":';
  const {events, remainder} = parseSseEvents(': keepalive\r\n\r\nevent: searching\r\ndata: {\r\ndata: "query":"猫"}\r\n\r\n' +
    'event: recognized\ndata: {"detail":"小猫"}\n\n' + tail);
  assert.deepEqual(events, [{event: "searching", data: {query: "猫"}}, {event: "recognized", data: {detail: "小猫"}}]);
  assert.equal(remainder, tail);
  assert.deepEqual(parseSseEvents(remainder + '"猫的胡须"}\r\n\r\n'), {
    events: [{event: "matched", data: {title: "猫的胡须"}}], remainder: ""
  });
});

test("SSE 每一阶段即时呈现，跨字节解码，直到 result 才记入足迹", async () => {
  const {calls, stream} = controlledStreams();
  const {get, clickPoint, points} = await openDemo({stream});
  clickPoint(60, 40);
  await flush();
  const call = calls[0];
  call.emit("stage", {stage: "vision_queue"});
  await flush();
  assert.equal(get("reply-label").textContent, "等待看图");
  assert.match(get("stage-hint").textContent, /等看山/);
  call.emit("stage", {stage: "vision"});
  await flush();
  assert.match(get("stage-hint").textContent, /正在辨认你指的这一处细节/);
  assert.match(get("kanshan-whisper").textContent, /看看/);
  const frame = Buffer.from('event: recognized\r\ndata: {"detail":"胡须","region":[0.2,0.3,0.25,0.2]}\r\n\r\n');
  const split = frame.indexOf("胡") + 1;
  call.bytes(frame.subarray(0, split));
  await flush();
  assert.equal(get("region-box").hidden, true);
  call.bytes(frame.subarray(split));
  await flush();
  assert.equal(get("region-box").hidden, false);
  assert.equal(get("region-box").style.left, "40px");
  assert.equal(get("region-tag").textContent, "胡须");
  assert.equal(get("reply-label").textContent, "已认出细节");
  assert.match(get("reply").textContent, /正在去知乎/);
  assert.match(get("kanshan-whisper").textContent, /胡须/);
  call.emit("searching", {query: "猫 胡须"});
  await flush();
  assert.equal(get("reply-label").textContent, "正在查知乎");
  assert.match(get("reply").textContent, /猫 胡须/);
  call.emit("matched", {author: "作者甲", title: "谈胡须", kind: "story"});
  await flush();
  assert.equal(get("reply-label").textContent, "已找到出处");
  assert.equal(get("reply-heading").textContent, "谈胡须");
  assert.match(get("kanshan-whisper").textContent, /作者甲/);
  assert.equal(get("photo-pins").children.length, 0);
  assert.equal(get("save-note").hidden, true);
  call.emit("result", {...call.body, ...finding("胡须")});
  await flush();
  assert.equal(get("reply").textContent, "胡须的讲述");
  assert.equal(get("save-note").hidden, false);
  assert.equal(get("guide")["data-busy"], "false");
  assert.equal(points.length, 0);
});

test("非 SSE、缺少 reader、404 和 405 均用同一请求体回退到 /point", async () => {
  for (const response of [jsonResponse({}), {ok: true, headers: new Headers({"content-type": "text/event-stream"}), body: {}},
    jsonResponse({}, 404), jsonResponse({}, 405)]) {
    const attempts = [];
    const stream = body => { attempts.push(body); return response; };
    const {get, points, clickPoint} = await openDemo({stream});
    clickPoint(40, 30);
    await flush();
    assert.equal(attempts.length, 1);
    assert.deepEqual(points[0].body, attempts[0]);
    points[0].resolve(finding("杯沿"));
    await flush();
    assert.equal(get("reply-heading").textContent, "杯沿");
  }
});

test("流式能力缺一时直接走 /point，无 AbortController 时也能丢弃晚到结果", async () => {
  for (const missing of ["TextDecoder", "ReadableStream"]) {
    const {calls, stream} = controlledStreams();
    const {get, points, clickPoint, requests} = await openDemo({
      stream, globals: {[missing]: undefined, AbortController: undefined, ResizeObserver: undefined}
    });
    clickPoint(40, 30);
    await flush();
    clickPoint(80, 30);
    await flush();
    points[1].resolve(finding("当前细节"));
    points[0].resolve(finding("旧细节"));
    await flush();
    assert.equal(calls.length, 0);
    assert.equal(requests.filter(url => url.endsWith("/point")).length, 2);
    assert.equal(get("reply-heading").textContent, "当前细节");
    assert.equal(get("photo-pins").children.length, 1);
  }
});

test("SSE 中途 409、503 可重试，结果仍须通过版本和点位校验", async () => {
  const {calls, stream} = controlledStreams();
  const {get, points, clickPoint} = await openDemo({stream});
  clickPoint(50, 40);
  await flush();
  for (const [index, status] of [409, 503].entries()) {
    calls[index].emit("recognized", {detail: "旧标签", region: [0.2, 0.3, 0.1, 0.2]});
    calls[index].emit("error", {status, detail: "服务提示 " + status});
    await flush();
    assert.equal(get("reply").textContent, "服务提示 " + status);
    assert.equal(get("retry").hidden, false);
    assert.equal(get("save-note").hidden, true);
    get("retry").fire("click");
    await flush();
    assert.ok(calls[index + 1].body.selection > calls[index].body.selection);
  }
  const last = calls[2];
  last.emit("result", {...last.body, selection: 1, ...finding("串位结果")});
  await flush();
  assert.match(get("reply").textContent, /没能对上/);
  assert.equal(get("trail-list").children.length, 0);
  assert.equal(points.length, 0);
});

test("切点和换图使晚到的 SSE 进度、结果与 401 全部失效", async () => {
  const {calls, stream} = controlledStreams();
  const {get, uploads, clickPoint} = await openDemo({stream});
  clickPoint(20, 40);
  await flush();
  clickPoint(170, 40);
  await flush();
  assert.equal(calls[0].signal.aborted, true);
  calls[1].emit("recognized", {detail: "新细节", region: [0.8, 0.3, 0.1, 0.2]});
  calls[0].emit("recognized", {detail: "迟到旧细节"});
  calls[0].emit("result", {...calls[0].body, ...finding("旧细节")});
  await flush();
  assert.equal(get("region-tag").textContent, "新细节");
  assert.equal(get("photo-pins").children.length, 0);
  get("sample-cat").fire("click");
  calls[1].emit("error", {status: 401, detail: "过期"});
  await flush();
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(get("reply-label").textContent, "准备好了");
  assert.equal(get("region-box").hidden, true);
  assert.equal(get("retry").hidden, true);
});

test("SSE 401 原点恢复所选样图，断流重试复用原选择", async () => {
  const {calls, stream} = controlledStreams();
  const {get, files, clickPoint} = await openDemo({stream});
  get("sample-coffee").fire("click");
  await flush();
  clickPoint(80, 40);
  await flush();
  calls[0].emit("error", {status: 401, detail: "过期"});
  await flush();
  assert.deepEqual(files.map(f => f.name), ["sample-ticket.png", "sample-coffee.png", "sample-coffee.png"]);
  assert.equal(calls[1].body.version, 3);
  assert.equal(calls[1].body.x, 0.4);
  calls[1].close();
  await flush();
  assert.equal(get("retry").hidden, false);
  get("retry").fire("click");
  await flush();
  assert.deepEqual(calls[2].body, calls[1].body);
  calls[2].emit("result", {...calls[2].body, ...finding("杯沿")});
  await flush();
  assert.equal(get("reply-heading").textContent, "杯沿");
});

test("四张样图分别上传对应文件，自定义图取消高亮，恢复上次所选示例", async () => {
  const {get, files, uploads} = await openDemo();
  const ids = ["ticket", "cat", "coffee", "astronaut"];
  function checkSelected(selected) {
    for (const id of ids) {
      assert.equal(get("sample-" + id)["aria-pressed"], String(id === selected));
      assert.equal(get("sample-" + id)["data-active"], String(id === selected));
    }
  }
  const prompts = new Set();
  for (const id of ids) {
    if (id !== "ticket") {
      get("sample-" + id).fire("click");
      await flush();
    }
    checkSelected(id);
    assert.equal(get("subject").src, "/assets/sample-" + id + ".png");
    assert.equal(files.at(-1).name, "sample-" + id + ".png");
    assert.equal(await files.at(-1).text(), get("subject").src);
    assert.ok(get("subject").alt.length > 5);
    prompts.add(get("reply").textContent);
  }
  assert.equal(prompts.size, 4);
  const uploaded = new Blob(["我的图片"], {type: "image/png"});
  uploaded.name = "私家照片.png";
  get("upload").files = [uploaded];
  get("upload").fire("change");
  await flush();
  checkSelected(null);
  assert.equal(files.at(-1).name, "私家照片.png");
  assert.equal(get("sample").hidden, false);
  get("sample").fire("click");
  await flush();
  checkSelected("astronaut");
  assert.equal(files.at(-1).name, "sample-astronaut.png");
  assert.deepEqual(uploads, [1, 2, 3, 4, 5, 6]);
});

test("图钉依据实际图像含留白定位，缩放后重排，点击可回访并按细节去重", async () => {
  const {get, clickPoint, points} = await openDemo();
  const pins = get("photo-pins");
  get("photo").getBoundingClientRect = () => ({left: 10, top: 15, width: 300, height: 300});
  get("subject").getBoundingClientRect = () => ({left: 20, top: 30, width: 200, height: 200});
  clickPoint(70, 105); // contained photo starts at (20, 80)
  await flush();
  points[0].resolve(finding("杯沿"));
  await flush();
  const first = pins.children[0];
  assert.equal(first.textContent, "1");
  assert.equal(first.style.left, "60px");
  assert.equal(first.style.top, "90px");
  assert.equal(first["data-mode"], "story");
  assert.equal(first["data-active"], "true");
  clickPoint(170, 155);
  await flush();
  points[1].resolve(finding("杯碟"));
  await flush();
  assert.deepEqual(pins.children.map(pin => pin.textContent), ["1", "2"]);
  assert.equal(pins.children[0]["data-active"], "false");
  get("subject").getBoundingClientRect = () => ({left: -100, top: -40, width: 500, height: 250});
  get("subject").fire("transitionend");
  assert.equal(pins.children[0].style.left, "15px");
  assert.equal(pins.children[0].style.top, "7.5px");
  pins.children[0].fire("click");
  await flush();
  assert.equal(points[2].body.x, 0.25);
  assert.equal(points[2].body.y, 0.25);
  points[2].resolve({...finding("杯沿"), mode: "science"});
  await flush();
  assert.equal(pins.children.length, 2);
  assert.equal(pins.children[0]["data-mode"], "science");
  assert.equal(pins.children[0]["data-active"], "true");
  assert.deepEqual(get("trail-list").children.map(chip => chip.textContent), ["杯沿", "杯碟"]);
  get("trail-list").children[1].fire("click");
  await flush();
  assert.equal(points[3].body.x, 0.75);
  assert.equal(points[3].body.y, 0.75);
});

test("仅成功发现显示保存按钮，最多保留六条，换图清空编号与足迹", async () => {
  const {get, points, clickPoint} = await openDemo();
  assert.equal(get("save-note").hidden, true);
  clickPoint(10, 20);
  await flush();
  points[0].resolve({status: "no_match", detail: "杯沿", text: "没有找到出处。"});
  await flush();
  assert.equal(get("save-note").hidden, true);
  for (let i = 1; i <= 7; i++) {
    clickPoint(20 * i, 30);
    await flush();
    points[i].resolve(finding("细节" + i));
    await flush();
    assert.equal(get("save-note").hidden, false);
  }
  assert.deepEqual(get("photo-pins").children.map(pin => pin.textContent), ["1", "2", "3", "4", "5", "6"]);
  assert.deepEqual(get("trail-list").children.map(chip => chip.textContent), ["细节7", "细节6", "细节5", "细节4", "细节3", "细节2"]);
  get("sample-cat").fire("click");
  assert.equal(get("save-note").hidden, true);
  assert.equal(get("photo-pins").children.length, 0);
  assert.equal(get("trail-list").children.length, 0);
});

test("手动改名取代原点的旧图钉，换点后仍用孩子纠正的名字回访", async () => {
  const {get, points, clickPoint} = await openDemo();
  const pins = get("photo-pins");
  clickPoint(80, 50);
  await flush();
  points[0].resolve(finding("头盔"));
  await flush();
  get("name-detail").fire("click");
  get("question").value = "徽章";
  get("question-form").fire("submit");
  await flush();
  points[1].resolve(finding("徽章"));
  await flush();
  assert.deepEqual(pins.children.map(pin => pin["aria-label"]), ["回访发现 1，徽章"]);
  clickPoint(180, 50);
  await flush();
  points[2].resolve(finding("旗帜"));
  await flush();
  pins.children[0].fire("click");
  await flush();
  assert.equal(points[3].body.rename, true);
  assert.equal(points[3].body.question, "徽章");
  assert.equal(points[3].body.x, points[0].body.x);
  assert.equal(points[3].body.y, points[0].body.y);
  points[3].resolve(finding("徽章"));
  await flush();
  assert.equal(pins.children.length, 2);
});

test("悬浮看山在静止时释放动画帧，指针、滚动和拖动仍可唤醒", async () => {
  const frames = [];
  const control = element();
  const window = Object.assign(control, {
    innerWidth: 1280, innerHeight: 800,
    requestAnimationFrame: cb => frames.push(cb)
  });
  const {get} = await openDemo({globals: {window}});
  const styles = {};
  get("avatar").style.setProperty = (key, value) => { styles[key] = value; };
  let now = 1000;
  function settle() {
    for (let i = 0; i < 200 && frames.length; i++) {
      const cb = frames.shift();
      now += 16;
      cb(now);
    }
    assert.equal(frames.length, 0);
  }
  settle();
  control.fire("pointermove", {pointerType: "mouse", clientX: 320, clientY: 250});
  assert.equal(frames.length, 1);
  control.fire("pointermove", {pointerType: "mouse", clientX: 375, clientY: 265});
  assert.equal(frames.length, 1);
  settle();
  assert.notEqual(styles["--dx"], "0.0px");
  control.fire("scroll");
  assert.equal(frames.length, 1);
  settle();
  get("kanshan-body").fire("pointerdown", {button: 0, clientX: 230, clientY: 200});
  control.fire("pointermove", {pointerType: "mouse", clientX: 290, clientY: 260});
  settle();
  assert.equal(get("avatar")["data-dragging"], "true");
  control.fire("pointerup");
  settle();
  assert.equal(get("avatar")["data-dragging"], "false");
  get("float-toggle").fire("click");
  settle();
  assert.equal(styles["--dx"], "0.0px");
  assert.equal(styles["--bank"], "0.00deg");
});

test("同细节追问保留此前讲述、问句、回复与署名，限四条，改名、切点及换图清空", async () => {
  const {get, points, clickPoint} = await openDemo();
  const thread = get("qa-thread");
  const ask = async (message, data) => {
    get("question").value = message;
    get("question-form").fire("submit");
    await flush();
    points.at(-1).resolve(data);
    await flush();
  };
  clickPoint(100, 60);
  await flush();
  points[0].resolve(finding("猫耳", "最初的讲述", "甲"));
  await flush();
  assert.equal(thread.hidden, true);
  await ask("第一问？", finding("猫耳", "第一答", "乙"));
  assert.equal(thread.hidden, false);
  assert.deepEqual(thread.children.map(row => row.children.map(child => child.textContent)), [
    ["看山 · 最初的讲述", "知乎作者 · 甲"], ["我问 · 第一问？", "看山 · 第一答", "知乎作者 · 乙"]
  ]);
  for (let i = 2; i <= 5; i++) await ask("问题" + i, finding("猫耳", "回答" + i, "丙"));
  assert.equal(thread.children.length, 4);
  assert.match(thread.children[0].children[0].textContent, /问题2/);
  assert.match(thread.children[3].children[1].textContent, /回答5/);
  get("name-detail").fire("click");
  await ask("胡须", finding("胡须", "改名后的讲述"));
  assert.equal(thread.hidden, true);
  assert.equal(thread.children.length, 0);
  await ask("多长？", finding("胡须", "新答"));
  assert.equal(thread.children.length, 2);
  clickPoint(160, 50);
  assert.equal(thread.hidden, true);
  assert.equal(thread.children.length, 0);
  await flush();
  points.at(-1).resolve(finding("杯碟"));
  await flush();
  await ask("怎么用？", finding("杯碟"));
  assert.equal(thread.children.length, 2);
  get("sample-coffee").fire("click");
  assert.equal(thread.hidden, true);
  assert.equal(thread.children.length, 0);
});

test("本地 Canvas 导出使用现有图片和印章，编号、换行摘要、出处齐全且无网络请求", async () => {
  const images = [];
  const labels = [];
  const arcs = [];
  const downloads = [];
  const ctx = {fillRect() {}, beginPath() {}, fill() {}, arc(...args) { arcs.push(args); },
    measureText: text => ({width: Array.from(text).length * 20}),
    drawImage(...args) { images.push(args); }, fillText(text, x, y) { labels.push({text, x, y}); }};
  const createElement = tag => {
    const node = element();
    if (tag === "canvas") {
      node.getContext = type => type === "2d" && ctx;
      node.toDataURL = type => { assert.equal(type, "image/png"); return "data:image/png;base64,dGVzdA=="; };
    }
    if (tag === "a") {
      node.download = "";
      node.click = () => downloads.push({filename: node.download, url: node.href});
    }
    return node;
  };
  const {get, points, clickPoint, requests} = await openDemo({createElement});
  clickPoint(50, 40);
  await flush();
  points[0].resolve(finding("车票", "字".repeat(140), "手记作者"));
  await flush();
  const before = requests.length;
  get("save-note").fire("click");
  await flush();
  assert.equal(requests.length, before);
  assert.equal(downloads.length, 1);
  assert.match(downloads[0].filename, /\.png$/);
  assert.match(downloads[0].url, /^data:image\/png/);
  assert.ok(images.some(([image]) => image === get("kanshan")));
  const [, left, top, width, height] = images.find(([image]) => image === get("subject"));
  assert.deepEqual(arcs[0].slice(0, 2), [left + 0.25 * width, top + 0.4 * height]);
  const lines = labels.map(label => label.text);
  assert.ok(lines.includes("指间万象 · 我的发现手记"));
  assert.ok(lines.includes("1"));
  assert.ok(lines.includes("1. 车票"));
  assert.ok(lines.includes("知乎 · 手记作者 · 《谈车票》"));
  assert.equal(lines.filter(line => line.startsWith("字")).length, 3);
  assert.ok(lines.some(line => line.endsWith("…")));
});

test("无 Canvas 导出能力时保留手记并提示，保存不会发起请求", async () => {
  const {get, points, clickPoint, requests} = await openDemo();
  clickPoint(60, 50);
  await flush();
  points[0].resolve(finding("站名"));
  await flush();
  const before = requests.length;
  get("save-note").fire("click");
  assert.match(get("upload-error").textContent, /暂不支持保存 PNG 手记/);
  assert.equal(get("save-note").hidden, false);
  assert.equal(requests.length, before);
});
