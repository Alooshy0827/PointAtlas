const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const file = path.join(__dirname, "../../frontend/assets/explore.js");
const html = fs.readFileSync(path.join(__dirname, "../../frontend/explore.html"), "utf8");
const script = fs.readFileSync(file, "utf8").replaceAll("\r\n", "\n");
const {safeSourceUrl} = require(file);

// 在轻量 DOM 中运行页面的实际渲染函数和“看依据”事件，不启动相机和网络。
function page() {
  const elements = new Map();
  const createElement = tagName => ({
    tagName, children: [], style: {setProperty() {}}, classList: {toggle() {}},
    append(...children) { this.children.push(...children); },
    replaceChildren() { this.children.length = 0; },
    setAttribute(key, value) { this[key] = value; },
    removeAttribute(key) { delete this[key]; },
    getAttribute(key) { return this[key]; },
    addEventListener(event, fn) { this[event] = fn; }
  });
  const el = id => {
    if (!elements.has(id)) elements.set(id, createElement("div"));
    return elements.get(id);
  };
  const ctx = {
    el, document: {createElement}, safeSourceUrl, example: true,
    homeClient: {}, twoColumns: {matches: true}, guide: {hasAttribute: () => false},
    isExample: () => ctx.example, isMobileViewport: () => false,
    cancelPerspectiveAutoplay() {}, refreshChainSummaryRow() {}, citeSources: [],
    vfActive: false, vfTitle: el("vf-title"), vfMd5: el("vf-md5"), vfStatus: el("vf-status"),
    vfResetPlayback() {}, vfCards: {}, vfStageState: {}, currentLabel: "", inspiration: ""
  };
  const section = (from, to) => {
    const start = script.indexOf(from);
    const end = script.indexOf(to, start + 1);
    assert.ok(start >= 0 && end > start, from);
    return script.slice(start, end);
  };
  vm.runInNewContext([
    section("const CHAIN_MARKS =", "let chainSteps ="),
    section("function chatCurrentAuthor(", "function chatSnapshotPrevious("),
    section("function vfSetStatus(", "function vfNormalizeCards("),
    section("function vfCardStateDone(", "function vfAddCard("),
    section("function vfBeginRun(", "function vfProgress("),
    section("function vfApplyComplete(", "function vfComplete("),
    section("function vfSyncChain(", "function vfPosition("),
    section("function chainCreditInfo(", "function refreshChainSummaryRow("),
    section("function exampleStep(", "function chainSeal("),
    section("function scrollResultTo(", "\n    }") + "\n    }",
    section("function citeEvidence(", "function highlightSource("),
    section("function highlightSource(", "\n    }") + "\n    }",
    section("function syncSourceBox(", "function cleanDisplayText("),
    section("function perspectiveAuthorHomeUrl(", "function buildPerspectiveAuthorIcon(")
  ].join("\n"), ctx);
  return ctx;
}

const source = {example: "eaves", url: "", title: "测试标题", author: "测试作者", excerpt: "测试片段"};
const result = {status: "ok", example: "eaves", mode: "science", narration: "example", sources: [source]};

test("桌面长讲述点击引用只滚正文，收起回到原句，第二处引用能定位到对应来源", () => {
  const app = page();
  const {el} = app;
  const body = el("sheet");
  body.clientHeight = 246;
  body.scrollTop = 172;
  body.getBoundingClientRect = () => ({top: 281});
  const at = offset => () => ({top: 281 + offset - body.scrollTop});
  el("source-receipt").getBoundingClientRect = at(993);
  app.showSources(result);
  const second = {getAttribute: () => "2", setAttribute() {}, getBoundingClientRect: at(1280)};
  el("sources").append(second);
  const [sentence] = app.buildReply("测试讲述。");
  sentence.children[0].click();
  assert.equal(body.scrollTop, 989);
  app.highlightSource(2);
  assert.equal(body.scrollTop, 1276);
  el("receipt-toggle").click();
  assert.equal(body.scrollTop, 172);
  app.twoColumns.matches = false;
  assert.equal(app.scrollResultTo(el("source-receipt")), false);
  app.twoColumns.matches = true;
  app.guide.hasAttribute = key => key === "data-scroll-card";
  assert.equal(app.scrollResultTo(el("source-receipt")), false);
  assert.equal(body.scrollTop, 172);
});

