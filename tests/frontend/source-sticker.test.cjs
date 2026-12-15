const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const sticker = read("pointatlas-home/src/components/SourceSticker.vue");
const linkConfirm = read("pointatlas-home/src/components/LinkConfirm.vue");
const app = read("pointatlas-home/src/App.vue");
const store = read("pointatlas-home/src/store/home.js");
const detail = read("pointatlas-home/src/components/JournalDetail.vue");
const sheet = read("pointatlas-home/src/components/TreasureSheet.vue");
const exploreJs = read("frontend/assets/explore.js");
const exploreCss = read("frontend/assets/explore.css");
const homeCss = read("pointatlas-home/src/styles/home.css");

test("出处贴纸统一呈现：答主、标题、摘录、依据与证据边界", () => {
  assert.match(sticker, /class="source-sticker"/);
  assert.match(sticker, /知乎答主 @\$\{props\.author\}/);
  assert.match(sticker, /\{\{ authorLine \}\}/);
  assert.match(sticker, /class="source-sticker-excerpt"/);
  assert.match(sticker, /class="source-sticker-evidence"/);
  assert.match(sticker, /观点属于答主本人/);
});

test("出处贴纸在两处详情里都用上了", () => {
  assert.match(detail, /import SourceSticker from '.\/SourceSticker.vue'/);
  assert.match(detail, /<SourceSticker[\s\S]{0,200}:author="entry.author"/);
  assert.match(sheet, /import SourceSticker from '.\/SourceSticker.vue'/);
  assert.match(sheet, /<SourceSticker[\s\S]{0,200}:author="item.zhihu_author"/);
});

test("儿童模式只看本地出处：外链那条标了家长专属", () => {
  assert.match(sticker, /class="source-sticker-link"[\s\S]{0,120}data-parent-only/);
  assert.match(homeCss, /\.home\[data-user-mode="child"\] \[data-parent-only\]/);
});

test("家长模式点知乎外链要过确认，确认后才在新标签打开", () => {
  assert.match(store, /export function askExternal/);
  assert.match(store, /export function confirmExternal/);
  assert.match(store, /window\.open\(url, '_blank', 'noopener,noreferrer'\)/);
  assert.match(app, /document\.addEventListener\('click', onLinkClick, true\)/);
  assert.match(app, /zhihu\\\.com/);
  assert.match(app, /<LinkConfirm v-if="state\.linkConfirm"/);
  assert.match(linkConfirm, /@click="confirmExternal"/);
  assert.match(linkConfirm, /@click="cancelExternal"/);
});

test("换答主视角时讲稿滑入，不再整段硬切", () => {
  assert.match(exploreJs, /classList\.add\("is-swap-in"\)/);
  assert.match(exploreCss, /#reply\.is-swap-in[\s\S]{0,120}persp-swap-in/);
  assert.match(exploreCss, /@keyframes persp-swap-in/);
  assert.match(exploreCss, /prefers-reduced-motion: reduce\)[\s\S]{0,160}is-swap-in \{ animation: none; \}/);
});
