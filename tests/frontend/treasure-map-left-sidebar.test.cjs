const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.join(__dirname, "../..");
const read = p => fs.readFileSync(path.join(root, p), "utf8");

const css = read("pointatlas-home/src/styles/treasure-duo.css");
const vue = read("pointatlas-home/src/components/TreasureMapPage.vue");
const side = read("pointatlas-home/src/components/TreasureSidePanel.vue");

test("桌面端把探险面板贴到最左侧，主路径在右侧区域居中", () => {
  assert.match(css, /@media \(min-width:\s*861px\)\s*\{[\s\S]*?grid-template-columns:\s*320px minmax\(0,\s*1fr\)/);
  // 战绩条已移进单元内部（横幅 → 战绩条 → 看山气泡与路径），外壳网格只剩 side / layout
  assert.match(css, /grid-template-areas:[\s\S]*?"side layout"/);
  assert.ok(!/"side stats"/.test(css), "战绩条不应再占外壳网格的一行");
  assert.match(css, /\.tmd-side\s*\{[\s\S]{0,200}grid-area:\s*side/);
  assert.match(css, /\.tmd-main\s*\{[\s\S]{0,200}max-width:\s*640px/);
  // 战绩条在单元里、位于切换横幅之后、路径之前
  const switchAt = vue.indexOf('class="tmd-switch"');
  const statsAt = vue.indexOf('class="tmd-stats"');
  const pathAt = vue.indexOf('class="tmd-path"');
  assert.ok(switchAt > 0 && statsAt > switchAt && pathAt > statsAt, "顺序应为 横幅 → 战绩条 → 路径");
});

test("移动端隐藏侧栏、显示紧凑顶条与折叠抽屉", () => {
  assert.match(css, /\.tmd-side\s*\{\s*display:\s*none/);
  assert.match(css, /@media \(max-width:\s*860px\)\s*\{[\s\S]{0,200}\.tmd-mobile-bar\s*\{/);
  assert.match(side, /class="tmd-mobile-bar"/);
  assert.match(side, /class="tmd-bury"/);
});

test("模板把侧栏交给 TreasureSidePanel，页面不再重复写一份", () => {
  assert.match(vue, /import TreasureSidePanel from '\.\/TreasureSidePanel\.vue'/);
  assert.match(vue, /<TreasureSidePanel[\s\S]{0,200}:mobile-open="mobileBuryOpen"/);
  assert.ok(!/class="tmd-side"/.test(vue), "页面里不应再出现侧栏本体");
});

function setupDrawers() {
  const props = { mobileOpen: false };
  const state = { userMode: "parent", treasureFilter: "all" };
  const requests = [];
  let onMode;
  const code = side.slice(side.indexOf("const props = defineProps"), side.indexOf("</script>"));
  const controls = vm.runInNewContext(code + "\n({ drawer, toggleDrawer, queryInput, submitDiscover, pickHotTopic, pickMemoryQuest })", {
    state, defineProps: () => props,
    defineEmits: () => action => {
      if (action === "toggle") props.mobileOpen = !props.mobileOpen;
      if (action === "close") props.mobileOpen = false;
    },
    ref: value => ({ value }), computed: get => Object.defineProperty({}, "value", {get}),
    watch: (_, fn) => { onMode = fn; }, isChildMode: () => state.userMode === "child",
    discoverCustomQuest: async (...args) => { requests.push(args); return { item: {} }; }
  });
  return { ...controls, props, requests, toChild() { state.userMode = "child"; onMode(true); } };
}

test("统计与记忆共用一个抽屉，目标、场景与问题共用另一个，切换时保留输入", () => {
  const controls = setupDrawers();
  assert.equal(controls.drawer.value, "progress");
  assert.equal(side.match(/class="tmd-drawer-toggle"/g).length, 2);
  assert.equal(side.match(/class="tmd-form"/g).length, 1);
  assert.match(side, /v-show="drawer === 'progress'"[\s\S]*?tmd-kpis[\s\S]*?看山记得你[\s\S]*?v-show="drawer === 'create'"[\s\S]*?tmd-form[\s\S]*?tmd-hot-list/);
  controls.toggleDrawer("create");
  controls.queryInput.value = "桥";
  assert.equal(controls.drawer.value, "create");
  controls.toggleDrawer("progress");
  assert.equal(controls.drawer.value, "progress");
  controls.toggleDrawer("progress");
  assert.equal(controls.drawer.value, "");
  assert.equal(controls.queryInput.value, "桥");
});

test("手机抽屉切换不重复打开，退回儿童模式后关闭家长操作并清空输入", async () => {
  const c = setupDrawers();
  c.toggleDrawer("progress", true);
  assert.equal(c.props.mobileOpen, true);
  c.toggleDrawer("create", true);
  assert.equal(c.drawer.value, "create");
  assert.equal(c.props.mobileOpen, true);
  c.toggleDrawer("create", true);
  assert.equal(c.props.mobileOpen, false);
  c.toggleDrawer("create", true);
  c.queryInput.value = "桥";
  await c.submitDiscover();
  assert.deepEqual(c.requests, [["桥", ""]]);
  assert.equal(c.props.mobileOpen, false);
  c.toggleDrawer("create", true);
  c.queryInput.value = "待提交";
  c.toChild();
  assert.equal(c.queryInput.value, "");
  c.toggleDrawer("create", true);
  assert.equal(c.props.mobileOpen, false);
  assert.equal(c.drawer.value, "progress");
  await c.submitDiscover("公园");
  await c.pickHotTopic({ title: "桥为什么是拱形？" });
  await c.pickMemoryQuest({ query: "桥" });
  assert.equal(c.requests.length, 1);
});

test("导航高度留在页面上方，单元横幅、双箭头与收集条留在独立滚动的任务路线之外", () => {
  const head = vue.slice(vue.indexOf('class="tmd-unit-head"'), vue.indexOf('class="tmd-path"'));
  for (const name of ["tmd-arrow is-prev", "tmd-banner", "tmd-arrow is-next", "tmd-stats", "tmd-steps"]) {
    assert.ok(head.includes('class="' + name + '"'));
  }
  assert.match(css, /padding-top:\s*var\(--map-top\)/);
  assert.match(css, /\.tmd-unit-head\s*\{[^}]*position:\s*sticky;[^}]*top:\s*0;/);
  assert.match(css, /\.tmd-path\s*\{[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto;/);
  assert.match(vue, /class="tmd-path" tabindex="0" role="region"/);
});
