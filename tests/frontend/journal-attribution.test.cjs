const { test, before, beforeEach, after } = require("node:test");
const assert = require("node:assert/strict");

const data = new Map();
let journal, atlas, keys;
before(async () => {
  global.window = {localStorage: {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key)
  }};
  journal = await import("../../pointatlas-home/src/lib/journal.js");
  atlas = await import("../../pointatlas-home/src/lib/atlas.js");
  keys = (await import("../../pointatlas-home/src/config.js")).KEYS;
});
beforeEach(() => data.clear());
after(() => { delete global.window; });

const label = "屋脊兽";
const first = {
  label, ts: 1000, mode: "science", captureKind: "camera", author: "作者甲", title: "文章甲",
  url: "https://www.zhihu.com/answer/101", excerpt: "甲的依据", summary: "甲的讲述",
  thumb: "data:image/png;base64,QQ==", photo: "data:image/png;base64,Qg=="
};
const companion = {label, ts: 2000, mode: "companion", captureKind: "inspiration", summary: "小百科的讲述"};
const last = {
  label, ts: 3000, mode: "story", captureKind: "upload", author: "作者乙", title: "文章乙",
  url: "https://www.zhihu.com/answer/102", summary: "乙的故事"
};

function checkCompanion(entry) {
  assert.equal(entry.summary, companion.summary);
  assert.equal(entry.mode, "companion");
  assert.equal(entry.captureKind, "inspiration");
  for (const field of ["url", "author", "title", "excerpt", "thumb"]) assert.equal(entry[field], "", field);
}

test("同名知乎甲 → AI → 知乎乙，换轮不串署名、摘录或照片，个人笔记和心情保留", () => {
  journal.upsertJournalEntry(first);
  journal.updateJournalNote(label, {myNote: "我数了五个", mood: "curious"});
  journal.upsertJournalEntry(companion);
  const [middle] = journal.readJournal([first], null, [{id: "roof", target: label}], {roof: first});
  checkCompanion(middle);
  assert.equal(middle.photo, "");
  assert.equal(middle.fromTreasure, null);
  assert.equal(middle.myNote, "我数了五个");
  assert.equal(middle.mood, "curious");
  journal.upsertJournalEntry(last);
  const [latest] = journal.readJournal([first]);
  assert.equal(latest.author, last.author);
  assert.equal(latest.url, last.url);
  assert.equal(latest.excerpt, "");
  assert.equal(latest.summary, last.summary);
  assert.equal(latest.captureKind, "upload");
  assert.match(journal.buildIdeaText(latest), /作者乙/);
  assert.doesNotMatch(journal.buildWeeklyText([latest]), /作者甲/);
});

test("独立探索页写了更新的印章，主页不再读取旧手记的讲稿和署名", () => {
  journal.upsertJournalEntry(first);
  data.set(keys.atlasV1, JSON.stringify([{...first, ...companion}]));
  const stamps = atlas.readAtlas();
  checkCompanion(stamps[0]);
  const [entry] = journal.readJournal(stamps);
  checkCompanion(entry);
  assert.equal(journal.journalAuthors([entry]).length, 0);
  assert.equal(atlas.atlasStats(stamps).authors, 0);
});

test("旧版手记中残留的知乎字段不进入分享文字、答主统计或任何一套周报图", async t => {
  const legacy = {...first, ...companion};
  data.set(keys.journal, JSON.stringify({[label]: legacy}));
  checkCompanion(journal.readJournal([first])[0]);
  assert.deepEqual(journal.journalAuthors([legacy]), []);
  const texts = [journal.buildIdeaText(legacy), journal.buildHomeworkText(legacy), journal.buildWeeklyText([legacy])];
  const ctx = new Proxy({
    fillText: text => texts.push(text),
    measureText: text => ({width: String(text).length * 10}),
    createLinearGradient: () => ({addColorStop() {}})
  }, {get: (target, key) => target[key] ?? (() => {})});
  global.document = {createElement: () => ({getContext: () => ctx, toDataURL: () => "data:image/png"})};
  t.after(() => { delete global.document; });
  await journal.renderJournalCardCanvas(legacy);
  for (const {id} of journal.WEEKLY_REPORT_TEMPLATES) {
    await journal.renderWeeklyJournalCanvas([legacy], {template: id});
  }
  assert.doesNotMatch(texts.join("\n"), /作者甲|文章甲|甲的依据|甲的讲述/);
  assert.match(texts.join("\n"), /第三方 AI 补充/);
});

