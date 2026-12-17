// 回归：讲述态收起（尤其「讲述中开设置 → 讲述在设置期间结束 → 关设置」）后，
// 3D 看山必须贴回「看山想问」圆框，不能停在框外 / 岛左上角兜底位（真机约偏下 260px）。
//
// 根因：设置打开期间主内容框（含头像框）display:none，恢复快照 mascotHold 会被
// mascotHome / setIslandState(答案回来的 revealCards→showSheet) / mascotGoTo 清掉；
// 关设置时 releaseMascotHold 见 hold=null 直接 return，看山停在「框隐藏时」算出的兜底位。
// 修复：settingsHold=true 期间保留打开那一刻的快照，关设置由 releaseMascotHold 按当前几何统一恢复。
//
// 桩沿用 tests/frontend/explore.test.cjs 验证过的 openDemo（element/fetch/deferred 逐字对齐），
// 叠加可控几何与同一虚拟时钟，让逐帧动画和出入框的时间守卫同步推进。
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const scriptPath = path.join(__dirname, "../../frontend/assets/explore.js");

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
    dataset: {}, clientWidth: 0, scrollWidth: 0,
    append(child) { this.children.push(child); },
    querySelector(selector) {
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
    classList: {toggle() {}, add() {}, remove() {}},
    replaceChildren() { this.children = []; },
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
const createElementStub = tag => Object.assign(element(), {tagName: String(tag || "").toUpperCase()});
function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}
const flush = () => new Promise(done => setImmediate(done));
const wait = ms => new Promise(done => setTimeout(done, ms));
const jsonResponse = (data, status = 200) => ({ok: status < 300, status, json: async () => data});
const photo = (name = "photo.png") => {
  const file = new Blob(["user image"], {type: "image/png"});
  file.name = name;
  return file;
};

// 默认几何：小框 32×32；讲述时 .nudge-avatar scale(4.8)，transform-origin 0% 100%（左下钉住往右上长）；
// pip（#avatar）默认 92、说话 124、讲述 146；3D 画布 168 见方、底边贴 pip 底。
function makeGeometry(size = 32, talkSize = size * 4.8) {
  return {
    vw: 1280, vh: 800,
    island: {left: 300, top: 300, width: 680, height: 500},
    frameBase: {left: 377, top: 360, width: size, height: size},
    frameShown: true,
    frameScaled: false,
    frameRect() {
      if (!this.frameShown) return {left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0};
      const b = this.frameBase;
      const bBottom = b.top + b.height;
      if (this.frameScaled) {
        const w = talkSize, h = talkSize;
        return {left: b.left, top: bBottom - h, width: w, height: h, right: b.left + w, bottom: bBottom};
      }
      return {left: b.left, top: b.top, width: b.width, height: b.height, right: b.left + b.width, bottom: bBottom};
    },
    avatarSize(av) {
      if (av.getAttribute("data-talking") === "true") return 146;
      if (av.getAttribute("data-speaking") === "true") return 124;
      return 92;
    },
    avatarRect(av) {
      const m = /translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/.exec(av.style.transform || "");
      const x = m ? parseFloat(m[1]) : 0, y = m ? parseFloat(m[2]) : 0;
      const w = this.avatarSize(av);
      return {left: x, top: y, width: w, height: w, right: x + w, bottom: y + w};
    },
    canvasRect(av, cv) {
      const ar = this.avatarRect(av);
      const scale = parseFloat((cv.style.transform || "").match(/scale\(([\d.]+)\)/)?.[1] || "1");
      const cw = 168 * scale, ch = 168 * scale;
      const cx = ar.left + ar.width / 2;
      return {left: cx - cw / 2, top: ar.bottom - ch, width: cw, height: ch, right: cx + cw / 2, bottom: ar.bottom};
    }
  };
}

