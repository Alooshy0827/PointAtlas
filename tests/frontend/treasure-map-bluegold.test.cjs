const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const vue = read("pointatlas-home/src/components/TreasureMapPage.vue");
const side = read("pointatlas-home/src/components/TreasureSidePanel.vue");
const css = read("pointatlas-home/src/styles/treasure-duo.css");
const onboarding = read("pointatlas-home/src/data/onboarding.js");

test("藏宝图采用多邻国骨架：顶部战绩条、彩色单元横幅、3D 节点与焦点浮层", () => {
  assert.match(vue, /class="tmd-stats"/);
  assert.match(vue, /class="tmd-banner"/);
  assert.match(vue, /:data-focus="isSpotlight\(item\)"/);
  assert.match(vue, /class="tmd-popover"/);
  assert.match(vue, /class="tmd-stone"/);
  assert.match(css, /\.tmd-banner\s*\{/);
  assert.match(css, /\.tmd-popover\s*\{/);
  assert.match(css, /\.tmd-stone\[data-state="done"\]/);
  assert.match(css, /\.tmd-stone\[data-state="current"\]/);
  assert.match(css, /\.tmd-stone\[data-state="ready"\]/);
  assert.match(css, /\.tmd-stone\[data-state="bounty"\]/);
});

test("配色只用我们自己的知乎蓝金，不用多邻国绿", () => {
  assert.ok(css.includes("#1772f6") || css.includes("--zhihu-blue"), "应使用知乎蓝");
  assert.ok(css.includes("#fcd868") || css.includes("--yellow"), "应使用暖金");
  assert.ok(!/#58cc02/i.test(css), "不得出现多邻国绿");
  assert.ok(!/#58cc02/i.test(vue), "模板不得出现多邻国绿");
});

test("路径上只保留看山短气泡，展开的推荐内容整块搬到侧栏", () => {
  assert.match(vue, /class="tmd-guide"/);
  assert.match(vue, /class="tmd-guide-bubble"/);
  assert.ok(!/class="tmd-guide-details"/.test(vue), "路径上不应再有展开面板");
  assert.ok(!/class="tmd-guide-toggle"/.test(vue), "路径上不应再有展开按钮");
  assert.ok(!/class="tmd-mascot"/.test(vue), "路径旁吉祥物已下线");
  // 推荐内容在侧栏
  assert.match(side, /class="tmd-card is-memory"/);
  assert.match(side, /class="tmd-rec"/);
  assert.match(side, /class="tmd-mem-quests"/);
  assert.match(side, /class="tmd-memory-block"/);
  assert.match(onboarding, /selectors:\s*\['\.tmd-guide'\]/);
});

test("改成左右切换单元：一次只渲染一个单元，箭头在横幅两侧，首末单元禁用", () => {
  assert.match(vue, /class="tmd-switch"/);
  assert.match(vue, /class="tmd-arrow is-prev"/);
  assert.match(vue, /class="tmd-arrow is-next"/);
  assert.match(vue, /:disabled="!canPrevUnit"/);
  assert.match(vue, /:disabled="!canNextUnit"/);
  assert.match(vue, /function goUnit\(delta\)/);
  assert.match(vue, /v-for="unit in visibleUnits"/);
  // 顶部筛选条已下线
  assert.ok(!/class="tmd-filters"/.test(vue), "不应再有顶部单元筛选条");
  assert.ok(!/class="tmd-chip"/.test(vue), "不应再有筛选胶囊");
});

test("儿童态只显示当前单元且不渲染箭头；家长态可切换", () => {
  assert.match(vue, /const childMode = computed\(\(\) => isChildMode\(\)\)/);
  assert.match(vue, /v-if="!childMode"[\s\S]{0,200}class="tmd-arrow is-prev"/);
  assert.match(vue, /v-if="!childMode"[\s\S]{0,200}class="tmd-arrow is-next"/);
  assert.match(vue, /const currentUnitId = computed/);
});

test("藏宝图保留节点、宝箱和移动端入口", () => {
  assert.match(vue, /class="tmd-chest"/);
  assert.match(vue, /<TreasureSidePanel/);
  assert.match(side, /class="tmd-mobile-bar"/);
  assert.match(side, /class="tmd-side"/);
  assert.ok(!vue.includes("🏆"), "新界面不再使用装饰性 emoji");
});

test("已下线的死规则清干净：样式里不再有吉祥物与筛选条规则", () => {
  assert.ok(!/tmd-mascot/.test(css), "样式里不应再有吉祥物死规则");
  assert.ok(!/tmd-filters/.test(css), "样式里不应再有筛选条死规则");
  assert.ok(!/tmd-chip/.test(css), "样式里不应再有筛选胶囊死规则");
});

test("弹出卡落位由实测决定，且贴节点盒外缘（不压铭牌）", () => {
  assert.match(vue, /function measurePopover\(\)/);
  assert.match(vue, /:data-side="popSide"/);
  assert.match(vue, /--pop-w/);
  assert.match(css, /\.tmd-popover\[data-side="right"\]\s*\{[\s\S]{0,80}left:\s*calc\(100%\s*\+\s*12px\)/);
  assert.match(css, /\.tmd-popover\[data-side="left"\]\s*\{[\s\S]{0,80}right:\s*calc\(100%\s*\+\s*12px\)/);
});

test("弹出卡循环动画在交互时暂停，触屏设备直接关闭", () => {
  assert.match(css, /\.tmd-popover:focus-within\s*\{[\s\S]{0,60}animation-play-state:\s*paused/);
  assert.match(css, /@media \(hover:\s*none\)[\s\S]{0,160}animation-name:\s*none/);
});

test("手机抽屉展开态是浮层，不下推地图", () => {
  assert.match(side, /class="tmd-mobile-wrap"/);
  assert.match(css, /\.tmd-bury\s*\{[\s\S]{0,120}position:\s*absolute/);
  assert.ok(!/grid-area:\s*bury/.test(css), "外壳网格不应再有 bury 行");
});
