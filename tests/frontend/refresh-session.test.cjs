const test = require("node:test");
const assert = require("node:assert/strict");
const { webcrypto } = require("node:crypto");

const api = "/api/explore";
const session = api + "/session";
const modulePath = "../../pointatlas-home/src/lib/api.js";
let instance = 0;

function browser(t) {
  const snapshots = new Map();
  const beacons = [];
  const storage = {
    getItem: key => snapshots.get(key) ?? null,
    setItem: (key, value) => snapshots.set(key, value),
    removeItem: key => snapshots.delete(key)
  };
  const global = (key, value) => {
    const old = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, writable: true, value });
    t.after(() => old ? Object.defineProperty(globalThis, key, old) : delete globalThis[key]);
  };
  global("navigator", { sendBeacon: (path, blob) => { beacons.push({ path, blob }); return true; } });
  global("window", null);
  global("fetch", null);
  async function open(type = "navigate", store = storage) {
    const page = new EventTarget();
    window = Object.assign(page, {
      sessionStorage: store, crypto: webcrypto, performance: {getEntriesByType: () => [{type}]}
    });
    const client = await import(modulePath + "?page=" + ++instance);
    return { client, leave: () => page.dispatchEvent(new Event("pagehide")) };
  }
  return { snapshots, beacons, open };
}

test("同标签页接续只传一次随机标识，复制标签页或普通导航不共享旧凭证", async t => {
  const { open, snapshots, beacons } = browser(t);
  const starts = [];
  globalThis.fetch = async (path, options) => {
    assert.equal(path, session);
    starts.push(JSON.parse(options.body));
    return Response.json({ token: "private-" + starts.length });
  };
  const first = await open();
  await Promise.all([first.client.getSession(),first.client.sessionToken()]);
  assert.equal(starts.length, 1);
  assert.match(starts[0].page_key, /^[a-f0-9]{64}$/);
  assert.equal(snapshots.size, 0);
  first.leave();
  assert.equal(beacons.length, 1);
  assert.deepEqual(JSON.parse(await beacons[0].blob.text()), {token:"private-1"});
  assert.doesNotMatch(JSON.stringify([...snapshots]), /private-/);
  const cloned = new Map(snapshots);
  const interim = await open("reload");
  assert.equal(snapshots.size, 0);
  interim.leave();
  const reloaded = await open("reload");
  assert.equal(await reloaded.client.sessionToken(), "private-2");
  assert.equal(starts[1].resume_key, starts[0].page_key);
  assert.notEqual(starts[1].page_key, starts[0].page_key);
  assert.equal(snapshots.size, 0);
  const copy = await open("navigate", {getItem: k => cloned.get(k),removeItem: k => cloned.delete(k)});
  await copy.client.getSession();
  assert.equal(starts[2].resume_key, undefined);
  assert.notEqual(starts[2].page_key, starts[1].page_key);
});

test("创建响应未到就刷新时能释放空会话，旧凭证晚到时也会被回收", async t => {
  const { open, snapshots, beacons } = browser(t);
  let finish, body;
  globalThis.fetch = (path, request) => {
    body = JSON.parse(request.body);
    return new Promise(resolve => {finish = resolve;});
  };
  const first = await open();
  const pending = first.client.sessionToken();
  first.leave();
  first.leave();
  assert.equal(beacons.length,1);
  assert.equal(beacons[0].path, session + "/release");
  assert.deepEqual(JSON.parse(await beacons[0].blob.text()), {page_key:body.page_key});
  assert.equal(snapshots.size, 1);
  const next = await open("reload");
  assert.equal(snapshots.size, 0);
  let resume;
  globalThis.fetch = async (path, request) => {
    resume = JSON.parse(request.body);
    return Response.json({ token:"current" });
  };
  assert.equal(await next.client.sessionToken(), "current");
  assert.equal(resume.resume_key, body.page_key);
  finish(Response.json({token:"late"}));
  await assert.rejects(pending, {status:0});
  assert.deepEqual(JSON.parse(await beacons[1].blob.text()), {token:"late"});
  assert.equal(await next.client.sessionToken(), "current");
});

test("创建请求被限流时不再发送无效的释放请求", async t => {
  const { open, snapshots, beacons } = browser(t);
  const tab = await open();
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return Response.json({}, {status:429});
  };
  await assert.rejects(tab.client.getSession(), {status:429});
  tab.leave();
  assert.equal(calls,1);
  assert.equal(beacons.length,0);
  assert.equal(snapshots.size,0);
});

