const test = require("node:test");
const assert = require("node:assert/strict");

// 每个用例相当于一个新标签页。只替换浏览器接口，实际运行 Vue 使用的客户端。
async function tab(t, fetch, sendBeacon) {
  const window = new EventTarget();
  for (const [key, value] of Object.entries({ window, fetch, navigator: { sendBeacon } })) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true });
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, key, previous);
      else delete globalThis[key];
    });
  }
  const api = await import("../../pointatlas-home/src/lib/api.js?" + encodeURIComponent(t.name));
  return { api, fire: type => window.dispatchEvent(new Event(type)) };
}

test("藏宝图普通读取保持公开，两个并发刷新共用一次 401 续期", async t => {
  let sessions = 0;
  const requests = [];
  const { api } = await tab(t, async (url, options) => {
    if (url.endsWith("/session")) return Response.json({ token: String(++sessions) });
    assert.equal(options.method, "GET");
    const auth = options.headers.Authorization;
    requests.push([url, auth]);
    return Response.json({}, { status: auth === "Bearer 1" ? 401 : 200 });
  });
  await api.getTreasureMap();
  assert.equal(sessions, 0);
  await Promise.all([api.getTreasureMap({ refresh: true }), api.getTreasureMap({ refresh: true })]);
  const map = "/api/explore/treasure-map";
  assert.deepEqual(requests, [
    [map, undefined],
    ...[1, 1, 2, 2].map(token => [map + "?refresh=1", "Bearer " + token])
  ]);
  assert.equal(sessions, 2);
});

test("藏宝图续期后仍被拒绝时只重试一次", async t => {
  let sessions = 0;
  const { api } = await tab(t, async url => {
    if (url.endsWith("/session")) return Response.json({ token: String(++sessions) });
    return Response.json({}, { status: 401 });
  });
  await assert.rejects(api.getTreasureMap({ refresh: true }), { status: 401 });
  assert.equal(sessions, 2);
});

test("pagehide 用 Beacon 释放会话，恢复后按需重建，Beacon 拒绝时改用 keepalive", async t => {
  const beacons = [], fallback = [];
  let sessions = 0;
  const { api, fire } = await tab(t, async (url, options) => {
    if (options.method === "DELETE") fallback.push([url, options]);
    else return Response.json({ token: String(++sessions) });
  }, (url, blob) => {
    beacons.push([url, blob]);
    return beacons.length === 1;
  });
  assert.equal(await api.sessionToken(), "1");
  fire("pagehide");
  fire("pagehide");
  assert.equal(beacons.length, 1);
  assert.equal(beacons[0][0], "/api/explore/session/release");
  assert.deepEqual(JSON.parse(await beacons[0][1].text()), { token: "1" });
  await assert.rejects(api.sessionToken(), { status: 0 });
  fire("pageshow");
  assert.equal(sessions, 1);
  assert.equal(await api.sessionToken(), "2");
  fire("pagehide");
  assert.deepEqual(fallback, [["/api/explore/session", {
    method: "DELETE", headers: { Authorization: "Bearer 2" }, keepalive: true
  }]]);
});

test("页面恢复后才抵达的旧会话会被释放，不会覆盖当前会话", async t => {
  let finish;
  const later = new Promise(resolve => { finish = resolve; });
  const bodies = [];
  let sessions = 0;
  const { api, fire } = await tab(t, async () =>
    ++sessions === 1 ? later : Response.json({ token: "new" }),
  (url, body) => { bodies.push(body); return true; });
  const old = api.sessionToken();
  fire("pagehide");
  fire("pageshow");
  assert.equal(await api.sessionToken(), "new");
  finish(Response.json({ token: "old" }));
  await assert.rejects(old, { status: 0 });
  assert.equal(await api.sessionToken(), "new");
  assert.equal(sessions, 2);
  assert.deepEqual(JSON.parse(await bodies[0].text()), { token: "old" });
});
