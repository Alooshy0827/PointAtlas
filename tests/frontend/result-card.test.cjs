const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const read = file => fs.readFileSync(path.join(__dirname, "../../frontend", file), "utf8");
const js = read("assets/explore.js");
const css = read("assets/explore.css");
const html = read("explore.html");

// 只运行真实的卡片事件处理函数，用固定几何数值替代浏览器布局。
function handlers(names, context) {
  const code = names.map(name => {
    const start = js.indexOf("    function " + name + "(");
    assert.notEqual(start, -1, name);
    return js.slice(start, js.indexOf("\n    }", start) + 6);
  });
  return vm.runInNewContext(code.join("\n") + "\n({" + names.join(",") + "})", context);
}

test("桌面和手机对话按可用空间限制结果卡，吸顶栏不能盖住标题", () => {
  const styles = {};
  const ctx = {
    chatIslandInner: {clientHeight: 515}, chatHead: {offsetHeight: 0},
    island: {getAttribute: () => "sheet"},
    guide: {toggleAttribute(key, value) { styles[key] = value; }, style: {setProperty(key, value) { styles[key] = value; }}}
  };
  const {fitResultCard} = handlers(["fitResultCard"], ctx);
  fitResultCard();
  const desktop = parseFloat(styles["--result-room"]);
  assert.ok(desktop <= 515 && desktop >= 490);
  ctx.chatIslandInner.clientHeight = 449;
  ctx.chatHead.offsetHeight = 62;
  fitResultCard();
  const mobile = parseFloat(styles["--result-room"]);
  assert.equal(desktop - mobile, 515 - 449 + 62);
  assert.equal(styles["data-scroll-card"], false);
  ctx.chatIslandInner.clientHeight = 171;
  fitResultCard();
  assert.equal(styles["data-scroll-card"], true);
  assert.match(css, /\.sheet-card\s*\{[^}]*max-height:\s*var\(--result-room/);
  assert.match(css, /\[data-state="sheet"\] \.sheet\s*\{[^}]*overflow-y:\s*auto/);
  assert.match(html, /id="sheet"[^>]+tabindex="0"/);
});

test("打开对话清除未读提示，新回复与追问均从正文起始位置阅读", () => {
  const attrs = () => ({setAttribute(key, value) { this[key] = value; }});
  const call = attrs(), chatToggle = attrs();
  const nodes = {sheet: {scrollTop: 155, parentElement: {scrollTop: 42}}};
  const el = id => nodes[id] ||= {};
  const {chatUnread, openChat, showNote} = handlers(["chatUnread", "openChat", "showNote", "resetResultScroll"],
    {call, chatToggle, el, peekText: {}, stopTalking() {}});
  chatUnread(true);
  assert.equal(chatToggle["data-unread"], "true");
  assert.match(chatToggle["aria-label"], /新回复/);
  openChat();
  assert.equal(call["data-chat-full"], "true");
  assert.equal(chatToggle["data-unread"], "false");
  assert.equal(chatToggle["aria-label"], "对话");
  assert.equal(nodes.sheet.scrollTop, 0);
  assert.equal(nodes.sheet.parentElement.scrollTop, 0);
  nodes.sheet.scrollTop = 423;
  showNote("知识发现", "杯把手", "这是追问的第一句。");
  assert.equal(nodes.sheet.scrollTop, 0);
  assert.equal(nodes.reply.textContent, "这是追问的第一句。");
});
