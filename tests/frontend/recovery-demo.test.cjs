const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

// 使用探索页现有的受控 SSE 和 DOM，不发真实请求，不访问摄像头和本机数据。
const file = path.join(__dirname, "explore.test.cjs");
const harness = vm.compileFunction(fs.readFileSync(file, "utf8") +
  "\nreturn {openDemo, flush, controlledStreams};", ["require", "__dirname"], {filename: file});
const { openDemo, flush, controlledStreams } = harness(id => id === "node:test" ? () => {} : require(id), __dirname);
const homeClient = () => ({
  controls: {}, getSession: async () => ({ token: "private-test-session" }),
  getInspirations: async () => ({ items: [] }), openOffline() {}
});

test("家长遇到限流与超时可原点重试、看录像或打开互动示例，恢复或退出家长模式即撤下", async () => {
  const { stream, calls } = controlledStreams();
  const { get, browser, clickPoint, document } = await openDemo({ stream, homeClient: homeClient() });
  document.baseURI = "https://example.test/home/?view=sample";
  const mode = mode => browser.fire("pointatlas:mode-changed", {detail: {mode}});
  mode("parent");
  clickPoint(70, 60);
  await flush();
  for (const status of [429, 408, 504]) {
    const item = calls.at(-1);
    item.emit("error", {status, detail: "hidden-technical-detail"});
    await flush();
    assert.match(get("reply").textContent, status === 429 ? /人有点多/ : /等得有点久/);
    assert.doesNotMatch(get("reply").textContent, /hidden|[0-9]/);
    assert.equal(get("demo-video").href, "https://example.test/home/demo/pointatlas.mp4");
    for (const key of ["demo-video", "offline-discovery", "retry"]) assert.equal(get(key).hidden, false);
    mode("child");
    assert.equal(get("demo-video").hidden, true);
    assert.equal(get("demo-video").href, undefined);
    assert.equal(get("offline-discovery").hidden, true);
    mode("parent");
    get("retry").fire("click");
    await flush();
    assert.equal(get("demo-video").hidden, true);
    assert.equal(calls.at(-1).body.x, item.body.x);
  }
  calls.at(-1).emit("result", {...calls.at(-1).body, status: "ok", text: "这是一片银杏叶。", detail: "银杏叶"});
  await flush();
  assert.equal(get("demo-video").hidden, true);
  assert.equal(get("reply").textContent, "这是一片银杏叶。");
});

test("独立页断网保留重试并使用同源演示路径，儿童没有录像链接", async () => {
  const { get, browser, clickPoint, points } = await openDemo({globals: {navigator: {onLine: false}}});
  clickPoint(70, 60);
  await flush();
  points.at(-1).fail();
  await flush();
  assert.match(get("reply").textContent, /网络断开/);
  assert.equal(get("retry").hidden, false);
  assert.equal(get("demo-video").hidden, true);
  browser.fire("pointatlas:mode-changed", {detail: {mode: "parent"}});
  assert.equal(get("demo-video").hidden, false);
  assert.equal(get("demo-video").href, "/home/demo/pointatlas.mp4");
});

test("正式出处仅使用知乎文章或回答，不将检索、重定向、问题页冒充原文", async () => {
  const { safeSourceUrl } = require("../../frontend/assets/explore.js");
  const { zhihuPostUrl } = await import("../../pointatlas-home/src/lib/api.js");
  for (const read of [url => safeSourceUrl(url, true), zhihuPostUrl]) {
    for (const url of ["https://www.zhihu.com/question/1/answer/2", "https://zhuanlan.zhihu.com/p/3"]) {
      assert.equal(read(url + "?source=test#foo"), url);
    }
    for (const url of ["https://www.zhihu.com/question/1", "https://www.zhihu.com/search?q=x",
      "https://www.zhihu.com/people/a", "https://link.zhihu.com/?target=test",
      "https://www.zhihu.com.evil.invalid/p/3", "javascript:void(0)"]) {
      assert.equal(read(url), "");
    }
  }
});
