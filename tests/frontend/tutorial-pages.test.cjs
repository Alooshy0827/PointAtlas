const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const topbar = read("pointatlas-home/src/components/TopBar.vue");
const camera = read("pointatlas-home/src/components/CameraStart.vue");
const dialog = read("pointatlas-home/src/components/SettingsDialog.vue");
const overlay = read("pointatlas-home/src/components/OnboardingOverlay.vue");
const stage = read("pointatlas-home/src/components/ExploreStage.vue");

// 只检查用户可见文案：注释里保留旧称呼不算回归。
function stripComments(source) {
  return source
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:])\/\/.*$/gm, "$1");
}

// 按花括号配对截出函数体，避免被函数内的嵌套块或字符串干扰。
function extractFunction(source, name) {
  const patterns = [
    new RegExp(`function\\s+${name}\\s*\\([^)]*\\)\\s*\\{`),
    new RegExp(`(?:const|let|var)\\s+${name}\\s*=\\s*(?:async\\s*)?\\([^)]*\\)\\s*=>\\s*\\{`)
  ];
  let start = -1;
  let bodyStart = -1;
  for (const re of patterns) {
    const match = re.exec(source);
    if (match) {
      start = match.index;
      bodyStart = match.index + match[0].length;
      break;
    }
  }
  assert.ok(start >= 0, `未找到函数 ${name}`);
  let depth = 1;
  let quote = null;
  let i = bodyStart;
  while (i < source.length && depth > 0) {
    const ch = source[i];
    const next = source[i + 1];
    if (quote) {
      if (ch === "\\") {
        i += 2;
        continue;
      }
      if (ch === quote) quote = null;
      i++;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === "`") {
      quote = ch;
      i++;
      continue;
    }
    if (ch === "/" && next === "/") {
      i += 2;
      while (i < source.length && source[i] !== "\n") i++;
      continue;
    }
    if (ch === "/" && next === "*") {
      i += 2;
      while (i < source.length && !(source[i] === "*" && source[i + 1] === "/")) i++;
      i += 2;
      continue;
    }
    if (ch === "{") depth++;
    else if (ch === "}") depth--;
    i++;
  }
  return source.slice(start, i);
}

test("TUTORIALS 新增手记与藏宝图教程，结构完整且 child 仍为 11 步", async () => {
  const { TUTORIALS } = await import("../../pointatlas-home/src/data/onboarding.js");
  assert.equal(TUTORIALS.child.length, 11);
  for (const [key, page] of [["child-journal", "journal"], ["child-map", "map"]]) {
    const steps = TUTORIALS[key];
    assert.ok(Array.isArray(steps) && steps.length > 0, `${key} 应为非空步骤数组`);
    const ids = new Set();
    for (const step of steps) {
      assert.equal(typeof step.id, "string", `${key} 步骤缺少 id`);
      assert.ok(step.id.length > 0, `${key} 存在空 id`);
      assert.ok(!ids.has(step.id), `${key} 步骤 id 重复：${step.id}`);
      ids.add(step.id);
      assert.equal(typeof step.title, "string", `${step.id} 缺少 title`);
      assert.ok(step.title.trim().length > 0, `${step.id} 的 title 为空`);
      assert.equal(typeof step.text, "string", `${step.id} 缺少 text`);
      assert.ok(step.text.trim().length > 0, `${step.id} 的 text 为空`);
      assert.ok(Array.isArray(step.selectors), `${step.id} 的 selectors 应为数组`);
      assert.ok(step.selectors.every(sel => typeof sel === "string" && sel.length > 0), `${step.id} 的 selectors 含无效项`);
      assert.equal(step.page, page, `${step.id} 的 page 应为 ${page}`);
    }
  }
});

