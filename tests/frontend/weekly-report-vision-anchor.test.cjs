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
  assert.match(exploreJs, /if \(vfWanted\) vfMount\(\);\s*else vfUnmount\(\)/);
  assert.ok(
    !/#call\[data-vision-float="true"\] \.sheet-card\[data-body="wait"\]\s*\{\s*display:\s*none/.test(exploreCss),
    "等待期不再把主内容框整体隐藏"
  );
  assert.ok(
    !/\.sheet-card\[data-body="wait"\] #reply\s*[,{]/.test(exploreCss),
    "等待期过渡正文保持可见"
  );
});
