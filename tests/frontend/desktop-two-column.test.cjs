// 桌面左右双栏（2026-12-14）这条线的静态契约测试。
// 只读文件做断言：explore.css 末尾那一段必须是「只在宽屏生效」的追加段，
// 手机端（360/390/414/594）不能被它碰到；explore.js 的 layoutFrame 必须认得「岛与舞台不重叠」。
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const cssPath = path.join(__dirname, "../../frontend/assets/explore.css");
const jsPath = path.join(__dirname, "../../frontend/assets/explore.js");
const css = fs.readFileSync(cssPath, "utf8");
const js = fs.readFileSync(jsPath, "utf8");

const MARK = "2026-12-14 · 桌面左右双栏 + 聊天线程 + 手机「对话全屏」";
const markIndex = css.indexOf(MARK);
assert.ok(markIndex > 0, "explore.css 末尾必须留着本线的追加段标题注释");
// 标题写在注释里：从它所在那条注释的开头切起，解析器才不会被半截注释带偏
const block = css.slice(css.lastIndexOf("/*", markIndex));

// ── 把追加段拆成顶层规则：[{prelude, body}]，@media 整块算一条 ──────────────
function topLevelRules(text) {
  const rules = [];
  let i = 0;
  while (i < text.length) {
    if (text.startsWith("/*", i)) {
      const end = text.indexOf("*/", i + 2);
      if (end === -1) break;
      i = end + 2;
      continue;
    }
    const open = text.indexOf("{", i);
    if (open === -1) break;
    let depth = 1;
    let j = open + 1;
    while (j < text.length && depth > 0) {
      if (text[j] === "{") depth++;
      else if (text[j] === "}") depth--;
      j++;
    }
    const prelude = text.slice(i, open).replace(/\/\*[\s\S]*?\*\//g, "").trim();
    if (prelude) rules.push({prelude, body: text.slice(open + 1, j - 1)});
    i = j;
  }
  return rules;
}

const allRules = topLevelRules(block);
// 并行线（知乎头像列等）会在本线追加段之后继续往文件末尾追加。测试只收口到
// 「本线聊天段」：从 MARK 起顺序解析，遇到第一个不属于聊天契约的顶层规则即停止，
// 别的线追加在后面的规则就不会被误算进本线白名单。
const CHAT_ALLOWED = new Set([
  ".chat-thread", ".chat-thread-head", ".chat-list", ".chat-msg",
  '.chat-msg[data-role="user"]', ".chat-avatar", ".chat-avatar img",
  ".chat-bubble", '.chat-msg[data-role="user"] .chat-bubble', ".chat-text",
  ".chat-toggle", ".chat-toggle-ico"
]);
function isChatSectionRule(r) {
  if (/^@media/i.test(r.prelude)) {
    // 本线唯一的媒体查询就是宽屏双栏那一块；别的线若追加媒体块，同样在此收口。
    return /min-width:\s*900px/.test(r.prelude) && /min-height:\s*560px/.test(r.prelude);
  }
  return CHAT_ALLOWED.has(r.prelude) || r.prelude.startsWith('#call[data-chat-full="true"]');
}
const rules = [];
for (const r of allRules) {
  if (!isChatSectionRule(r)) break;
  rules.push(r);
}
const mediaRules = rules.filter(r => /^@media/i.test(r.prelude));
const plainRules = rules.filter(r => !/^@media/i.test(r.prelude));

test("追加段只有一个媒体查询，且断点是宽屏 + 够高", () => {
  assert.equal(mediaRules.length, 1, "追加段应当只有一个 @media 块");
  const prelude = mediaRules[0].prelude;
  assert.match(prelude, /min-width:\s*900px/, "断点必须 ≥900px，手机 360/390/414/594 才落在外面");
  assert.match(prelude, /min-height:\s*560px/, "矮屏不能进双栏");
  assert.doesNotMatch(prelude, /max-width/, "双栏段不能带 max-width，否则会误伤手机");
});

test("手机默认界面不受影响：聊天段里非媒体查询的规则只许是聊天线程基础长相或对话全屏", () => {
  for (const rule of plainRules) {
    const ok = CHAT_ALLOWED.has(rule.prelude) || rule.prelude.startsWith('#call[data-chat-full="true"]');
    assert.ok(ok, `聊天段里出现了会落到手机默认界面的规则：${rule.prelude}`);
  }
  // 12 条基础长相 + 7 条对话全屏 = 19；少于这个数说明切分被提前截断。
  assert.ok(plainRules.length >= 18, `聊天段规则应被完整收口，实际只有 ${plainRules.length} 条`);
});

test("聊天线程与「对话」按钮默认不显示（手机默认界面必须与现在一致）", () => {
  const bySelector = new Map(plainRules.map(r => [r.prelude, r.body]));
  assert.match(bySelector.get(".chat-thread") || "", /display:\s*none/, "线程默认必须隐藏");
  assert.match(bySelector.get(".chat-thread-head") || "", /display:\s*none/, "线程标题条默认必须隐藏");
});

test("对话全屏的规则全部挂在 #call[data-chat-full=\"true\"] 上", () => {
  const full = plainRules.filter(r => r.prelude.startsWith('#call[data-chat-full="true"]'));
  assert.ok(full.length >= 5, "对话全屏至少要有：岛铺满、线程区可滚、线程显示、按钮隐藏、标题条");
  const joined = full.map(r => r.prelude + r.body).join("\n");
  assert.match(joined, /z-index:\s*65/, "对话全屏要压过舞台与看山小窗");
  assert.match(joined, /background:\s*var\(--paper\)/, "对话全屏要有不透明底，否则照片会透出来");
  assert.match(joined, /overflow-y:\s*auto/, "对话全屏的线程区要能滚");
});

test("宽屏照片在左、手账在右，线程常显、对话按钮隐藏", () => {
  const body = mediaRules[0].body;
  assert.match(body, /--journal-width:\s*clamp\(/, "手账宽度要能适配小尺寸桌面");
  assert.match(body, /\.stage\s*\{[^}]*left:\s*0[^}]*right:\s*var\(--journal-width\)/, "左侧照片要给右侧手账留出空间");
  assert.match(body, /\.island[^{]*\{[^}]*left:\s*auto[^}]*right:\s*0/, "手账应靠右排列");
  assert.match(body, /\.island[^{]*\{[^}]*width:\s*var\(--journal-width\)/);
  assert.match(body, /\.island[^{]*\{[^}]*max-height:\s*none/, "双栏下岛不再限高");
  assert.match(body, /\.island-inner\s*\{[^}]*overflow-y:\s*auto/, "手账内容超高时在栏内滚动");
  assert.match(body, /\.chat-thread\s*\{\s*display:\s*block/, "桌面端线程常显");
  assert.match(body, /\.chat-toggle\s*\{\s*display:\s*none/, "桌面端不需要「对话」按钮");
});

test("双栏段不改动任何历史规则：设置面板那一段仍在原处，本线段排在其后", () => {
  assert.ok(css.includes("2026-12-14 · 设置面板两页统一 + 窄屏适配"), "历史段不能被删");
  assert.ok(
    css.indexOf(MARK) > css.indexOf("2026-12-14 · 设置面板两页统一 + 窄屏适配"),
    "本线段必须排在设置段之后（并行线可能在本线之后继续追加，故不要求它是文件最后一段）"
  );
});

test("layoutFrame 认得「岛与舞台不重叠」，且对测试替身（没有 right/bottom）安全", () => {
  const start = js.indexOf("function layoutFrame()");
  assert.ok(start > 0, "layoutFrame 必须在");
  const body = js.slice(start, js.indexOf("\n    }", start));
  assert.match(body, /sideBySide/, "必须有并排判定");
  assert.match(body, /box\.right \?\?/, "舞台矩形缺 right 时要能兜住（测试替身没有 right）");
  assert.match(body, /islandBox\.right \?\?/, "岛矩形缺 right 时要能兜住");
  assert.match(body, /!sideBySide[\s\S]*islandBox\.top/, "上下堆叠时仍然按面板顶边算照片区");
  assert.match(body, /:\s*box\.bottom/, "并排时照片区用整块舞台高度");
});

test("短对话桌面居中、手机全屏贴底，二者都禁用浏览器自动滚动锚定", () => {
  const normMedia = mediaRules[0].body.replace(/\s+/g, " ");
  assert.ok(
    normMedia.includes(".island-inner { justify-content: safe center; }"),
    "桌面短对话应居中，内容超高时仍能滚回开头"
  );
  assert.ok(normMedia.includes("overflow-anchor: none;"), "桌面滚动容器必须禁用 overflow-anchor，避免 UA 锚定与 JS 贴底打架");
  const full = plainRules.filter(r => r.prelude.startsWith('#call[data-chat-full="true"]'));
  const normFull = full.map(r => (r.prelude + " { " + r.body + " }").replace(/\s+/g, " ")).join(" ");
  assert.ok(normFull.includes(".chat-thread { margin-top: auto; }"), "手机对话全屏线程同样 margin-top:auto 贴底");
  assert.ok(normFull.includes("overflow-anchor: none;"), "手机全屏滚动容器同样禁用 overflow-anchor");
  assert.ok(
    normFull.includes(".nudge-card { position: static; }"),
    "全屏必须取消手机默认模型里 .nudge-card 的 sticky，避免它和「对话记录」头抢同一顶部（z 更高会盖住返回）"
  );
  assert.ok(
    normFull.includes("position: sticky; top: 0; z-index: 3;"),
    "「对话记录 / 返回」头在全屏必须 sticky 钉顶且不被内容盖"
  );
});

test("滚动跟随：暂停 stick 只由真实用户输入触发，scroll 事件仅在贴底时恢复（防流式 clamp 竞态误停）", () => {
  assert.match(js, /addEventListener\("wheel"/, "监听 wheel 识别用户上翻");
  assert.match(js, /addEventListener\("touchmove"/, "监听 touchmove 识别触摸滑动");
  assert.match(js, /addEventListener\("keydown"/, "监听键盘翻页");
  assert.match(js, /addEventListener\("pointerdown"/, "监听滚动条拖拽 pointerdown");
  assert.match(js, /chatUserInputAt/, "用用户输入时间窗区分程序滚动与用户滚动");
  assert.match(js, /Date\.now\(\) - chatUserInputAt < 220/, "用户输入后 220ms 窗口内的 scroll 才算用户滚动");
  const scrollIdx = js.indexOf('chatIslandInner.addEventListener("scroll"');
  assert.ok(scrollIdx > 0, "必须有 chatIslandInner 的 scroll 监听");
  const scrollBody = js.slice(scrollIdx, scrollIdx + 700);
  assert.match(scrollBody, /chatStickBottom = chatScrollAtBottom\(\)/, "用户输入窗口内允许按当前位置更新 stick（上翻暂停 / 回底恢复）");
  assert.match(
    scrollBody,
    /else if \(chatScrollAtBottom\(\)\) \{\s*chatStickBottom = true/,
    "窗口外的 scroll（程序滚底 / 收缩 clamp / 锚定）只在确实贴底时恢复 stick，绝不能仅凭位置翻 false"
  );
  assert.match(js, /chatScrollBottom\(true\)/, "用户发消息 / 追问时 force 强制贴底");
});

test("答主消息名字标签复用 .nudge-kicker：名字取当前视角 author，快照时冻结进历史 DOM", () => {
  const appendStart = js.indexOf("function chatAppendMessage");
  assert.ok(appendStart > 0, "chatAppendMessage 必须存在");
  const appendBody = js.slice(appendStart, js.indexOf("\n    function ", appendStart + 12));
  assert.match(appendBody, /function chatAppendMessage\(role, kind, text, round, label\)/, "必须接收 label 形参");
  assert.match(appendBody, /className = "nudge-kicker"/, "名字标签必须复用 .nudge-kicker（不另造字号/颜色）");
  assert.match(appendBody, /kicker\.textContent = String\(label\)/, "标签文本来自传入 label");
  const authorStart = js.indexOf("function chatCurrentAuthor");
  assert.ok(authorStart > 0, "chatCurrentAuthor 必须存在");
  const authorBody = js.slice(authorStart, js.indexOf("\n    function ", authorStart + 12));
  assert.match(authorBody, /activePerspectives/, "优先从 activePerspectives 取当前视角");
  assert.match(authorBody, /row && row\.active/, "找 active 的那一枚视角");
  assert.match(authorBody, /active\.author/, "取该视角 author 字段（与头像列高亮同源）");
  const snapStart = js.indexOf("function chatSnapshotPrevious");
  assert.ok(snapStart > 0, "chatSnapshotPrevious 必须存在");
  const snapBody = js.slice(snapStart, js.indexOf("\n    function ", snapStart + 12));
  assert.match(snapBody, /const author = chatCurrentAuthor\(\)/, "快照时取一次 author");
  assert.match(
    snapBody,
    /chatAppendMessage\("kanshan", "guide", guideText, chatRound, "刘看山"\)/,
    "看山引导语历史消息标签固定「刘看山」"
  );
  assert.match(
    snapBody,
    /chatAppendMessage\("kanshan", "reply", replyText, chatRound, author \|\| "答主"\)/,
    "答主讲稿历史消息标签=快照这一刻的 author（冻结），取不到回退「答主」"
  );
});

test("「对话记录」头是 .island-inner 直接子节点且插在线程之前（sticky 头与 margin-top:auto 贴底互不干扰）", () => {
  const mountStart = js.indexOf("const chatIslandInner");
  assert.ok(mountStart > 0, "必须能定位 chatIslandInner 挂载段");
  const mountBody = js.slice(mountStart, js.indexOf("// 手机端「对话」浮标", mountStart));
  assert.match(mountBody, /chatIslandInner\.insertBefore\(chatThread, chatReference\)/, "线程插到 .island-inner");
  assert.match(mountBody, /chatIslandInner\.insertBefore\(chatHead, chatThread\)/, "头插到线程之前、同为 .island-inner 直接子节点");
  assert.doesNotMatch(mountBody, /chatThread\.append\(chatHead\)/, "头不得挂进 .chat-thread 内部（否则会被 margin-top:auto 一起压走、sticky 失效）");
});