test("公共首屏缓存 90 秒后到期，手动刷新仍需鉴权并替换地图", async t => {
  const { open, snapshots } = browser(t);
  const hits = new Map();
  globalThis.fetch = async (path, options) => {
    const n = (hits.get(path) || 0) + 1;
    hits.set(path,n);
    if (path === session) return Response.json({token:"private-value"});
    if (path.endsWith("inspirations")) return Response.json({items:[{title:"问题" + n}]});
    if (path.endsWith("planets")) return Response.json({planets:[{id:n}]});
    if (path.includes("refresh")) assert.equal(options.headers.Authorization,"Bearer private-value");
    return Response.json({routes:[{id:1}],items:[{id:1,target:path.includes("refresh")?"新目标":"原目标"}]});
  };
  function initial(client) {
    return Promise.all([client.getInspirations(),client.getPlanets(),client.getTreasureMap()]);
  }
  const first = await open();
  const result = await initial(first.client);
  first.leave();
  const second = await open("reload");
  assert.deepEqual(await initial(second.client),result);
  assert.deepEqual([...hits.values()],[1,1,1]);
  assert.equal(hits.has(session),false);
  await second.client.getTreasureMap({refresh:true});
  assert.equal((await second.client.getTreasureMap()).items[0].target,"新目标");
  assert.doesNotMatch(JSON.stringify([...snapshots]),/private-value/);
  for (const [k,v] of snapshots) snapshots.set(k, JSON.stringify({...JSON.parse(v),at:Date.now()-91000}));
  const third = await open("reload");
  const fresh = await initial(third.client);
  assert.equal(fresh[0].items[0].title,"问题2");
  assert.equal(fresh[1].planets[0].id,2);
  assert.equal(hits.get(api+"/treasure-map"),2);
});

test("缓存损坏、禁用存储及服务错误均可恢复，临时失败不写缓存", async t => {
  const { open, snapshots } = browser(t);
  snapshots.set("pointatlas.public.v1.inspirations","{");
  let count = 0;
  globalThis.fetch = async path => {
    if (path === session) return Response.json({token:"ephemeral"});
    if (++count===1) return Response.json({}, {status:503});
    return Response.json({items:[{title:"正常"}]});
  };
  const first = await open();
  await assert.rejects(first.client.getInspirations(), {status:503});
  assert.equal((await first.client.getInspirations()).items[0].title,"正常");
  const blocked = await open("reload",new Proxy({},{get(){throw Error("denied");}}));
  assert.equal((await blocked.client.getInspirations()).items[0].title,"正常");
  assert.equal(await blocked.client.sessionToken(),"ephemeral");
  blocked.leave();
  assert.equal(count,3);
});

function dialogueView() {
  return {
    answer: {version: 1, selection: 2, dialogue: "c".repeat(32), text: "故事", detail: "屋脊兽", status: "ok"},
    inspiration: "这是什么？", point: {x: .5, y: .5}, notes: [],
    history: [{detail: "屋脊兽", message: "故事呢？", text: "故事"}]
  };
}

test("接续仅在刷新后主动使用，历史和预览不作为请求正文提交，凭证不落盘", async t => {
  const { open, snapshots, beacons } = browser(t);
  const starts = [];
  globalThis.fetch = async (path, options) => {
    assert.equal(path, session);
    starts.push(JSON.parse(options.body));
    return Response.json({token: "secret-" + starts.length, continued: starts.length > 1});
  };
  const first = await open();
  await first.client.getSession();
  const view = dialogueView();
  first.client.dialogue.remember(view);
  assert.equal(snapshots.size,0);
  first.leave();
  assert.deepEqual(JSON.parse(await beacons[0].blob.text()), { token: "secret-1", dialogue: view.answer.dialogue });
  assert.doesNotMatch(JSON.stringify([...snapshots]), /secret-/);
  const fresh = await open("reload");
  assert.deepEqual(fresh.client.dialogue.read(),view);
  assert.equal(snapshots.size,0);
  fresh.leave();
  const final = await open("reload");
  assert.equal(starts.length,1);
  const result = await final.client.getSession();
  assert.deepEqual(starts[1], {page_key: starts[1].page_key, resume_key: starts[0].page_key, dialogue: view.answer.dialogue});
  assert.equal(result.restored,view.answer.dialogue);
  final.client.dialogue.clear();
  final.leave();
  assert.deepEqual(JSON.parse(await beacons[1].blob.text()),{token:"secret-2"});
  assert.equal((await open("reload")).client.dialogue.read(),undefined);
});

test("普通导航、过期、损坏或禁用临时存储，都不会带入上一次对话", async t => {
  const {open, snapshots, beacons} = browser(t);
  const view = dialogueView();
  const name = "pointatlas.reload.v1.home";
  for (const [type, at, dialogue] of [
    ["navigate",Date.now(),view],
    ["reload",Date.now()-300001,view],
    ["reload",Date.now(),{...view,history:[null]}],
    ["reload",Date.now(),{...view,inspiration:"",photo:"https://example.invalid/track"}]
  ]) {
    snapshots.set(name,JSON.stringify({value:"a".repeat(64),at,dialogue}));
    const tab = await open(type);
    assert.equal(tab.client.dialogue.read(),undefined);
    assert.equal(snapshots.size,0);
  }
  globalThis.fetch = async () => Response.json({token: "short-lived"});
  const failed = await open("navigate",{setItem() { throw Error("quota"); },removeItem() {}});
  await failed.client.getSession();
  failed.client.dialogue.remember(view);
  failed.leave();
  assert.deepEqual(JSON.parse(await beacons[0].blob.text()),{token:"short-lived"});
});
