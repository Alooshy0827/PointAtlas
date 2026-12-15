const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const journalPage = fs.readFileSync(path.join(root, "pointatlas-home/src/components/JournalPage.vue"), "utf8");
const journalDetail = fs.readFileSync(path.join(root, "pointatlas-home/src/components/JournalDetail.vue"), "utf8");
const homeStore = fs.readFileSync(path.join(root, "pointatlas-home/src/store/home.js"), "utf8");
const homeCss = fs.readFileSync(path.join(root, "pointatlas-home/src/styles/home.css"), "utf8");
const html = fs.readFileSync(path.join(root, "frontend/explore.html"), "utf8");
const css = fs.readFileSync(path.join(root, "frontend/assets/explore.css"), "utf8");
const js = fs.readFileSync(path.join(root, "frontend/assets/explore.js"), "utf8");

test("手记右栏为月历/周历切换，点击日期打开当前筛选详情序列", () => {
  assert.match(journalPage, /const journalView = ref\('month'\)/);
  assert.match(journalPage, /class="jnl-calendar-views"/);
  assert.match(journalPage, /@click="chooseJournalView\('month'\)"/);
  assert.match(journalPage, /@click="chooseJournalView\('week'\)"/);
  assert.match(journalPage, /class="jnl-calendar-month"/);
  assert.match(journalPage, /class="jnl-calendar-week"/);
  assert.match(journalPage, /openJournalEntry\(day\.entries\[0\], filteredEntries\.value/);
  assert.match(journalPage, /@click="openWeekEntry\(entry\)"/);
  assert.match(journalPage, /openJournalEntry\(entry, filteredEntries\.value\)/);
});

test("手记详情改成像图三的展开手账页，两侧箭头可循环切换", () => {
  assert.match(journalDetail, /class="jnl-book-spread"/);
  assert.match(journalDetail, /class="jnl-book-cover"/);
  assert.match(journalDetail, /class="jnl-book-page"/);
  assert.match(journalDetail, /class="journal-detail-nav is-prev"/);
  assert.match(journalDetail, /class="journal-detail-nav is-next"/);
  assert.match(journalDetail, /@click="stepEntry\(-1\)"/);
  assert.match(journalDetail, /@click="stepEntry\(1\)"/);
  assert.match(journalDetail, /展开编辑与分享/);
  assert.match(journalDetail, /v-if="moreOpen" class="jnl-detail-more"/);
  assert.match(homeStore, /journalDetailOrder: \[\]/);
  assert.match(homeStore, /openJournalEntry\(entry, entryList = null\)/);
  assert.match(homeCss, /\.jnl-book-spread\s*\{/);
});

test("观点切换迁入标题条、增加左右箭头与观点计数，并保留自动切换下一位", () => {
  assert.match(html, /id="perspective-switch-meta"/);
  assert.match(html, /id="guide-head-bar"[\s\S]*?id="perspective-switch-meta"[\s\S]*?id="perspective-avatars"[\s\S]*?id="drawer-handle"/);
  assert.match(js, /PERSPECTIVE_HINT_KEY = "pointatlas\.perspective-hint\.v1"/);
  assert.match(js, /function buildPerspectiveNav\(direction\)/);
  assert.match(js, /点头像或左右箭头，换一位答主/);
  assert.match(js, /box\.append\(buildPerspectiveNav\(-1\)\)/);
  assert.match(js, /box\.append\(buildPerspectiveNav\(1\)\)/);
  assert.match(js, /function cyclePerspective\(delta\)/);
  assert.match(js, /function advancePerspectiveAutoplay\(gen\)/);
  assert.match(js, /switchPerspective\(next\.id\)/);
  assert.match(css, /\.perspective-nav\s*\{/);
  assert.match(css, /\.perspective-first-hint\s*\{/);
  assert.match(css, /\.guide-head-bar > #perspective-avatars\s*\{[\s\S]*?flex-direction:\s*row/);
});

test("今日灵感改为本地图库带图左右轮播", () => {
  assert.match(html, /id="hot-sparks-prev"/);
  assert.match(html, /id="hot-sparks-next"/);
  assert.match(html, /id="hot-sparks-dots"/);
  assert.match(js, /const HOT_INSPIRATION_IMAGES = \[/);
  assert.match(js, /return "\/home\/assets\/inspirations\/" \+ file/);
  assert.match(js, /image\.className = "spark-image"/);
  assert.match(js, /list\.scrollTo\(\{left: Math\.max\(0, target\), behavior\}\)/);
  assert.match(css, /\.hot-sparks-list\s*\{[\s\S]*?display:\s*flex;[\s\S]*?scroll-snap-type:\s*x mandatory/);
  assert.match(css, /\.spark-image\s*\{[\s\S]*?object-fit:\s*cover/);
});
