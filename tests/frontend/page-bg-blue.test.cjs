// 2026-12-14 · 主页背景统一浅蓝（bg-blue 线）静态契约测试。
// 只做只读文件断言：
//   1) 蓝色必须铺在双栏共同父容器 #call 上（实测左栏计算底色 #b9cfea），并铺满视口；
//   2) 左栏 .island / 右栏 .stage 透明继承，中缝无分隔阴影；
//   3) 右栏舞台黑/深灰底（.stage 底色、.stage::before 深色遮罩、.media-backdrop 暗填充）去掉；
//   4) 照片相框 .photo::before（描边/圆角/投影）与白顶栏 .solo-topbar 不被本线改动；
//   5) 本线规则是顶层规则（不包在 min-width 媒体查询里），手机端同样生效；
//   6) 只追加带日期标题注释的新段，不编辑历史规则（用唯一的 #call 前缀选择器定位本线段）。
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const cssPath = path.join(__dirname, "../../frontend/assets/explore.css");
const htmlPath = path.join(__dirname, "../../frontend/explore.html");
const rawCss = fs.readFileSync(cssPath, "utf8");
const html = fs.readFileSync(htmlPath, "utf8");
const css = rawCss.replace(/\/\*[\s\S]*?\*\//g, ""); // 去注释后再做规则解析

const MARK = "主页背景统一浅蓝";
const DATE = "2026-12-14";

function norm(s) {
  return String(s || "").replace(/\s+/g, " ").trim();
}
function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
// 统计 index 之前未闭合的花括号深度（去注释后的源码；本文件 data-URI 已百分号编码，无裸花括号）
function braceDepthAt(source, index) {
  let d = 0;
  for (let k = 0; k < index; k++) {
    if (source[k] === "{") d++;
    else if (source[k] === "}") d--;
  }
  return d;
}
// 按「归一化选择器精确匹配 + 花括号配对」找规则；from 为去注释源码的起始搜索位置。
function findRule(prelude, from = 0) {
  const target = norm(prelude);
  const pattern = target.split(/\s+/).map(escapeRe).join("\\s+") + "\\s*\\{";
  const re = new RegExp(pattern, "g");
  re.lastIndex = from;
  let m;
  while ((m = re.exec(css))) {
    const open = m.index + m[0].length - 1;
    let depth = 1;
    let j = open + 1;
    while (j < css.length && depth > 0) {
      if (css[j] === "{") depth++;
      else if (css[j] === "}") depth--;
      j++;
    }
    const close = j - 1;
    const matchedPrelude = norm(css.slice(m.index, open));
    if (matchedPrelude === target) {
      return {
        prelude: matchedPrelude,
        body: norm(css.slice(open + 1, close)),
        open,
        close,
        depth: braceDepthAt(css, m.index),
      };
    }
  }
  return null;
}

test("追加段带 2026-12-14 日期标题注释，且标记存在", () => {
  assert.ok(rawCss.includes(MARK), "explore.css 必须保留 bg-blue 线的标题注释");
  const idx = rawCss.indexOf(MARK);
  assert.ok(rawCss.slice(Math.max(0, idx - 400), idx + 40).includes(DATE), "标题注释必须带日期 " + DATE);
});

test("左栏实测浅蓝来源 --paper:#b9cfea 仍在（先量再写，不凭感觉调色）", () => {
  assert.match(rawCss, /--paper:\s*#b9cfea\b/i, "左栏计算底色来源 --paper 应为实测 #b9cfea");
});

test("蓝色铺在双栏共同父容器 #call 上并铺满视口（静态盒或 fixed 层均可）", () => {
  const r = findRule("#call");
  assert.ok(r, "必须有 #call 规则（双栏共同父容器）");
  assert.equal(r.depth, 0, "#call 规则必须在顶层，手机端也要生效");
  assert.match(r.body, /background-color:\s*#b9cfea\b/i, "#call 背景色必须是实测浅蓝 #b9cfea");
  assert.match(r.body, /linear-gradient\([^)]*#b9cfea[^)]*#d4e2f4/i, "#call 沿用左栏同一套浅蓝渐变");
  assert.ok(
    /min-height:\s*100(?:vh|dvh)/i.test(r.body) || /position:\s*fixed/i.test(r.body),
    "#call 必须铺满视口（min-height:100vh/dvh 或 position:fixed）"
  );
});

test("左栏 .island 透明继承 #call 的蓝（且不覆盖手机对话全屏的不透明底）", () => {
  const r = findRule("#call .island");
  assert.ok(r, "必须有 #call .island 透明继承规则");
  assert.equal(r.depth, 0, "#call .island 必须在顶层");
  assert.match(r.body, /background-color:\s*transparent/i);
  // 手机对话全屏规则特异性 (1,2,0) 高于本规则 (1,1,0)，其 var(--paper) 底必须保留
  assert.match(
    css,
    /#call\[data-chat-full="true"\]\s*\.island[^{]*\{[^}]*background:\s*var\(--paper\)/,
    "必须保留 #call[data-chat-full] .island 对话全屏不透明蓝底"
  );
});

test("右栏 .stage 透明且去掉中缝 1px 分隔阴影", () => {
  const r = findRule("#call .stage");
  assert.ok(r, "必须有 #call .stage 覆盖规则");
  assert.equal(r.depth, 0, "#call .stage 必须在顶层");
  assert.match(r.body, /background:\s*transparent|background-color:\s*transparent/i);
  assert.match(r.body, /box-shadow:\s*none/i);
});

test("右栏舞台深色磨砂遮罩 .stage::before 被压掉（透明/无模糊/不显示）", () => {
  const r = findRule("#call .stage::before");
  assert.ok(r, "必须有 #call .stage::before 覆盖规则");
  assert.equal(r.depth, 0, "舞台遮罩覆盖规则必须在顶层");
  assert.match(r.body, /background:\s*transparent|background-color:\s*transparent/i);
  assert.match(r.body, /opacity:\s*0/i);
  assert.match(r.body, /backdrop-filter:\s*none/i);
});

test("照片外模糊暗填充层 .media-backdrop 隐藏，留白露蓝", () => {
  const r = findRule("#call .stage .media-backdrop");
  assert.ok(r, "必须有 #call .stage .media-backdrop 覆盖规则");
  assert.equal(r.depth, 0, "背景填充层覆盖规则必须在顶层");
  assert.match(r.body, /opacity:\s*0/i);
  assert.match(r.body, /visibility:\s*hidden/i);
});

test("照片相框 .photo::before 的描边/投影与白顶栏 .solo-topbar 未被本线改动", () => {
  const mine = ["#call", "#call .island", "#call .stage", "#call .stage::before", "#call .stage .media-backdrop"]
    .map((p) => findRule(p));
  for (const r of mine) {
    assert.ok(r, `缺少本线规则`);
    assert.ok(!/\.photo::before/.test(r.prelude), "本线不得改照片相框 .photo::before");
    assert.ok(!/\.solo-topbar/.test(r.prelude), "本线不得改白顶栏 .solo-topbar");
  }
  // 历史相框规则仍在且保留半透明白底 + 投影
  const frame = findRule(".photo::before");
  assert.ok(frame, "历史 .photo::before 相框规则必须保留");
  assert.match(frame.body, /rgba\(255,\s*255,\s*255,\s*\.46\)/i, "相框半透明白底保留");
  assert.match(frame.body, /box-shadow:[^;]*34px/i, "相框投影保留");
  // 白顶栏仍在
  const topbar = findRule(".solo-topbar");
  assert.ok(topbar, "历史 .solo-topbar 白顶栏规则必须保留");
  assert.match(topbar.body, /background:\s*var\(--sheet\)|#fffdf8/i, "顶栏白底保留");
});

test("explore.html 双栏共同父容器与关键节点 id/class 齐全（无需改 HTML）", () => {
  for (const id of ["call", "stage", "island", "photo", "subject-backdrop", "cam-backdrop"]) {
    assert.ok(new RegExp(`id="${id}"`).test(html), `explore.html 必须保留 #${id}`);
  }
  assert.ok(/class="[^"]*solo-topbar/.test(html), "explore.html 必须保留 .solo-topbar 白顶栏");
});

test("本线规则不包在 min-width 媒体查询里（手机端同样生效）", () => {
  for (const p of ["#call", "#call .stage", "#call .stage::before", "#call .stage .media-backdrop"]) {
    const r = findRule(p);
    assert.ok(r, `缺少 ${p}`);
    assert.equal(r.depth, 0, `${p} 必须是顶层规则，不能只在宽屏媒体查询里`);
  }
});