test("场景随印章和手记保留，分享不把灵感、示例或历史记录写成实地验证", () => {
  for (const kind of ["inspiration", "camera", "sample", "upload", undefined]) {
    const stamp = {...first, captureKind: kind};
    data.set(keys.atlasV1, JSON.stringify([stamp]));
    const [entry] = journal.readJournal(atlas.readAtlas());
    assert.equal(entry.captureKind, kind || "unknown");
    const texts = [journal.buildIdeaText(entry), journal.buildHomeworkText(entry), journal.buildAskMoreText(entry)];
    assert.doesNotMatch(texts.join("\n"), /实地|亲眼|打卡验证|现场|现实里|拍到了/);
    if (kind === "sample") assert.match(texts[0], /示范图/);
    if (kind === "upload") assert.match(texts[0], /照片中/);
  }
});

test("旧动物印章读到同名企业报道时隐藏错误讲述和署名，保留原始记录、照片和笔记", () => {
  const old = {...first, label: "红蜻蜓", title: "某皮鞋公司业绩", summary: "红蜻蜓拥抱电商", myNote: "有四片翅膀"};
  const raw = JSON.stringify({红蜻蜓: old});
  data.set(keys.journal, raw);
  data.set(keys.atlasV1, JSON.stringify([old]));
  const [entry] = journal.readJournal(atlas.readAtlas());
  assert.equal(entry.myNote, old.myNote);
  assert.equal(entry.photo, old.photo);
  for (const field of ["author", "url", "title", "excerpt"]) assert.equal(entry[field], "");
  assert.doesNotMatch(entry.summary, /电商/);
  assert.equal(data.get(keys.journal), raw);
  journal.upsertJournalEntry({...last, label: old.label, summary: "蜻蜓有两对翅膀。"});
  assert.equal(journal.readJournal(atlas.readAtlas())[0].url, last.url);
});

test("照片中的窗格不展示软件教程，保留真实建筑来源和主动查阅的软件主题", () => {
  const wrong = {...first, label: "窗格", title: "资源管理器的窗格", summary: "切换水平或垂直布局。"};
  assert.equal(atlas.discoveryFields(wrong).url, "");
  assert.equal(atlas.discoveryFields({...wrong, captureKind: "inspiration"}).url, first.url);
  assert.equal(atlas.discoveryFields({...wrong, title: "传统民居的木窗格"}).url, first.url);
});

test("同次探索追问、切换答主、答题只更新手记，再次探索才改变回访计划", () => {
  const fs = require("node:fs");
  const vm = require("node:vm");
  const js = fs.readFileSync(require.resolve("../../frontend/assets/explore.js"), "utf8");
  let now = 100;
  const context = vm.createContext({
    atlasItems: [], isExample: () => false, currentFile: null, inspiration: "",
    frameFromCamera: false, lastExploreMode: "science", lastChildQuestion: "",
    ATLAS_MAX: 200, capturePointThumb: () => "", safeSourceUrl: () => true,
    journalText: () => String(now), citeSources: [last], renderAtlas() {},
    writeAtlas: items => data.set(keys.atlasV1, JSON.stringify(items)),
    Date: {now: () => ++now}, window: {}
  });
  vm.runInContext(js.slice(js.indexOf("function recordAtlasEntry("), js.indexOf("function clearAtlas(")), context);
  function record(src, quiz, newVisit) {
    context.recordAtlasEntry(label, src, quiz, newVisit);
    const [before] = atlas.readAtlas();
    atlas.syncGrowth();
    const [after] = atlas.readAtlas();
    assert.equal(after.reviews, before.reviews);
    return after;
  }
  const start = record(first, false, true);
  assert.equal(start.reviews, 0);
  for (const update of [record(first, false, false), record(last, false, false), record(last, true, false)]) {
    assert.equal(update.reviews, 0);
    assert.equal(update.due_at, start.due_at);
  }
  assert.equal(atlas.readAtlas()[0].author, last.author);
  assert.equal(atlas.readAtlas()[0].quizPassed, true);
  assert.equal(record(first, false, true).reviews, 1);
  assert.equal(record(first, false, false).reviews, 1);
});
