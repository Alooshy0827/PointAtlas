const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const src = file => fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src", file), "utf8");
const card = {topic: {title: "为什么故宫屋檐上总排着一队小神兽？", url: "https://www.zhihu.com/search?q=roof"}};
const source = {author: "测试作者", title: "屋脊兽的来历", excerpt: "一排屋脊兽。", url: "https://www.zhihu.com/question/1/answer/2?from=test"};
const answer = {status: "ok", mode: "science", narration: "zhida", text: "原文讲到了屋脊兽。", sources: [source]};

// 隔离依赖图像和 Vue 的部分，运行真实选题、弹窗状态逻辑和 API 客户端。
function topicStore(explainTopic) {
  const code = src("store/home.js");
  const context = vm.createContext({
    state: {}, api: {explainTopic}, KEYS: {}, appendEvent() {}, AbortController,
    setTimeout, clearTimeout, explainController: null
  });
  const methods = code.slice(code.indexOf("function cancelTopic()"), code.indexOf("export function openPage("))
    + code.slice(code.indexOf("export function closeOverlay()"), code.indexOf("export function visitStamp("));
  vm.runInContext(methods.replace(/^export /gm, ""), context);
  return context;
}

test("精选题不标热榜，弹窗只链接返回的原文并保留家长确认", () => {
  const seed = src("data/seed.js");
  const context = vm.createContext({});
  vm.runInContext(seed.slice(seed.indexOf("const BLOCK_TERMS"), seed.indexOf("export const DEMO_SAMPLES"))
    .replace(/^export /gm, ""), context);
  for (const [tag, expected] of [["古建冷知识", "精选灵感"], ["知乎热榜灵感", "知乎热榜"], [undefined, "精选灵感"]]) {
    assert.equal(context.pickChildTopics([{...card.topic, tag}])[0].originLabel, expected);
  }
  const vue = src("components/TopicOverlay.vue");
  assert.match(vue, /data-parent-only :href="s\.url"/);
  assert.match(vue, /第三方 AI 补充/);
  assert.match(vue, /再试一次/);
  assert.match(vue, /去拍实物/);
  assert.doesNotMatch(vue, /activeTopic\??\.url|尚未接入|实时知乎热榜|@click="ask\(/);
});

test("只发送题目，登录会话下保留真实署名、摘录及原文查询参数", async t => {
  const api = await import("../../pointatlas-home/src/lib/api.js?topic");
  let reply = answer;
  t.mock.method(global, "fetch", async (url, options) => {
    if (url === "/api/explore/session") return Response.json({token: "test"});
    assert.equal(url, "/api/explore/topic/explain");
    assert.equal(options.method, "POST");
    assert.equal(options.headers.Authorization, "Bearer test");
    assert.deepEqual(JSON.parse(options.body), {title: card.topic.title});
    return Response.json(reply);
  });
  const read = () => api.explainTopic(card.topic);
  for (const url of [source.url, "https://zhuanlan.zhihu.com/p/42", "https://zhihu.com/answer/123"]) {
    reply = {...answer, sources: [{...source, url}]};
    assert.deepEqual((await read()).sources, reply.sources);
  }
  for (const bad of [{url: card.topic.url}, {url: "https://www.zhihu.com/question/1"},
    {url: "https://zhihu.com.invalid/answer/3"}, {author: " "}, {title: ""}]) {
    reply = {...answer, sources: [{...source, ...bad}]};
    assert.deepEqual(await read(), {status: "no_match", sources: []});
  }
  for (const status of ["no_match", "unavailable"]) {
    reply = {...answer, status};
    assert.deepEqual(await read(), {status, sources: []});
  }
  reply = {...answer, mode: "companion", narration: "third_party_ai"};
  assert.equal((await read()).status, "no_match");
  reply.sources = [];
  const ai = await read();
  assert.equal(ai.status, "ok");
  assert.equal(ai.mode, "companion");
  assert.deepEqual(ai.sources, []);
});

test("换题和关闭时取消请求，旧请求的结果、失败或 finally 不影响新卡", async () => {
  const requests = [];
  const {state, openTopic, closeOverlay} = topicStore((topic, signal) =>
    new Promise((resolve, reject) => requests.push({resolve, reject, signal})));
  const old = openTopic(card);
  const current = openTopic({topic: {title: "云为什么能飘起来？"}});
  assert.equal(requests[0].signal.aborted, true);
  requests[0].resolve(answer);
  await old;
  assert.equal(state.explainBusy, true);
  assert.equal(state.explain, null);
  closeOverlay();
  assert.equal(requests[1].signal.aborted, true);
  requests[1].reject(new Error("迟到的故障"));
  await current;
  assert.equal(state.explainBusy, false);
  assert.equal(state.explainError, "");
  assert.equal(state.explain, null);
});

test("故障和限流保留题目可手动重试，过期题不复用旧讲稿", async () => {
  const replies = [{status: "unavailable"}, {status: 429}, answer, {status: 422}];
  const {state, openTopic} = topicStore(async () => {
    const reply = replies.shift();
    if (typeof reply.status === "number") throw reply;
    return reply;
  });
  for (const hint of [/连不上/, /人有点多/]) {
    await openTopic(card);
    assert.equal(state.activeTopic.title, card.topic.title);
    assert.match(state.explainError, hint);
    assert.equal(state.explain, null);
  }
  await openTopic(card);
  assert.equal(state.explain, answer);
  assert.equal(state.explainError, "");
  await openTopic(card);
  assert.equal(state.explain.status, "expired");
  assert.equal(state.explain.sources.length, 0);
  assert.equal(replies.length, 0);
});

test("复核未知、离线或回页检查中，儿童不能通过话题参数发起讲解", async () => {
  let calls = 0;
  const store = topicStore(async () => {calls++; return answer;});
  store.state.userMode = "child";
  for (const moderation of ["checking", "offline", "ready"]) {
    store.state.moderation = moderation;
    store.state.recheckingAccess = moderation === "ready";
    await store.openTopic(card);
    assert.equal(calls, 0);
  }
  store.state.recheckingAccess = false;
  await store.openTopic(card);
  assert.equal(calls, 1);
});
