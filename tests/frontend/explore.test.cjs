const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const scriptPath = path.join(__dirname, "../../frontend/assets/explore.js");
const {imageArea, imagePoint, safeSourceUrl, imageError, makeClock, parseSseEvents, encodeWav16k} = require(scriptPath);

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

test("出处编号仅标识来源记录，等待与结果页不承诺事实核验", () => {
  const html = fs.readFileSync(path.join(__dirname, "../../frontend/explore.html"), "utf8");
  const script = fs.readFileSync(scriptPath, "utf8");
  const tutorial = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/data/onboarding.js"), "utf8");
  assert.match(html, /MD5 根据作者、标题和链接生成，仅用于区分来源记录/);
  assert.match(script, /已附知乎出处/);
  assert.match(script, /可打开原文对照/);
  assert.doesNotMatch([html, script, tutorial].join("\n"),
    /已校验知乎原文|来源核验|核验通过|核验完成|内容指纹|来源鉴权|每一站都对应真实知乎原帖|每一条发现都有知乎真实出处/);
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

// 替身要认得几种选择器：跑马灯（syncTicker）启动时就会遍历轨道与真按钮，
// 圆桌卡重渲染时也要按类名清掉旧卡。原先这两个方法都不存在，整页脚本在启动那一拍就抛错，
// 于是每一个会启动页面的用例都跟着红（上一轮加了跑马灯之后没重跑，46/61 是红的）。
function matches(node, selector) {
  if (!node || typeof node !== "object") return false;
  const sel = String(selector || "").trim();
  if (sel === "button") return node.tagName === "BUTTON";
  if (sel.startsWith(".")) return String(node.className || "").split(/\s+/).includes(sel.slice(1));
  if (sel === '[data-ghost="true"]') return node.getAttribute?.("data-ghost") === "true" || node.dataset?.ghost === "true";
  if (sel === "[id]") return node.getAttribute?.("id") !== undefined;
  if (sel === "[hidden]") return node.hidden === true;
  return false;
}

function element() {
  const listeners = new Map();
  return {
    value: "", textContent: "", hidden: false, disabled: false, children: [],
    style: {setProperty() {}}, naturalWidth: 200, naturalHeight: 100,
    dataset: {}, clientWidth: 0, scrollWidth: 0, scrollTo() {},
    append(child) { this.children.push(child); },
    get lastElementChild() { return this.children.at(-1); },
    removeChild(child) { this.children.splice(this.children.indexOf(child), 1); },
    querySelector(selector) {
      // 命中就按选择器给；没命中时沿用原先的兜底（懒造一个子节点），免得改动既有用例依赖的行为
      return this.children.find(child => matches(child, selector)) || (this.children[0] ||= element());
    },
    querySelectorAll(selector) { return this.children.filter(child => matches(child, selector)); },
    closest(selector) { return matches(this, selector) ? this : null; },
    cloneNode() {
      const copy = element();
      Object.assign(copy, {tagName: this.tagName, className: this.className, textContent: this.textContent, hidden: this.hidden});
      copy.children = this.children.map(child => (typeof child.cloneNode === "function" ? child.cloneNode(true) : child));
      return copy;
    },
    classList: (() => {
      const set = new Set();
      return {
        toggle(name, force) { const on = force === undefined ? !set.has(name) : !!force; on ? set.add(name) : set.delete(name); return on; },
        add(...names) { for (const n of names) set.add(n); },
        remove(...names) { for (const n of names) set.delete(n); },
        contains(name) { return set.has(name); }
      };
    })(),
    replaceChildren(...children) { this.children = children; },
    setAttribute(name, value) { this[name] = value; },
    getAttribute(name) { return this[name]; },
    hasAttribute(name) { return this[name] !== undefined; },
    removeAttribute(name) { delete this[name]; },
    focus() {},
    addEventListener(name, handler) { listeners.set(name, handler); },
    fire(type, attrs = {}) {
      listeners.get(type)?.({type, target: this, preventDefault() {}, ...attrs});
    },
    getBoundingClientRect() { return {left: 0, top: 0, width: 200, height: 100}; }
  };
}

// 页面用 document.createElement 造出来的节点要带标签名，上面的 matches 才认得出 button
const createElementStub = tag => Object.assign(element(), {tagName: String(tag || "").toUpperCase()});

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}

const flush = () => new Promise(done => setImmediate(done));
const jsonResponse = (data, status = 200) => ({ok: status < 300, status, json: async () => data});
const photo = (name = "photo.png") => {
  const file = new Blob(["user image"], {type: "image/png"});
  file.name = name;
  return file;
};

async function openDemo({stream, quiz, perspective, hotspots, inspirations, homeClient, storage, customSpeech, remoteAsr, Audio, AudioContext, createElement = createElementStub,
                         globals = {}, upload = true, visualViewport, avatarFrame = false} = {}) {
  const elements = new Map();
  const browser = element();
  if (storage) browser.localStorage = storage;
  const get = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  // 仅模拟停止按钮在进度条与标题栏间移动的父节点关系。
  const row = className => ({className, append(button) { button.parentElement = this; }});
  get("stop").parentElement = row("reply-meta");
  get("name-detail").parentElement = row("guide-title-row");
  // 头像框：默认测试里没有这张卡（frameEl() 为 null，看山只会站在岛角）。
  // 要验「缩在框里 / 站在外面」的分类时传 avatarFrame，用 frame.shown = false 模拟主内容框让位（display:none → 没有 rects）。
  const frame = avatarFrame ? Object.assign(element(), {
    getClientRects() { return this.shown === false ? [] : [{}]; }
  }) : null;
  const points = [];
  const uploads = [];
  const files = [];
  const requests = [];
  const stops = [];
  const speech = {current: null, getVoices: () => [], cancel() { this.current = null; }, speak(u) { this.current = u; }};
  if (customSpeech) get("read-aloud").setAttribute("data-remote-tts", "true");
  if (remoteAsr) get("mic").setAttribute("data-remote-asr", "true");
  const fetch = async (url, options = {}) => {
    requests.push(url);
    if (url === "/assets/sample-coffee.png" || url === "/assets/sample-ticket.png" || url === "/assets/sample-eaves.jpg") return {ok: true, blob: async () => photo()};
    if (url.endsWith("/inspirations")) return jsonResponse({items: inspirations || []});
    if (url.endsWith("/session")) return jsonResponse({token: "private-test-session", version: 0});
    assert.equal(options.headers.Authorization, "Bearer private-test-session");
    if (url.endsWith("/asr") && typeof remoteAsr === "function") return jsonResponse(await remoteAsr(options));
    const example = url.endsWith("/image?example=eaves");
    if (url.endsWith("/image") || example) {
      const version = Number(options.body.get("version"));
      uploads.push(version);
      files.push(options.body.get("file"));
      return jsonResponse({version, width: 200, height: 100, ...(example ? {example: "eaves"} : {})});
    }
    const body = JSON.parse(options.body);
    if (quiz && url.endsWith("/quiz")) return jsonResponse(await quiz);
    if (perspective && url.endsWith("/perspective")) return jsonResponse({...body, ...await perspective});
    if (hotspots && url.endsWith("/hotspots")) return jsonResponse(await hotspots());
    if (customSpeech && url.endsWith("/speech")) return customSpeech(body, options);
    if (stream && url.endsWith("/point/stream")) return stream(body, options);
    if (url.endsWith("/stop")) { stops.push(body); return jsonResponse({ok: true}); }
    assert.ok(url.endsWith("/point"));
    // Deliberately finish late, even after fetch was aborted.
    const pending = deferred();
    points.push({body, signal: options.signal, expire: () => pending.resolve(jsonResponse({detail: "请重新开始探索。"}, 401)), resolve: result => pending.resolve(jsonResponse({...body, ...result})), fail: () => pending.resolve(Promise.reject(new TypeError("disconnected")))});
    return pending.promise;
  };
  const document = {getElementById: get, createElement,
    querySelectorAll: () => [],
    querySelector: selector => (selector === ".sheet-card" ? get("sheet-card")
      : selector === ".nudge-avatar" ? frame : null)};
  if (homeClient) document.currentScript = {pointAtlasClient: homeClient};
  const docListeners = new Map();
  document.addEventListener = (name, handler) => {
    if (!docListeners.has(name)) docListeners.set(name, []);
    docListeners.get(name).push(handler);
  };
  const opened = [];
  browser.open = (...args) => { opened.push(args); };
  vm.runInNewContext(fs.readFileSync(scriptPath, "utf8"), {
    document,
    window: {...browser, Audio, AudioContext, visualViewport, innerHeight: visualViewport ? 800 : undefined,
      speechSynthesis: speech, SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } }},
    ResizeObserver: class { observe() {} },
    // 跑马灯的 watchTicker 用 MutationObserver 盯着真按钮的变化；页面里还有几处也在用。
    MutationObserver: class { observe() {} disconnect() {} },
    fetch, FormData, Blob, URL, AbortController, TypeError,
    ...(stream ? {TextDecoder, ReadableStream} : {}), ...globals
  });
  await flush();
  const fireDocument = (type, attrs = {}) => {
    const event = {
      type,
      defaultPrevented: false,
      propagationStopped: false,
      immediatePropagationStopped: false,
      preventDefault() { this.defaultPrevented = true; },
      stopPropagation() { this.propagationStopped = true; },
      stopImmediatePropagation() { this.immediatePropagationStopped = true; },
      ...attrs
    };
    for (const handler of docListeners.get(type) || []) handler(event);
    return event;
  };
  const choose = name => {
    const input = get("upload");
    input.files = [photo(name)];
    input.fire("change");
  };
  // 页面不再自带示范图：测试里先替用户选一张图，再开始点选。
  if (upload) {
    choose();
    await flush();
  }
  const clickPoint = (x, y) => {
    browser.fire("click", {isTrusted: true});
    get("surface").fire("click", {detail: 1, clientX: x, clientY: y});
  };
  return {get, points, uploads, stops, clickPoint, speech, files, requests, choose, document, frame, fireDocument, opened, browser};
}

test("教程结束只收起本次屋檐示例未识别的卡片，仍可继续点选", async () => {
  for (const status of ["unclear", "ok", "no_match", "unavailable"]) {
    const {get, browser, clickPoint, points, requests, files} = await openDemo({upload: false});
    get("try-eaves").fire("click", {pointatlasExploreSample: true});
    await flush();
    assert.equal(points.length, 1);
    assert.equal(files[0].name, "sample-eaves.jpg");
    assert.ok(requests.some(url => url.endsWith("/image")));
    assert.deepEqual([points[0].body.x, points[0].body.y], [0.78, 0.54]);
    points[0].resolve({status, detail: "屋脊兽", text: "这次的响应。", mode: "science"});
    await flush();
    const presentation = get("island")["data-state"];
    browser.fire("pointatlas:tutorial-finish");
    if (status === "ok") {
      assert.equal(get("reply").textContent, "这次的响应。");
      assert.equal(get("island")["data-state"], presentation);
      assert.ok(["sheet", "bubble"].includes(presentation));
    } else {
      assert.equal(get("island")["data-state"], "intro");
      clickPoint(120, 40);
      await flush();
      assert.equal(points.length, 2);
    }
  }
});

test("示例后已换落点，教程收尾不能清除后一次的提示", async () => {
  const {get, browser, clickPoint, points} = await openDemo({upload: false});
  get("try-eaves").fire("click", {pointatlasExploreSample: true});
  await flush();
  points[0].resolve({status: "unclear", text: "示例"});
  await flush();
  clickPoint(138, 40);
  await flush();
  points[1].resolve({status: "unclear", text: "再换一个角度看看。"});
  await flush();
  browser.fire("pointatlas:tutorial-finish");
  assert.equal(get("island")["data-state"], "sheet");
  assert.equal(get("reply").textContent, "再换一个角度看看。");
});

test("手机键盘缩小可视区域时抬高输入栏，失焦后恢复", async () => {
  const visualViewport = Object.assign(element(), {height: 480, offsetTop: 20, scale: 1});
  const {get, document} = await openDemo({visualViewport, upload: false});
  const question = get("question");
  const island = get("island");
  const properties = new Map();
  island.style.setProperty = (name, value) => properties.set(name, value);

  visualViewport.fire("resize");
  assert.equal(properties.size, 0);
  document.activeElement = question;
  question.fire("focus");
  assert.equal(island.getAttribute("data-keyboard"), "true");
  assert.equal(properties.get("--keyboard-height"), "480px");
  assert.equal(properties.get("--keyboard-offset"), "300px");
  visualViewport.offsetTop = 50;
  visualViewport.fire("scroll");
  assert.equal(properties.get("--keyboard-offset"), "270px");
  document.activeElement = null;
  question.fire("blur");
  assert.equal(island.getAttribute("data-keyboard"), "false");
  assert.equal(properties.get("--keyboard-offset"), "");
});

test("千问首讲展示知乎依据和真实生成方", async () => {
  const {get, clickPoint, points} = await openDemo();
  clickPoint(60, 40);
  await flush();
  points[0].resolve({status: "ok", detail: "叶脉", mode: "science", narration: "qwen",
    text: "叶脉能够输送水分。", sources: [
      {url: "https://www.zhihu.com/question/1/answer/2", title: "树叶", author: "阿禾", evidence: "叶脉能够输送水分。"}
    ]});
  await flush();
  assert.equal(get("source-credit").textContent, "知乎原文 · 阿禾");
  const rows = get("sources").children;
  assert.equal(rows[2].textContent, "原文线索 · 叶脉能够输送水分。");
  assert.equal(rows[3].textContent, "这段讲述由通义千问根据所列知乎原文片段生成。");
});

