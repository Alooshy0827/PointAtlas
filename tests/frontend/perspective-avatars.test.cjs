// 知乎圆桌「多答主视角」头像列 + 自动播放：只测 explore.js 的 renderPerspectives /
// switchPerspective / 自动播放逻辑。DOM/CSS 契约见任务说明：
//   容器 #perspective-avatars；每枚 button.perspective-avatar
//   data-id/data-active/data-pending/data-lens/data-kind，内含 .perspective-avatar-initial 首字。
// 本文件自带 vm 桩（多监听器 + 可控假时钟），不依赖 explore.test.cjs 的内部 harness。
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const scriptPath = path.join(__dirname, "../../frontend/assets/explore.js");
const scriptCode = fs.readFileSync(scriptPath, "utf8");

const flush = () => new Promise(done => setImmediate(done));
const jsonResponse = (data, status = 200) => ({
  ok: status < 300, status,
  headers: {get: () => null},
  json: async () => data,
  blob: async () => new Blob(["voice"], {type: "audio/wav"})
});
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return {promise, resolve, reject};
}

function matches(node, selector) {
  if (!node || typeof node !== "object") return false;
  const sel = String(selector || "").trim();
  if (!sel) return false;
  // 支持本项目用到的简单选择器：裸 tag（button/img/span）、.class、#id、[attr]，以及 tag.class 复合
  const head = /^([a-zA-Z][a-zA-Z0-9]*)/.exec(sel);
  const tag = head ? head[1].toUpperCase() : "";
  const rest = head ? sel.slice(head[0].length) : sel;
  if (tag && node.tagName !== tag) return false;
  const tokens = rest.match(/\[[^\]]+\]|[.#]?[a-zA-Z0-9_-]+/g) || [];
  for (const token of tokens) {
    if (token === "[hidden]") {
      if (node.hidden !== true) return false;
    } else if (token.startsWith("[")) {
      const attr = /^\[([^\]=]+)(?:=["']?([^"']*)["']?)?\]$/.exec(token);
      if (!attr) return false;
      const [, name, value] = attr;
      if (!(name in node)) return false;
      if (value !== undefined && String(node[name]) !== value) return false;
    } else if (token.startsWith(".")) {
      if (!String(node.className || "").split(/\s+/).includes(token.slice(1))) return false;
    } else if (token.startsWith("#")) {
      if (node.id !== token.slice(1)) return false;
    } else if (!String(node.className || "").split(/\s+/).includes(token)) {
      return false;
    }
  }
  return true;
}

// 比 explore.test.cjs 的桩多一层：同一事件支持多个监听器（自动播放的取消监听要和既有 handler 共存）。
function element(tag) {
  const listeners = new Map();
  const node = {
    tagName: String(tag || "").toUpperCase(),
    value: "", textContent: "", innerHTML: "", hidden: false, disabled: false, checked: false,
    children: [], dataset: {}, style: {setProperty() {}, removeProperty() {}},
    files: [], naturalWidth: 200, naturalHeight: 100, clientWidth: 0, scrollWidth: 0,
    parentNode: null,
    append(...kids) {
      for (const kid of kids) {
        if (!kid) continue;
        kid.parentNode = this;
        this.children.push(kid);
      }
    },
    replaceChildren(...kids) {
      this.children = [];
      for (const kid of kids) this.append(kid);
    },
    removeChild(child) {
      const index = this.children.indexOf(child);
      if (index >= 0) this.children.splice(index, 1);
      if (child) child.parentNode = null;
      return child;
    },
    querySelector(selector) {
      return this.children.find(child => matches(child, selector))
        || (this.children[0] ||= element());
    },
    querySelectorAll(selector) { return this.children.filter(child => matches(child, selector)); },
    closest(selector) { return matches(this, selector) ? this : (this.parentNode?.closest?.(selector) || null); },
    cloneNode() {
      const copy = element(this.tagName);
      copy.className = this.className;
      copy.textContent = this.textContent;
      copy.hidden = this.hidden;
      copy.children = this.children.map(child => child.cloneNode(true));
      return copy;
    },
    classList: {toggle() {}, add() {}, remove() {}, contains() { return false; }},
    setAttribute(name, value) {
      this[name] = value;
      if (name === "class") this.className = value;
      if (name === "id") this.id = value;
    },
    getAttribute(name) { return this[name]; },
    hasAttribute(name) { return name in this; },
    removeAttribute(name) { delete this[name]; },
    focus() {}, blur() {}, click() { this.fire("click"); },
    addEventListener(name, handler) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(handler);
    },
    removeEventListener(name, handler) { listeners.get(name)?.delete(handler); },
    fire(type, attrs = {}) {
      const event = {type, target: this, currentTarget: this, preventDefault() {}, stopPropagation() {}, ...attrs};
      for (const handler of [...(listeners.get(type) || [])]) handler(event);
      return event;
    },
    getBoundingClientRect() { return {left: 0, top: 0, width: 200, height: 100, right: 200, bottom: 100}; },
    getClientRects() { return [{}]; },
    contains(other) { return this === other || this.children.some(child => child.contains?.(other)); },
    play: async function () { this.playing = true; },
    pause() { this.playing = false; },
    load() {}
  };
  return node;
}

