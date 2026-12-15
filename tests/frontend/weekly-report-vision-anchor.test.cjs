const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const journal = fs.readFileSync(path.join(root, "pointatlas-home/src/lib/journal.js"), "utf8");
const journalPage = fs.readFileSync(path.join(root, "pointatlas-home/src/components/JournalPage.vue"), "utf8");
const exploreHtml = fs.readFileSync(path.join(root, "frontend/explore.html"), "utf8");
const exploreCss = fs.readFileSync(path.join(root, "frontend/assets/explore.css"), "utf8");
const exploreJs = fs.readFileSync(path.join(root, "frontend/assets/explore.js"), "utf8");

test("探索周报提供三套可选模板并在弹窗内切换预览", () => {
  assert.match(journal, /WEEKLY_REPORT_TEMPLATES/);
  for (const id of ["scrapbook", "blue", "adventure"]) {
    assert.match(journal, new RegExp(`id: '${id}'`));
  }
  assert.match(journal, /drawWeeklyScrapbook\(ctx, data, imgs, mascot\)/);
  assert.match(journal, /drawWeeklyBlue\(ctx, data, imgs, mascot\)/);
  assert.match(journal, /drawWeeklyAdventure\(ctx, data, imgs, mascot\)/);
  assert.match(journal, /KANSHAN_STICKER_SRC = '\.\/assets\/kanshan-front\.png'/);
  assert.match(journalPage, /class="weekly-template-tabs"/);
  assert.match(journalPage, /@click="chooseWeeklyTemplate\(tpl\.id\)"/);
  assert.match(journalPage, /renderWeeklyJournalCanvas\(weeklyEntries\.value, \{ template: weeklyTemplate\.value \}\)/);
  assert.match(journalPage, /下载当前版本/);
});

test("周报内容采用主发现 + 其余发现 + 周统计 + 答主与问题", () => {
  assert.match(journal, /function weeklyPayload/);
  assert.match(journal, /rest: list\.slice\(1\)/);
  assert.match(journal, /authorCount: authors\.length/);
  assert.match(journal, /questionCount: questions\.length/);
  assert.match(journal, /这周还点亮了/);
  assert.match(journal, /本周还发现了/);
  assert.match(journal, /这一路还找到了/);
});

test("识图进度卡固定在点击点旁并由细线直连", () => {
  assert.match(exploreHtml, /id="vision-float-link"/);
  assert.match(exploreHtml, /id="vision-float-link-line"/);
  assert.match(exploreHtml, /id="vision-float-link-dot"/);
  assert.match(exploreCss, /#vision-float\s*\{[\s\S]*?position:\s*fixed/);
  assert.match(exploreCss, /\.vision-float-link\s*\{[\s\S]*?position:\s*fixed/);
  assert.match(exploreJs, /function vfPosition\(\)[\s\S]*?pointToClient\(point\)/);
  assert.match(exploreJs, /vfLinkLine\.setAttribute\("d"/);
  assert.ok(!exploreJs.includes("vfStartLoop"), "进度卡不再逐帧跟随看山");
  assert.ok(!exploreJs.includes("vfTwoCol"), "桌面与手机统一启用点击点贴片");
});

test("主内容框先弹出来，处理完成后进度贴片与连线一起收起", () => {
  assert.match(exploreJs, /if \(vfLink\) vfLink\.hidden = true/);
  assert.match(exploreJs, /if \(vfWanted\) \{[\s\S]{0,120}vfMount\(\);[\s\S]{0,90}vfUnmount\(\)/);
  assert.ok(
    !/#call\[data-vision-float="true"\] \.sheet-card\[data-body="wait"\]\s*\{\s*display:\s*none/.test(exploreCss),
    "等待期不再把主内容框整体隐藏"
  );
  assert.ok(
    !/\.sheet-card\[data-body="wait"\] #reply\s*[,{]/.test(exploreCss),
    "等待期过渡正文保持可见"
  );
});

test("来源核对在等待时逐拍展示，结果到达立即收起", () => {
  const groups = [...exploreHtml.matchAll(/data-vf-link="(collect|recognize|search|verify)"/g)].map(m => m[1]);
  assert.deepEqual(groups, ["collect", "recognize", "search", "verify"]);

  const lines = [...exploreHtml.matchAll(/class="vf-line [^"]*"[^>]*pathLength="1"/g)];
  assert.ok(lines.length >= 12, `应至少有 12 条清晰流线，实际 ${lines.length} 条`);
  assert.match(exploreHtml, /--vf-delay:80ms/);
  assert.match(exploreHtml, /--vf-delay:480ms/);
  assert.match(exploreHtml, /class="vf-port-layer"/);
  assert.match(exploreCss, /@keyframes vf-ribbon-draw/);
  assert.match(exploreCss, /stroke-dashoffset:\s*1/);
  assert.match(exploreCss, /animation-duration:\s*calc\(var\(--vf-duration/);
  assert.match(exploreCss, /animation-delay:\s*calc\(var\(--vf-delay/);
  assert.match(exploreCss, /\.vf-port\.is-on\.vf-port-start/);
  assert.match(exploreCss, /\.vf-port\.is-on\.vf-port-end/);
  assert.match(
    exploreCss,
    /#vision-float \.vf-card\[data-state="running"\]::before\s*\{[\s\S]*?transform:\s*translateY\(-50%\)/
  );
  assert.match(exploreCss, /animation:\s*vf-card-glow/);
  assert.match(exploreCss, /#call\[data-user-mode="child"\] #vision-float/);
  assert.match(exploreCss, /#vision-float \.vf-flow\s*\{[\s\S]{0,180}min-height:\s*360px/);

  const step = Number(exploreJs.match(/const VF_STEP_MS = (\d+)/)?.[1]);
  assert.ok(step >= 1400, "等待期间保留逐拍进度");
  const complete = exploreJs.slice(exploreJs.indexOf("function vfComplete("), exploreJs.indexOf("function vfSyncChain("));
  assert.match(complete, /syncVisionFloat\(false\)/, "收到结果立即收起工作台");
  assert.doesNotMatch(complete, /vfVisualQueue\.push|later\(/, "不补造检索事件或延长等待");
  assert.match(exploreJs, /vfVisualQueue\.push\(\{event, data\}\)/);
  assert.match(exploreJs, /function vfKickPlayback\(\)/);
  assert.match(exploreJs, /ensurePort\("start"/);
  assert.match(exploreJs, /ensurePort\("end"/);
  assert.match(exploreJs, /function vfAllowedInMode\(\)/);
  assert.match(exploreJs, /if \(!vfAllowedInMode\(\)\)/);
  assert.match(exploreJs, /vfStageState\.verify === "done" \|\| vfStageState\.verify === "warn"/);
});

test("桌面端扩大曲线留白，手机端保留原画布与动画参数", () => {
  assert.match(
    exploreCss,
    /@media \(min-width:\s*900px\)\s*\{[\s\S]*?#vision-float\s*\{[\s\S]*?width:\s*min\(1360px/
  );
  assert.match(exploreCss, /min-height:\s*420px/);
  assert.match(exploreCss, /gap:\s*clamp\(44px,\s*5\.6vw,\s*88px\)/);
  assert.match(exploreCss, /@media \(max-width:\s*899px\)[\s\S]*?min-width:\s*860px/);
  assert.match(exploreJs, /const wideLayout = typeof window !== "undefined" && Number\(window\.innerWidth\) >= 900/);
});