test("看山的过程提示放在图下，同一行在提示结束后恢复显示最新步骤", () => {
  const app = page();
  const footer = app.vfMirror = app.el("vision-float-chain");
  app.avatar = app.el("avatar");
  app.whisperEl = app.el("kanshan-whisper");
  app.el("chain").querySelectorAll = () => [{textContent: "最新一步"}];
  app.avatar.setAttribute("data-whisper-open", "true");
  app.whisperEl.textContent = "一起看看「屋脊兽」吧！";
  app.vfSyncChain();
  assert.equal(footer["data-speaker"], "kanshan");
  assert.equal(footer.textContent, app.whisperEl.textContent);
  assert.equal(footer.hidden, false);
  app.avatar.setAttribute("data-whisper-open", "false");
  app.vfSyncChain();
  assert.equal(footer["data-speaker"], undefined);
  assert.equal(footer.textContent, "最新一步");
  const home = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/styles/home.css"), "utf8");
  assert.match(home, /:has\(#call\[data-vision-float="true"\]\) \.msg-whisper\s*\{\s*display: none/);
});

test("示例的留存片段可展开和收起，不继承上轮原文或作者链接", () => {
  const app = page();
  const {el} = app;
  const live = {title: "在线标题", author: "在线作者", url: "https://www.zhihu.com/question/123/answer/456"};
  app.example = false;
  assert.equal(app.showSources({sources: [live]}), live);
  assert.equal(el("receipt-title").href, live.url);
  app.example = true;
  for (const narration of ["example", "attribution"]) {
    assert.equal(app.showSources({...result, narration}), source);
    assert.match(el("receipt-kind").textContent, /示例.*留存/);
    assert.equal(el("receipt-provenance").hidden, false);
    assert.match(html, /id="receipt-provenance"[^>]*>留存截图.*未核实/);
    assert.equal(el("receipt-title").textContent, source.title);
    assert.equal(el("receipt-author").href, undefined);
    assert.equal(el("receipt-title").href, undefined);
    assert.equal(app.buildChainSumNode().children[0].tagName, "span");
    assert.match(app.chainSummary(), /示例.*留存/);
    assert.match(app.chatCurrentAuthor(), /示例.*测试作者/);
    el("receipt-toggle").click();
    assert.equal(el("source-box").open, true);
    const rows = el("sources").children;
    assert.ok(rows.every(row => row.href === undefined));
    assert.ok(rows.some(row => row["data-hl"] === "true" && row.textContent.includes(source.excerpt)));
    el("receipt-toggle").click();
    assert.equal(el("source-box").open, false);
    const [sentence] = app.buildReply("测试讲述。");
    sentence.children[0].click();
    assert.equal(el("source-box").open, true);
    assert.equal(el("receipt-toggle")["aria-expanded"], "true");
  }
  app.example = false;
  app.showSources({sources: [live]});
  assert.equal(el("receipt-provenance").hidden, true);
  assert.equal(el("receipt-title").href, live.url);
  assert.equal(el("receipt-title").style.textDecoration, "");
});

test("看依据只加载对应的本地留存截图，换一轮不留旧截图", () => {
  const app = page();
  for (const snapshot of ["eaves-name.png", "eaves-use.png", "https://example.com/x.png", "../unknown.png"]) {
    app.showSources({...result, sources: [{...source, snapshot}]});
    const images = app.el("sources").children.filter(row => row.tagName === "img");
    assert.deepEqual(images.map(row => row.src), snapshot.startsWith("eaves-") ? ["/assets/" + snapshot] : []);
  }
});

test("普通照片不放宽来源校验，无出处、缺标记与非法链接均无示例回执", () => {
  const app = page();
  for (const bad of [
    {...result, example: undefined}, {...result, status: "no_match"}, {...result, sources: []},
    ...[{example: undefined}, {excerpt: ""}, {author: ""}, {url: "javascript:void(0)"}]
      .map(change => ({...result, sources: [{...source, ...change}]}))
  ]) {
    app.showSources(result);
    assert.equal(app.showSources(bad), null);
    assert.equal(app.el("source-receipt").hidden, true);
    assert.equal(app.el("receipt-toggle").hidden, true);
    assert.doesNotMatch(app.chatCurrentAuthor(), /测试作者/);
  }
  app.example = false;
  assert.equal(app.showSources(result), null);
  assert.equal(app.showSources({sources: [{...source, example: undefined}]}), null);
});

test("进度和过程条按示例事件显示留存资料，不补造实时检索、命中或 MD5", () => {
  const app = page();
  app.vfBeginRun("屋檐", {x: 0.8, y: 0.3});
  for (const [event, fields] of [
    ["stage", {stage: "vision"}], ["recognized", {detail: "屋脊兽"}],
    ["searching", {query: "屋脊兽"}], ["matched", source]
  ]) {
    const data = {example: "eaves", ...fields};
    const step = app.chainFromEvent(event, data);
    app.vfApplyProgress(event, data);
    assert.doesNotMatch(JSON.stringify([step, app.vfCards, app.vfTitle.textContent]), /检索|MD5|候选原文/);
  }
  app.vfApplyComplete({...result, source_md5: "ignore"});
  assert.equal(app.vfMd5.hidden, true);
  assert.equal(app.vfStatus.textContent, "已附资料");
  assert.match(app.vfTitle.textContent, /看依据/);
  app.vfApplyComplete({...result, status: "unclear", sources: []});
  assert.equal(app.vfStatus.textContent, "暂无资料");
  app.example = false;
  app.vfBeginRun("普通照片", {x: 0.3, y: 0.5});
  assert.match(app.vfTitle.textContent, /查找知乎原文/);
});
