const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const read = name => fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src", name), "utf8");
const store = read("store/home.js");
const detail = read("components/JournalDetail.vue");
const sample = Object.freeze({
  example: "eaves", label: "屋脊兽", ts: 100, thumb: "/assets/sample-eaves.jpg",
  author: "伯洛古建", title: "探索中国古建筑屋顶上的脊兽", excerpt: "保护木栓和铁钉",
  summary: "屋脊兽能保护木栓和铁钉。", question: "它有什么用？", quizPassed: true
});

function setup() {
  const real = Object.freeze({ label: sample.label, myNote: "我的记录", author: "真实作者" });
  const journal = Object.freeze([real, { label: "茶杯" }]);
  const events = [];
  const state = { page: "explore", homeStage: "ar", journal, activeJournal: null };
  const context = vm.createContext({
    state, KEYS: { events: "events" }, appendEvent: (_, event) => events.push(event),
    readJournal: () => journal, treasureList: () => [], cancelTopic() {},
    computed: get => Object.defineProperty({}, "value", { get })
  });
  // 除正常打开手记外，不提供写入、导航或网络依赖；误调用会直接报错。
  const extract = (from, to) => store.slice(store.indexOf(from), store.indexOf(to)).replace(/^export /gm, "");
  vm.runInContext([
    extract("function refreshJournal()", "function notifyExploreMemory"),
    extract("function onDiscovered(", "function setQuest("),
    extract("export function openExampleJournal(", "export function visitStamp("),
    detail.slice(detail.indexOf("const entry = computed"), detail.indexOf("useEscape(closeOverlay)")),
    "this.canSwitch = () => canSwitchEntry.value"
  ].join("\n"), context);
  return { context, state, real, journal, events };
}

test("示例保留本轮追问和摘录，刷新、关闭都不影响同名真实手记", () => {
  const { context, state, real, journal, events } = setup();
  context.openExampleJournal({ ...sample, url: "https://example.org", myNote: "忽略" });
  context.refreshJournal();
  assert.equal(state.overlayShown, "journal");
  assert.equal(state.activeJournal.author, sample.author);
  assert.equal(state.activeJournal.summary, sample.summary);
  assert.equal(state.activeJournal.excerpt, sample.excerpt);
  assert.equal(state.activeJournal.questions[0], sample.question);
  assert.equal(state.activeJournal.quizPassed, true);
  assert.equal(state.activeJournal.url, undefined);
  assert.equal(state.activeJournal.myNote, undefined);
  assert.equal(context.canSwitch(), false);
  context.closeOverlay();
  context.settleOverlay();
  assert.equal(state.activeJournal, null);
  assert.equal(state.page, "explore");
  assert.equal(state.homeStage, "ar");
  assert.equal(state.journal, journal);
  assert.deepEqual(events, []);
  context.openJournalEntry(real);
  assert.equal(state.activeJournal, real);
  assert.equal(context.canSwitch(), true);
  assert.equal(events[0].type, "journal-detail");
});

test("示例不写发现或进度，不请求延伸阅读，也不能发起回访和悬赏", async () => {
  const { context, state, events } = setup();
  context.openJournalEntry({ ...sample, question: "", quizPassed: false });
  assert.equal(state.activeJournal.questions.length, 0);
  assert.equal(state.activeJournal.quizPassed, false);
  context.onDiscovered({ detail: sample });
  context.saveJournalNote(sample.label, { myNote: "不会保存" });
  assert.equal((await context.loadRelatedZhihu()).length, 0);
  await context.sendJournalToBounty();
  context.visitJournalEntry();
  assert.equal(state.overlayShown, "journal");
  assert.equal(state.journal[0].myNote, "我的记录");
  assert.deepEqual(events, []);
});

test("示例复用原手记浮层，禁用原文外链、编辑分享和复习操作", () => {
  assert.match(detail, /示例手记 · 不计入进度/);
  assert.match(detail, /知乎摘录 · 团队留存/);
  assert.match(detail, /v-if="!isExample && entry.url"/);
  assert.match(detail, /<Transition v-if="!isExample"[^>]*>[\s\S]*?jnl-note-editor[\s\S]*?tsheet-receipt/);
  assert.match(detail, /<button v-if="!isExample"[^>]*@click="visitJournalEntry/);
  assert.match(detail, /@click="closeOverlay">\{\{ isExample \? '返回探索'/);
});
