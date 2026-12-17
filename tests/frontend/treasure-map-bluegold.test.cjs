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

test("藏宝图保留单元进度和立体节点，任务操作集中到看山卡片", () => {
  assert.match(vue, /class="tmd-stats"/);
  assert.match(vue, /class="tmd-banner"/);
  assert.match(vue, /:data-focus="isSpotlight\(item\)"/);
  assert.match(vue, /class="tmd-guide-actions"/);
  assert.match(vue, /class="tmd-stone"/);
  assert.match(css, /\.tmd-banner\s*\{/);
  assert.match(css, /\.tmd-guide-actions\s*\{/);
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

test("看山提示与路径分开，推荐详情可以在进度抽屉展开", () => {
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

test("改成左右切换单元：一次只渲染一个单元，箭头在标题旁，首末单元禁用", () => {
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

test("任务卡独立于路线，线索、出发和完成后查看手账都使用当前单元", () => {
  const guide = vue.slice(vue.indexOf('class="tmd-guide"'), vue.indexOf('</aside>'));
  assert.ok(guide.length > 0);
  assert.match(guide, /openTreasure\(focusItem\)/);
  assert.match(guide, /startQuest\(focusItem\)/);
  assert.match(guide, /activeUnit\.done[\s\S]*?openJournal\(activeUnit.name, activeUnit.items\)/);
  assert.match(vue, /activeUnit\.value\?\.items\.find\(isSpotlight\)/);
  assert.doesNotMatch(vue.slice(vue.indexOf('class="tmd-path"')), /class="tmd-guide"|class="tmd-popover"/);
  assert.doesNotMatch(onboarding, /\.tmd-popover/);
});

test("看山不自动漫游，桌面任务卡在左栏，窄屏在路线下方，横屏并排", () => {
  assert.match(vue, /<Mascot3DRunner[^>]*:roam="false"/);
  assert.match(css, /\.tmd-guide\s*\{[^}]*grid-area:\s*guide/);
  assert.match(css, /"bar"\s*"layout"\s*"guide"/);
  assert.match(css, /"guide layout"\s*"side layout"/);
  assert.match(css, /"guide layout"\s*"bar layout"/);
});

test("手机抽屉展开态是浮层，不下推地图", () => {
  assert.match(side, /class="tmd-mobile-wrap"/);
  assert.match(css, /\.tmd-bury\s*\{[\s\S]{0,120}position:\s*absolute/);
  assert.ok(!/grid-area:\s*bury/.test(css), "外壳网格不应再有 bury 行");
});