test("点一下直接讲述，保留追问与原文出处，不调用浏览器朗读", async () => {
  const {get, clickPoint, points, speech} = await openDemo();
  assert.equal(get("surface").disabled, false);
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
  assert.equal(rows.length, 4);
  assert.equal(rows[0].rel, "noopener noreferrer");
  assert.equal(rows[1].textContent, "作者 · 作者");
  assert.equal(rows[2].textContent, "原文线索 · 手里的纸票");
  assert.equal(rows[3].textContent, "这段讲述由知乎直答根据所列原文片段生成。");
  assert.equal(speech.current, null);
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

test("后端返回 clarify 时展示确认卡和候选芯片，点芯片带名称继续探索", async () => {
  const {get, clickPoint, points} = await openDemo();
  clickPoint(60, 40);
  await flush();
  assert.equal(points[0].body.interaction, "direct");
  points[0].resolve({
    status: "clarify", detail: "咖啡杯", mode: "science",
    text: "你想了解的是咖啡杯吗？", options: ["咖啡杯"], sources: []
  });
  await flush();
  assert.equal(get("reply-label").textContent, "想确认一下");
  assert.deepEqual(get("options").children.map(b => b.textContent), ["咖啡杯"]);
  assert.doesNotMatch(get("sheet").textContent, /未能完成/);
  get("options").children[0].fire("click");
  await flush();
  assert.equal(points[1].body.question, "咖啡杯");
  assert.equal(points[1].body.interaction, "direct");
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
  assert.equal(get("source-credit").textContent, "");
  assert.equal(get("source-box").classList.contains("has-credit"), false);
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

async function openHomeChat(globals = {}) {
  const lists = [];
  const demo = await openDemo({globals, homeClient: {
    controls: {}, getSession: async () => ({token: "private-test-session"}), invalidateSession() {},
    getInspirations: async () => ({items: []})
  }, createElement(tag) {
    const node = createElementStub(tag);
    if (tag === "ol") lists.push(node);
    return node;
  }});
  const rows = ({visibleOnly = false} = {}) => lists.find(node => node.id === "chat-list").children
    .filter(li => !visibleOnly || !li.hidden).map(li => ({
      role: li["data-role"], kind: li["data-kind"], round: li["data-round"],
      text: li.children.at(-1).children.at(-1).textContent
    }));
  const tap = async () => { demo.clickPoint(80, 40); await flush(); };
  const speakers = () => lists.find(node => node.id === "chat-list").children
    .filter(li => li["data-kind"] === "reply").map(li => li.children.at(-1).children[0].textContent);
  return {...demo, rows, tap, speakers};
}

test("主页区分检索中断和无匹配，重试后清掉上轮错误，文字输入一直可用", async () => {
  const {get, tap, points} = await openHomeChat();
  await tap();
  points[0].resolve({status: "unavailable", detail: "茶杯", text: "我暂时连不上知乎。", guide: "网络打了个盹儿。"});
  await flush();
  assert.equal(get("guide")["data-lookup-outcome"], "unavailable");
  assert.equal(get("peek-title").textContent, "这次没查完");
  assert.match(get("reply").textContent, /茶杯/);
  assert.equal(get("guide-nudge").hidden, true);
  assert.equal(get("retry").textContent, "重新查询");
  assert.equal(get("question-form")["data-collapsed"], "false");
  get("retry").fire("click");
  await flush();
  points[1].resolve({status: "no_match", detail: "茶杯", text: "这里还没有适合讲给你听的依据。"});
  await flush();
  assert.equal(get("peek-title").textContent, "没找到合适的原文");
  assert.match(get("reply").textContent, /换个问法/);
  assert.equal(get("retry").textContent, "再找一次");
  get("retry").fire("click");
  await flush();
  points[2].resolve(finding("茶杯"));
  await flush();
  assert.equal(get("guide")["data-lookup-outcome"], undefined);
  assert.equal(get("peek-title").textContent, "茶杯");
  assert.equal(get("question-form")["data-collapsed"], "false");
});

test("手机检索失败后直接填写新名称，重试查询新物品，数字未被识别时提示换名", async () => {
  const {get, tap, points, rows} = await openHomeChat({window: {innerWidth: 390, addEventListener() {}}});
  const failed = {status: "unavailable", detail: "茶杯", text: "我暂时连不上知乎。"};
  await tap();
  points[0].resolve(failed);
  await flush();
  assert.match(get("reply").textContent, /茶杯/);
  assert.match(get("question").placeholder, /新名称/);
  get("question").value = "桌子";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[1].body.question, "桌子");
  assert.equal(points[1].body.rename, true);
  assert.equal(points[1].body.x, points[0].body.x);
  points[1].resolve({...failed, detail: "桌子"});
  await flush();
  assert.match(get("reply").textContent, /桌子/);
  get("retry").fire("click");
  await flush();
  assert.equal(points[2].body.rename, true);
  assert.equal(points[2].body.question, "桌子");
  points[2].resolve({status: "no_match", detail: "桌子", text: "这里还没有适合讲给你听的依据。"});
  await flush();
  get("question").value = "666";
  get("question").fire("keydown", {key: "Enter"});
  await flush();
  assert.equal(points[3].body.rename, true);
  points[3].resolve({status: "unclear", detail: "", text: "可以填一个物品或部位的名字，也可以再指一处。"});
  await flush();
  assert.doesNotMatch(get("reply").textContent, /茶杯|桌子/);
  assert.match(get("reply-heading").textContent, /换个物品名/);
  assert.equal(get("zoom-detail").hidden, true);
  assert.deepEqual(rows().filter(row => row.role === "user").map(row => row.text), ["茶杯", "桌子", "666"]);
});

test("主页失败后重试和问句保留语境，失败回复不把上轮标签当作本轮问题", async () => {
  const {get, tap, points} = await openHomeChat();
  const failed = {status: "unavailable", detail: "茶杯", text: "我暂时连不上知乎。"};
  await tap();
  points[0].resolve(failed);
  await flush();
  for (const text of ["它是什么材质", "为什么杯口是圆的？", "有什么用", "再试一次", "重试"]) {
    get("question").value = text;
    get("question-form").fire("submit");
    await flush();
    assert.equal(points.at(-1).body.question, text);
    assert.equal(points.at(-1).body.rename, undefined, text);
    points.at(-1).resolve(failed);
    await flush();
    assert.doesNotMatch(get("reply").textContent, /茶杯/);
  }
  get("question").value = "桌子";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points.at(-1).body.rename, true);
  points.at(-1).resolve(failed); // 兼容仍回传前一个标签的旧服务
  await flush();
  assert.doesNotMatch(get("reply").textContent, /茶杯/);
  get("retry").fire("click");
  await flush();
  points.at(-1).resolve(finding("桌子"));
  await flush();
  assert.doesNotMatch(get("question").placeholder, /新名称/);
  get("question").value = "木头";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points.at(-1).body.rename, undefined, "恢复成功后短词也是追问");
});

test("主页浏览器语音草稿在检索失败后同样可改名", async () => {
  const time = fakeClock();
  class SpeechRecognition {
    start() { this.onstart(); this.onresult({results: [[{transcript: "木桌。"}]]}); this.onend(); }
  }
  const {get, tap, points, rows} = await openHomeChat({...time.globals, window: {SpeechRecognition, addEventListener() {}}});
  await tap();
  points[0].fail();
  await flush();
  get("mic").fire("pointerdown", {pointerId: 1});
  time.advance(500);
  get("mic").fire("pointerup", {pointerId: 1});
  get("question-form").fire("submit");
  await flush();
  assert.equal(rows().at(-1).kind, "voice");
  assert.equal(points[1].body.question, "木桌。");
  assert.equal(points[1].body.rename, true);
});

test("主页按住说话的自动发送会区分新名称和对当前物品的追问", async () => {
  const time = fakeClock();
  let processor;
  class AudioContext {
    createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
    createScriptProcessor() { return processor = {connect() {}, disconnect() {}}; }
  }
  const words = ["桌子", "它是木头做的吗"];
  const {get, clickPoint, points} = await openDemo({
    globals: {...time.globals, navigator: {mediaDevices: {getUserMedia: async () => ({getTracks: () => []})}}},
    homeClient: {getSession: async () => ({token: "private-test-session"}), getInspirations: async () => ({items: []})},
    remoteAsr: () => ({text: words.shift(), emotion: "curious"}), AudioContext
  });
  const say = async () => {
    get("mic").fire("pointerdown", {pointerId: 1});
    time.advance(500);
    await flush();
    processor.onaudioprocess({inputBuffer: {getChannelData: () => new Float32Array(4096)}});
    get("mic").fire("pointerup", {pointerId: 1});
    await flush();
  };
  clickPoint(80, 40);
  await flush();
  points[0].resolve({status: "no_match", detail: "茶杯", text: "这里还没有适合讲给你听的依据。"});
  await flush();
  await say();
  assert.equal(points[1].body.rename, true);
  assert.equal(points[1].body.question, "桌子");
  assert.equal(points[1].body.emotion, "curious");
  points[1].resolve({status: "unavailable", detail: "桌子", text: "我暂时连不上知乎。"});
  await flush();
  await say();
  assert.equal(points[2].body.question, "它是木头做的吗");
  assert.equal(points[2].body.rename, undefined);
});

test("主页点图看不清时只留结果卡，后续历史保留原文，填写名称后恢复成功讲解", async () => {
  const {get, points, rows, tap} = await openHomeChat();
  const text = "从这个角度，看山只看到了它的一小部分，还没认出来。";
  const guide = "不知道它叫什么也没关系～可以点下面「放大这里再指」！";
  await tap();
  assert.deepEqual(rows(), []);
  points[0].resolve({status: "unclear", text, guide});
  await flush();
  assert.deepEqual(rows(), []);
  assert.equal(get("guide")["data-point-unclear"], "true");
  assert.equal(get("guide-nudge-card").hidden, true);
  assert.equal(get("reply-label").textContent, "还没看清");
  assert.equal(get("reply-heading").textContent, "可以再指近一点");
  assert.equal(get("reply").textContent, text);
  assert.equal(get("zoom-detail").hidden, false);
  get("question").value = "杯沿";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[1].body.rename, true);
  assert.deepEqual(rows(), [
    {role: "kanshan", kind: "guide", round: "1", text: text + " " + guide},
    {role: "user", kind: "type", round: "2", text: "杯沿"}
  ]);
  points[1].resolve({...finding("杯沿"), guide: "再看看杯底吧。"});
  await flush();
  assert.equal(get("guide")["data-point-unclear"], undefined);
  assert.equal(get("guide-nudge-card").hidden, false);
  assert.equal(get("guide-nudge").textContent, "再看看杯底吧。");
  assert.equal(get("source-credit").textContent, "知乎原文 · 作者甲");
});

test("本机识图不可用兼容新错误码和旧提示，只引导手动填名，普通模糊仍可放大", async () => {
  const {get, points, rows, tap} = await openHomeChat();
  for (const result of [
    {vision_unavailable: true, text: "识图服务暂时关闭，请填名。"},
    {text: "这台设备的本机识图功能暂时不可用。你可以输入物品或细节的名字，继续找故事。"},
    {text: "设备上的细节识别模型暂时不可用。可以告诉我你指的是什么，或重新启动探索网页。"}
  ]) {
    await tap();
    points.at(-1).resolve({status: "unclear", guide: "放大再指，或换个角度重拍。", ...result});
    await flush();
    assert.equal(get("reply-heading").textContent, "告诉我它叫什么");
    assert.equal(get("reply-label").textContent, "识图暂不可用");
    assert.equal(get("reply").textContent, "暂时无法识图，输入物品名就能继续。");
    assert.equal(get("zoom-detail").hidden, true);
    assert.equal(get("name-detail").hidden, false);
    assert.equal(get("question-form")["data-editing-name"], "true");
    assert.equal(get("question").disabled, false);
    assert.equal(get("resume-live")["data-emphasis"], "false");
    assert.doesNotMatch(get("guide-nudge").textContent + get("kanshan-whisper").textContent, /重拍|放大/);
  }
  await tap();
  points.at(-1).resolve({status: "unclear", text: "刚才的画面有点糊。", photo_quality: "blurry"});
  await flush();
  assert.equal(get("reply-heading").textContent, "画面有点模糊");
  assert.equal(get("zoom-detail").hidden, false);
  assert.equal(rows().some(row => row.role === "user"), false);
});

test("连续识图故障只显示当前提示，补名时恢复一条历史，不跨用户输入合并", async () => {
  const {get, points, rows, tap} = await openHomeChat();
  const text = "暂时无法识图，输入物品名就能继续。";
  const failVision = async () => {
    await tap();
    points.at(-1).resolve({status: "unclear", vision_unavailable: true, text: "本机识别暂不可用。"});
    await flush();
    assert.equal(get("reply").textContent, text);
  };
  for (let i = 0; i < 3; i++) {
    await failVision();
    assert.deepEqual(rows({visibleOnly: true}), []);
    assert.equal(rows().length, Math.min(i, 1));
  }
  get("question").value = "茶杯";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points.at(-1).body.rename, true);
  const history = [
    {role: "kanshan", kind: "guide", round: "1", text},
    {role: "user", kind: "type", round: "4", text: "茶杯"}
  ];
  assert.deepEqual(rows({visibleOnly: true}), history);
  points.at(-1).resolve({...finding("茶杯"), guide: "看看杯沿。"});
  await flush();
  await failVision();
  await failVision();
  const visible = rows({visibleOnly: true});
  assert.deepEqual(visible.slice(0, 2), history);
  assert.equal(visible.filter(row => row.text === text).length, 1);
  assert.equal(visible.at(-1).kind, "reply");
  await tap();
  points.at(-1).resolve({status: "unclear", text: "画面有点糊。", photo_quality: "blurry"});
  await flush();
  assert.equal(get("reply").textContent, "画面有点糊。");
  assert.deepEqual(rows({visibleOnly: true}).filter(row => row.text === text).map(row => row.round), ["1", "5"]);
});

test("无名点选失败或断网不补占位，成功后保留物品名、快捷追问和真实键入的“这里。”", async () => {
  const {get, points, tap, rows} = await openHomeChat();
  await tap();
  points.at(-1).fail();
  await flush();
  assert.equal(get("retry").hidden, false);
  for (const [status, detail] of [["unavailable", "这里。"], ["no_match", "这里"], ["no_match", ""]]) {
    await tap();
    points.at(-1).resolve({status, detail, guide: "可以换个问题。", text: "这次没有找到。" });
    await flush();
    assert.equal(get("guide-nudge-card").hidden, false);
  }
  assert.equal(rows().some(row => row.role === "user"), false);
  await tap();
  points.at(-1).resolve({...finding("小孔"), followups: ["它有什么用？"]});
  await flush();
  get("options").children[0].fire("click");
  await flush();
  points.at(-1).resolve(finding("小孔"));
  await flush();
  get("question").value = "这里。";
  get("question-form").fire("submit");
  await flush();
  assert.deepEqual(rows().filter(row => row.role === "user").map(row => [row.kind, row.text]),
    [["point", "小孔"], ["followup", "它有什么用？"], ["type", "这里。"]]);
  points.at(-1).resolve({status: "unclear", text: "请告诉我名字。", guide: "请再说一次。"});
  await flush();
  assert.equal(get("guide-nudge-card").hidden, false);
});

test("主页有麦克风时也常驻输入和发送，中文选词回车不误发，连续追问与重试后仍可打字", async () => {
  const {get, points, tap} = await openHomeChat({window: {SpeechRecognition: class {}, addEventListener() {}}});
  const form = get("question-form");
  const question = get("question");
  const ask = get("ask");
  form.requestSubmit = button => { assert.equal(button, ask); form.fire("submit"); };
  const checkDock = () => {
    assert.equal(form["data-collapsed"], "false");
    assert.equal(get("mic").hidden, false);
    assert.equal(get("voice-dock").hidden, false);
    assert.equal(get("typing-toggle").hidden, true);
    assert.equal(ask.hidden, false);
  };
  await tap();
  points[0].resolve(finding("小孔"));
  await flush();
  checkDock();
  let focused = false;
  question.focus = () => { focused = true; };
  get("mic").fire("click", {detail: 0});
  assert.equal(focused, true);
  checkDock();
  question.fire("compositionstart");
  question.value = "wei";
  question.fire("input");
  assert.equal(ask.disabled, true);
  question.fire("keydown", {key: "Enter", isComposing: true});
  form.fire("submit");
  question.value = "为什么有孔？";
  question.fire("compositionend");
  question.fire("keydown", {key: "Enter", keyCode: 229});
  question.fire("keydown", {key: "Enter", repeat: true});
  await flush();
  assert.equal(points.length, 1);
  assert.equal(ask.disabled, false);
  question.fire("keydown", {key: "Enter"});
  await flush();
  checkDock();
  assert.equal(points.length, 2);
  assert.equal(points[1].body.question, "为什么有孔？");
  points[1].resolve(finding("小孔"));
  await flush();
  checkDock();
  assert.equal(question.disabled, false);
  question.value = "谁打的孔？";
  question.fire("input");
  form.fire("submit");
  await flush();
  assert.equal(points[2].body.question, "谁打的孔？");
  points[2].fail();
  await flush();
  checkDock();
  get("retry").fire("click");
  await flush();
  points[3].fail();
  await flush();
  checkDock();
  assert.equal(question.disabled, false);
  question.value = "还能接着问吗？";
  question.fire("input");
  assert.equal(ask.disabled, false);
});

test("主页语音转写的“这里”按真实消息保留，语音提交后仍可用键盘", async () => {
  const time = fakeClock();
  class SpeechRecognition {
    start() { this.onstart(); this.onresult({results: [[{transcript: "这里"}]]}); this.onend(); }
  }
  const {get, points, tap, rows} = await openHomeChat({...time.globals, window: {SpeechRecognition, addEventListener() {}}});
  await tap();
  points[0].resolve(finding("小孔"));
  await flush();
  get("mic").fire("pointerdown", {pointerId: 1});
  time.advance(500);
  get("mic").fire("pointerup", {pointerId: 1});
  assert.equal(get("question-form")["data-collapsed"], "false");
  get("question-form").fire("submit");
  await flush();
  assert.deepEqual(rows().at(-1), {role: "user", kind: "voice", round: "2", text: "这里"});
  assert.equal(points[1].body.question, "这里");
  points[1].resolve(finding("小孔"));
  await flush();
  assert.equal(get("question-form")["data-collapsed"], "false");
  assert.equal(get("question").disabled, false);
  get("question").value = "再讲一遍好吗？";
  get("question").fire("input");
  get("question").fire("keydown", {key: "Enter"});
  await flush();
  assert.equal(points[2].body.question, "再讲一遍好吗？");
  points[2].resolve(finding("小孔"));
  await flush();
  assert.equal(get("question-form")["data-collapsed"], "false");
});

test("嵌入主页时共用首屏灵感、会话和足迹写入，离开时只由主页释放", async t => {
  const homeCalls = [];
  t.mock.method(global, "fetch", async url => {
    homeCalls.push(url);
    if (url.endsWith("/session")) return Response.json({token: "private-test-session"});
    return Response.json({items: [{title: "为什么屋顶有小兽？", hint: "找找屋檐", tag: "古建"}]});
  });
  const homeClient = await import("../../pointatlas-home/src/lib/api.js?embedded");
  await Promise.all([homeClient.getInspirations(), homeClient.getSession()]);
  const {get, browser, requests, uploads} = await openDemo({homeClient});
  assert.deepEqual(uploads, [1]);
  assert.equal(get("hot-sparks-list").children.length, 1);
  browser.fire("pointatlas:memory-updated", {detail: {memory: {treasure_history: [{target: "屋脊兽"}]}}});
  browser.fire("pointatlas:quest-changed", {detail: {quest: null}});
  browser.fire("pointatlas:memory-updated", {detail: {reset: true}});
  browser.fire("pagehide", {persisted: true});
  await flush();
  assert.deepEqual(homeCalls, ["/api/explore/inspirations", "/api/explore/session"]);
  assert.deepEqual(requests.filter(url => url.startsWith("/api/explore/")), ["/api/explore/image"]);
});

test("主页续期后再次点选，先把当前照片恢复到新会话，再请求原点位", async () => {
  let token = "first";
  const homeClient = {getSession: async () => ({token}), getInspirations: async () => ({items: []})};
  const trace = [];
  const fetch = async (url, options) => {
    if (!url.startsWith("/api/explore/")) return jsonResponse({});
    trace.push([url.split("/").pop(), options.headers.Authorization]);
    if (url.endsWith("/image")) return jsonResponse({version: Number(options.body.get("version"))});
    return jsonResponse({...JSON.parse(options.body), status: "unclear", text: "稍微换个角度。"});
  };
  const {clickPoint} = await openDemo({homeClient, globals: {fetch}});
  token = "renewed";
  clickPoint(120, 60);
  await flush();
  assert.deepEqual(trace, [["image", "Bearer first"], ["image", "Bearer renewed"], ["point", "Bearer renewed"]]);
});