function createTimers() {
  const queue = [];
  let seq = 0;
  let now = 0;
  return {
    setTimeout(fn, ms) {
      const id = ++seq;
      queue.push({id, fn, at: now + (Number(ms) || 0)});
      return id;
    },
    clearTimeout(id) {
      const index = queue.findIndex(item => item.id === id);
      if (index >= 0) queue.splice(index, 1);
    },
    // 按触发点推进：定时器里新排的相对定时器会以「当前触发时刻」为基准，和真实 setTimeout 一致。
    async advance(ms) {
      const target = now + (Number(ms) || 0);
      let guard = 0;
      while (guard++ < 200000) {
        queue.sort((a, b) => a.at - b.at);
        const next = queue[0];
        if (!next || next.at > target) break;
        queue.shift();
        now = next.at;
        next.fn();
        await flush();
      }
      now = target;
    },
    pendingCount() { return queue.length; }
  };
}

const GUIDE = "慢慢看这个木纹，旁边还有咖啡杯，有想问的随时点我。";
const BODY = "这些美丽的木纹是由于木材构成的细胞的种类、大小、排列、分布和组合方式的不同，包含木材宏观水平和微观水平的各种木纹图案。";
const READ_MS = Math.max(3600, (GUIDE + " " + BODY).replace(/\s+/g, "").length * 165);

function perspectives(activeId = "p0") {
  const rows = [
    {id: "p0", lens: "funfact", lens_label: "冷知识", kind: "science", author: "鲁班园", title: "木纹是什么", excerpt: "木纹是细胞排列…", url: "https://www.zhihu.com/question/1001/answer/2001"},
    {id: "p1", lens: "story", lens_label: "亲历故事", kind: "story", author: "鲁小北", title: "我家的木桌", excerpt: "我小时候家里…", url: "https://zhuanlan.zhihu.com/p/3001"},
    {id: "p2", lens: "principle", lens_label: "行家拆解", kind: "science", author: "源氏木语实木家居", title: "木材细胞", excerpt: "细胞的种类…", url: "https://www.zhihu.com/question/1002/answer/2002"}
  ];
  return rows.map(row => ({...row, active: row.id === activeId}));
}

function pointResult(overrides = {}) {
  return {
    status: "ok", detail: "木纹", mode: "science", narration: "zhida",
    guide: GUIDE, text: BODY,
    perspectives: perspectives("p0"),
    sources: [{url: "https://www.zhihu.com/question/1001/answer/2001", title: "木纹是什么", author: "鲁班园", evidence: "木材细胞排列"}],
    ...overrides
  };
}

function perspectiveResult(activeId, text = BODY) {
  return {
    status: "ok", detail: "木纹", mode: "science", text,
    sources: [{url: "https://www.zhihu.com/question/1001/answer/" + activeId, title: "答主" + activeId, author: "作者" + activeId, evidence: "依据"}],
    perspectives: perspectives(activeId)
  };
}

