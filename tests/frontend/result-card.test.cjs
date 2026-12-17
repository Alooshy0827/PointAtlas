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

test("出处图只连相邻步骤，相邻列 1 至 4 张卡片之间的连线不重复、不交叉", () => {
  const {vfAdjacentRoutes} = handlers(["vfAdjacentRoutes"], {});
  for (let left = 0; left <= 4; left++) {
    for (let right = 0; right <= 4; right++) {
      const routes = vfAdjacentRoutes(left, right);
      assert.equal(routes.length, left && right ? Math.max(left, right) : 0);
      let fromY = -1, toY = -1;
      for (const {from, to, ay, by} of routes) {
        assert.ok(from < left && to < right);
        assert.ok(ay > 0 && ay < 1 && by > 0 && by < 1);
        assert.ok(from + ay > fromY && to + by > toY);
        fromY = from + ay;
        toY = to + by;
      }
    }
  }
});

test("桌面和手机对话按可用空间限制结果卡，吸顶栏不能盖住标题", () => {
  const styles = {};
  const ctx = {
    chatIslandInner: {clientHeight: 515}, chatHead: {offsetHeight: 0}, chatList: {}, homeClient: null,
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
  assert.equal(styles["--chat-head-height"], "62px");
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
  const nodes = {
    sheet: {scrollTop: 155, parentElement: {scrollTop: 42}},
    "confirm-targets": {children: ["旧选项"], replaceChildren() { this.children = []; }}
  };
  const el = id => nodes[id] ||= {};
  const {chatUnread, openChat, showNote} = handlers(["chatUnread", "openChat", "showNote", "clearTargetChoices", "resetResultScroll"],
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
  assert.equal(nodes["confirm-targets"].hidden, true);
  assert.deepEqual(nodes["confirm-targets"].children, []);
});

test("小屏全屏对话长回答从吸顶栏下方开始，短答和上翻阅读不受干扰", () => {
  const inner = {scrollTop: 1300, scrollHeight: 1800, clientHeight: 500, getBoundingClientRect: () => ({top: 64})};
  const rect = y => ({top: 64 + y - inner.scrollTop});
  let start = 1220;
  const nodes = {
    sheet: {parentElement: {getClientRects: () => [rect(start)], getBoundingClientRect: () => rect(start)}},
    "history-toggle": {getAttribute: () => "false"}
  };
  const ctx = {
    homeClient: {}, twoColumns: {matches: false}, inspiration: "", island: {getAttribute: () => "sheet"},
    call: {getAttribute: () => "true"}, chatHead: {offsetHeight: 62}, el: id => nodes[id],
    chatIslandInner: inner, chatStickBottom: true
  };
  const {chatScrollBottom} = handlers(["followCurrentTurn", "chatScrollBottom"], ctx);
  chatScrollBottom(false);
  assert.equal(rect(start).top, 64 + 62 + 4);
  start = 1480;
  chatScrollBottom(false);
  assert.equal(inner.scrollTop, 1300);
  ctx.chatStickBottom = false;
  inner.scrollTop = 288;
  chatScrollBottom(false);
  assert.equal(inner.scrollTop, 288);
});

for (const [id, name] of [["receipt-toggle", "依据"], ["history-toggle", "历史"], ["quiz-card", "测验"], ["zhihu-ask-card", "知乎提问"]]) {
  test(`展开${name}时保持阅读位置，新一轮和收起后仍能定位到本轮问题`, () => {
    const inner = {scrollTop: 580, scrollHeight: 1500, getBoundingClientRect: () => ({top: 100})};
    const rect = y => ({top: 100 + y - inner.scrollTop});
    const nodes = {
      "receipt-toggle": {expanded: false, getAttribute(key) { return key === "aria-expanded" ? String(this.expanded) : null; }},
      "history-toggle": {expanded: false, getAttribute(key) { return key === "aria-expanded" ? String(this.expanded) : null; }},
      "quiz-card": {hidden: true},
      "zhihu-ask-card": {hidden: true},
      "guide-nudge-card": {getClientRects: () => [rect(380)], getBoundingClientRect: () => rect(380)}
    };
    const setOpen = open => {
      if (id.endsWith("-toggle")) nodes[id].expanded = open;
      else nodes[id].hidden = !open;
    };
    let nextFrame;
    const {chatScrollBottom} = handlers(["followCurrentTurn", "chatScrollBottom"], {
      homeClient: {}, twoColumns: {matches: true}, inspiration: "", island: {getAttribute: () => "sheet"},
      el: key => nodes[key], chatIslandInner: inner, chatStickBottom: true,
      chatList: {lastElementChild: {getAttribute: () => "user", getBoundingClientRect: () => rect(320)}},
      requestFrame: fn => { nextFrame = fn; }
    });
    setOpen(true);
    chatScrollBottom(false);
    assert.equal(inner.scrollTop, 580);
    nextFrame();
    assert.equal(inner.scrollTop, 580, "下一帧布局变化不能抢走阅读位置");

    chatScrollBottom(true);
    assert.equal(inner.scrollTop, 316, "新一轮应把问题定位到顶部下方 4px");
    inner.scrollTop = 450;
    nextFrame();
    assert.equal(inner.scrollTop, 316, "新一轮的下一帧也要保留强制定位");

    setOpen(false);
    inner.scrollTop = 580;
    chatScrollBottom(false);
    nextFrame();
    assert.equal(inner.scrollTop, 316, "收起后恢复自动跟随本轮问题");
  });
}

test("双栏照片给问题和头像留出高度，操作按钮独立于正文滚动", () => {
  const sizes = {};
  const ctx = {
    homeClient: {}, twoColumns: {matches: true}, inspiration: "",
    island: {getAttribute: () => "sheet"}, chatHead: {offsetHeight: 0},
    chatIslandInner: {clientHeight: 515},
    chatList: {lastElementChild: {getBoundingClientRect: () => ({top: 99}), getAttribute: () => "user"}},
    guide: {getBoundingClientRect: () => ({top: 158}), toggleAttribute() {},
      style: {setProperty(key, value) { sizes[key] = parseInt(value); }}}
  };
  const {fitResultCard} = handlers(["fitResultCard"], ctx);
  fitResultCard();
  assert.equal(sizes["--result-room"], 515 - 18);
  assert.equal(sizes["--question-room"], 59);
  ctx.guide.getBoundingClientRect = () => ({top: 260});
  fitResultCard();
  assert.equal(sizes["--question-room"], 86);
  assert.match(html, /id="qa-thread"[^>]*><\/ol>\s*<\/div>\s*<div class="guide-actions"/);
});
