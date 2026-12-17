const test = require("node:test");
const assert = require("node:assert/strict");

const modulePath = "../../pointatlas-home/src/lib/startup-check.js";
const ready = {app: "ok", provider: "local", vision: "ready", zhihu: "cli"};
const response = data => ({ok: true, json: async () => data});

test("启动只读现有健康接口一次，不复用缓存或启动其他请求", async t => {
  const {checkStartup} = await import(modulePath);
  const fetch = t.mock.method(globalThis, "fetch", async () => response(ready));
  assert.equal(await checkStartup(), "ok");
  assert.equal(fetch.mock.callCount(), 1);
  const [url, options] = fetch.mock.calls[0].arguments;
  assert.equal(url, "/api/explore/health");
  assert.equal(options.method, "GET");
  assert.equal(options.cache, "no-store");
  assert.equal(options.body, undefined);
  assert.ok(options.signal instanceof AbortSignal);
});

test("识图与检索状态独立，优先使用新字段，未知状态不等于确定不可用", async t => {
  const {checkStartup} = await import(modulePath);
  let data;
  t.mock.method(globalThis, "fetch", async () => response(data));
  for (const [change, expected] of [
    [{vision: "configured", zhihu: "api"}, "ok"],
    [{vision: "ready", vision_issue: "cloud_missing", zhihu_status: "configured"}, "ok"],
    [{vision: "degraded"}, "vision"],
    [{zhihu: "none"}, "zhihu"],
    [{vision: "degraded", zhihu: "none"}, "both"],
    [{zhihu: "none", zhihu_status: "configured"}, "ok"],
    [{vision: "degraded", zhihu_status: "configured"}, "vision"],
    [{zhihu_status: "unavailable"}, "zhihu"],
    [{vision: "degraded", zhihu_status: "unavailable"}, "both"],
    [{zhihu: "none", zhihu_status: "unknown"}, "uncertain"],
    [{vision: "degraded", zhihu_status: "unknown"}, "vision-uncertain"]
  ]) {
    data = {...ready, ...change};
    assert.equal(await checkStartup(), expected, JSON.stringify(change));
  }
});

test("离线、HTTP 错误、解析失败和字段异常均不误报正常", async t => {
  const {checkStartup} = await import(modulePath);
  const replies = [
    () => {throw new TypeError("offline");},
    () => ({...response(ready), ok: false, status: 503}),
    () => ({ok: true, json: async () => {throw new SyntaxError("not JSON");}}),
    ...[null, {}, {...ready, app: "error"}, {...ready, vision: "loading"},
      {...ready, zhihu: null}, {...ready, zhihu_status: "invalid"}].map(value => () => response(value))
  ];
  let reply;
  t.mock.method(globalThis, "fetch", async () => reply());
  for (reply of replies) assert.equal(await checkStartup(), "unreachable");
});

test("进入前已取消则不发请求，挂载中取消时立即终止并静默返回", async t => {
  const {checkStartup} = await import(modulePath);
  const fetch = t.mock.method(globalThis, "fetch", () => new Promise(() => {}));
  const closed = new AbortController();
  closed.abort();
  assert.equal(await checkStartup(closed.signal), "");
  assert.equal(fetch.mock.callCount(), 0);
  const current = new AbortController();
  const pending = checkStartup(current.signal);
  const signal = fetch.mock.calls[0].arguments[1].signal;
  current.abort();
  assert.equal(await pending, "");
  assert.equal(signal.aborted, true);
});

test("3.5 秒时限覆盖已取得响应头但仍未读完的响应体", async t => {
  const {checkStartup} = await import(modulePath);
  t.mock.timers.enable({apis: ["setTimeout"]});
  const fetch = t.mock.method(globalThis, "fetch", async () => ({
    ok: true, json: () => new Promise(() => {})
  }));
  const pending = checkStartup();
  await Promise.resolve();
  const signal = fetch.mock.calls[0].arguments[1].signal;
  t.mock.timers.tick(3499);
  assert.equal(signal.aborted, false);
  t.mock.timers.tick(1);
  assert.equal(signal.aborted, true);
  assert.equal(await pending, "unreachable");
});


test("复核与启动自检共享请求。只接受在线 Qwen，旧通道及不完整响应不能解锁", async t => {
  const {checkStartup} = await import(modulePath);
  const {moderationReady} = await import("../../frontend/assets/explore-health.mjs");
  let data;
  const fetch = t.mock.method(globalThis, "fetch", async () => response(data));
  let result;
  for (const [change, allowed] of [
    [{}, false],
    [{moderation: "ready"}, false],
    [{moderation: "ready", moderation_reason: "local"}, false],
    [{moderation: "ready", moderation_reason: "cloud"}, false],
    [{moderation: "offline", moderation_reason: "forced"}, false],
    [{moderation: "ready", moderation_reason: "qwen"}, true]
  ]) {
    data = {...ready, ...change};
    const count = fetch.mock.callCount();
    assert.equal(await checkStartup(undefined, r => {result = moderationReady(r);}), "ok");
    assert.equal(result, allowed);
    assert.equal(fetch.mock.callCount(), count + 1);
  }
  data = null;
  assert.equal(await checkStartup(undefined, r => {result = moderationReady(r);}), "unreachable");
  assert.equal(result, false);
});