async function openDemo(options = {}) {
  const {customSpeech, Audio, AudioContext, upload = true, modeManifest, illustratedManifest} = options;
  const elements = new Map();
  const get = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const browser = element("window");
  Object.assign(browser, {
    Audio, AudioContext, innerHeight: 800,
    speechSynthesis: {getVoices: () => [], cancel() {}, speak() {}},
    SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } },
    matchMedia: () => ({matches: false, addEventListener() {}, removeEventListener() {}})
  });
  const timers = createTimers();
  const points = [];
  const perspectiveCalls = [];
  const speechCalls = [];
  const players = [];
  const modeManifestCalls = [];
  const illustratedManifestCalls = [];

  // Node 22 自带 URL.createObjectURL；老环境没有时补一个桩（只在测试进程内）。
  if (typeof URL.createObjectURL !== "function") URL.createObjectURL = () => "blob:test";
  if (typeof URL.revokeObjectURL !== "function") URL.revokeObjectURL = () => {};

  const fetchStub = async (url, options = {}) => {
    const u = String(url);
    if (u.endsWith("/session")) return jsonResponse({token: "test-token", version: 0});
    if (u.endsWith("/image")) {
      const version = Number(options.body.get("version"));
      return jsonResponse({version, width: 200, height: 100});
    }
    if (u.endsWith("/speech")) {
      const body = JSON.parse(options.body || "{}");
      speechCalls.push(body);
      return customSpeech ? customSpeech(body, options) : jsonResponse({});
    }
    if (u.endsWith("/perspective")) {
      const body = JSON.parse(options.body);
      const d = deferred();
      // 传进来的若是现成 Response（带 json 方法，如 422 错误响应）就原样透传，否则包成 200 JSON。
      const resolve = result => d.resolve(
        result && typeof result.json === "function" && "status" in result ? result : jsonResponse(result)
      );
      perspectiveCalls.push({body, resolve, reject: d.reject});
      return d.promise;
    }
    if (u.endsWith("/stop")) return jsonResponse({ok: true});
    if (u.endsWith("/point")) {
      const body = JSON.parse(options.body);
      const d = deferred();
      points.push({body, resolve: result => d.resolve(jsonResponse({...body, ...result})), reject: d.reject});
      return d.promise;
    }
    // 答主头像套图：先匹配更具体的 illustrated 子目录，再匹配顶层 mode manifest。
    // 未传 / 传 "missing" 一律 404（对应磁盘目录尚未落地，生产代码静默回退首字纯色圆）。
    if (u.includes("/expert-avatars/illustrated/manifest.json")) {
      illustratedManifestCalls.push(u);
      if (illustratedManifest === "missing" || illustratedManifest === null || illustratedManifest === undefined) {
        return {ok: false, status: 404, headers: {get: () => null}, json: async () => ({detail: "not found"})};
      }
      if (typeof illustratedManifest === "function") return illustratedManifest(u, options);
      return jsonResponse(illustratedManifest);
    }
    if (u.includes("/expert-avatars/manifest.json")) {
      modeManifestCalls.push(u);
      if (modeManifest === "missing" || modeManifest === null || modeManifest === undefined) {
        return {ok: false, status: 404, headers: {get: () => null}, json: async () => ({detail: "not found"})};
      }
      if (typeof modeManifest === "function") return modeManifest(u, options);
      return jsonResponse(modeManifest);
    }
    return jsonResponse({});
  };

  const documentStub = {
    getElementById: get,
    createElement: tag => element(tag),
    querySelectorAll: () => [],
    querySelector: selector => (selector === ".sheet-card" ? get("sheet-card") : null),
    addEventListener() {},
    activeElement: null
  };

  if (customSpeech) get("read-aloud").setAttribute("data-remote-tts", "true");

  vm.runInNewContext(scriptCode, {
    document: documentStub,
    window: browser,
    setTimeout: timers.setTimeout,
    clearTimeout: timers.clearTimeout,
    setImmediate, clearImmediate,
    console,
    fetch: fetchStub,
    FormData, Blob, URL, AbortController,
    TypeError, Error, Promise, Date, Math, JSON, Object, Array, String, Number, Boolean, RegExp, Map, Set,
    parseInt, parseFloat, isNaN, isFinite,
    ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
    MutationObserver: class { observe() {} disconnect() {} },
    location: {search: ""},
    navigator: {mediaDevices: undefined}
  });
  await flush();

  const choose = () => {
    const input = get("upload");
    input.files = [new Blob(["user image"], {type: "image/png"})];
    input.fire("change");
  };
  if (upload) {
    choose();
    await flush();
  }
  const clickPoint = (x = 52, y = 48) => {
    browser.fire("click", {isTrusted: true});
    get("surface").fire("click", {detail: 1, clientX: x, clientY: y});
  };
  const resolvePoint = result => { points.at(-1).resolve(result); };
  const resolvePerspective = (activeId, text) => { perspectiveCalls.at(-1).resolve(perspectiveResult(activeId, text)); };

  return {get, timers, points, perspectiveCalls, speechCalls, players, modeManifestCalls, illustratedManifestCalls, clickPoint, resolvePoint, resolvePerspective, flush};
}