// 逐字对齐 explore.test.cjs 的 openDemo，额外：avatarFrame 时叠加几何桩；fakeTimers 时注入假定时器。
async function openMascotDemo({stream, customSpeech, Audio, AudioContext, createElement = createElementStub,
                         globals = {}, upload = true, visualViewport, avatarFrame = true,
                         fakeTimers = true, motion = false, geometry = makeGeometry(), scrollport = null} = {}) {
  const elements = new Map();
  const browser = element();
  const get = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  // frame.shown 可由测试手动翻转（对齐 explore.test.cjs 的设置恢复用例）；
  // 同时真实地跟随 island[data-main=hidden]（CSS 只藏 .island-body，#island 外层 rect 保留）。
  const frameHidden = () => frame.shown === false || get("island").getAttribute("data-main") === "hidden";
  const frame = avatarFrame ? Object.assign(element(), {
    shown: true,
    getClientRects() { return frameHidden() ? [] : [{}]; },
    getBoundingClientRect() {
      if (frameHidden()) return {left: 0, top: 0, width: 0, height: 0, right: 0, bottom: 0};
      geometry.frameScaled = get("guide-nudge-card").getAttribute("data-talking") === "true";
      return geometry.frameRect();
    }
  }) : null;
  const points = [];
  const uploads = [];
  const files = [];
  const requests = [];
  const stops = [];
  const speech = {current: null, getVoices: () => [], cancel() { this.current = null; }, speak(u) { this.current = u; }};
  if (customSpeech) get("read-aloud").setAttribute("data-remote-tts", "true");

  // 几何桩：avatar / canvas / island
  const avatar = get("avatar");
  Object.defineProperty(avatar, "offsetWidth", {get() { return geometry.avatarSize(avatar); }});
  Object.defineProperty(avatar, "offsetHeight", {get() { return geometry.avatarSize(avatar); }});
  avatar.getBoundingClientRect = () => geometry.avatarRect(avatar);
  const cv = get("kanshan-3d");
  cv.getBoundingClientRect = () => geometry.canvasRect(avatar, cv);
  const island = get("island");
  island.getBoundingClientRect = () => ({...geometry.island, right: geometry.island.left + geometry.island.width, bottom: geometry.island.top + geometry.island.height});

  // 假定时器（rAF 在桩里退化成 16ms setTimeout，也进队列）。
  // 用「绝对 due 排序」的优先级队列：讲述链有 3600ms 长定时器，3D 渲染循环又会无限排 16ms 帧，
  // 简化的 delay 累加调度器会让长定时器被短帧饿死。
  const queue = [];
  let vclock = 0;
  let seq = 0;
  const timers = {
    setTimeout(fn, ms) {
      const id = ++seq;
      queue.push({id, due: vclock + (ms || 0), fn, done: false});
      return id;
    },
    clearTimeout(id) { const t = queue.find(x => x.id === id); if (t) t.done = true; },
    now: () => vclock,
    advance(budget) {
      const end = vclock + budget;
      let guard = 0;
      while (guard++ < 200000) {
        let pick = null;
        for (const t of queue) {
          if (t.done || t.due > end) continue;
          if (!pick || t.due < pick.due) pick = t;
        }
        if (!pick) break;
        pick.done = true;
        vclock = pick.due;
        pick.fn();
      }
      vclock = end;
      return budget;
    },
    pending: () => queue.filter(t => !t.done).length
  };

  const fetch = async (url, options = {}) => {
    requests.push(url);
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
    const pending = deferred();
    points.push({body, signal: options.signal, expire: () => pending.resolve(jsonResponse({detail: "请重新开始探索。"}, 401)),
      resolve: result => pending.resolve(jsonResponse({...body, ...result})),
      fail: () => pending.resolve(Promise.reject(new TypeError("disconnected")))});
    return pending.promise;
  };
  const document = {getElementById: get, createElement,
    querySelectorAll: () => [],
    querySelector: selector => (selector === ".sheet-card" ? get("sheet-card")
      : selector === ".nudge-avatar" ? frame : selector === ".island-inner" ? scrollport : null)};
  const raf = fn => timers.setTimeout(() => fn(timers.now()), 16);
  const caf = id => timers.clearTimeout(id);
  const win = Object.assign(browser, {innerWidth: geometry.vw, innerHeight: geometry.vh,
    WebGL2RenderingContext: class {}, // 放行 startMascot3d，实际渲染由下方 fakeMascot 接管。
    matchMedia: query => ({matches: !motion && query.includes("prefers-reduced-motion")}),
    Audio, AudioContext, visualViewport,
    requestAnimationFrame: raf, cancelAnimationFrame: caf,
    speechSynthesis: speech, SpeechSynthesisUtterance: class { constructor(text) { this.text = text; } }});
  const fakeMascot = {play() {}, setState() {}, step() {}, render() {}, setSize() {}};
  const sandbox = {
    console,
    document,
    window: win,
    ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
    MutationObserver: class { observe() {} disconnect() {} },
    fetch, FormData, Blob, URL, AbortController, TypeError,
    ...(stream ? {TextDecoder, ReadableStream} : {}), ...globals
  };
  if (fakeTimers) {
    const epoch = Date.now();
    sandbox.Date = class extends Date { static now() { return epoch + timers.now(); } };
    sandbox.performance = {now: timers.now};
    sandbox.setTimeout = timers.setTimeout;
    sandbox.clearTimeout = timers.clearTimeout;
    sandbox.requestAnimationFrame = raf;
    sandbox.cancelAnimationFrame = caf;
  }
  let code = fs.readFileSync(scriptPath, "utf8");
  // 测试桩：把动态 import("./mascot3d.js") 换成注入的假模块 Promise。
  // 仅替换测试内读取的源码字符串、不落盘；避免 vm 动态 import 需要 --experimental-vm-modules，
  // 也不依赖真实 WebGL。替换数暴露给测试，源码若改了 import 写法会立刻暴露。
  const mascotImportCount = (code.match(/import\(\s*["']\.\/mascot3d\.js["']\s*\)/g) || []).length;
  code = code.replace(/import\(\s*["']\.\/mascot3d\.js["']\s*\)/g, "__mascot3dModule");
  sandbox.__mascot3dModule = Promise.resolve({createMascot: () => fakeMascot});
  const context = vm.createContext(sandbox);
  const script = new vm.Script(code, {filename: scriptPath});
  script.runInContext(context);
  await flush();
  await flush();   // 让 startMascot3d 的 import().then 微任务落地，mascot3d 才会被赋值
  const choose = name => {
    const input = get("upload");
    input.files = [photo(name)];
    input.fire("change");
  };
  if (upload) { choose(); await flush(); if (fakeTimers) { timers.advance(2000); await flush(); } }
  const clickPoint = (x, y) => {
    browser.fire("click", {isTrusted: true});
    get("surface").fire("click", {detail: 1, clientX: x, clientY: y});
  };
  const resolveFinding = async (detail = "上海站", text = "作者讲起旧车票，这是一段足够长的讲述文本，用来让讲述态保持足够久。".repeat(3)) => {
    await flush();
    points[0].resolve({status: "ok", detail, mode: "story", narration: "zhida", text,
      sources: [{author: "李乐贤", title: "谈上海站", url: "https://www.zhihu.com/question/1/answer/2"}]});
    await flush();
  };
  const settings = () => get("btn-settings").fire("click");
  // 稳定基准：小框（未放大）的中心，按 92 尺寸算 homeSpot。
  // 即使设置打开、框被 display:none，也用它做「收起后应回到哪」的参照，避免拿零 rect 误算。
  const HOME92 = {
    x: geometry.frameBase.left + (geometry.frameBase.width - 92) / 2,
    y: geometry.frameBase.top + (geometry.frameBase.height - 92) / 2
  };
  const snap = () => {
    const fr = frame.getBoundingClientRect();
    const m = /translate\((-?[\d.]+)px,\s*(-?[\d.]+)px\)/.exec(avatar.style.transform || "");
    const tx = m ? +m[1] : null, ty = m ? +m[2] : null;
    return {tx, ty,
      dHomeX: tx == null ? null : Math.round(tx - HOME92.x),
      dHomeY: ty == null ? null : Math.round(ty - HOME92.y),
      frameRect: frame.getClientRects().length ? {l: Math.round(fr.left), t: Math.round(fr.top), w: Math.round(fr.width), h: Math.round(fr.height)} : null,
      avHome: avatar.getAttribute("data-home"), avTalk: avatar.getAttribute("data-talking"),
      guideTalk: get("guide").getAttribute("data-talking"),
      cardTalk: get("guide-nudge-card").getAttribute("data-talking"),
      main: get("island").getAttribute("data-main"),
      frameShown: frame.getClientRects().length > 0};
  };
  return {get, frame, geometry, motion, timers, points, uploads, stops, clickPoint, resolveFinding, settings, snap,
    mascotImportCount,
    fireResize: () => browser.fire("resize"),
    avatar, guide: get("guide"), card: get("guide-nudge-card"), flush, HOME92,
    wait: fakeTimers ? ms => { timers.advance(ms); return flush(); } : wait};
}

// 走到「正在圆框里用 3D 讲」的稳定态（对齐 explore.test.cjs 用例③的 settle 节奏）。
// text 可传多句长文：单句短文本的收尾定时器固定在 narrate 起后约 1000ms，
// 长文（多句、baseMs=max(3600,len*165)）会把收尾推到十几秒后，便于「讲述不结束」用例留足余量。
async function reachTalking(h, text = "讲完就回去。") {
  await h.wait(540);                 // 初始落框 500ms 守卫过期
  h.clickPoint(60, 40);
  await h.flush();
  await h.wait(h.motion ? 1800 : 220); // 完成离框和起跑
  await h.resolveFinding("杯沿", text);
  await h.flush();
  h.timers.advance(h.motion ? 760 : 120); // 完成飞行，进入讲述
  await h.wait(60);
  h.timers.advance(40);
  await h.flush();
}

// 多句长讲述：收尾在 narrate 起后约 15s 以上，短推进不会结束讲述。
const LONG_TALK = "作者讲起旧车票，说那是一段被雨水打湿的记忆。站台的灯昏黄，列车晚点了很久。"
  + "他在候车室里翻出一张泛黄的照片。照片背面写着一行潦草的字，是多年前的约定。"
  + "后来他才明白，有些告别其实从未真正发生。如今再回到这座小城，风里依然有熟悉的味道。";

// 打开设置：手动把框置为隐藏（模拟 CSS display:none），再触发设置开合 + 一次 resize。
function openSettings(h) {
  h.frame.shown = false;
  h.settings();
  h.timers.advance(60);
  h.fireResize();
  h.timers.advance(60);
}

// 关设置并等「主内容框回来 → releaseMascotHold → enterFrame」整条链跑完。
async function closeSettings(h) {
  h.frame.shown = true;
  h.settings();
  h.timers.advance(120);
  h.timers.advance(120);
  await h.wait(120);
  h.timers.advance(400);
  await h.flush();
}

// 让讲述链（step 3600 + 收尾 1000）在设置仍开着时自然结束；分块推进避免无限 rAF 饿死长定时器。
async function endNarrationWhileOpen(h) {
  h.timers.advance(5200);
  await h.flush();
  await h.wait(120);
  h.timers.advance(400);
  await h.flush();
}

test("回归：讲述中开设置、讲述在设置期间结束，关设置后 3D 看山贴回圆框（不再停在框外）", async () => {
  const h = await openMascotDemo();
  assert.equal(h.mascotImportCount, 1, "应恰好替换一处 mascot3d 动态 import");
  await reachTalking(h);
  const talking = h.snap();
  assert.equal(talking.avTalk, "true", "前置：已进入讲述态");
  assert.equal(talking.guideTalk, "true");

  openSettings(h);
  assert.equal(h.snap().main, "hidden", "前置：设置打开后岛主内容区隐藏");

  await endNarrationWhileOpen(h);
  const endedOpen = h.snap();
  assert.equal(endedOpen.main, "hidden", "讲述结束时设置仍开着");
  assert.notEqual(endedOpen.avTalk, "true", "前置：讲述确实在设置打开期间结束");

  await closeSettings(h);
  const after = h.snap();
  assert.equal(after.main, "back", "关设置后主内容区恢复");
  assert.equal(after.frameShown, true, "圆框恢复显示");
  assert.equal(after.avHome, "true", "看山应回到框内（data-home=true）");
  assert.notEqual(after.avTalk, "true", "讲述已结束，不应残留 data-talking");
  assert.notEqual(after.guideTalk, "true");
  assert.ok(Math.abs(after.dHomeX) <= 4 && Math.abs(after.dHomeY) <= 4,
    `关设置后应贴回圆框 HOME92=${JSON.stringify(h.HOME92)}，实际 d=(${after.dHomeX},${after.dHomeY}) tx=${after.tx},ty=${after.ty}`);
});

test("回归：讲述中开/关设置且讲述未结束，关设置后 3D 继续在圆框里讲（不切成 2D、不丢讲述态）", async () => {
  const h = await openMascotDemo();
  await reachTalking(h, LONG_TALK);
  assert.equal(h.snap().avTalk, "true");

  openSettings(h);
  // 长文收尾在十几秒后，这里只推进几百毫秒，讲述应仍在进行
  h.timers.advance(120);
  assert.equal(h.snap().avTalk, "true", "设置打开期间讲述不应被打断");

  await closeSettings(h);
  const after = h.snap();
  assert.equal(after.main, "back");
  assert.equal(after.frameShown, true);
  assert.equal(after.avTalk, "true", "关设置后应经 releaseMascotHold→followTalk 恢复讲述");
  assert.equal(after.guideTalk, "true");
  assert.equal(after.cardTalk, "true");
});

test("对照：不开设置，讲述正常结束后看山收回圆框（修复不得影响设置关闭时的常规路径）", async () => {
  const h = await openMascotDemo();
  await reachTalking(h);
  assert.equal(h.snap().avTalk, "true");

  // 给足假时钟，覆盖减少动态效果时的直接交接。
  h.timers.advance(5200);
  await h.flush();
  await h.wait(120);
  h.timers.advance(800);
  await h.flush();

  const after = h.snap();
  assert.equal(after.avHome, "true", "正常讲述结束后应 data-home=true（2D 头留在框里）");
  assert.notEqual(after.avTalk, "true", "讲述态应清除");
  assert.notEqual(after.guideTalk, "true", "引导气泡讲述态应清除");
});

for (const [start, speaking, end] of [[48, 48, 48], [32, 80, 32], [32, 80, 48]]) {
  test(`头像框 ${start}→${speaking}→${end}px：讲完后 3D 隐藏，2D 接回头像`, async () => {
    const geometry = makeGeometry(start, speaking);
    const h = await openMascotDemo({geometry, motion: true});
    assert.equal(h.snap().frameRect.w, start);
    await reachTalking(h, "听一听。讲完了。");
    await h.wait(640); // 飞行、入场都已经结束，仍在讲第一句。
    assert.equal(h.avatar.getAttribute("data-mascot"), "3d", "必须走 3D 分支，避免线稿回退让测试误过");
    assert.equal(h.snap().frameRect.w, speaking);
    assert.equal(h.snap().avTalk, "true");
    assert.equal(h.snap().avHome, "false", "讲述期间 3D 应当可见");
    assert.equal(h.frame.getAttribute("data-live"), "false", "讲述期间不应叠加线稿");

    // 模拟入场时卡片还在缩放，最终小框比首次测量更宽。旧版按入场宽度
    // 推算缩回阈值，32→48 时即使动画已停，shrink 也会永远等待下一帧。
    Object.assign(geometry.frameBase, {width: end, height: end});
    await h.wait(3000);
    const after = h.snap();
    assert.equal(after.frameRect.w, end);
    assert.equal(after.avHome, "true", "3D 应已隐藏");
    assert.equal(h.avatar.hasAttribute("data-talking"), false, "必须完成讲述态清理");
    assert.equal(h.frame.getAttribute("data-live"), "true", "头像框应重新显示 2D");
  });
}

test("讲完交接头像时再次点选，上一轮的清理不能把新一轮的看山藏起来", async () => {
  const h = await openMascotDemo({motion: true});
  await reachTalking(h);
  assert.equal(h.snap().avTalk, "true");
  await h.wait(215); // 单句在 1000ms 时自然结束，进入收回动画。
  assert.notEqual(h.snap().guideTalk, "true");
  assert.equal(h.snap().avTalk, "true", "3D 还在交接中");
  h.clickPoint(120, 55);
  await h.flush();
  assert.equal(h.points.length, 2);
  await h.wait(1050); // 经过上一轮的渐隐兜底时间和下一轮的起跑时间。
  assert.equal(h.snap().avHome, "false");
  assert.equal(h.avatar.hasAttribute("data-talking"), false);
  assert.notEqual(h.get("kanshan-3d").style.opacity, "0");
  assert.equal(h.frame.getAttribute("data-live"), "false");
});

test("3D 讲述按聊天视口和吸顶栏裁切，滚回、收起再展开和转场时同步跟随", async () => {
  const geometry = makeGeometry();
  const scrollport = element();
  scrollport.getBoundingClientRect = () => ({left:300, right:900, top:200, bottom:740, width:600, height:540});
  const h = await openMascotDemo({
    geometry, scrollport, motion:true,
    globals: {getComputedStyle: () => ({overflowY:"auto", getPropertyValue: () => ""})}
  });
  const head = scrollport.children.find(node => node.className === "chat-thread-head");
  head.getClientRects = () => [{}];
  head.getBoundingClientRect = () => ({bottom:270});
  await reachTalking(h, LONG_TALK);
  assert.equal(h.snap().avTalk, "true");
  // 32px 的框放大后头部高于 pip，上沿必须允许负 inset。
  const checkClip = () => {
    const inset = h.avatar.style.clipPath.match(/(-?[.\d]+)px/g).map(parseFloat);
    const box = h.avatar.getBoundingClientRect();
    assert.deepEqual(inset, [270 - box.top, box.right - 900, box.bottom - 740, 300 - box.left]);
  };
  checkClip();
  geometry.frameBase.top = 205;
  await h.wait(48);
  assert.equal(h.avatar.style.clipPath, "inset(50%)");
  geometry.frameBase.top = 786;
  await h.wait(48);
  checkClip();
  h.frame.shown = false;
  await h.wait(1000);
  assert.equal(h.avatar.getAttribute("data-viewport-clipped"), "true");
  h.frame.shown = true;
  geometry.frameBase.top = 340;
  await h.wait(48);
  assert.equal(h.avatar.hasAttribute("data-viewport-clipped"),false);
  checkClip();
  h.clickPoint(120,55);
  await h.wait(1200);
  assert.equal(h.avatar.style.clipPath,"");
  assert.equal(h.avatar.hasAttribute("data-viewport-clipped"),false);
});

test("头像交回 2D 的淡出过程中上翻，3D 不留在原位置", async () => {
  const geometry = makeGeometry(48,48);
  const h = await openMascotDemo({geometry,motion:true});
  await reachTalking(h);
  await h.wait(215);
  assert.equal(h.snap().avTalk,"true");
  assert.equal(h.get("kanshan-3d").style.opacity,"0");
  const top = h.snap().ty;
  geometry.frameBase.top -= 84;
  await h.wait(40);
  assert.equal(h.snap().ty,top - 84);
  await h.wait(400);
  assert.equal(h.snap().avHome,"true");
  assert.equal(h.frame.getAttribute("data-live"),"true");
});
