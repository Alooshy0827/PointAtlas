const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");
const { isExternalLinkHref } = require("../../frontend/assets/explore.js");

const PHRASE = "当前处于儿童模式，请点击右上角模式按钮，切换到家长模式后再打开链接。";

test("离站链接分类覆盖知乎原文、第三方外链并排除站内与危险协议", () => {
  const base = "http://127.0.0.1:18769/home/";
  for (const href of [
    "https://www.zhihu.com/question/1/answer/2",
    "https://zhuanlan.zhihu.com/p/88",
    "https://commons.wikimedia.org/wiki/File:Example.png",
    "//example.com/share",
  ]) {
    assert.equal(isExternalLinkHref(href, base), true, href);
  }
  for (const href of [
    "",
    "/api/oauth/zhihu/login",
    "#section",
    "http://127.0.0.1:18769/home/?page=map",
    "mailto:parent@example.com",
    "javascript:alert(1)",
  ]) {
    assert.equal(isExternalLinkHref(href, base), false, href);
  }
});

test("主页儿童态只弹模式提醒，不直接打开家长门禁；家长态仍走确认", () => {
  const app = read("pointatlas-home/src/App.vue");
  const store = read("pointatlas-home/src/store/home.js");
  const reminder = read("pointatlas-home/src/components/LinkReminder.vue");

  assert.ok(app.includes("document.addEventListener('auxclick', onLinkClick, true)"));
  assert.ok(app.includes("document.removeEventListener('auxclick', onLinkClick, true)"));
  assert.match(app, /function externalHref\(href\)/);
  assert.match(app, /if \(!targetUrl\) return/);
  assert.match(app, /if \(state\.userMode === 'child'\) \{\s*event\.preventDefault\(\)\s*event\.stopImmediatePropagation\(\)\s*showChildLinkReminder\(\)/s);
  assert.match(app, /if \(askExternal\(targetUrl\)\) event\.preventDefault\(\)/);
  assert.match(app, /<LinkReminder v-if="state\.linkReminder"/);

  assert.match(store, /linkReminder:\s*false/);
  const show = store.match(/export function showChildLinkReminder\(\) \{([\s\S]*?)\n\}/);
  assert.ok(show, "缺少 showChildLinkReminder");
  assert.match(show[1], /state\.linkConfirm = ''/);
  assert.match(show[1], /state\.linkReminder = true/);
  assert.ok(!/parentGate|startModeSwitch|unlockParentMode/.test(show[1]), "提醒不能直接打开家长门禁");
  assert.match(store, /export function dismissLinkReminder\(\)/);

  assert.ok(reminder.includes(PHRASE));
  assert.match(reminder, /role="alertdialog"/);
  assert.match(reminder, /@click="dismissLinkReminder">知道了/);
});

test("独立探索页也有提醒与家长确认两层门，并在主页让位给 App.vue", () => {
  const js = read("frontend/assets/explore.js");
  const html = read("frontend/explore.html");
  const css = read("frontend/assets/explore.css");

  assert.ok(js.includes(PHRASE));
  assert.match(html, /id="link-gate"/);
  assert.match(html, /id="link-gate-title"/);
  assert.match(html, /id="link-gate-ok"/);
  assert.match(html, /id="link-gate-cancel"/);

  assert.match(js, /function isExternalLinkHref\(value, base/);
  assert.match(js, /if \(embeddedInHomeExplore\(\)\) return;/);
  assert.match(js, /if \(!isExternalLinkHref\(href, currentPageHref\(\)\)\) return;/);
  assert.match(js, /event\.preventDefault\(\);\s*event\.stopPropagation\(\);/s);
  assert.match(js, /showLinkGate\(child \? "reminder" : "confirm", targetUrl\)/);
  assert.match(js, /window\.open\(url, "_blank", "noopener,noreferrer"\)/);
  assert.match(js, /if \(linkGateOpen\) \{ event\.preventDefault\?\.\(\); dismissLinkGate\(\); return; \}/);

  assert.match(css, /\.link-gate-url/);
  assert.match(css, /\.link-gate-actions/);
});

test("家长确认弹层按来源类型使用准确文案", () => {
  const confirm = read("pointatlas-home/src/components/LinkConfirm.vue");
  assert.match(confirm, /要去知乎看原文吗？/);
  assert.match(confirm, /要打开这个外部链接吗？/);
  assert.match(confirm, /@click="confirmExternal"/);
  assert.match(confirm, /@click="cancelExternal"/);
});
