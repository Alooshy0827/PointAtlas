const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// 共用探索页的 DOM 和手动网络响应，执行实际 explore.js，不重复注册其它测试。
const filename = path.join(__dirname, "explore.test.cjs");
const {openDemo, element, flush, finding, fakeClock} = vm.compileFunction(
  fs.readFileSync(filename, "utf8") + "\nreturn {openDemo, element, flush, finding, fakeClock};",
  ["require", "__dirname"], {filename}
)(id => id === "node:test" ? () => {} : require(id), __dirname);

async function openPhoto(mobile = false) {
  const time = fakeClock();
  const window = Object.assign(element(), {
    innerWidth: mobile ? 390 : 1280, innerHeight: 800,
    matchMedia: query => ({matches: !mobile && query.includes("min-width: 900px")})
  });
  const homeClient = {
    getSession: async () => ({token: "private-test-session"}),
    getInspirations: async () => ({items: []})
  };
  const app = await openDemo({homeClient, globals: {...time.globals, window,
    Date: class extends Date { static now() { return time.globals.Date.now(); } }
  }});
  const {get, clickPoint} = app;
  const avatar = get("avatar");
  const body = get("kanshan-body");
  get("island").getBoundingClientRect = () => mobile
    ? {left: 0, top: 460, width: 390, height: 340}
    : {left: 840, top: 52, width: 440, height: 748};
  get("stage").getBoundingClientRect = () => ({left: 0, top: 52, width: 840, height: 748});
  avatar.setAttribute("data-mascot", "3d");
  avatar.getBoundingClientRect = () => {
    const [left, top] = avatar.style.transform.match(/-?\d+/g).map(Number);
    return {left, top, width: 84, height: 84};
  };
  avatar.append({
    className: "mascot-3d", getClientRects: () => [{}],
    getBoundingClientRect() {
      const {left, top} = avatar.getBoundingClientRect();
      return {left: left - 42, top: top - 84, width: 168, height: 168};
    }
  });
  body.setPointerCapture = id => { body.held = id; };
  body.hasPointerCapture = id => id === body.held;
  body.releasePointerCapture = () => { body.held = null; };
  const pointer = {pointerType: mobile ? "touch" : "mouse", pointerId: 7, button: 0, clientX: 120, clientY: 100};
  function press() {
    window.fire("pointerdown", {...pointer, target: body});
    body.fire("pointerdown", pointer);
  }
  time.advance(1000);
  clickPoint(60, 40);
  await flush();
  assert.equal(get("call")["data-explored"], "true");
  return {...app, time, window, avatar, body, pointer, press};
}

for (const status of ["unclear", "unavailable", "no_match", "ok", "network"]) {
  test("结果页可将看山拖到照片上，松手不误选、不自动归位，下一次点选复位 / " + status, async () => {
    const {get, points, clickPoint, time, window, avatar, body, pointer, press} = await openPhoto();
    time.advance(1100);
    press();
    assert.equal(body.held, undefined, "请求进行中不抢走看山");
    if (status === "network") points[0].fail();
    else points[0].resolve({...finding("杯沿", "杯沿的形状。"), status});
    await flush();
    time.advance(400);
    const whisper = get("kanshan-whisper").textContent;
    const {left, top} = avatar.getBoundingClientRect();
    press();
    assert.equal(body.held, 7);
    window.fire("pointermove", {...pointer, clientX: pointer.clientX + 350 - left, clientY: pointer.clientY + 240 - top});
    assert.equal(avatar["data-dragging"], "true");
    assert.equal(avatar.style.transform, "translate(350px, 240px)", "双栏不把落点夹回右栏");
    window.fire("pointerup", pointer);
    assert.equal(body.held, null);
    assert.equal(avatar["data-stand"], "true");
    assert.equal(get("kanshan-whisper").textContent, whisper);
    // 即使抬手产生的 click 落到照片，也不能再发一次点选请求。
    clickPoint(96, 60);
    await flush();
    assert.equal(points.length, 1);
    window.fire("resize");
    time.advance(9000);
    assert.equal(avatar.style.transform, "translate(350px, 240px)");
    window.fire("pointerdown", {target: get("surface")});
    clickPoint(180, 42);
    await flush();
    assert.equal(points.length, 2);
    assert.notEqual(avatar["data-stand"], "true");
    assert.notEqual(avatar.style.transform, "translate(350px, 240px)");
  });
}

test("触屏只跟随按下的手指，取消后可再拖，窗口收窄仍能看到整只看山", async () => {
  const {get, points, time, window, avatar, body, pointer, press} = await openPhoto(true);
  points[0].resolve({status: "unclear", text: "还没看清。"});
  await flush();
  time.advance(2000);
  get("kanshan-3d").dataset.startPose = "point";
  press();
  assert.equal(body.held, undefined, "首页借走模型时不响应");
  delete get("kanshan-3d").dataset.startPose;
  press();
  window.fire("pointermove", {...pointer, clientX: 124, clientY: 103});
  window.fire("pointermove", {...pointer, pointerId: 8, clientX: 380});
  window.fire("pointerup", {...pointer, pointerId: 8});
  assert.notEqual(avatar["data-dragging"], "true");
  assert.equal(body.held, 7);
  window.fire("pointermove", {...pointer, clientX: 700, clientY: -40});
  assert.equal(avatar.style.transform, "translate(256px, 144px)");
  window.fire("pointercancel", pointer);
  assert.equal(avatar["data-dragging"], "false");
  assert.equal(body.held, null);
  window.innerWidth = 320;
  window.fire("resize");
  time.advance(100);
  assert.equal(avatar.style.transform, "translate(186px, 144px)");
  press();
  window.fire("pointermove", {...pointer, clientX: 42, clientY: 144});
  body.fire("lostpointercapture", pointer);
  assert.equal(avatar.style.transform, "translate(108px, 188px)");
  assert.equal(avatar["data-stand"], "true");
});