test("手记与藏宝图教程高亮关键页面元素", async () => {
  const { TUTORIALS } = await import("../../pointatlas-home/src/data/onboarding.js");
  const selectorsOf = key => new Set(TUTORIALS[key].flatMap(step => step.selectors || []));

  const journal = selectorsOf("child-journal");
  assert.ok(journal.has(".jnl-cover"), "手记教程应覆盖 .jnl-cover");
  assert.ok(journal.has(".jnl-main") || journal.has(".jnl-calendar-shell"), "手记教程应覆盖 .jnl-main 或 .jnl-calendar-shell");

  const map = selectorsOf("child-map");
  assert.ok(map.has(".tmd-banner"), "藏宝图教程应覆盖 .tmd-banner");
  assert.ok(map.has(".tmd-side") || map.has(".tmd-mobile-bar"), "藏宝图教程应覆盖 .tmd-side 或 .tmd-mobile-bar");
  assert.ok(map.has(".tmd-path") || map.has(".tmd-nodes"), "藏宝图教程应覆盖 .tmd-path 或 .tmd-nodes");
  assert.ok(map.has(".tmd-chest"), "藏宝图教程应覆盖 .tmd-chest");
});

test("顶栏教程按钮按当前页面选择对应教程，文案改为「教程」", () => {
  const body = extractFunction(topbar, "replayTutorial");
  assert.match(body, /state\.page/, "replayTutorial 应按当前页面选择教程");
  assert.match(body, /requestTutorial/);
  for (const variant of ["child-journal", "child-map", "child", "parent"]) {
    assert.ok(body.includes(`'${variant}'`) || body.includes(`"${variant}"`), `replayTutorial 缺少 ${variant}`);
  }

  const visible = stripComments(topbar);
  assert.ok(visible.includes(">教程<"), "教程按钮文案应包含 >教程<");
  assert.match(visible, /aria-label="教程"/);
  assert.match(visible, /title="教程"/);
  assert.doesNotMatch(visible, /新手教程/);
});

test("相机起始页、设置弹窗与教程遮罩的可见文案不再出现「新手教程」", () => {
  const cameraVisible = stripComments(camera);
  assert.ok(cameraVisible.includes(">教程<"), "相机页教程按钮应显示「教程」");
  assert.doesNotMatch(cameraVisible, /新手教程/);

  const dialogVisible = stripComments(dialog);
  assert.match(dialogVisible, /<p class="panel-label">教程<\/p>/, "设置分组标题应为「教程」");
  assert.doesNotMatch(dialogVisible, /新手教程/);

  const overlayVisible = stripComments(overlay);
  assert.doesNotMatch(overlayVisible, /新手教程/);
  assert.match(overlayVisible, /aria-label="[^"]*教程[^"]*"/, "教程遮罩的 aria-label 兜底应为「教程」");
});

test("教程遮罩支持 TUTORIALS 任意 key，is-child 覆盖所有 child-* 变体", () => {
  const startBody = extractFunction(overlay, "start");
  const requestBody = extractFunction(overlay, "onRequest");
  const logic = startBody + "\n" + requestBody;
  const lookup = /TUTORIALS\[[^\]]+\]/.test(logic)
    || /hasOwn(?:Property)?(?:\.call)?\(\s*TUTORIALS\s*,/.test(logic)
    || /\bin\s+TUTORIALS\b/.test(logic)
    || /Object\.keys\(TUTORIALS\)/.test(logic);
  assert.ok(lookup, "variant 校验应支持 TUTORIALS 中的任意 key");
  assert.match(logic, /['"]child['"]/, "未知 variant 应回退到 child");
  assert.doesNotMatch(logic, /===\s*['"]parent['"]\s*\?\s*['"]parent['"]\s*:\s*['"]child['"]/, "不能只硬编码 child/parent 两套");

  const visible = stripComments(overlay);
  const isChild = /startsWith\(\s*['"]child['"]\s*\)/.test(visible)
    || /\/\^child\/\.test\(/.test(visible)
    || /slice\(\s*0\s*,\s*5\s*\)\s*===?\s*['"]child['"]/.test(visible);
  assert.ok(isChild, "is-child 应对所有 child 前缀教程生效");
});

test("ExploreStage 只在 explore 页且 child/parent 教程启动时切到示例图", () => {
  const body = extractFunction(stage, "tutorialStart");
  assert.match(body, /state\.page\s*!==\s*['"]explore['"]/, "非 explore 页应早退");
  assert.match(body, /variant/i, "应对教程 variant 做判断");
});