async function setupThree(options = {}) {
  const demo = await openDemo(options);
  demo.clickPoint();
  await demo.flush();
  demo.resolvePoint(pointResult());
  await demo.flush();
  return demo;
}

test("头像列契约：三枚圆形头像带首字与完整作者/视角名，旧文字卡不再渲染", async () => {
  const {get} = await setupThree();
  const wrap = get("perspectives-wrap");
  assert.equal(wrap.hidden, false);
  const box = get("perspective-avatars");
  const avatars = box.children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars.length, 3);
  assert.equal(avatars[0].getAttribute("data-id"), "p0");
  assert.equal(avatars[0].getAttribute("data-active"), "true");
  assert.equal(avatars[0].getAttribute("data-pending"), "false");
  assert.equal(avatars[0].getAttribute("data-lens"), "funfact");
  assert.equal(avatars[0].getAttribute("data-kind"), "science");
  assert.equal(avatars[1].getAttribute("data-lens"), "story");
  assert.equal(avatars[1].getAttribute("data-kind"), "story");
  // 首字：中文答主取第一个汉字
  assert.equal(avatars[0].children[0].className, "perspective-avatar-initial");
  assert.equal(avatars[0].children[0].textContent, "鲁");
  assert.equal(avatars[1].children[0].textContent, "鲁");
  assert.equal(avatars[2].children[0].textContent, "源");
  // 作者名 + 视角名放进 title / aria-label，不丢信息
  assert.match(avatars[0].title, /@鲁班园/);
  assert.match(avatars[0].title, /冷知识/);
  assert.match(avatars[0].getAttribute("aria-label"), /@鲁班园.*冷知识/);
  assert.match(avatars[2].getAttribute("aria-label"), /@源氏木语实木家居.*行家拆解/);
  // 旧的三张文字卡与旧列表不再有内容
  assert.equal(box.querySelectorAll(".perspective-card").length, 0);
  assert.equal(get("perspectives-list").children.length, 0);
});

test("头像首字兜底：空作者名用「知」，英文作者取首字母", async () => {
  const demo = await openDemo();
  demo.clickPoint();
  await demo.flush();
  demo.resolvePoint(pointResult({
    perspectives: [
      {id: "p0", lens: "principle", lens_label: "行家拆解", kind: "science", author: "", title: "无作者", active: true},
      {id: "p1", lens: "funfact", lens_label: "冷知识", kind: "science", author: "YJZhang", title: "英文作者", active: false}
    ]
  }));
  await demo.flush();
  const avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars[0].children[0].textContent, "知");
  assert.equal(avatars[1].children[0].textContent, "Y");
});

test("无声自动播放：按估时依次切 p1、p2，播完停在最后一位不循环", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, resolvePerspective, flush} = demo;
  // 第一段（p0）估时到点 → 切 p1
  await timers.advance(READ_MS + 1000);
  await flush();
  assert.equal(perspectiveCalls.length, 1);
  assert.equal(perspectiveCalls[0].body.perspective_id, "p1");
  resolvePerspective("p1");
  await flush();
  // p1 讲完 → 切 p2
  await timers.advance(READ_MS + 1000);
  await flush();
  assert.equal(perspectiveCalls.length, 2);
  assert.equal(perspectiveCalls[1].body.perspective_id, "p2");
  resolvePerspective("p2");
  await flush();
  // p2 是最后一位：再推进很久也不会发第三次请求（不循环）
  await timers.advance(READ_MS + 1000);
  await flush();
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 2);
  // 当前高亮停在 p2
  const avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars[2].getAttribute("data-active"), "true");
  assert.equal(avatars[0].getAttribute("data-active"), "false");
});

test("孩子开始答题后，自动轮播不能换掉正在看的题目", async () => {
  const {timers, perspectiveCalls, flush, get} = await setupThree();
  get("quiz-trigger").fire("click");
  await flush();
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
});

