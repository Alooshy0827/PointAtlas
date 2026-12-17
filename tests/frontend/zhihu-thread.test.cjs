const test = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const lib = import("../../pointatlas-home/src/lib/zhihu-thread.js");
const question = "https://www.zhihu.com/question/1234567890123456789";
const answer = question + "/answer/987654321";
const result = {
  item: {
    zhihu_ready: true, bounty: false, zhihu_url: answer + "?utm=test", zhihu_author: "测试答主",
    zhihu_title: "测试问题", zhihu_excerpt: "测试摘录"
  }
};

function browser(t) {
  const memory = new Map();
  const localStorage = {
    getItem: key => memory.get(key), setItem: (key, value) => memory.set(key, value),
    removeItem: key => memory.delete(key)
  };
  const old = globalThis.window;
  globalThis.window = Object.assign(new EventTarget(), { localStorage });
  t.after(() => { globalThis.window = old; });
  return { memory, localStorage };
}

test("只接收完整知乎问题或同题回答，保留大整数 ID，去除参数和锚点", async () => {
  const { questionUrl } = await lib;
  for (const url of [question, question.replace("www.", "") + "/?source=copy", answer + "#reply"]) {
    assert.equal(questionUrl(url), question);
  }
  for (const url of ["javascript:alert(1)", "http://www.zhihu.com/question/1", "//www.zhihu.com/question/1",
    "https://www.zhihu.com:443/question/1", "https://evil.test@zhihu.com/question/1",
    "https://www.zhihu.com.evil.test/question/1", "https://www.zhihu.com/answer/1",
    "https://link.zhihu.com/question/1", "https://www.zhihu.com/../question/1",
    "https://www.zhihu.com\\question/1", question + "a", question + "/x", null]) {
    assert.equal(questionUrl(url), "");
  }
});

test("只有服务返回的同问题、带署名和摘录的回答可关联，空悬赏不能当成回答", async () => {
  const { matchAnswer } = await lib;
  assert.equal(matchAnswer(question, result).url, answer);
  assert.equal(matchAnswer(question, { ...result, bounty: true }), null);
  for (const change of [{ zhihu_url: question }, { zhihu_url: question + "2/answer/3" },
    { zhihu_url: "https://www.zhihu.com/answer/987654321" }, { zhihu_author: "匿名用户" },
    { zhihu_excerpt: "" }, { zhihu_title: null }, { zhihu_ready: false }, { bounty: true }]) {
    assert.equal(matchAnswer(question, { item: { ...result.item, ...change } }), null);
  }
});

test("手记、关卡分别保存，去重、不覆盖旧来源，移除后过期响应不能写回", async t => {
  const { memory } = browser(t);
  const { saveThread, readThread, matchAnswer, removeThread, clearThreads } = await lib;
  memory.set("pointatlas.journal.v1", "原始讲解");
  const key = "journal:茶杯";
  const other = "treasure:茶杯";
  assert.ok(saveThread(key, question));
  assert.ok(saveThread(other, question));
  assert.equal(saveThread(key, question + "1"), false);
  const candidate = matchAnswer(question, result);
  assert.ok(saveThread(key, question, candidate));
  assert.ok(saveThread(key, question, candidate));
  assert.deepEqual(readThread(key).answers, [candidate]);
  assert.deepEqual(readThread(other).answers, []);
  assert.equal(saveThread(key, question, { ...candidate, url: "https://evil.test/answer/1" }), false);
  assert.ok(removeThread(key, question));
  assert.equal(saveThread(key, question, candidate), false);
  assert.equal(readThread(key), null);
  clearThreads();
  assert.deepEqual([...memory.entries()], [["pointatlas.journal.v1", "原始讲解"]]);
});

test("本地存储损坏、注入恶意跳转或配额不足时，拒绝展示或假报保存成功", async t => {
  const { memory, localStorage } = browser(t);
  const { saveThread, readThread } = await lib;
  const key = "journal:测试";
  assert.ok(saveThread(key, question));
  const storage = [...memory.keys()][0];
  memory.set(storage, "{");
  assert.equal(readThread(key), null);
  memory.set(storage, JSON.stringify({ [key]: { question: "javascript:alert(0)" } }));
  assert.equal(readThread(key), null);
  memory.set(storage, JSON.stringify({ [key]: { question, answers: [{ url: "javascript:alert(1)" }] } }));
  assert.deepEqual(readThread(key).answers, []);
  localStorage.setItem = () => { throw Error("quota"); };
  assert.equal(saveThread(key, question), false);
});

test("按问题查询使用既有会话鉴权，不提交笔记、照片或场景，可取消", async t => {
  browser(t);
  const previous = globalThis.fetch;
  t.after(() => { globalThis.fetch = previous; });
  const controller = new AbortController();
  const { discoverTreasure } = await import("../../pointatlas-home/src/lib/api.js?thread");
  globalThis.fetch = async (url, options) => {
    if (url.endsWith("/session")) return Response.json({ token: "test" });
    assert.equal(url, "/api/explore/treasure-map/discover");
    assert.equal(options.headers.Authorization, "Bearer test");
    assert.deepEqual(JSON.parse(options.body), { query: question, scene: "" });
    assert.equal(options.signal, controller.signal);
    return Response.json(result);
  };
  assert.deepEqual(await discoverTreasure({ query: question }, controller.signal), result);
});

test("两个详情仅在家长模式挂载，示例不挂载，断网保留旧记录，撤销全局数据后清理关联", () => {
  const read = file => readFileSync(join(__dirname, "../../pointatlas-home/src", file), "utf8");
  assert.match(read("components/JournalDetail.vue"), /<ZhihuQuestion\s+v-if="!isExample && state.userMode === 'parent'"/);
  assert.match(read("components/TreasureSheet.vue"), /<ZhihuQuestion\s+v-if="state.userMode === 'parent'"/);
  const panel = read("components/ZhihuQuestion.vue");
  assert.match(panel, /navigator\.onLine === false/);
  assert.match(panel, /if \(!allowed\(\) \|\| controller\.signal\.aborted\) return/);
  assert.match(panel, /onBeforeUnmount\(\(\) => request\?\.abort\(\)\)/);
  const store = read("store/home.js");
  assert.match(store, /function clearAll\(\) {[\s\S]{0,100}clearThreads\(\)/);
  assert.match(store, /removeThread\('treasure:' \+ id\)/);
});