test("内嵌探索的旧记忆读取晚到时，不能覆盖主页刚点亮的寻宝足迹", async () => {
  const old = deferred();
  const homeClient = {getSession: async () => ({token: "test"}), getInspirations: async () => ({items: []})};
  const writes = [];
  const storage = {getItem: () => null, setItem: (key, value) => writes.push(key)};
  let reading = false;
  const fetch = async (url, options) => {
    if (!url.startsWith("/api/explore/")) return jsonResponse({});
    if (url.endsWith("/image")) return jsonResponse({version: 1});
    if (url.endsWith("/memory")) { reading = true; return old.promise; }
    return jsonResponse({...JSON.parse(options.body), status: "ok", mode: "science", text: "屋檐上有小兽。", detail: "屋脊兽"});
  };
  const {clickPoint, get, browser} = await openDemo({homeClient, storage, globals: {fetch}});
  clickPoint(120, 60);
  await flush();
  assert.equal(reading, true);
  browser.fire("pointatlas:memory-updated", {detail: {memory: {treasure_history: [{target: "屋脊兽"}]}}});
  old.resolve(jsonResponse({memory: {treasure_history: []}}));
  await flush();
  assert.match(get("memory-stats").textContent, /1 处寻宝足迹/);
  assert.ok(!writes.includes("pointatlas.companion.memory.v1"));
});