test("手动点当前位头像：立刻取消自动播放且不发切换请求", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, flush, get} = demo;
  const activeAvatar = get("perspective-avatars").children.find(node => node.getAttribute("data-active") === "true");
  activeAvatar.fire("click");
  await flush();
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
});

test("手动点非当前位头像：取消自动播放并立即切到该位，之后不再自动连播", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, flush, get, resolvePerspective} = demo;
  const p1 = get("perspective-avatars").children.find(node => node.getAttribute("data-id") === "p1");
  p1.fire("click");
  await flush();
  assert.equal(perspectiveCalls.length, 1);
  assert.equal(perspectiveCalls[0].body.perspective_id, "p1");
  resolvePerspective("p1");
  await flush();
  // 手动切换后序列已取消：推进很久也不会自动切 p2
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 1);
});

test("发追问（提交表单）立刻取消自动播放", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, flush, get} = demo;
  get("question").value = "再讲讲木纹的年轮";
  get("question-form").fire("submit");
  await flush();
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
});

test("换落点（点画面）立刻取消自动播放", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, flush, get} = demo;
  get("surface").fire("click", {detail: 1, clientX: 120, clientY: 60});
  await flush();
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
});

test("开设置立刻取消自动播放", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, flush, get} = demo;
  get("btn-settings").fire("click");
  await flush();
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
});

test("关声音立刻取消自动播放（开声音不取消）", async () => {
  // 注意：Audio 构造发生在 setupThree 的 await 完成之前，不能引用尚未初始化的 demo，
  // 用外部 players 数组承接（与 explore.test.cjs 语音用例同一做法）。
  const players = [];
  class AudioStub {
    constructor() { players.push(this); }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  }
  const demo = await setupThree({Audio: AudioStub, customSpeech: () => jsonResponse({})});
  const {timers, perspectiveCalls, flush, get} = demo;
  await flush();
  assert.equal(players.length, 1);
  // 声音开着时先推进一段：还在朗读，不切
  await timers.advance(500);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
  // 关声音 → 取消
  get("read-aloud").fire("click");
  await flush();
  assert.equal(get("read-aloud").getAttribute("aria-label"), "开声音");
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
});

test("切换失败：弹服务端 toast 并取消整条自动播放，不再切下一位", async () => {
  const demo = await setupThree();
  const {timers, perspectiveCalls, flush, get} = demo;
  await timers.advance(READ_MS + 1000);
  await flush();
  assert.equal(perspectiveCalls.length, 1);
  // p1 切换被服务端拒绝（422 + 具体理由）
  perspectiveCalls[0].resolve({status: 422, json: async () => ({detail: "这位答主暂时没有可读依据"})});
  await flush();
  assert.match(get("upload-error").textContent, /这位答主暂时没有可读依据/);
  assert.equal(get("upload-error").hidden, false);
  // 失败后序列取消：推进很久也不会请求 p2
  await timers.advance(100000);
  await flush();
  assert.equal(perspectiveCalls.length, 1);
});

test("开声音时等这一段朗读结束才切下一位（onended 前不切，结束后切）", async () => {
  const players = [];
  class AudioStub {
    constructor() { players.push(this); }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  }
  const demo = await setupThree({Audio: AudioStub, customSpeech: () => jsonResponse({})});
  const {timers, perspectiveCalls, flush} = demo;
  await flush();
  assert.equal(players.length, 1);
  // 朗读进行中：推进若干个轮询周期也不切换
  await timers.advance(1200);
  await flush();
  assert.equal(perspectiveCalls.length, 0);
  // 模拟这一段语音自然播完（最后一段 onended → finish → remoteSpeech 清空）
  players[0].onended();
  await flush();
  // 轮询发现读完 + 260ms 宽限后切 p1
  await timers.advance(2000);
  await flush();
  assert.equal(perspectiveCalls.length, 1);
  assert.equal(perspectiveCalls[0].body.perspective_id, "p1");
});

// ── 答主头像套图（插画型）────────────────────────────────────────────────────
// 与 explore.js 内同一套 FNV-1a 稳定哈希，用于在测试里精确核对「按作者名选变体」。
function fnvIndex(text, mod) {
  const s = String(text || "");
  let h = 2166136261 >>> 0;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return mod > 0 ? (h >>> 0) % mod : 0;
}

