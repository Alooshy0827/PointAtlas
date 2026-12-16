const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const component = name => fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components", name + ".vue"), "utf8");
const journal = component("JournalPage");
const sample = component("JournalSample");
const friend = component("JournalKanshan");
const ref = value => ({value});
const computed = get => Object.defineProperty({}, "value", {get});
class CustomEvent {
  constructor(type, {detail}) { this.type = type; this.detail = detail; }
}

// 仅执行 setup 中的状态和生命周期，不运行 Vue、浏览器或实际的 WebGL。
function setup(source, props, dependencies, names) {
  const hooks = {};
  const script = source.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const result = vm.runInNewContext(script + "\n;({" + names + "})", {
    ref, computed, CustomEvent, defineProps: () => props, watch() {},
    onMounted(cb) { hooks.mount = cb; }, onBeforeUnmount(cb) { hooks.unmount = cb; },
    ...dependencies
  });
  return {...hooks, ...result};
}

test("空手记用故宫实拍图，换一句后按真实手记中的对象、追问和署名出题", () => {
  const props = {};
  const {topics, line, nextTopic} = setup(friend, props, {}, "topics, line, nextTopic");
  const first = line.value;
  assert.match(first, /小兽/);
  nextTopic();
  assert.notEqual(line.value, first);
  props.entry = {label: "银杏叶", author: "旧署名", questions: ["叶子为什么像扇子？"]};
  assert.match(topics.value.join(""), /银杏叶/);
  assert.match(topics.value.join(""), /叶子为什么像扇子/);
  assert.doesNotMatch(topics.value.join(""), /小兽|旧署名/);
  props.entry = {label: "杯沿", author: "甲", url: "https://www.zhihu.com/question/1/answer/2"};
  assert.match(topics.value.join(""), /@甲/);
  assert.match(journal, /EXPLORE_ASSET_BASE \+ 'sample-eaves.jpg'/);
  assert.match(journal, /class="jnl-empty-polaroid">\s*<img :src="samplePhoto"/);
  assert.match(journal, /<JournalSample [^>]+:photo="samplePhoto"/);
});

test("直达手记时等待探索页画布到位，点击只驱动这块画布，离开时按原次序归还", () => {
  let canvas, notify, disconnected = false;
  const events = [];
  const origin = {insertBefore(node, before) { node.parentElement = this; node.nextSibling = before; }};
  const after = {parentElement: origin};
  const document = {
    querySelector: selector => selector === ".explore-root" ? {} : canvas,
    getElementById: id => id === "kanshan-3d" && canvas
  };
  class MutationObserver {
    constructor(cb) { notify = cb; }
    observe() {}
    disconnect() { disconnected = true; }
  }
  const panel = setup(friend, {}, {document, MutationObserver}, "seat, ready, greet, nextTopic");
  panel.mount();
  assert.equal(panel.ready.value, false);
  canvas = {parentElement: origin, nextSibling: after, dataset: {}, dispatchEvent(event) { events.push(event); }};
  notify();
  assert.equal(disconnected, true);
  assert.equal(panel.ready.value, true);
  const seat = {append(node) { node.parentElement = this; node.nextSibling = null; }};
  panel.seat.value = {querySelector: () => canvas};
  const model = setup(component("StartKanshan"), {pose: "wave", controls: {greet: panel.greet}}, {document}, "seat");
  model.seat.value = seat;
  model.mount();
  assert.equal(canvas.parentElement, seat);
  assert.equal(canvas.dataset.startPose, "wave");
  panel.nextTopic();
  assert.equal(events.at(-1).type, "pointatlas:journal-greet");
  assert.equal(events.at(-1).detail.pose, "happy");
  panel.unmount();
  model.unmount();
  assert.equal(canvas.parentElement, origin);
  assert.equal(canvas.nextSibling, after);
  assert.equal(canvas.dataset.startPose, undefined);
});

test("示例手记独立展示两处观察，不写手记或构造知乎来源，按 Esc 可退出", () => {
  const events = [];
  let escape;
  const modal = setup(sample, {}, {
    defineEmits: () => action => events.push(action), useEscape(fn) { escape = fn; }
  }, "dialog, details");
  modal.dialog.value = {showModal() { events.push("open"); }, close() { events.push("dismiss"); }};
  modal.mount();
  assert.equal(modal.details.length, 2);
  assert.match(sample, /示例手记 · 不会保存/);
  assert.match(sample, /@click="selected = i"/);
  assert.doesNotMatch(sample, /store\/home|saveJournal|openJournalEntry|localStorage|https?:|fetch\(|知乎答主/);
  escape();
  modal.unmount();
  assert.deepEqual(events, ["open", "close", "dismiss"]);
});

test("离开示例先关闭弹窗，再打开指定首页，设备入口继续走原安全提醒流程", async () => {
  const code = journal.slice(journal.indexOf("const sampleOpen"), journal.indexOf("const AUTHOR_PREVIEW_COUNT"));
  for (const view of ["sample", "camera"]) {
    const actions = [];
    const api = vm.runInNewContext(code + "\n;({sampleOpen, exploreFromJournal})", {
      ref, CustomEvent, EXPLORE_ASSET_BASE: "/assets/", nextTick: async () => actions.push("tick"),
      openPage(page) { assert.equal(api.sampleOpen.value, false); actions.push(page); },
      window: {dispatchEvent(event) { actions.push(event.type, event.detail.view); }}
    });
    api.sampleOpen.value = true;
    await api.exploreFromJournal(view);
    assert.deepEqual(actions, ["explore", "tick", "pointatlas:show-home", view]);
    assert.ok(sample.includes("emit('explore', '" + view + "')"));
  }
});