test("后退恢复页面后等再次点选才恢复图片，不向空会话请求识别", async () => {
  const {browser, uploads, points, clickPoint} = await openDemo();
  browser.fire("pagehide", {persisted: true});
  browser.fire("pageshow", {persisted: true});
  await flush();
  assert.deepEqual(uploads, [1]);
  clickPoint(150, 30);
  await flush();
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(points.length, 1);
  assert.equal(points[0].body.version, 2);
  assert.equal(points[0].body.x, .75);
  points[0].resolve({status: "unclear", text: "还没看清。"});
  await flush();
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

test("手机上滑展开对话后，切到桌面双栏再返回仍保留讲稿和原点位", async () => {
  for (const [width, height] of [[390, 844], [932, 430]]) {
    const viewport = Object.assign(element(), {innerWidth: width, innerHeight: height});
    const {get, clickPoint, points} = await openDemo({globals: {
      window: viewport
    }});
    clickPoint(52, 48);
    await flush();
    points[0].resolve({status: "no_match", detail: "杯子把手", mode: "observation", text: "换个细节吧。", sources: []});
    await flush();
    const handle = get("drawer-handle");
    if (get("island")["data-state"] === "bubble") handle.fire("click");
    assert.equal(get("island")["data-state"], "sheet");
    handle.fire("pointerdown", {clientY: 580});
    handle.fire("pointermove", {clientY: 520});
    handle.fire("pointerup", {clientY: 510});
    handle.fire("click");
    assert.equal(get("call")["data-chat-full"], "true");
    assert.equal(get("island")["data-state"], "sheet");
    Object.assign(viewport, {innerWidth: 1440, innerHeight: 900});
    viewport.fire("resize");
    assert.equal(get("call")["data-chat-full"], undefined);
    Object.assign(viewport, {innerWidth: width, innerHeight: height});
    viewport.fire("resize");
    assert.equal(get("island")["data-state"], "sheet");
    assert.equal(get("peek-title").textContent, "杯子把手");
    assert.equal(points.length, 1);
  }
});

test("桌面双栏和手机上下排版都为工具留出空间，照片保持原比例", async () => {
  for (const [left, top, space] of [[200, 0, 66], [0, 80, 4]]) {
    const {get, clickPoint} = await openDemo({globals: {
      getComputedStyle: () => ({getPropertyValue: key => key === "--tools-space" ? space + "px" : ""})
    }});
    get("stage").getBoundingClientRect = () => ({left: 0, top: 0, bottom: 180, width: 200, height: 180});
    get("island").getBoundingClientRect = () => ({left, top, width: 200, height: 100});
    clickPoint(60, 40);
    await flush();
    const photo = get("photo").style;
    assert.equal(parseFloat(photo.width), 2 * parseFloat(photo.height));
    const edge = left === 0 ? top : 180;
    assert.equal(parseFloat(photo.top) + parseFloat(photo.height) + 26 + 12 + space, edge);
  }
});

test("手机在没有原文时改名，直接展开对话和名称输入框", async () => {
  const {get, clickPoint, points} = await openDemo({globals: {window: {innerWidth: 390, addEventListener() {}}}});
  clickPoint(52, 48);
  await flush();
  points[0].resolve({status: "no_match", detail: "屋脊兽", mode: "observation", text: "换个细节吧。", sources: []});
  await flush();
  get("name-detail").fire("click");
  assert.equal(get("call").getAttribute("data-chat-full"), "true");
  assert.equal(get("question-form").getAttribute("data-editing-name"), "true");
  assert.equal(get("question-form").getAttribute("data-collapsed"), "false");
});

test("无匹配后可以改名，断线重试保留改名意图，追问恢复仍使用新名称", async () => {
  const {get, points, uploads, clickPoint} = await openDemo();
  clickPoint(100, 70);
  await flush();
  points[0].resolve({status: "no_match", detail: "头盔", text: "还没有合适的文章。", query: "头盔"});
  await flush();
  assert.equal(get("source-credit").textContent, "");
  // 只翻到检索词、没有知乎原文时不标记 has-credit（胶囊保留用于改名称与文件名）。
  assert.equal(get("source-box").classList.contains("has-credit"), false);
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
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-line-front.png");
  clickPoint(50, 45);
  await flush();
  assert.equal(get("guide")["data-mood"], "looking");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-line-profile.png");
  points[0].resolve({
    status: "ok", detail: "北京站", mode: "story", narration: "zhida",
    region: [0.15, 0.35, 0.25, 0.2], text: "作者讲起老站台。", sources: []
  });
  await flush();
  assert.equal(get("guide")["data-mood"], "story");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-line-front.png");
  assert.equal(get("reply-heading").textContent, "北京站");
  assert.equal(get("trail-list").children.length, 1);
  assert.equal(get("trail-list").children[0].textContent, "北京站");
  clickPoint(170, 60);
  await flush();
  points[1].resolve({status: "unclear", detail: "", text: "这里还没看清。"});
  await flush();
  assert.equal(get("guide")["data-mood"], "curious");
  assert.equal(get("avatar")["data-pose"], "/assets/kanshan-line-side.png");
  assert.equal(get("region-halo").hidden, true);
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

test("刷新忽略旧照片与对话，新图从首个点位开始并继续同图追问", async () => {
  const legacy = {...finding("保温杯", "杯壁有夹层。", "阿禾"), dialogue: "a".repeat(32), version: 3, selection: 6};
  let reads = 0, writes = 0;
  const homeClient = {
    dialogue: {read() { reads++; return {answer:legacy, photo:"data:image/jpeg;base64,YQ=="}; }, remember() { writes++; }},
    getInspirations: async () => ({items: []}),
    getSession: async () => ({token: "private-test-session", restored: legacy.dialogue})
  };
  const {get, points, requests, uploads, choose, clickPoint} = await openDemo({homeClient, upload:false});
  assert.equal(reads, 0);
  assert.equal(get("reply").textContent, "");
  assert.equal(get("source-credit").textContent, "");
  assert.equal(get("surface").disabled, true);
  assert.deepEqual(requests, []);
  choose("新照片.png");
  await flush();
  clickPoint(60, 40);
  await flush();
  assert.equal(points[0].body.version, 1);
  assert.equal(points[0].body.selection, 1);
  points[0].resolve({...finding("茶杯"), dialogue:"b".repeat(32)});
  await flush();
  get("question").value = "它有什么用？";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points.length, 2);
  assert.equal(points[1].body.question, "它有什么用？");
  assert.equal(points[1].body.version, 1);
  assert.equal(points[1].body.selection, 2);
  assert.deepEqual(uploads,[1]);
  assert.equal(writes,0);
});

test("离线横幅与服务探测共用结果，儿童只提示找家长，恢复后收起", async () => {
  const {browser,get,requests} = await openDemo({upload:false});
  browser.fire("offline");
  assert.match(get("net-banner").textContent,/家长/);
  assert.doesNotMatch(get("net-banner").textContent,/示例/);
  browser.fire("pointatlas:health", {detail:{ok:false}});
  assert.equal(get("net-banner").hidden,false);
  assert.match(get("net-banner").textContent,/家长/);
  get("call").setAttribute("data-user-mode","parent");
  browser.fire("pointatlas:health", {detail:{ok:false}});
  assert.doesNotMatch(get("net-banner").textContent,/家长/);
  browser.fire("pointatlas:health", {detail:{ok:true}});
  assert.equal(get("net-banner").hidden,true);
  assert.equal(requests.some(path => path.endsWith("/health")), false);
});

test("独立页复核与家长验证互斥，旧后端不放行，返回前台重新检查且不清照片", async t => {
  const {mountSoloGate} = await import("../../frontend/assets/solo-gate.mjs");
  t.mock.timers.enable({apis:["setTimeout"]});
  globalThis.document = new EventTarget();
  globalThis.window = new EventTarget();
  t.after(() => { delete globalThis.document; delete globalThis.window; });
  const requests = [];
  t.mock.method(globalThis, "fetch", (path, {signal}) =>
    new Promise(resolve => requests.push({path, signal, reply: data => resolve({ok:true, json:async () => data})})));
  const parent = new EventTarget();
  const dialog = Object.assign(new EventTarget(), {
    open: false,
    showModal() { this.open = true; },
    close() { this.open = false; },
    querySelector: () => parent
  });
  let mode = "child", restricted;
  const call = {getAttribute: () => mode}, nav = {}, pending = {};
  const gate = mountSoloGate({call, nav, dialog, pending, openSoloGate: () => gate.suspend(),
    setExploreRestricted: on => { restricted = on; }});
  const snapshot = () => [call.inert, nav.inert, restricted, dialog.open];
  const ready = {app:"ok", moderation:"ready", moderation_reason:"qwen"};
  assert.deepEqual(snapshot(), [true, true, true, false]);
  assert.equal(requests[0].path, "/api/explore/health");
  requests[0].reply({app:"ok", moderation:"ready"});
  await flush();
  assert.deepEqual(snapshot(), [true, true, true, true]);
  assert.equal(dialog.dispatchEvent(new Event("cancel", {cancelable:true})), false);
  parent.dispatchEvent(new Event("click"));
  assert.deepEqual(snapshot(), [true, true, true, false]);
  document.dispatchEvent(new Event("visibilitychange"));
  requests.at(-1).reply(null);
  await flush();
  assert.equal(dialog.open, false);
  gate.resume();
  assert.equal(dialog.open, true);
  parent.dispatchEvent(new Event("click"));
  mode = "parent";
  window.dispatchEvent(new Event("pointatlas:mode-changed"));
  assert.deepEqual(snapshot(), [false, false, false, false]);
  mode = "child";
  window.dispatchEvent(new Event("pointatlas:mode-changed"));
  assert.deepEqual(snapshot(), [true, true, true, false]);
  requests.at(-1).reply(ready);
  await flush();
  assert.deepEqual(snapshot(), [false, false, false, false]);
  document.dispatchEvent(new Event("visibilitychange"));
  assert.deepEqual(snapshot(), [true, true, false, false]);
  const stale = requests.at(-1);
  window.dispatchEvent(new Event("offline"));
  assert.equal(stale.signal.aborted, true);
  stale.reply(ready);
  await flush();
  assert.deepEqual(snapshot(), [true, true, true, true]);
  window.dispatchEvent(new Event("online"));
  requests.at(-1).reply(ready);
  await flush();
  assert.deepEqual(snapshot(), [false, false, false, false]);
});

test("家长识别完成即关闭出处流程，后续检索和停止仍在结果卡内工作", async () => {
  const {calls, stream} = controlledStreams();
  const {get, clickPoint, document} = await openDemo({stream});
  get("call").setAttribute("data-user-mode","parent");
  const meta = element(), parent = element(), slot = get("vf-meta-slot");
  meta.parentNode = parent;
  parent.appendChild = slot.appendChild = function(node) { node.parentNode = this; };
  const query = document.querySelector;
  document.querySelector = selector => selector === ".reply-meta" ? meta : query(selector);
  clickPoint(60,40);
  await flush();
  assert.equal(get("call")["data-vision-float"],"true");
  assert.equal(meta.parentNode,slot);
  calls[0].emit("stage",{stage:"vision"});
  await flush();
  assert.equal(get("vision-float").hidden,false);
  calls[0].emit("recognized",{detail:"杯沿"});
  await flush();
  assert.equal(get("vision-float").hidden,true);
  assert.equal(meta.parentNode,parent);
  calls[0].emit("searching",{query:"杯沿"});
  await flush();
  assert.equal(get("vision-float").hidden,true);
  assert.equal(get("reply-label").textContent,"正在查知乎");
  get("stop").fire("click");
  await flush();
  assert.equal(calls[0].signal.aborted,true);
});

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
  assert.notEqual(get("reply-label").textContent, "已认出细节");
  call.bytes(frame.subarray(split));
  await flush();
  assert.equal(get("reply-label").textContent, "已认出细节");
  assert.equal(get("reply-heading").textContent, "胡须");
  assert.match(get("reply").textContent, /正在去知乎/);
  assert.match(get("kanshan-whisper").textContent, /胡须/);
  call.emit("searching", {query: "猫 胡须"});
  await flush();
  assert.equal(get("reply-label").textContent, "正在查知乎");
  assert.match(get("reply").textContent, /猫 胡须/);
  call.emit("matched", {author: "作者甲", title: "谈胡须", kind: "story"});
  await flush();
  assert.equal(get("reply-label").textContent, "正在读原文片段");
  assert.equal(get("reply-heading").textContent, "谈胡须");
  assert.match(get("kanshan-whisper").textContent, /作者甲/);
  assert.equal(get("photo-pins").children.length, 0);
  assert.equal(get("save-note").disabled, true);
  call.emit("result", {...call.body, ...finding("胡须")});
  await flush();
  assert.equal(get("reply").textContent, "胡须的讲述");
  assert.equal(get("save-note").disabled, false);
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
    assert.equal(get("save-note").disabled, true);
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
  const {get, uploads, clickPoint, choose} = await openDemo({stream});
  clickPoint(20, 40);
  await flush();
  clickPoint(170, 40);
  await flush();
  assert.equal(calls[0].signal.aborted, true);
  calls[1].emit("recognized", {detail: "新细节", region: [0.8, 0.3, 0.1, 0.2]});
  calls[0].emit("recognized", {detail: "迟到旧细节"});
  calls[0].emit("result", {...calls[0].body, ...finding("旧细节")});
  await flush();
  assert.equal(get("reply-heading").textContent, "新细节");
  assert.equal(get("photo-pins").children.length, 0);
  choose("next.png");
  calls[1].emit("error", {status: 401, detail: "过期"});
  await flush();
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(get("reply-label").textContent, "准备好了");
  assert.equal(get("region-halo").hidden, true);
  assert.equal(get("retry").hidden, true);
});

test("SSE 401 恢复当前图片，断流重试复用原选择", async () => {
  const {calls, stream} = controlledStreams();
  const {get, files, clickPoint, choose} = await openDemo({stream});
  choose("next.png");
  await flush();
  clickPoint(80, 40);
  await flush();
  calls[0].emit("error", {status: 401, detail: "过期"});
  await flush();
  assert.deepEqual(files.map(f => f.name), ["photo.png", "next.png", "next.png"]);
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

test("不再带任何示范图：没摄像头时只有空状态提示，选一张图才开始探索", async () => {
  const {get, files, uploads, requests, points, clickPoint, choose} = await openDemo({upload: false});
  assert.equal(get("empty").hidden, false);
  assert.equal(get("subject").src, undefined);
  assert.equal(get("surface").disabled, true);
  assert.equal(uploads.length, 0);
  assert.ok(!requests.some(url => url.includes("sample-")));
  choose("我的照片.png");
  await flush();
  assert.equal(get("empty").hidden, true);
  assert.equal(get("subject").src.startsWith("blob:"), true);
  assert.equal(get("subject").alt, "你选来探索的图片");
  assert.deepEqual(files.map(f => f.name), ["我的照片.png"]);
  assert.deepEqual(uploads, [1]);
  assert.equal(get("surface").disabled, false);
  assert.match(get("reply").textContent, /好奇/);
  clickPoint(100, 50);
  await flush();
  assert.equal(points[0].body.x, .5);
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
  const {get, points, clickPoint, choose} = await openDemo();
  assert.equal(get("save-note").disabled, true);
  clickPoint(10, 20);
  await flush();
  points[0].resolve({status: "no_match", detail: "杯沿", text: "没有找到出处。"});
  await flush();
  assert.equal(get("save-note").disabled, true);
  for (let i = 1; i <= 7; i++) {
    clickPoint(20 * i, 30);
    await flush();
    points[i].resolve(finding("细节" + i));
    await flush();
    assert.equal(get("save-note").disabled, false);
  }
  assert.deepEqual(get("photo-pins").children.map(pin => pin.textContent), ["1", "2", "3", "4", "5", "6"]);
  assert.deepEqual(get("trail-list").children.map(chip => chip.textContent), ["细节7", "细节6", "细节5", "细节4", "细节3", "细节2"]);
  choose("next.png");
  assert.equal(get("save-note").disabled, true);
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

test("刘看山小窗可点按打招呼、可拖到别处，飘动开关切换状态", async () => {
  const control = element();
  const window = Object.assign(control, {innerWidth: 1280, innerHeight: 800});
  const {get} = await openDemo({globals: {window}});
  assert.equal(get("avatar")["data-float"], "true");
  assert.equal(get("float-toggle").textContent, "飘动");
  // 待命时停靠在灵动岛右上角
  assert.equal(get("avatar")["data-away"], "false");
  assert.equal(get("avatar").style.transform, "translate(6px, -86px)");
  get("kanshan-body").fire("click");
  assert.equal(get("avatar")["data-hop"], "true");
  assert.match(get("kanshan-whisper").textContent, /点一下画面/);
  get("kanshan-body").fire("pointerdown", {button: 0, clientX: 230, clientY: 200});
  control.fire("pointermove", {pointerType: "mouse", clientX: 234, clientY: 203});
  assert.notEqual(get("avatar")["data-dragging"], "true");
  control.fire("pointermove", {pointerType: "mouse", clientX: 290, clientY: 260});
  assert.equal(get("avatar")["data-dragging"], "true");
  assert.equal(get("avatar").style.transform, "translate(60px, 60px)");
  assert.equal(get("avatar")["data-away"], "true");
  assert.equal(get("avatar")["data-facing"], "right");
  control.fire("pointerup");
  assert.equal(get("avatar")["data-dragging"], "false");
  // 松手后停在落点并站稳（2026-12-15 起文案由「飘在这儿」改为「站在这儿」，并落一下再站直）
  assert.match(get("kanshan-whisper").textContent, /站在这儿/);
  assert.equal(get("avatar")["data-stand"], "true");
  get("float-toggle").fire("click");
  assert.equal(get("avatar")["data-float"], "false");
  assert.equal(get("float-toggle").textContent, "安静");
});

test("刘看山：点选时从岛里跑到点击处，讲完跑回岛里", async () => {
  const control = element();
  const window = Object.assign(control, {innerWidth: 1280, innerHeight: 800});
  const queue = [];
  const timers = {
    setTimeout: (fn, ms) => { queue.push({fn, ms}); return queue.length; },
    clearTimeout: id => { if (id) queue[id - 1] = null; },
    drain() { for (let i = 0; i < 20 && queue.length; i++) for (const item of queue.splice(0)) item?.fn(); }
  };
  const {get, points, clickPoint} = await openDemo({
    globals: {window, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout}
  });
  const docked = get("avatar").style.transform;
  assert.equal(docked, "translate(6px, -86px)");
  clickPoint(60, 40);
  await flush();
  // 岛挡着点击处时让到岛的外侧；朝向跑来的方向
  assert.equal(get("avatar")["data-away"], "true");
  assert.equal(get("avatar")["data-moving"], "true");
  assert.equal(get("avatar")["data-facing"], "right");
  assert.equal(get("avatar").style.transform, "translate(212px, 64px)");
  // 岛让开以后回到点击处旁边
  get("island").getBoundingClientRect = () => ({left: 0, top: 400, width: 200, height: 100});
  control.fire("resize");
  assert.equal(get("avatar").style.transform, "translate(84px, 64px)");
  assert.equal(get("avatar")["data-facing"], "left");
  // 岛又展开过来：再让到外侧
  get("island").getBoundingClientRect = () => ({left: 0, top: 0, width: 200, height: 100});
  control.fire("resize");
  assert.equal(get("avatar").style.transform, "translate(212px, 64px)");
  points[0].resolve(finding("杯沿", "讲完就回去。"));
  await flush();
  assert.equal(get("avatar")["data-speaking"], "true");
  timers.drain();
  // 讲完：跑回停靠位（测试里没有「看山想问」卡，退回岛角）
  assert.equal(get("avatar")["data-away"], "false");
  assert.equal(get("avatar")["data-moving"], "false");
  assert.equal(get("avatar").style.transform, docked);
});

test("设置与主内容互斥：看山按打开那一刻的状态分类恢复，3D 不会被切成 2D", async () => {
  const control = element();
  const window = Object.assign(control, {innerWidth: 1280, innerHeight: 800, matchMedia: () => ({matches: true})});
  const queue = [];
  const timers = {
    setTimeout: (fn, ms) => { queue.push({fn, ms: ms || 0, done: false}); return queue.length; },
    clearTimeout: id => { if (id) queue[id - 1] = null; },
    // 按时间顺序跑到虚拟时刻 budget 为止：讲稿的句子高亮排在后面，别一口气把整段讲完
    advance(budget) {
      let now = 0;
      for (let guard = 0; guard < 100; guard++) {
        let pick = -1;
        for (let i = 0; i < queue.length; i++) {
          const item = queue[i];
          if (!item || item.done || now + item.ms > budget) continue;
          if (pick < 0 || item.ms < queue[pick].ms) pick = i;
        }
        if (pick < 0) break;
        const item = queue[pick];
        item.done = true;
        now += item.ms;
        item.fn();
      }
    }
  };
  const {get, frame, points, clickPoint} = await openDemo({
    avatarFrame: true,
    globals: {window, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout}
  });
  const avatar = get("avatar");
  const guide = get("guide");
  const settings = () => get("btn-settings").fire("click");
  const settle = () => new Promise(done => setTimeout(done, 540));   // 刚落框 500ms 内别因为一次抖动就判「框没了」

  // 初始：框在画面上 → 他缩在框里，2D 头亮着
  assert.equal(avatar["data-home"], "true");
  assert.equal(frame["data-live"], "true");

  // ① 打开时缩在框里（2D）：设置打开 → 3D 顶出来站到岛左上角；收起 → 回到框里
  await settle();
  frame.shown = false;                    // 主内容框让位给设置卡
  settings();
  control.fire("resize");                 // 岛重排
  assert.equal(avatar["data-home"], "false");
  assert.equal(frame["data-live"], "false");
  frame.shown = true;                     // 主内容框回来
  settings();
  timers.advance(50);
  assert.equal(avatar["data-home"], "true");
  assert.equal(frame["data-live"], "true");

  // ② 打开时就是 3D 站在外面：收起后主内容框回来了，他也不进框、不换 2D
  frame.shown = false;
  control.fire("resize");
  assert.equal(avatar["data-home"], "false");
  settings();
  frame.shown = true;
  settings();
  timers.advance(50);
  control.fire("resize");                 // 回来后的布局回声也别把他按进框里
  assert.equal(avatar["data-home"], "false");
  assert.equal(frame["data-live"], "false");

  // ③ 打开时正在圆框里讲：设置期间 3D 原地等着（不被当成「讲完了」），收起后仍在讲
  await new Promise(done => setTimeout(done, 820));   // 上一步「出门」的动作窗口（120ms）先过去
  clickPoint(60, 40);
  await flush();
  await new Promise(done => setTimeout(done, 200));   // 出门动作窗口（减少动态效果时 120ms）先过去
  points[0].resolve(finding("杯沿", "讲完就回去。"));
  await flush();
  timers.advance(100);
  assert.equal(guide["data-talking"], "true");
  frame.shown = false;
  settings();
  control.fire("resize");
  assert.equal(guide["data-talking"], "true");
  frame.shown = true;
  settings();
  timers.advance(50);
  assert.equal(guide["data-talking"], "true");
});

test("停止追问后仍是提问模式，旧响应无效，改名仍需主动选择", async () => {
  const {get, points, tap, stops, rows} = await openHomeChat();
  await tap();
  points[0].resolve(finding("杯把手", "杯把手用来拿杯子。"));
  await flush();
  get("options").children[0].fire("click");
  await flush();
  get("stop").fire("click");
  await flush();
  assert.equal(points[1].signal.aborted, true);
  assert.equal(stops.length, 1);
  assert.ok(stops[0].selection > points[1].body.selection);
  assert.equal(get("ask")["aria-label"], "发送问题");
  assert.match(get("reply").textContent, /继续问/);
  get("question").value = "那木头做的呢？";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[2].body.rename, undefined);
  assert.equal(points[2].body.question, "那木头做的呢？");
  assert.equal(rows().find(row => row.text.includes("继续问")).kind, "guide");
  assert.equal(points[2].body.x, points[0].body.x);
  assert.ok(points[2].body.selection > stops[0].selection);
  points[2].resolve(finding("杯把手", "木头传热慢。"));
  points[1].resolve(finding("旧物品", "迟到的讲解。"));
  await flush();
  assert.equal(get("reply").textContent, "木头传热慢。");
  get("name-detail").fire("click");
  get("question").value = "杯沿";
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[3].body.rename, true);
  get("stop").fire("click");
  assert.equal(get("ask")["aria-label"], "按这个名称探索");
});

test("追问过期只恢复图片和草稿，重发前不显示已发送气泡", async () => {
  const {get, points, tap, rows, uploads} = await openHomeChat();
  await tap();
  points[0].resolve(finding("杯把手", "原来的回答。"));
  await flush();
  const draft = "那金属的呢？";
  get("question").value = draft;
  get("question-form").fire("submit");
  await flush();
  points[1].expire();
  await flush();
  assert.deepEqual(uploads, [1, 2]);
  assert.equal(points[2].body.question, "");
  points[2].resolve(finding("杯把手", "已恢复的讲解。"));
  await flush();
  assert.equal(points.length, 3);
  assert.equal(get("question").value, draft);
  assert.match(get("upload-error").textContent, /还没发出/);
  assert.equal(rows().filter(row => row.text === draft).length, 0);
  assert.ok(rows().some(row => row.text === "原来的回答。"));
  get("question-form").fire("submit");
  await flush();
  assert.equal(points[3].body.question, draft);
  assert.equal(points[3].body.rename, undefined);
  assert.equal(rows().filter(row => row.text === draft).length, 1);
  assert.equal(get("upload-error").hidden, true);
});

test("同细节历史只含以前的讲述、问句、回复与署名，最近四条含当前轮，改名、切点及换图清空", async () => {
  const {get, points, clickPoint, choose} = await openDemo();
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
    ["看山 · 最初的讲述", "知乎作者 · 甲"]
  ]);
  for (let i = 2; i <= 5; i++) await ask("问题" + i, finding("猫耳", "回答" + i, "丙"));
  assert.equal(thread.children.length, 3);
  assert.match(thread.children[0].children[0].textContent, /问题2/);
  assert.match(thread.children[2].children[1].textContent, /回答4/);
  assert.equal(get("reply").textContent, "回答5");
  assert.equal(get("history-toggle").textContent, "展开历史 · 前面 3 轮问答");
  get("history-toggle").fire("click");
  assert.equal(get("history-toggle")["aria-expanded"], "true");
  get("name-detail").fire("click");
  await ask("胡须", finding("胡须", "改名后的讲述"));
  assert.equal(thread.hidden, true);
  assert.equal(thread.children.length, 0);
  await ask("多长？", finding("胡须", "新答"));
  assert.equal(thread.children.length, 1);
  clickPoint(160, 50);
  assert.equal(thread.hidden, true);
  assert.equal(thread.children.length, 0);
  await flush();
  points.at(-1).resolve(finding("杯碟"));
  await flush();
  await ask("怎么用？", finding("杯碟"));
  assert.equal(thread.children.length, 1);
  choose("next.png");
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
  assert.ok(lines.some(line => line.includes("AI 补充仅供参考")));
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
  assert.equal(get("save-note").disabled, false);
  assert.equal(requests.length, before);
});

test("灵动岛：首屏标题 → 进度卡 → 小气泡 → 讲稿纸，新指一处先收成进度卡，换图回到空态", async () => {
  const queue = [];
  const timers = {
    setTimeout: (fn, ms) => { queue.push({fn, ms}); return queue.length; },
    clearTimeout: id => { if (id) queue[id - 1] = null; },
    drain() { for (let i = 0; i < 20 && queue.length; i++) for (const item of queue.splice(0)) item?.fn(); }
  };
  const {get, points, clickPoint, choose} = await openDemo({globals: {setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout}});
  assert.equal(get("island")["data-state"], "intro");
  assert.equal(get("guide")["data-empty"], "true");
  assert.equal(get("guide")["data-open"], "false");
  clickPoint(60, 40);
  await flush();
  assert.equal(get("island")["data-state"], "busy");
  points[0].resolve(finding("杯沿"));
  await flush();
  // 先弹两行小气泡
  assert.equal(get("island")["data-state"], "bubble");
  assert.equal(get("guide")["data-empty"], "false");
  assert.equal(get("guide")["data-open"], "false");
  assert.equal(get("peek-title").textContent, "杯沿");
  assert.equal(get("peek-sub").textContent, "知乎 · 亲历故事");
  assert.equal(get("peek-text").textContent, "杯沿的讲述");
  assert.equal(get("peek-more").textContent, "展开");
  assert.equal(get("avatar")["data-speaking"], "true");
  // 停两秒自动展开成讲稿纸
  timers.drain();
  assert.equal(get("island")["data-state"], "sheet");
  assert.equal(get("guide")["data-open"], "true");
  assert.equal(get("drawer-handle")["aria-expanded"], "true");
  assert.equal(get("peek-more").textContent, "收起");
  // 点把手：在小气泡与讲稿纸之间切换
  get("drawer-handle").fire("click");
  assert.equal(get("island")["data-state"], "bubble");
  assert.equal(get("guide")["data-open"], "false");
  assert.equal(get("drawer-handle")["aria-expanded"], "false");
  get("drawer-handle").fire("click");
  assert.equal(get("island")["data-state"], "sheet");
  // 新指一处：先收成进度卡，让画面露出来
  clickPoint(120, 40);
  await flush();
  assert.equal(get("island")["data-state"], "busy");
  points[1].resolve(finding("杯碟"));
  await flush();
  assert.equal(get("island")["data-state"], "bubble");
  // 换图：清空讲述，首屏标题不再回来
  choose("next.png");
  assert.equal(get("guide")["data-empty"], "true");
  await flush();
  assert.equal(get("island")["data-state"], "idle");
});

test("实时摄像头下点选先冻结当前帧并上传，同一帧再点不重复抓帧，回到实时只能靠显式入口", async () => {
  const frames = [];
  const cameraStops = [];
  const audioStops = [];
  const createElement = tag => {
    const node = element();
    if (tag === "canvas") {
      node.getContext = type => type === "2d" && {drawImage() {}};
      node.toBlob = (done, type) => { frames.push(type); done(new Blob(["frame"], {type: "image/jpeg"})); };
    }
    return node;
  };
  const videoStream = {getTracks: () => [{stop() { cameraStops.push(true); }}]};
  const audioStream = {getTracks: () => [{stop() { audioStops.push(true); }}]};
  const navigator = {mediaDevices: {getUserMedia: async constraints => constraints.video ? videoStream : audioStream}};
  const {get, points, uploads, files, clickPoint} = await openDemo({createElement, globals: {navigator, File}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  const cam = get("cam");
  cam.videoWidth = 200;
  cam.videoHeight = 100;
  assert.equal(get("call")["data-mode"], "camera");
  assert.equal(get("call")["data-frozen"], "false");
  assert.equal(get("photo")["data-show"], "cam");
  assert.equal(get("surface").disabled, false);
  assert.equal(get("resume-live").hidden, true);
  assert.equal(get("frozen-badge").hidden, true);
  clickPoint(60, 40);
  await flush();
  assert.equal(frames.length, 1);
  assert.deepEqual(uploads, [1]);
  assert.equal(files.at(-1).name, "camera.jpg");
  assert.equal(get("call")["data-frozen"], "true");
  assert.equal(get("photo")["data-show"], "still");
  assert.equal(get("resume-live").hidden, false);
  assert.equal(get("frozen-badge").hidden, false);
  assert.equal(points[0].body.version, 1);
  assert.equal(points[0].body.x, 0.3);
  points[0].resolve(finding("杯沿"));
  await flush();
  assert.equal(get("island")["data-state"], "bubble");
  clickPoint(100, 40);
  await flush();
  assert.equal(frames.length, 1);
  assert.deepEqual(uploads, [1]);
  assert.equal(points[1].body.version, 1);
  assert.equal(get("island")["data-state"], "busy");
  points[1].resolve(finding("杯碟"));
  await flush();
  assert.equal(get("island")["data-state"], "bubble");
  assert.match(get("stage-hint").textContent, /「实时」/);
  // 岛在「小气泡 ↔ 讲稿纸」之间变形只是收起讲述，不偷偷恢复镜头；回到实时只能点显式入口。
  get("drawer-handle").fire("click");
  assert.equal(get("island")["data-state"], "sheet");
  assert.equal(get("call")["data-frozen"], "true");
  get("drawer-handle").fire("click");
  assert.equal(get("island")["data-state"], "bubble");
  assert.equal(get("call")["data-frozen"], "true");
  assert.equal(get("photo")["data-show"], "still");
  assert.equal(get("resume-live").hidden, false);
  get("resume-live").fire("click");
  assert.equal(get("media-gate").hidden, false);
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(get("call")["data-frozen"], "false");
  assert.equal(get("photo")["data-show"], "cam");
  assert.equal(get("surface").disabled, false);
  assert.equal(get("resume-live").hidden, true);
  assert.equal(get("frozen-badge").hidden, true);
  assert.equal(get("island")["data-state"], "idle");
  assert.equal(get("source-credit").textContent, "");
  assert.equal(get("options").children.length, 0);
  assert.equal(get("name-detail").hidden, true);
  assert.equal(get("zoom-detail").hidden, true);
  assert.equal(cameraStops.length, 0);
});

test("冻结帧直接点相机重拍时也清掉上一幕的选中状态与证据", async () => {
  const frames = [];
  const createElement = tag => {
    const node = element();
    if (tag === "canvas") {
      node.getContext = type => type === "2d" && {drawImage() {}};
      node.toBlob = (done, type) => { frames.push(type); done(new Blob(["frame"], {type: "image/jpeg"})); };
    }
    return node;
  };
  const videoStream = {getTracks: () => []};
  const audioStream = {getTracks: () => []};
  const navigator = {mediaDevices: {getUserMedia: async constraints => constraints.video ? videoStream : audioStream}};
  const {get, points, clickPoint} = await openDemo({createElement, globals: {navigator, File}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  get("cam").videoWidth = 200;
  get("cam").videoHeight = 100;
  clickPoint(60, 40);
  await flush();
  points[0].resolve({status: "ok", detail: "银色内袋", mode: "science", text: "这是上一幕。", sources: [
    {url: "https://www.zhihu.com/question/1/answer/2", title: "上一幕", author: "作者", evidence: "银色内袋"}
  ], region: [0.2, 0.2, 0.6, 0.6]});
  await flush();
  assert.equal(get("call")["data-frozen"], "true");
  assert.equal(get("source-credit").textContent, "知乎原文 · 作者");
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(get("call")["data-mode"], "camera");
  assert.equal(get("call")["data-frozen"], "false");
  assert.equal(get("source-credit").textContent, "");
  assert.equal(get("options").children.length, 0);
  assert.equal(get("name-detail").hidden, true);
  assert.equal(get("zoom-detail").hidden, true);
});

test("摄像头被拒时显示空状态并用授权卡给出提示，不重复弹 toast", async () => {
  const navigator = {mediaDevices: {getUserMedia: async () => { throw new Error("denied"); }}};
  const {get} = await openDemo({globals: {navigator}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  assert.equal(get("media-gate").hidden, false);
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(get("media-gate").hidden, false);
  assert.match(get("media-gate-tip").textContent, /网站设置/);
  assert.doesNotMatch(get("upload-error").textContent, /摄像头没打开/);
  assert.equal(get("call")["data-mode"], "still");
  assert.equal(get("call")["data-frozen"], "false");
  assert.equal(get("empty").hidden, false);
  assert.equal(get("surface").disabled, true);
});

test("初次加载不申请权限。点相机才打开偏好镜头，再点才反转，均不请求麦克风", async () => {
  const calls = [];
  const navigator = {userAgent: "MicroMessenger", mediaDevices: {getUserMedia: async constraints => {
    calls.push(constraints);
    return {getTracks: () => []};
  }}};
  const storage = {getItem: key => key === "pointatlas.camera.facing.v1" ? "user" : null};
  const {get} = await openDemo({globals: {navigator}, storage, upload: false});
  assert.equal(calls.length, 0);
  assert.equal(get("media-gate").hidden, true);
  assert.equal(get("empty-title").textContent, "选张照片，点一点");
  assert.equal(get("btn-flip")["aria-label"], "打开相机");
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].video.facingMode.ideal, "user");
  assert.equal(calls[0].audio, false);
  assert.equal(get("call")["data-mode"], "camera");
  assert.equal(get("empty").hidden, false);
  assert.equal(get("media-gate").hidden, true);
  assert.equal(get("empty-title").textContent, "点点画面里好奇的地方");
  assert.equal(get("btn-flip")["aria-label"], "反转镜头");
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(calls.length, 2);
  assert.equal(calls[1].video.facingMode.ideal, "environment");
  assert.equal(calls[1].audio, false);
});

test("手动选择同时开启时先启动相机，麦克风授权或拒绝不会阻断实时画面", async () => {
  const calls = [];
  const micPending = deferred();
  const navigator = {mediaDevices: {getUserMedia: async constraints => {
    calls.push(constraints);
    if (calls.length === 1) throw new Error("denied");
    return constraints.video ? {getTracks: () => []} : micPending.promise;
  }}};
  const {get} = await openDemo({globals: {navigator}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  assert.equal(get("media-gate").hidden, false);
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(get("media-gate").hidden, false);
  get("media-gate-agree").fire("click");
  await flush();
  assert.equal(calls.length, 3);
  assert.ok(calls[1].video);
  assert.equal(calls[1].audio, false);
  assert.equal(calls[2].video, undefined);
  assert.ok(calls[2].audio);
  assert.equal(get("call")["data-mode"], "camera");
  micPending.resolve(Promise.reject(new Error("denied")));
  await flush();
  assert.equal(get("call")["data-mode"], "camera");
  assert.equal(get("media-gate").hidden, true);
});

test("上传与点选均不申请设备权限，按住语音才单独申请麦克风", async () => {
  const time = fakeClock();
  const calls = [];
  const navigator = {mediaDevices: {getUserMedia: async constraints => {
    calls.push(constraints);
    throw new Error("denied");
  }}};
  const {get, points, clickPoint} = await openDemo({
    globals: {navigator, ...time.globals}, remoteAsr: true, AudioContext: class {}
  });
  clickPoint(60, 40);
  await flush();
  points[0].resolve(finding("杯沿"));
  await flush();
  assert.equal(calls.length, 0);
  get("mic").fire("pointerdown", {pointerId: 1});
  time.advance(500);
  await flush();
  get("mic").fire("pointerup", {pointerId: 1});
  assert.equal(calls.length, 1);
  assert.ok(calls[0].audio);
  assert.equal(calls[0].video, undefined);
  assert.equal(get("surface").disabled, false);
});

test("岛面一级只剩讲述与图标：控制条是图标按钮，提示行只在需要动手时出现，照片只占面板以上那一截", async () => {
  const {get, points, clickPoint} = await openDemo();
  // 控制条是图标按钮：靠 aria-label / title 说明，不在按钮里写文字。
  assert.equal(get("btn-flip")["aria-label"], "拍实物");
  assert.equal(get("btn-flip").title, "拍实物");
  assert.equal(get("read-aloud")["aria-label"], "仅文字");
  assert.equal(get("read-aloud").disabled, true);
  // 平时不显示提示行，也不需要它。
  assert.equal(get("note").hidden, true);
  // 面板顶边在 y=60（舞台 200×100、图 200×100）：照片区就是它上面那一截，照片完整显示在里面。
  get("island").getBoundingClientRect = () => ({left: 0, top: 60, width: 200, height: 40});
  clickPoint(60, 40);
  await flush();
  assert.equal(get("island")["data-state"], "busy");
  assert.equal(get("note").hidden, true);
  // 照片完整落在面板上方：上沿留 12px 相框边，底边连同 26px 的相纸下巴仍在面板顶边之上。
  const top = parseFloat(get("photo").style.top);
  const height = parseFloat(get("photo").style.height);
  assert.equal(top, 12);
  assert.ok(top + height + 26 <= 60 - 12, "照片不能压到面板上");
  // 不再整体上移去躲面板：答案回来、圈选框更低时，照片原地不动。
  assert.equal(get("photo").style.transform, "");
  points[0].resolve({...finding("杯沿"), region: [0.2, 0.3, 0.25, 0.2]});
  await flush();
  assert.equal(get("photo").style.top, "12px");
  assert.equal(get("photo").style.transform, "");
});

test("没有 WebGL 时刘看山保留线稿：3D 模块不加载，情绪与动作仍走线稿姿态", async () => {
  const {get, points, clickPoint} = await openDemo();
  const avatar = get("avatar");
  assert.notEqual(avatar["data-mascot"], "3d");
  assert.match(avatar["data-pose"], /kanshan-line-front\.png$/);
  clickPoint(60, 40);
  await flush();
  // 跑到点击处、凑近细看
  assert.equal(avatar["data-away"], "true");
  assert.equal(avatar["data-moving"], "true");
  assert.equal(avatar["data-mood"], "looking");
  assert.match(avatar["data-pose"], /kanshan-line-profile\.png$/);
  points[0].resolve(finding("票孔"));
  await flush();
  assert.equal(avatar["data-mood"], "story");
  assert.match(avatar["data-pose"], /kanshan-line-front\.png$/);
  assert.equal(avatar["data-speaking"], "true");
  assert.notEqual(avatar["data-mascot"], "3d");
});

test("停止按钮在朗读时跟随标题，停止后保留正文，再点选时回到进度行", async () => {
  const voice = deferred();
  const {get, clickPoint, points} = await openDemo({Audio: class {}, customSpeech: () => voice.promise});
  const stop = get("stop");
  const progress = stop.parentElement;
  clickPoint(60, 40);
  await flush();
  assert.equal(stop.parentElement, progress);
  assert.equal(stop["aria-label"], "停止探索");
  points[0].resolve({status: "ok", detail: "网布", text: "这是网布。", mode: "science", sources: []});
  await flush();
  assert.equal(stop.hidden, false);
  assert.equal(stop.parentElement, get("name-detail").parentElement);
  assert.equal(stop["aria-label"], "停止朗读");
  stop.fire("click");
  await flush();
  assert.equal(stop.hidden, true);
  assert.equal(get("reply").textContent, "这是网布。");
  clickPoint(100, 40);
  await flush();
  assert.equal(stop.parentElement, progress);
  assert.equal(stop.hidden, false);
  assert.equal(stop["aria-label"], "停止探索");
  stop.fire("click");
  voice.resolve(jsonResponse({}, 503));
  await flush();
  assert.equal(points[1].signal.aborted, true);
  assert.equal(stop.hidden, true);
});

test("全程只用定制 TTS（永不回退浏览器朗读），换点后忽略迟到的语音", async () => {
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
  assert.equal(get("read-aloud")["aria-pressed"], "true");
  assert.equal(get("read-aloud")["aria-label"], "关声音");
  async function answer(x, text, status = "ok") {
    clickPoint(x, 40);
    await flush();
    points.at(-1).resolve({status, detail: "杯子", mode: "science", text, sources: []});
    await flush();
  }
  await answer(60, "第一段讲解。");
  assert.equal(get("avatar")["data-speaking"], "false");
  assert.deepEqual(Object.keys(attempts[0].body).sort(), ["selection", "version"]);
  attempts[0].respond(jsonResponse({}, 503));
  await flush();
  assert.equal(speech.current, null);
  assert.match(get("speech-status").textContent, /暂时不可用/);

  await answer(80, "光线有点暗。", "unclear");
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
  assert.equal(get("avatar")["data-speaking"], "true");
  get("stop").fire("click");
  await flush();
  assert.equal(players[0].playing, false);
  assert.equal(get("avatar")["data-speaking"], "false");
  assert.equal(get("reply").textContent, "第三段讲解。");
  assert.equal(get("ask")["aria-label"], "发送问题");
});

test("首次点选先激活音频输出，云端返回讲解后自动朗读", async () => {
  const events = [];
  class Audio {
    constructor() { assert.fail("已唤醒的 Web Audio 应复用同一音频上下文"); }
  }
  class AudioContext {
    state = "suspended";
    destination = {};

    async resume() {
      events.push("resume");
      this.state = "running";
    }

    async decodeAudioData() {
      events.push("decode");
      return {duration: 2};
    }

    createBufferSource() {
      return {
        connect() {},
        disconnect() {},
        start() { events.push("play"); },
        stop() { events.push("stop"); },
      };
    }
  }
  const {get, points, clickPoint} = await openDemo({Audio, AudioContext, customSpeech() {
    events.push("request");
    return {ok: true, blob: async () => new Blob(["voice"], {type: "audio/wav"})};
  }});
  assert.deepEqual(events, []);
  clickPoint(60, 40);
  assert.deepEqual(events, ["resume"]);
  await flush();
  points[0].resolve(finding("杯子"));
  await flush();
  assert.deepEqual(events, ["resume", "request", "decode", "play"]);
  assert.equal(get("avatar")["data-speaking"], "true");
  get("stop").fire("click");
  assert.equal(events.at(-1), "stop");
});

test("自动朗读被浏览器拦截后，点一次声音按钮即可重试当前讲解", async () => {
  let playAttempts = 0;
  class Audio {
    async play() {
      if (++playAttempts === 1) {
        const error = new Error("play needs a user gesture");
        error.name = "NotAllowedError";
        throw error;
      }
    }

    pause() {}
  }
  const calls = [];
  const {get, points, clickPoint} = await openDemo({Audio, customSpeech(body) {
    calls.push(body);
    return {ok: true, blob: async () => new Blob(["voice"], {type: "audio/wav"})};
  }});
  clickPoint(60, 40);
  await flush();
  points[0].resolve(finding("杯子"));
  await flush();
  assert.equal(get("read-aloud")["aria-label"], "播放朗读");
  assert.match(get("speech-status").textContent, /点一下/);
  get("read-aloud").fire("click");
  await flush();
  assert.equal(playAttempts, 2);
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(get("read-aloud")["aria-label"], "关声音");
  assert.equal(get("avatar")["data-speaking"], "true");
});

test("儿童引导语、多条追问芯片与拍暗重拍入口按状态展示", async () => {
  const {get, points, clickPoint, speech} = await openDemo();
  clickPoint(60, 40);
  await flush();
  points[0].resolve({
    status: "ok", detail: "勺子", mode: "story", text: "作者写过咖啡勺的用法。",
    guide: "真有意思吧！要不要再瞧瞧旁边的咖啡杯？",
    followups: ["它有什么用？", "它为什么长这样？", "再多讲一点吧"],
    sources: []
  });
  await flush();
  assert.equal(get("guide-nudge").hidden, false);
  assert.equal(get("guide-nudge").textContent, "真有意思吧！要不要再瞧瞧旁边的咖啡杯？");
  assert.deepEqual(get("options").children.map(b => b.textContent), ["它有什么用？", "它为什么长这样？", "再多讲一点吧"]);
  // 讲得出来时不在底部「实时」按钮上强调重拍。
  assert.equal(get("resume-live")["data-emphasis"], "false");
  assert.equal(speech.current, null);

  clickPoint(120, 50);
  await flush();
  points[1].resolve({
    status: "unclear", photo_quality: "dark", text: "这里光线有点暗，看山眯起眼睛也没看清。",
    guide: "要不要挪到亮一点的地方，再重新拍一张给我看？"
  });
  await flush();
  assert.equal(get("reply-heading").textContent, "光线有点暗");
  assert.equal(get("guide-nudge").hidden, false);
  assert.equal(get("resume-live")["data-emphasis"], "true");
});

test("没有合适出处时，通用兜底句不再和看山想问重复", async () => {
  const {get, points, clickPoint} = await openDemo();
  clickPoint(80, 40);
  await flush();
  points[0].resolve({
    status: "no_match", detail: "眼睛",
    text: "我找到的帖子还不足以解释你问的这一处。我们换个细节看看吧。",
    guide: "我认出这里像眼睛，不过知乎里这次还没翻到最适合讲给小朋友听的故事。"
  });
  await flush();
  // 兜底句和看山想问说的是一件事，只留看山那句更具体的。
  assert.equal(get("reply").textContent, "");
  assert.equal(get("guide-nudge").hidden, false);
  assert.match(get("guide-nudge").textContent, /像眼睛/);
  assert.equal(get("resume-live")["data-emphasis"], "true");
});

test("16kHz 单声道 WAV 编码器与养成记忆面板可正确工作并支持清空 localStorage", async () => {
  const input = [new Float32Array(480).fill(0.25), new Float32Array(480).fill(-0.25)];
  const blob = encodeWav16k(input, 48000);
  const bytes = Buffer.from(await blob.arrayBuffer());
  assert.equal(bytes.subarray(0, 4).toString("ascii"), "RIFF");
  assert.equal(bytes.subarray(8, 12).toString("ascii"), "WAVE");
  assert.equal(bytes.readUInt32LE(24), 16000);
  assert.equal(bytes.length, 44 + 320 * 2);

  const store = new Map();
  const localStorage = {
    getItem: k => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: k => store.delete(k)
  };
  const {get, points, clickPoint} = await openDemo({
    globals: {window: {localStorage, addEventListener() {}}}
  });
  clickPoint(60, 40);
  await flush();
  points[0].resolve({
    status: "ok", detail: "勺子", mode: "science", text: "咖啡勺用来搅匀油脂。",
    memory: {
      photo_items: ["勺子"], photo_turns: 1,
      long_term: [{summary: "一起观察了向日葵，还聊到了「为什么向着太阳」。"}],
      persona: {title: "理性小百科", total_turns: 3, science_ratio: 80, override_style: "science", override_pace: "active", trait_note: "更偏爱清晰理性的原理与用途讲解。"}
    },
    sources: []
  });
  await flush();
  assert.equal(get("persona-title").textContent, "理性小百科");
  // 一级只剩一个「设置」入口，记忆、声音、手记都收在里面。
  assert.match(get("btn-settings").title, /理性小百科 · 1/);
  assert.equal(get("memory-list").children.length, 1);
  assert.ok(store.size > 0);
  get("btn-settings").fire("click");
  assert.equal(get("memory-panel").hidden, false);
  get("memory-clear").fire("click");
  await flush();
  assert.equal(store.size, 0);
});

test("设置弹窗点击内部保持打开，点击遮罩会关闭", async () => {
  const {get, fireDocument} = await openDemo();
  get("btn-settings").fire("click");
  assert.equal(get("memory-panel").hidden, false);
  assert.equal(get("memory-island")["data-open"], "true");

  const insidePanel = {closest: selector => selector === "#memory-panel" ? insidePanel : null};
  fireDocument("pointerdown", {target: insidePanel});
  assert.equal(get("memory-island")["data-open"], "true");

  // 遮罩位于 #memory-panel 之外；现有 DOM 是 #memory-island 自身，closest 不会命中面板或入口。
  fireDocument("pointerdown", {target: {closest: () => null}});
  assert.equal(get("memory-island")["data-open"], "false");
});

test("先大后小：首次识别大物体时渲染局部细节下钻按钮，点击直接切换该细节", async () => {
  const {get, points, clickPoint} = await openDemo();
  clickPoint(55, 50);
  await flush();
  points[0].resolve({
    status: "ok", detail: "饮料瓶", mode: "science",
    text: "饮料瓶大多用轻巧结实的 PET 塑料吹塑而成。",
    guide: "我们先认识了整个「饮料瓶」！你刚才点在上面的「图案」附近，点下面就能接着看「图案」。",
    sub_detail: "图案",
    sub_detail_query: "饮料瓶的图案",
    followups: ["它有什么用？"],
    sources: []
  });
  await flush();
  const options = get("options").children;
  assert.equal(options[0].textContent, "看看上面的「图案」");
  assert.equal(options[1].textContent, "它有什么用？");
  options[0].fire("click");
  await flush();
  assert.equal(points.length, 2);
  assert.equal(points[1].body.rename, true);
  assert.equal(points[1].body.question, "饮料瓶的图案");
});

test("正文中不重复显示知乎作者前缀以与语音逐字同步，来源卡片保留完整署名", async () => {
  const {get, points, clickPoint} = await openDemo();
  clickPoint(50, 50);
  await flush();
  points[0].resolve({
    status: "ok", detail: "饮料瓶", mode: "science", narration: "qwen",
    text: "结合知乎作者快马财媒的解释来说，生产饮料瓶的核心材料是聚酯塑料。",
    sources: [{url: "https://zhuanlan.zhihu.com/p/88", title: "饮料瓶材料", author: "快马财媒", evidence: "PET"}]
  });
  await flush();
  assert.equal(get("reply").textContent, "生产饮料瓶的核心材料是聚酯塑料。");
  assert.equal(get("source-credit").textContent, "知乎原文 · 快马财媒");
});

test("长文本超过阈值时分段请求语音并预取后续段无缝续播", async () => {
  const calls = [];
  const players = [];
  class Audio {
    constructor() { players.push(this); }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  }
  const {get, clickPoint, points} = await openDemo({Audio, customSpeech(body) {
    calls.push(body);
    return Promise.resolve({
      ok: true,
      headers: {get: k => (k.toLowerCase() === "x-pointatlas-speech-segments" ? "2" : "40")},
      blob: async () => new Blob(["seg-" + body.segment], {type: "audio/wav"})
    });
  }});
  clickPoint(50, 50);
  await flush();
  points[0].resolve({
    status: "ok", detail: "苹果", mode: "science",
    text: "这是苹果，它是一种又脆又甜的常见水果，咬一口汁水满满。苹果是营养很全面的水果之一，富含水分、维生素以及多种微量元素，可以补充每天所需。",
    guide: "你更喜欢吃红苹果还是青苹果呀？",
    sources: []
  });
  await flush();
  assert.equal(calls.length, 2);
  assert.equal(calls[0].segment, 0);
  assert.equal(calls[1].segment, 1);
  assert.equal(players.length, 2);
  assert.equal(players[0].playing, true);
  assert.equal(players[1].playing, undefined);
  // Segment 0 ends -> seamlessly plays preloaded segment 1
  players[0].onended();
  await flush();
  assert.equal(players[1].playing, true);
  assert.equal(get("avatar")["data-speaking"], "true");
  players[1].onended();
  await flush();
  assert.equal(get("avatar")["data-speaking"], "false");
});

test("后续语音段播放拒绝不会卡死播放态，且正文中的「创作者」不被误改", async () => {
  const players = [];
  class Audio {
    constructor() { players.push(this); }
    async play() {
      if (players.indexOf(this) === 1) throw new Error("decode failed");
      this.playing = true;
    }
    pause() { this.playing = false; }
  }
  const {get, clickPoint, points} = await openDemo({Audio, customSpeech(body) {
    return Promise.resolve({
      ok: true,
      headers: {get: k => (k.toLowerCase() === "x-pointatlas-speech-segments" ? "2" : "40")},
      blob: async () => new Blob(["seg-" + body.segment], {type: "audio/wav"})
    });
  }});
  clickPoint(50, 50);
  await flush();
  points[0].resolve({
    status: "ok", detail: "打字机", mode: "science", narration: "zhida",
    text: "这是打字机。知乎作者阿禾这样解释。创作者先画出了草图，再把它一点点打磨成能敲出清晰字母的机械结构。",
    guide: "你想看看哪一部分？",
    sources: [{url: "https://zhuanlan.zhihu.com/p/77", title: "打字机", author: "阿禾", evidence: "草图"}]
  });
  await flush();
  assert.match(get("reply").textContent, /创作者先画出了草图/);
  assert.doesNotMatch(get("reply").textContent, /创有位朋友/);
  assert.equal(get("avatar")["data-speaking"], "true");
  players[0].onended();
  await flush();
  assert.equal(get("avatar")["data-speaking"], "false");
});

test("方案 A：支持语音时默认收起打字框，点击键盘按钮或改名称展开，提交后自动收起", async () => {
  const {get, clickPoint, points} = await openDemo({globals: {window: {SpeechRecognition: function SpeechRecognition() {}, addEventListener() {}}}});
  assert.equal(get("mic").hidden, false);
  assert.equal(get("typing-toggle").hidden, false);
  assert.equal(get("question-form")["data-collapsed"], "true");
  clickPoint(48, 52);
  await flush();
  points[0].resolve({
    status: "ok", detail: "屋脊兽", mode: "science", narration: "zhida",
    text: "这是屋脊兽，常立在古建筑屋檐正脊上。",
    guide: "你猜古人为什么选它守在屋顶？",
    sources: [{url: "https://zhuanlan.zhihu.com/p/88", title: "什么是中国屋脊兽？", author: "艺旅文化", evidence: "屋脊兽"}]
  });
  await flush();
  assert.equal(get("guide-actions").hidden, true);
  assert.equal(get("name-detail").hidden, false);
  assert.equal(get("question-form")["data-collapsed"], "true");

  // 点击右侧「打字」切换按钮展开输入框
  assert.equal(get("typing-toggle").hidden, false);
  assert.equal(get("typing-toggle")["aria-controls"], "question-form");
  get("typing-toggle").fire("click");
  assert.equal(get("question-form")["data-collapsed"], "false");
  assert.equal(get("typing-toggle")["aria-pressed"], "true");
  assert.equal(get("typing-toggle")["aria-expanded"], "true");
  assert.equal(get("typing-toggle").hidden, true);

  // 文字框展开后，轻点麦克风切回语音。
  get("mic").fire("click", {detail: 0});
  assert.equal(get("question-form")["data-collapsed"], "true");
  assert.equal(get("typing-toggle").hidden, false);
  assert.equal(get("typing-toggle")["aria-expanded"], "false");

  // 点击顶部「改名称」自动展开输入框并进入改名态
  get("name-detail").fire("click");
  assert.equal(get("question-form")["data-collapsed"], "false");
  assert.equal(get("question-form")["data-editing-name"], "true");

  // 提交后自动收起
  get("question").value = "螭吻";
  get("question-form").fire("submit");
  await flush();
  assert.equal(get("question-form")["data-collapsed"], "true");
});

// ── 来源证据链：每一拍至少 1 秒、检索多轮都画、缺拍以实际原文为准、正文不等链条收拢 ──
function fakeClock() {
  let now = 1000000;
  let seq = 0;
  const timers = [];
  const globals = {
    Date: {now: () => now},
    setTimeout: (fn, ms) => { timers.push({id: ++seq, at: now + (ms || 0), fn}); return seq; },
    clearTimeout: id => { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); }
  };
  const advance = ms => {
    const target = now + ms;
    for (let guard = 0; guard < 500; guard += 1) {
      const due = timers.filter(t => t.at <= target).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      timers.splice(timers.indexOf(due), 1);
      now = Math.max(now, due.at);
      due.fn();
    }
    now = target;
  };
  return {globals, advance};
}

const chainNodes = get => get("chain").children
  .filter(li => li.className === "chain-node")
  .map(li => ({kind: li["data-kind"], old: li["data-old"], label: li.children[1].children[0].textContent, value: li.children[1].children[1].textContent}));

test("证据链按真实进度逐拍出现，每拍至少 1 秒；主内容框与正文不等链条收拢", async () => {
  const clock = fakeClock();
  const {calls, stream} = controlledStreams();
  const {get, clickPoint} = await openDemo({stream, globals: clock.globals});
  clickPoint(60, 40);
  await flush();
  const call = calls[0];
  call.emit("stage", {stage: "vision_queue"});
  await flush();
  assert.deepEqual(chainNodes(get).map(n => n.label), ["排队"]);
  call.emit("stage", {stage: "vision"});
  call.emit("recognized", {detail: "胡须", region: [0.2, 0.3, 0.25, 0.2]});
  call.emit("searching", {query: "猫 胡须"});
  call.emit("searching", {query: "胡须 作用"});
  call.emit("matched", {author: "作者甲", title: "谈胡须", kind: "story"});
  await flush();
  // 一拍只放一个：差 1 毫秒都不许挤进来
  for (let expected = 2; expected <= 6; expected += 1) {
    clock.advance(999);
    assert.equal(chainNodes(get).length, expected - 1);
    clock.advance(1);
    assert.equal(chainNodes(get).length, expected);
  }
  assert.deepEqual(chainNodes(get).map(n => n.label), ["排队", "看图", "认出", "检索 ①", "检索 ②", "候选原文"]);
  assert.equal(chainNodes(get)[4].value, "胡须 作用");   // 第二轮换了检索词，也照样画出来
  // 卡片就那么高：只留最新两条，更早的卷成上面一行
  assert.deepEqual(chainNodes(get).map(n => n.old), ["true", "true", "true", "true", "false", "false"]);
  assert.equal(get("chain-more").hidden, false);
  assert.match(get("chain-more").textContent, /前面还有 4 步/);
  get("chain-more").fire("click");
  assert.equal(get("chain")["data-open"], "true");
  assert.match(get("chain-more").textContent, /收起/);
  get("chain-more").fire("click");
  assert.equal(get("chain")["data-open"], "false");
  assert.equal(get("sheet-card")["data-body"], "wait");  // 识别中：等待态，但主内容框仍由 CSS 保持可见
  call.emit("result", {...call.body, ...finding("胡须")});
  await flush();
  assert.equal(get("sheet-card")["data-body"], "in");    // 答案一到立刻显形，不等链逐拍收拢
  clock.advance(1000);
  await flush();
  const last = get("chain").children.at(-1);
  assert.equal(last.className, "chain-sum");
  // 收拢后合并为整行来源链接：li.chain-sum > a.chain-sum-link > span.chain-sum-text + span.chain-sum-credit
  const linkKids = last.children[0]?.children || [];
  const sumText = linkKids.find(c => c.className === "chain-sum-text")?.textContent || "";
  const creditText = linkKids.find(c => c.className === "chain-sum-credit")?.textContent || "";
  assert.match(sumText, /^来源 · 检索 2 次 → 知乎 · 亲历故事$/);
  assert.match(creditText, /^知乎原文 · 作者甲$/);
  assert.equal(get("chain")["data-state"], "done");
  clock.advance(400);                                        // 收拢动画走完
  await flush();
  assert.equal(get("sheet-card")["data-body"], "in");    // 正文保持显形
});

test("没有检索事件时，证据链只标注最终原文，不推断缓存来源", async () => {
  const clock = fakeClock();
  const {calls, stream} = controlledStreams();
  const {get, clickPoint} = await openDemo({stream, globals: clock.globals});
  clickPoint(60, 40);
  await flush();
  const call = calls[0];
  call.emit("recognized", {detail: "车票", region: [0.2, 0.3, 0.25, 0.2]});
  await flush();
  call.emit("result", {...call.body, ...finding("车票")});
  await flush();
  clock.advance(2000);
  await flush();
  const labels = chainNodes(get).map(n => n.label);
  assert.deepEqual(labels, ["认出", "知乎原文"]);
  assert.ok(!labels.some(label => label.startsWith("检索")));
  assert.equal(get("chain-more").hidden, true);   // 只有两步，用不着「前面还有 N 步」
});

test("识别不到时不再收卡跳回：讲稿纸原地展开，看山留在原地", async () => {
  const {get, clickPoint, points} = await openDemo();
  clickPoint(60, 40);
  await flush();
  points[0].resolve({status: "unclear", detail: "", text: "从 this 角度，看山只看到了它的一小部分。", photo_quality: "far"});
  await flush();
  assert.equal(get("reply-label").textContent, "还没看清");
  assert.equal(get("island")["data-state"], "sheet");          // 原地展开，没有退回小气泡
  assert.equal(get("guide")["data-return"], undefined);        // 也没有「先把卡收掉、等看山蹦回来」
  // 正常识别出来的那一轮照旧走原来的流程（不再原地展开）
  clickPoint(80, 60);
  await flush();
  points[1].resolve({status: "ok", detail: "票孔", mode: "story", text: "作者讲起旧车票。", sources: []});
  await flush();
  assert.equal(get("island")["data-state"], "bubble");
});

test("选图立即收起授权提示，迟到的摄像头结果不会再请求麦克风或覆盖照片", async () => {
  const pending = deferred();
  let calls = 0, stopped = 0;
  const navigator = {mediaDevices: {getUserMedia: async () => {
    if (++calls === 1) throw new Error("denied");
    return pending.promise;
  }}};
  const {get, choose} = await openDemo({globals: {navigator}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  get("media-gate-agree").fire("click");
  assert.equal(get("media-gate").hidden, false);
  choose("photo.png");
  assert.equal(get("media-gate").hidden, true);
  pending.resolve({getTracks: () => [{stop() { stopped++; }}]});
  await flush();
  assert.equal(calls, 2);
  assert.equal(stopped, 1);
  assert.equal(get("call")["data-no-media"], "false");
  assert.equal(get("surface").disabled, false);
});

test("先不用只暂缓提示，拒绝权限的晚到结果不重新弹窗", async () => {
  const pending = deferred();
  let calls = 0;
  const navigator = {mediaDevices: {getUserMedia: async () => {
    if (++calls === 1) throw new Error("denied");
    return pending.promise;
  }}};
  const {get, document} = await openDemo({globals: {navigator}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  assert.equal(get("media-gate").hidden, false);
  get("media-gate-cam").fire("click");
  await flush();
  assert.equal(get("media-gate").hidden, false);
  get("media-gate-cam").fire("click");
  await flush();
  get("media-gate-close").fire("click");
  pending.resolve(Promise.reject(new Error("denied")));
  await flush();
  assert.equal(calls, 2);
  assert.equal(get("media-gate").hidden, true);
  assert.match(document.cookie, /pa_media_deferred=1;.*max-age=86400/);
  assert.doesNotMatch(document.cookie, /pa_media_consent/);
});

test("流式点选已识别后挂起，可原点重试且旧结果失效", async () => {
  const time = fakeClock();
  const {stream, calls} = controlledStreams();
  const {get, clickPoint, uploads} = await openDemo({stream, globals: time.globals});
  clickPoint(72, 38);
  await flush();
  const first = calls[0];
  first.emit("recognized", {detail: "屋顶"});
  await flush();
  time.advance(8000);
  assert.match(get("reply-label").textContent, /停止/);
  time.advance(17000);
  await flush();
  assert.equal(first.signal.aborted, true);
  assert.equal(get("retry").hidden, false);
  assert.equal(get("stop").hidden, true);
  assert.match(get("reply").textContent, /再试/);
  get("retry").fire("click");
  await flush();
  const next = calls[1];
  assert.deepEqual(uploads, [1]);
  assert.equal(first.body.x, next.body.x);
  assert.equal(first.body.y, next.body.y);
  assert.ok(next.body.selection > first.body.selection);
  next.emit("result", {...next.body, ...finding("屋顶")});
  await flush();
  first.emit("result", {...first.body, ...finding("错误旧结果")});
  await flush();
  assert.equal(get("reply").textContent, "屋顶的讲述");
  assert.equal(get("retry").hidden, true);
});

test("首段语音未到不隐去文字，自动朗读超时后允许主动再听", async () => {
  const time = fakeClock();
  const requests = [];
  const players = [];
  class Audio {
    constructor() { players.push(this); }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  }
  const {get, points, clickPoint, speech} = await openDemo({globals: time.globals, Audio,
    customSpeech(body, options) {
      const pending = deferred();
      requests.push({...pending, signal: options.signal});
      return pending.promise;
    }});
  clickPoint(60, 40);
  await flush();
  points[0].resolve({...finding("屋顶"), guide: "发现小兽了吗？"});
  await flush();
  assert.equal(get("reply").textContent, "屋顶的讲述");
  assert.notEqual(get("guide").getAttribute("data-stage"), "nudge");
  time.advance(6000);
  await flush();
  assert.equal(requests[0].signal.aborted, true);
  assert.equal(get("speech-retry").hidden, false);
  assert.equal(speech.current, null);
  get("speech-retry").fire("click");
  await flush();
  const success = {ok: true, blob: async () => new Blob(["voice"], {type: "audio/wav"})};
  requests[0].resolve(success);
  await flush();
  assert.equal(players.length, 0);
  requests[1].resolve(success);
  await flush();
  assert.equal(players.length, 1);
  assert.equal(players[0].playing, true);
  assert.equal(get("speech-retry").hidden, true);
});

test("来源卡可收展，切换答主不遗留前一篇的依据", async () => {
  const {get, switchAuthor} = await demoRoundtable();
  assert.equal(get("source-receipt").hidden, false);
  assert.equal(get("receipt-author").textContent, "@阿禾");
  assert.equal(get("receipt-title").href, "https://zhuanlan.zhihu.com/p/11");
  get("receipt-toggle").fire("click");
  assert.equal(get("receipt-toggle")["aria-expanded"], "true");
  assert.equal(get("source-box").open, true);
  await switchAuthor();
  assert.equal(get("receipt-author").textContent, "@小林");
  assert.equal(get("receipt-title").href, "https://zhuanlan.zhihu.com/p/22");
  assert.equal(get("receipt-toggle")["aria-expanded"], "false");
  assert.equal(get("source-box").open, false);
});

test("识图不清或隐私提示保留追问输入，不误报知乎检索失败或引导发问", async () => {
  const {get, points, tap} = await openHomeChat();
  await tap();
  points[0].resolve(finding("猫咪", "小猫有灵敏的鼻子。", "林老师"));
  await flush();
  for (const [n, issue, question, heading] of [[1, "unclear", "旁边是什么？", "这次没看清"],
    [2, "privacy", "图片里的孩子是谁？", "保护隐私"]]) {
    get("question").value = question;
    get("question-form").fire("submit");
    await flush();
    points[n].resolve({status: "no_match", mode: "observation", narration: "none", detail: "猫咪",
      visual_issue: issue, sources: [], text: "可以指一件物品。"});
    await flush();
    assert.equal(get("reply-heading").textContent, heading);
    assert.equal(get("reply-label").textContent, "看图观察");
    assert.equal(get("ask-zhihu-trigger").hidden, true);
    assert.equal(get("sources").children.length, 0);
    assert.equal(get("question").disabled, false);
  }
});

test("纯看图回答与历史保留 AI 看图标识，不把原来的知乎文章当作图片依据", async () => {
  const time = fakeClock();
  const {get, points, tap, speakers} = await openHomeChat(time.globals);
  await tap();
  points[0].resolve(finding("鼻尖", "猫鼻尖和嗅觉有关。", "许老师"));
  await flush();
  get("question").value = "照片里它是什么颜色？";
  get("question-form").fire("submit");
  await flush();
  points[1].resolve({status: "ok", mode: "observation", narration: "visual_observation",
    detail: "鼻尖", text: "从画面看，鼻尖是粉红色的。", sources: []});
  await flush();
  time.advance(10000);
  await flush();
  assert.match(get("reply-label").textContent, /AI 看图观察/);
  assert.equal(get("source-credit").textContent, "");
  assert.equal(get("sources").children.length, 0);
  assert.ok(get("reply").children.every(span => !span.children.some(child => child.className === "cite")));
  assert.equal(get("quiz-trigger").hidden, true);
  get("question").value = "它有什么用？";
  get("question-form").fire("submit");
  await flush();
  assert.match(speakers().at(-1), /AI 看图观察/);
  points[2].resolve(finding("鼻尖", "猫会用鼻子闻气味。", "吴老师"));
  await flush();
  const observation = get("qa-thread").children.at(-1);
  assert.match(observation.children.at(-1).textContent, /AI 看图观察.*粉红色/);
  assert.equal(observation.children.some(n => n.tagName === "SMALL"), false);
});

test("看图加原文讲解在重新渲染逐句朗读时只给讲解加角标，换轮后正常引用", async () => {
  const {get, points, tap, speakers} = await openHomeChat();
  await tap();
  const visual = "从画面看，鼻尖是粉红色的。";
  const explanation = "说到原因，颜色和色素有关。";
  points[0].resolve({...finding("鼻尖", visual + explanation, "林老师"), mode: "science",
    narration: "qwen", visual_note: visual});
  await flush();
  const marks = () => get("reply").children.map(span => span.children.filter(c => c.className === "cite").length);
  assert.deepEqual(marks(), [0, 1]);
  assert.equal(get("source-credit").textContent, "知乎原文 · 林老师");
  get("reply").children[1].children[0].fire("click");
  assert.equal(get("source-box").open, true);
  get("question").value = "作者怎么说？";
  get("question-form").fire("submit");
  await flush();
  points[1].resolve({...finding("鼻尖", visual + explanation, "吴老师"), mode: "science", narration: "qwen"});
  await flush();
  assert.deepEqual(marks(), [1, 1]);
  assert.match(speakers().at(-1), /AI 看图.*讲解参考.*林老师/);
  assert.match(get("qa-thread").children[0].children.at(-1).textContent, /讲解参考.*林老师/);
});

test("候选原文未采用时标出第三方 AI，收起后的来源也不引用候选答主", async () => {
  const time = fakeClock();
  const {stream, calls} = controlledStreams();
  const {get, clickPoint} = await openDemo({stream, globals: time.globals});
  clickPoint(60, 40);
  await flush();
  const call = calls[0];
  call.emit("matched", {title: "候选文章", author: "候选作者"});
  call.emit("result", {...call.body, ...finding("杯子"), mode: "companion", narration: "third_party_ai", sources: []});
  await flush();
  time.advance(10000);
  await flush();
  assert.equal(get("source-receipt").hidden, false);
  assert.match(get("receipt-kind").textContent, /第三方 AI/);
  assert.equal(get("receipt-title").hidden, true);
  assert.equal(get("receipt-author").hidden, true);
  assert.equal(get("sources").children.length, 0);
  assert.match(get("guide-status").textContent, /第三方 AI/);
  const last = get("chain").children.at(-1);
  assert.equal(last.className, "chain-sum");
  const summary = last.children[0].children.find(node => node.className === "chain-sum-text").textContent;
  assert.match(summary, /第三方 AI/);
  assert.doesNotMatch(summary, /候选作者|候选文章/);
});

test("无匹配原文允许再试，出题超时也能重新操作", async () => {
  const time = fakeClock();
  const pending = deferred();
  const {get, clickPoint, points} = await openDemo({globals: time.globals, quiz: pending.promise});
  clickPoint(70, 30);
  await flush();
  points[0].resolve({status: "no_match", detail: "树叶", text: "换个角度再看看。", sources: []});
  await flush();
  assert.equal(get("retry").hidden, false);
  get("retry").fire("click");
  await flush();
  points[1].resolve(finding("树叶"));
  await flush();
  get("quiz-trigger").fire("click");
  await flush();
  assert.equal(get("quiz-trigger").disabled, true);
  time.advance(20000);
  await flush();
  assert.equal(get("quiz-trigger").disabled, false);
  pending.resolve({available: true, question: "迟到的题目"});
  await flush();
  assert.equal(get("quiz-card").hidden, true);
});

test("正文句子挂角标，点角标展开出处并高亮对应那一条", async () => {
  const {get, clickPoint, points} = await openDemo();
  clickPoint(60, 40);
  await flush();
  points[0].resolve({status: "ok", detail: "票孔", mode: "story", narration: "zhida", text: "作者讲起旧车票。它是硬纸板做的。",
    sources: [
      {url: "https://www.zhihu.com/question/1/answer/2", title: "旧车票", author: "作者", evidence: "硬纸板做的"},
      {url: "https://www.zhihu.com/question/3/answer/4", title: "另一种票", author: "另一位", evidence: "软纸印的"}
    ]});
  await flush();
  const marks = get("reply").children.map(span => span.children.find(child => child.className === "cite")).filter(Boolean);
  assert.equal(marks.length, 1);                              // 只给真正对得上的那句挂角标，不硬凑
  assert.deepEqual(marks.map(mark => mark["data-mark"]), ["①"]);   // 「硬纸板做的」对得上第一篇的原文线索
  assert.equal(get("reply").textContent, "有位朋友讲起旧车票。它是硬纸板做的。");  // 角标不带文字，不污染正文
  marks[0].fire("click");
  assert.equal(get("source-box").open, true);
  const rows = get("sources").children;
  assert.deepEqual(rows.map(row => row["data-hl"]), ["true", "true", "true", "false", "false", "false", "false"]);
});

test("决赛增强：显性展示知乎同款提问、多答主视角圆桌、猜猜看入口与本地图鉴印章", async () => {
  const storage = new Map();
  const localStorage = {
    getItem: k => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => { storage.set(k, String(v)); },
    removeItem: k => { storage.delete(k); }
  };
  const {get, clickPoint, points} = await openDemo({globals: {window: {localStorage, addEventListener() {}}}});
  clickPoint(52, 48);
  await flush();
  points[0].resolve({
    status: "ok", detail: "屋脊兽", mode: "science", narration: "zhida",
    text: "屋脊兽最早是用来罩住固定瓦片的大铁钉，防止雨水渗进木头里。",
    zhihu_question: "为什么故宫屋檐上要排一排屋脊兽？",
    perspectives: [
      {id: "p0", lens: "funfact", lens_label: "冷知识", kind: "science", author: "艺旅文化", title: "什么是中国屋脊兽？", excerpt: "屋脊兽最早…", url: "https://www.zhihu.com/question/1001/answer/2001", active: true},
      {id: "p1", lens: "story", lens_label: "亲历故事", kind: "story", author: "古建漫游者", title: "带孩子看故宫屋脊兽", excerpt: "我小时候…", url: "https://zhuanlan.zhihu.com/p/3001", active: false}
    ],
    sources: [{url: "https://www.zhihu.com/question/1001/answer/2001", title: "什么是中国屋脊兽？", author: "艺旅文化", evidence: "屋脊兽最早是用来罩住固定瓦片的大铁钉"}]
  });
  await flush();
  // 前置两颗永远排在这一行最前
  assert.equal(get("quiz-trigger").hidden, false);
  assert.equal(get("radar-btn").hidden, false);
  // 核心入口确定性可见：知乎同款好奇、去知乎发问与追问选项不再被随机隐藏
  assert.equal(get("zhihu-question").hidden, false);
  assert.equal(get("ask-zhihu-trigger").hidden, false);
  assert.ok(get("options").children.some(node => !node.hidden));
  assert.match(get("zhihu-question").children.map(node => node.textContent).join(""), /为什么故宫屋檐上要排一排屋脊兽？/);
  assert.equal(get("perspectives-wrap").hidden, false);
  const perspectiveAvatars = (get("perspective-avatars").children || []).filter(node => node.className === "perspective-avatar");
  assert.equal(perspectiveAvatars.length, 2);
  assert.equal(perspectiveAvatars[0]["data-active"], "true");
  assert.equal(get("atlas-grid").children.length, 1);
  assert.match(get("atlas-stats").textContent, /1 枚印章 · 1 位知乎答主/);
  assert.equal(get("share-zhihu").disabled, false);

  // 点击「去知乎发问」展开手绘提问预览卡，并自动填充提问文案
  get("ask-zhihu-trigger").fire("click");
  assert.equal(get("zhihu-ask-card").hidden, false);
  assert.match(get("zhihu-ask-draft").value, /屋脊兽/);
  assert.match(get("zhihu-ask-draft").value, /#指间万象/);
  get("zhihu-copy-btn").fire("click");
  assert.equal(get("zhihu-copy-btn").textContent, "已复制 ✓");
  get("zhihu-ask-close").fire("click");
  assert.equal(get("zhihu-ask-card").hidden, true);
});

async function demoRoundtable(quiz) {
  const views = [
    {id: "p0", kind: "science", author: "阿禾", title: "瓦片", url: "https://zhuanlan.zhihu.com/p/11", evidence: "瓦片能防雨"},
    {id: "p1", kind: "story", author: "小林", title: "屋顶", url: "https://zhuanlan.zhihu.com/p/22", evidence: "我见过屋顶的小兽"}
  ];
  const view = index => ({
    status: "ok", detail: "屋脊兽", mode: views[index].kind, narration: "zhida",
    text: views[index].evidence + "。", sources: [views[index]],
    perspectives: views.map((item, i) => ({...item, active: i === index})),
    guide: index ? "你看见了什么？" : "它挡住了什么？",
    followups: [index ? "它有什么用？" : "有故事吗？"]
  });
  const demo = await openDemo({quiz, perspective: view(1)});
  demo.clickPoint(52, 48);
  await flush();
  demo.points[0].resolve(view(0));
  await flush();
  const card = demo.get("quiz-card");
  card.append = (...nodes) => card.children.push(...nodes);
  return {...demo, card, trigger: demo.get("quiz-trigger"), switchAuthor: async () => {
    demo.get("perspective-avatars").querySelectorAll(".perspective-avatar")[1].fire("click");
    await flush();
    assert.equal(demo.get("source-credit").textContent, "知乎原文 · 小林");
  }};
}

test("换答主后丢弃迟到的旧题，出处、引导语和追问同步换新", async () => {
  const pending = deferred();
  const {get, card, trigger, switchAuthor} = await demoRoundtable(pending.promise);
  trigger.fire("click");
  await flush();
  assert.equal(trigger.disabled, true);
  await switchAuthor();
  pending.resolve({available: true, question: "上一位的题？", options: ["甲", "乙"], answer_index: 0});
  await flush();
  assert.equal(card.hidden, true);
  assert.equal(trigger.disabled, false);
  assert.equal(trigger.textContent, "考考我 · 猜猜看");
  assert.equal(get("guide-nudge").textContent, "你看见了什么？");
  assert.equal(get("options").children[0].textContent, "它有什么用？");
  assert.deepEqual(get("sources").children.filter(row => row.href).map(row => row.href),
    ["https://zhuanlan.zhihu.com/p/22"]);
});

test("切换后再追问，历史记录里只保留刚才听到的答主和讲述", async () => {
  const {get, points, switchAuthor} = await demoRoundtable();
  await switchAuthor();
  get("options").children[0].fire("click");
  await flush();
  points.at(-1).resolve(finding("屋脊兽", "下一问的讲述", "小林"));
  await flush();
  const thread = get("qa-thread");
  assert.equal(thread.children.length, 1);
  assert.deepEqual(thread.children[0].children.map(node => node.textContent),
    ["看山 · 我见过屋顶的小兽。", "知乎作者 · 小林"]);
});

test("收起和重开猜猜看保持按钮文案同步，换答主后重置", async () => {
  const {card, trigger, switchAuthor} = await demoRoundtable({available: true, question: "瓦片有什么用？",
    options: ["甲", "乙"], answer_index: 0});
  trigger.fire("click");
  await flush();
  assert.equal(card.hidden, false);
  trigger.fire("click");
  assert.equal(card.hidden, true);
  assert.equal(trigger.textContent, "考考我 · 猜猜看");
  trigger.fire("click");
  assert.equal(trigger.textContent, "收起猜猜看");
  await switchAuthor();
  assert.equal(card.hidden, true);
  assert.equal(trigger.textContent, "考考我 · 猜猜看");
});

test("原文不足时只隐藏该答主的挑战入口", async () => {
  const {trigger, switchAuthor} = await demoRoundtable({available: false});
  trigger.fire("click");
  await flush();
  assert.equal(trigger.hidden, true);
  await switchAuthor();
  assert.equal(trigger.hidden, false);
  assert.equal(trigger.disabled, false);
});

test("雷达按钮只发送当前图的热点编号和坐标，手动点图不沿用热点", async () => {
  const spot = {id: "h1", label: "纸风车", x: .28, y: .61};
  const {get, clickPoint, points} = await openDemo({hotspots: () => ({hotspots: [spot]})});
  get("radar-quick-btn").fire("click");
  await flush();
  get("photo-hotspots").children[0].fire("click");
  await flush();
  assert.equal(points[0].body.hotspot_id, "h1");
  assert.equal(points[0].body.x, spot.x);
  assert.equal(points[0].body.y, spot.y);
  assert.equal(points[0].body.question, "");
  assert.ok(!JSON.stringify(points[0].body).includes(spot.label));
  points[0].resolve({status: "ok", detail: "纸风车", mode: "science", text: "迎风转。", sources: []});
  await flush();
  clickPoint(42, 38);
  await flush();
  assert.equal(points[1].body.hotspot_id, undefined);
  points[1].resolve({status: "unclear", text: "再看看。"});
  await flush();
});

test("功能部件标题交代所属物品", async () => {
  const {get, clickPoint, points} = await openDemo();
  clickPoint(80, 50);
  await flush();
  points[0].resolve({status: "ok", detail: "光圈", object_name: "照相机",
    mode: "science", text: "调节进光量。", sources: []});
  await flush();
  assert.equal(get("reply-heading").textContent, "照相机的光圈");
  assert.equal(get("peek-title").textContent, "照相机的光圈");
});

test("扫描时改指，旧扫描结束后雷达按钮可再次点击", async () => {
  const pending = deferred();
  const {get, clickPoint, points} = await openDemo({hotspots: () => pending.promise});
  get("radar-quick-btn").fire("click");
  await flush();
  clickPoint(52, 48);
  await flush();
  points[0].resolve({status: "ok", detail: "井盖", mode: "science", text: "观察井盖。", sources: []});
  await flush();
  pending.resolve({hotspots: []});
  await flush();
  assert.equal(get("radar-btn").disabled, false);
  assert.equal(get("radar-btn")["data-loading"], "false");
});

test("印章落盘后派发 pointatlas:discovered，初次发现与答对挑战都携带对应出处", async () => {
  const storage = new Map();
  const events = [];
  const window = {
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key)
    },
    addEventListener() {},
    dispatchEvent(event) {
      if (event.type === "pointatlas:discovered") {
        events.push({detail: event.detail, saved: storage.get("pointatlas.atlas.v1")});
      }
    }
  };
  const source = {author: "测试作者", title: "测试标题", url: "https://www.zhihu.com/question/1/answer/2"};
  const quiz = {
    available: true, question: "观察到了什么？", options: ["井盖", "树叶"], answer_index: 0,
    explanation: "看到了井盖。", source_author: source.author, source_title: source.title, source_url: source.url
  };
  const {get, clickPoint, points} = await openDemo({quiz, globals: {
    window, CustomEvent: class { constructor(type, {detail}) { this.type = type; this.detail = detail; } }
  }});
  clickPoint(52, 48);
  await flush();
  points[0].resolve({status: "ok", detail: "井盖", mode: "science", text: "观察井盖。", sources: [source]});
  await flush();
  const card = get("quiz-card");
  card.append = (...nodes) => card.children.push(...nodes);
  get("quiz-trigger").fire("click");
  await flush();
  card.querySelector(".quiz-opts").children[0].fire("click");
  assert.equal(events.length, 2);
  for (const [index, {detail, saved}] of events.entries()) {
    const [entry] = JSON.parse(saved);
    assert.deepEqual({...detail}, {
      label: "井盖", ...source, captureKind: "upload", quizPassed: index === 1, thumb: entry.thumb, photo: "",
      summary: "观察井盖。", mode: "science", question: "", excerpt: "", ts: entry.ts, needsBounty: false
    });
    assert.equal(entry.label, detail.label);
    assert.equal(entry.captureKind, detail.captureKind);
    assert.equal(entry.quizPassed, detail.quizPassed);
  }
  clickPoint(80, 50);
  await flush();
  points[1].resolve({status: "ok", detail: "苔藓", mode: "companion", text: "看看表面的纹理。", sources: []});
  await flush();
  assert.equal(events[2].detail.label, "苔藓");
  assert.equal(events[2].detail.needsBounty, true);
  assert.equal(events[2].detail.mode, "companion");
  assert.equal(events[2].detail.summary, "看看表面的纹理。");
  assert.equal(events[2].detail.author, "");
  assert.equal(events[2].detail.url, "");
});

test("知乎暂无合适出处时自动突出「去知乎发问」反哺入口（仅家长）", async () => {
  const {get, clickPoint, points} = await openDemo();
  get("call").setAttribute("data-user-mode", "parent");
  clickPoint(50, 50);
  await flush();
  points[0].resolve({
    status: "no_match", detail: "日晷", mode: "observation", narration: "none",
    text: "我找到的帖子还不足以解释你问的这一处。", sources: []
  });
  await flush();
  assert.equal(get("quiz-bar").hidden, false);
  assert.equal(get("quiz-trigger").hidden, true);
  assert.equal(get("ask-zhihu-trigger")["data-highlight"], "true");
  get("ask-zhihu-trigger").fire("click");
  assert.equal(get("zhihu-ask-card").hidden, false);
  assert.match(get("zhihu-ask-draft").value, /日晷/);
});

test("儿童态无来源不显示去知乎发问，仍保留重拍与追问入口", async () => {
  const {get, clickPoint, points} = await openDemo();
  clickPoint(50, 50);
  await flush();
  points[0].resolve({
    status: "no_match", detail: "日晷", mode: "observation", narration: "none",
    text: "我找到的帖子还不足以解释你问的这一处。", sources: []
  });
  await flush();
  assert.equal(get("ask-zhihu-trigger").hidden, true);
  assert.equal(get("zhihu-ask-card").hidden, true);
  assert.equal(get("quiz-bar").hidden, false);
});

function externalAnchor(href) {
  return {
    getAttribute(name) { return name === "href" ? href : null; },
    closest(selector) { return selector === "a[href]" ? this : null; }
  };
}

test("儿童和家长点灵感都在站内提问，只有点击讲解的出处才触发外链提醒或确认", async () => {
  const title = "为什么故宫屋檐上总排着一队小神兽？";
  const url = "https://www.zhihu.com/question/1/answer/2";
  for (const mode of ["child", "parent"]) {
    const {get, points, uploads, fireDocument, opened} = await openDemo({
      upload: false, inspirations: [{title, url: "https://www.zhihu.com/search?q=roof"}]
    });
    get("call").setAttribute("data-user-mode", mode);
    const card = get("hot-sparks-list").children[0];
    assert.equal(card.tagName, "BUTTON");
    assert.equal(card.href, undefined);
    assert.equal(fireDocument("click", {target: card}).defaultPrevented, false);
    card.fire("click");
    await flush();
    assert.equal(points[0].body.inspiration, title);
    assert.deepEqual(uploads, []);
    assert.equal(get("surface").disabled, true);
    points[0].resolve({status: "ok", detail: "屋脊兽", mode: "science", narration: "zhida",
      text: "屋脊兽能保护屋顶。", sources: [{url, title: "屋脊兽的由来", author: "测试作者"}]});
    await flush();
    assert.equal(get("reply-heading").textContent, "屋脊兽");
    assert.equal(get("name-detail").hidden, true);
    assert.equal(get("radar-btn").hidden, true);
    assert.equal(get("sources").children[0].href, url);
    assert.equal(fireDocument("click", {target: externalAnchor(url)}).defaultPrevented, true);
    assert.equal(get("link-gate")["data-kind"], mode === "child" ? "reminder" : "confirm");
    get("link-gate-cancel").fire("click");
    assert.deepEqual(opened, []);
    get("options").children[0].fire("click");
    await flush();
    assert.equal(points[1].body.inspiration, title);
    assert.ok(points[1].body.question);
  }
});

test("灵感换题、会话过期和重新选图都不会串用前一题", async () => {
  const titles = ["第一张灵感", "第二张灵感"];
  const {get, points, uploads, choose, clickPoint} = await openDemo({
    upload: false, inspirations: titles.map(title => ({title}))
  });
  const [first, second] = get("hot-sparks-list").children;
  first.fire("click");
  await flush();
  second.fire("click");
  await flush();
  assert.equal(points[0].signal.aborted, true);
  points[1].expire();
  await flush();
  assert.equal(points[2].body.inspiration, titles[1]);
  points[2].resolve({status: "no_match", detail: "第二题", text: "没找到合适的原文。"});
  points[0].resolve({status: "ok", detail: "第一题", text: "迟到的结果。"});
  await flush();
  assert.equal(get("reply-heading").textContent, "第二题");
  assert.equal(get("source-box").hidden, true);
  assert.equal(get("quiz-trigger").hidden, true);
  choose("photo.png");
  await flush();
  clickPoint(40, 30);
  await flush();
  assert.equal(uploads.length, 1);
  assert.equal(points[3].body.inspiration, undefined);
});

test("中键打开外链也要过儿童提醒或家长确认，右键和站内跳转保持原样", async () => {
  const {get, fireDocument, opened} = await openDemo({upload: false});
  const target = externalAnchor("https://www.zhihu.com/question/1/answer/2");
  assert.equal(fireDocument("auxclick", {button: 2, target}).defaultPrevented, false);
  assert.equal(fireDocument("auxclick", {button: 1, target: externalAnchor("/home/")}).defaultPrevented, false);
  for (const mode of ["child", "parent"]) {
    get("call").setAttribute("data-user-mode", mode);
    assert.equal(fireDocument("auxclick", {button: 1, target}).defaultPrevented, true);
    assert.equal(get("link-gate").getAttribute("data-kind"), mode === "child" ? "reminder" : "confirm");
    get("link-gate-cancel").fire("click");
  }
  assert.equal(opened.length, 0);
});

test("独立探索页：儿童点外链先提醒，家长点外链确认后才打开新标签", async () => {
  const {get, fireDocument, opened} = await openDemo({upload: false});
  const call = get("call");
  const reminder = "当前处于儿童模式，请点击右上角模式按钮，切换到家长模式后再打开链接。";

  call.setAttribute("data-user-mode", "child");
  const childEvent = fireDocument("click", {
    target: externalAnchor("https://www.zhihu.com/question/1/answer/2")
  });
  assert.equal(childEvent.defaultPrevented, true);
  assert.equal(childEvent.propagationStopped, true);
  assert.equal(childEvent.immediatePropagationStopped, true);
  assert.equal(opened.length, 0);
  assert.equal(get("link-gate").hidden, false);
  assert.equal(get("link-gate").getAttribute("data-kind"), "reminder");
  assert.equal(get("link-gate-title").textContent, "儿童模式提醒");
  assert.equal(get("link-gate-note").textContent, reminder);
  assert.equal(get("link-gate-url").hidden, false);
  assert.equal(get("link-gate-url").textContent, "将前往：zhihu.com");
  assert.equal(get("link-gate-cancel").hidden, true);
  assert.equal(get("link-gate-ok").textContent, "知道了");
  get("link-gate-ok").fire("click");
  assert.equal(get("link-gate").hidden, true);

  call.setAttribute("data-user-mode", "parent");
  const parentEvent = fireDocument("click", {
    target: externalAnchor("https://www.zhihu.com/question/9/answer/9")
  });
  assert.equal(parentEvent.defaultPrevented, true);
  assert.equal(opened.length, 0, "确认前不能打开新标签");
  assert.equal(get("link-gate").hidden, false);
  assert.equal(get("link-gate").getAttribute("data-kind"), "confirm");
  assert.equal(get("link-gate-title").textContent, "要打开这个外部链接吗？");
  assert.equal(get("link-gate-url").textContent, "https://www.zhihu.com/question/9/answer/9");
  assert.equal(get("link-gate-cancel").hidden, false);
  assert.equal(get("link-gate-ok").textContent, "继续打开");
  get("link-gate-ok").fire("click");
  assert.equal(get("link-gate").hidden, true);
  assert.deepEqual(opened, [["https://www.zhihu.com/question/9/answer/9", "_blank", "noopener,noreferrer"]]);
});

test("设置打开时焦点进入面板，首尾循环，Esc 关闭后回到入口", async () => {
  const {get, document, fireDocument} = await openDemo();
  const entry = get("btn-settings");
  const first = get("settings-close");
  const last = get("float-toggle");
  for (const node of [entry, first, last]) {
    node.tabIndex = 0;
    node.getClientRects = () => [{}];
    node.focus = () => { document.activeElement = node; };
  }
  get("memory-panel").querySelectorAll = () => [first, last];
  entry.focus();
  entry.fire("click");
  assert.equal(document.activeElement, first);
  assert.equal(fireDocument("keydown", {key: "Tab", shiftKey: true}).defaultPrevented, true);
  assert.equal(document.activeElement, last);
  assert.equal(fireDocument("keydown", {key: "Tab"}).defaultPrevented, true);
  assert.equal(document.activeElement, first);
  fireDocument("keydown", {key: "Escape"});
  assert.equal(document.activeElement, entry);
  assert.equal(fireDocument("keydown", {key: "Tab"}).defaultPrevented, false);
});

test("浏览器语音识别失败时按原因提示，不向孩子显示接口错误码", async () => {
  const time = fakeClock();
  let error;
  class SpeechRecognition {
    start() { this.onstart(); this.onerror({error}); this.onend(); }
  }
  const {get} = await openDemo({globals: {...time.globals, window: {SpeechRecognition, addEventListener() {}}}});
  for (const [code, hint] of [
    ["audio-capture", /可用的麦克风/], ["not-allowed", /麦克风权限/],
    ["no-speech", /没听清/], ["network", /暂时不可用/]
  ]) {
    error = code;
    get("mic").fire("pointerdown", {pointerId: 1});
    time.advance(500);
    get("mic").fire("pointerup", {pointerId: 1});
    assert.match(get("speech-status").textContent, hint);
    assert.doesNotMatch(get("speech-status").textContent, /[a-z]/i);
  }
});

test("未认出物体且未发起检索时，来源不误报检索无结果", async () => {
  const time = fakeClock();
  const {stream, calls} = controlledStreams();
  const {get, clickPoint} = await openDemo({stream, globals: time.globals});
  clickPoint(60, 40);
  await flush();
  const call = calls[0];
  call.emit("stage", {stage: "vision"});
  call.emit("result", {...call.body, status: "unclear", detail: "", text: "请再指一处试试。"});
  await flush();
  time.advance(5000);
  await flush();
  const last = get("chain").children.at(-1);
  const summary = last.children[0].children.find(node => node.className === "chain-sum-text").textContent;
  assert.match(summary, /尚未检索/);
  assert.doesNotMatch(summary, /暂无合适原文/);
});

test("上传错误依次显示五秒，新的提示替换旧提示并重新计时", async () => {
  const time = fakeClock();
  const navigator = {mediaDevices: {getUserMedia: async () => { throw new Error("denied"); }}};
  const {get, uploads} = await openDemo({globals: {navigator, ...time.globals}, upload: false});
  get("btn-flip").fire("click");
  await flush();
  get("media-gate-cam").fire("click");
  await flush();
  const toast = get("upload-error");
  assert.equal(get("media-gate").hidden, false);
  assert.equal(toast.textContent, "");
  let first = true;
  for (const file of [
    {type: "text/plain", size: 10},
    {type: "image/png", size: 9 * 1024 * 1024}
  ]) {
    if (!first) {
      time.advance(4999);
      assert.equal(toast.hidden, false);
    }
    get("upload").files = [file];
    get("upload").fire("change");
    assert.equal(toast.textContent, imageError(file));
    first = false;
  }
  time.advance(4999);
  assert.equal(toast.hidden, false);
  time.advance(1);
  assert.equal(toast.hidden, true);
  assert.equal(uploads.length, 0);
});

test("上传副本按字节预算缩放，保留原图并释放临时位图", async () => {
  const draws = [], sizes = [800000, 432100];
  let closed = 0;
  const canvas = {
    getContext: () => ({fillRect() {}, drawImage(bitmap, x, y, w, h) { draws.push([w, h]); }}),
    toBlob(callback, type) { callback({size: sizes.shift(), type}); }
  };
  const context = {
    module: {exports: {}},
    createImageBitmap: async () => ({width: 3000, height: 2000, close() { closed++; }}),
    File: class {constructor([blob], name) { Object.assign(this, blob, {name}); }}
  };
  vm.runInNewContext(fs.readFileSync(scriptPath, "utf8"), context);
  context.document = {createElement: () => canvas};
  const {uploadCopy} = context.module.exports;
  const original = {name: "photo.png", size: 1800000};
  const small = {size: 500000};
  assert.equal(await uploadCopy(small), small);
  assert.equal(await uploadCopy(original, {aborted: true}), original);
  assert.deepEqual(draws, []);
  const copy = await uploadCopy(original);
  assert.equal(copy.size, 432100);
  assert.equal(copy.type, "image/jpeg");
  assert.equal(original.size, 1800000);
  assert.equal(closed, 1);
  assert.equal(draws.length, 2);
  assert.equal(draws[0][0], 2048);
  assert.ok(draws[1][0] < 2048 && Math.abs(draws[1][0] / draws[1][1] - 1.5) < .002);
  context.createImageBitmap = async () => { throw new Error("no decoder"); };
  assert.equal(await uploadCopy(original), original);
});