const ILLUSTRATED_MANIFEST = {
  default: "illu-a",
  sets: [
    {id: "illu-a", name: "插画套A", variants: [
      {id: "a0", img: "a/v0.png"}, {id: "a1", img: "a/v1.png"}, {id: "a2", img: "a/v2.png"},
      {id: "a3", img: "a/v3.png"}, {id: "a4", img: "a/v4.png"}, {id: "a5", img: "a/v5.png"}
    ]},
    {id: "illu-b", name: "插画套B", variants: [
      {id: "b0", img: "b/v0.png"}, {id: "b1", img: "b/v1.png"}
    ]}
  ]
};
// 顶层 manifest：mode 开关 + 保留的首字底板四套（本测试只验证 illustration 分支，底板套不参与渲染）。
const MODE_ILLUSTRATION = {
  mode: "illustration", default: "base-a",
  sets: [{id: "base-a", name: "首字底板套A", variants: [{id: "x0", bg: "base/x0.png", fg: "#ffffff"}]}]
};

test("插画头像：mode=illustration 时按作者名哈希选变体、放 img 铺满圆并隐藏首字，跨轮次稳定", async () => {
  const demo = await setupThree({modeManifest: MODE_ILLUSTRATION, illustratedManifest: ILLUSTRATED_MANIFEST});
  await demo.flush();
  await demo.flush();
  const box = demo.get("perspective-avatars");
  const avatars = box.children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars.length, 3);
  const byId = new Map(perspectives("p0").map(row => [row.id, row]));
  const firstSrc = new Map();
  for (const btn of avatars) {
    const id = btn.getAttribute("data-id");
    const author = byId.get(id).author;
    const expectedSrc = "/assets/expert-avatars/illustrated/a/v" + fnvIndex(author, 6) + ".png";
    const imgs = btn.querySelectorAll("img.perspective-avatar-img");
    assert.equal(imgs.length, 1, id + " 应有一枚插画 img");
    const img = imgs[0];
    assert.equal(img.getAttribute("src"), expectedSrc);
    assert.equal(img.style.objectFit, "cover");
    assert.equal(img.style.borderRadius, "50%");
    assert.equal(img.style.width, "100%");
    assert.equal(img.style.height, "100%");
    assert.equal(img.alt, "");
    // 首字被隐藏（hidden + 内联 display:none），不再叠任何字
    const initial = btn.querySelector(".perspective-avatar-initial");
    assert.equal(initial.hidden, true);
    assert.equal(initial.style.display, "none");
    firstSrc.set(id, img.getAttribute("src"));
  }
  // 同一作者在全新页面上下文（模拟刷新 / 新一轮）必须选到同一张
  const demo2 = await setupThree({modeManifest: MODE_ILLUSTRATION, illustratedManifest: ILLUSTRATED_MANIFEST});
  await demo2.flush();
  await demo2.flush();
  for (const btn of demo2.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar")) {
    const id = btn.getAttribute("data-id");
    assert.equal(btn.querySelector("img.perspective-avatar-img").getAttribute("src"), firstSrc.get(id));
  }
});

test("插画头像回退：顶层 manifest 缺失（404）时保持首字纯色圆，不报错、头像列不消失", async () => {
  const demo = await setupThree({modeManifest: "missing", illustratedManifest: ILLUSTRATED_MANIFEST});
  await demo.flush();
  await demo.flush();
  const box = demo.get("perspective-avatars");
  assert.equal(box.hidden, false);
  const avatars = box.children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars.length, 3);
  for (const btn of avatars) {
    assert.equal(btn.querySelectorAll("img.perspective-avatar-img").length, 0);
    const initial = btn.querySelector(".perspective-avatar-initial");
    assert.equal(initial.hidden, false);
    assert.notEqual(initial.style.display, "none");
    assert.equal(btn.children[0].className, "perspective-avatar-initial");
    assert.ok(btn.getAttribute("data-lens")); // data-lens 纯色底契约仍在
  }
  // 顶层都没了，就不会再去拉插画 manifest
  assert.equal(demo.illustratedManifestCalls.length, 0);
});

test("插画头像回退：mode 不是 illustration 时保持首字纯色圆，且不请求插画 manifest", async () => {
  const demo = await setupThree({modeManifest: {mode: "base", default: "base-a", sets: []}, illustratedManifest: ILLUSTRATED_MANIFEST});
  await demo.flush();
  await demo.flush();
  const avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars.length, 3);
  for (const btn of avatars) assert.equal(btn.querySelectorAll("img.perspective-avatar-img").length, 0);
  assert.equal(demo.modeManifestCalls.length, 1);
  assert.equal(demo.illustratedManifestCalls.length, 0);
});

test("插画头像回退：插画 manifest 缺失或结构非法（无 sets/variants）时回退首字圆", async () => {
  const badManifests = [
    "missing",
    {default: "x", sets: []},
    {default: "x", sets: [{id: "x", variants: []}]}
  ];
  for (const illustratedManifest of badManifests) {
    const demo = await setupThree({modeManifest: MODE_ILLUSTRATION, illustratedManifest});
    await demo.flush();
    await demo.flush();
    const avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
    assert.equal(avatars.length, 3);
    for (const btn of avatars) assert.equal(btn.querySelectorAll("img.perspective-avatar-img").length, 0);
  }
});

test("插画头像：单张 img onerror 只回退该枚为首字圆，其它头像保持插画", async () => {
  const demo = await setupThree({modeManifest: MODE_ILLUSTRATION, illustratedManifest: ILLUSTRATED_MANIFEST});
  await demo.flush();
  await demo.flush();
  const avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars.length, 3);
  const [first, second, third] = avatars;
  const firstImg = first.querySelectorAll("img.perspective-avatar-img")[0];
  assert.ok(firstImg);
  firstImg.fire("error");
  await demo.flush();
  // 第一枚：img 移除、首字恢复显示
  assert.equal(first.querySelectorAll("img.perspective-avatar-img").length, 0);
  const initial0 = first.querySelector(".perspective-avatar-initial");
  assert.equal(initial0.hidden, false);
  assert.notEqual(initial0.style.display, "none");
  // 另外两枚仍是插画
  assert.equal(second.querySelectorAll("img.perspective-avatar-img").length, 1);
  assert.equal(third.querySelectorAll("img.perspective-avatar-img").length, 1);
});

test("插画头像：首帧先出首字纯色圆不阻塞，manifest 到了再切；同一轮多次渲染只请求一次", async () => {
  const modeD = deferred();
  const illuD = deferred();
  const demo = await setupThree({
    modeManifest: () => modeD.promise,
    illustratedManifest: () => illuD.promise
  });
  // 两个 manifest 都在途：头像列已同步出现且是首字圆，没有 img
  let avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars.length, 3);
  assert.equal(avatars[0].querySelectorAll("img.perspective-avatar-img").length, 0);
  assert.equal(demo.modeManifestCalls.length, 1);
  assert.equal(demo.illustratedManifestCalls.length, 0);
  // 顶层 mode 先到（illustration）：开始拉插画 manifest，但图还没到，仍无 img
  modeD.resolve(jsonResponse(MODE_ILLUSTRATION));
  await demo.flush();
  await demo.flush();
  assert.equal(demo.illustratedManifestCalls.length, 1);
  avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars[0].querySelectorAll("img.perspective-avatar-img").length, 0);
  // 插画 manifest 到了 → 异步切插画
  illuD.resolve(jsonResponse(ILLUSTRATED_MANIFEST));
  await demo.flush();
  await demo.flush();
  avatars = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(avatars[0].querySelectorAll("img.perspective-avatar-img").length, 1);
  // 手动切换一次答主（pending / 成功 / 收尾会重渲染多次）：复用缓存，不重复请求 manifest
  const p1 = demo.get("perspective-avatars").children.find(node => node.getAttribute("data-id") === "p1");
  p1.fire("click");
  await demo.flush();
  assert.equal(demo.perspectiveCalls.length, 1);
  demo.resolvePerspective("p1");
  await demo.flush();
  await demo.flush();
  assert.equal(demo.modeManifestCalls.length, 1);
  assert.equal(demo.illustratedManifestCalls.length, 1);
  // 切换后重建的新按钮仍被补上插画（缓存命中、同步 apply）
  const after = demo.get("perspective-avatars").children.filter(node => node.className === "perspective-avatar");
  assert.equal(after.length, 3);
  for (const btn of after) assert.equal(btn.querySelectorAll("img.perspective-avatar-img").length, 1);
});
