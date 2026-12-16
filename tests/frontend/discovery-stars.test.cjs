const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const src = name => fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src", name), "utf8");
const journal = src("components/JournalPage.vue");
const stage = src("components/AuthorMindmapStage.vue");
const ref = value => ({value});
const computed = get => Object.defineProperty({}, "value", {get});

function openJournal(query) {
  const state = {journal: [{label: "蜜蜂"}]};
  const location = new URL("https://example.org/home?" + query + "#anchor");
  const history = {state: {keep: true}, replaceState(data, _, url) {
    assert.equal(data, history.state);
    location.href = new URL(url, location).href;
  }};
  const picked = [];
  let mount;
  const code = journal.slice(journal.indexOf("const authorCardRef"), journal.indexOf("function onAuthorStageFilter"));
  const api = vm.runInNewContext(code + "\n({authorStageOpen, openAuthorStage, closeAuthorStage, onAuthorStagePick})", {
    state, ref, URL, URLSearchParams, window: {location, history},
    onMounted(callback) { mount = callback; }, openJournalEntry(entry) { picked.push(entry); }
  });
  return {...api, state, location, picked, mount};
}

test("发现星图入口不依赖手记或答主，直达在挂载后打开，合上保留其他参数和锚点", () => {
  const card = journal.match(/<section [^>]*ref="authorCardRef"[\s\S]*?<\/button>/)[0];
  assert.doesNotMatch(card, /v-if|v-show/);
  assert.match(card, /@click="openAuthorStage"[\s\S]*?发现星图/);
  const page = openJournal("page=journal&view=stars&mode=day");
  assert.equal(page.authorStageOpen.value, false);
  page.mount();
  assert.equal(page.authorStageOpen.value, true);
  page.closeAuthorStage();
  assert.equal(page.authorStageOpen.value, false);
  assert.equal(page.location.href, "https://example.org/home?page=journal&mode=day#anchor");
  const regular = openJournal("page=journal&view=month");
  regular.mount();
  assert.equal(regular.authorStageOpen.value, false);
  regular.openAuthorStage();
  regular.closeAuthorStage();
  assert.equal(regular.location.searchParams.get("view"), "month");
});

test("星图详情只接收自己的手记，查看原手记也会清掉直达参数", () => {
  const page = openJournal("page=journal&view=stars");
  page.mount();
  page.onAuthorStagePick({label: "蜜蜂"});
  assert.deepEqual(page.picked, []);
  page.onAuthorStagePick(page.state.journal[0]);
  assert.deepEqual(page.picked, page.state.journal);
  assert.equal(page.location.searchParams.has("view"), false);
});

// 运行组件的树形分组和切换逻辑。用仓库的印章条目，替换仅在 Vite 里可用的图片导入。
const library = src("data/stamp-library.js");
const stamps = vm.runInNewContext(library.slice(library.indexOf("[", library.indexOf("export const STAMP_LIBRARY")),
  library.indexOf("import { FLOWER_LIBRARY")));
const stampEntry = key => stamps.find(stamp => stamp.name === key || stamp.id === key);
const {discoveryIcon, themeInk, discoveryLayout} = vm.runInNewContext(
  [src('lib/discovery-art.js'), src('lib/discovery-layout.js')].join('\n').replace(/export function /g, 'function ') +
  '\n({discoveryIcon, themeInk, discoveryLayout})');

function stars(entries = []) {
  const props = {entries, authors: [], activeAuthor: ""};
  const picked = [];
  const code = stage.match(/<script setup>([\s\S]*?)<\/script>/)[1].replace(/^import .*$/gm, "");
  const api = vm.runInNewContext(code + "\n({tree, themeSummary, setPreview, previewing, panelEntry, onPanelPick, mode})", {
    ref, shallowRef: ref, computed, stampEntry, planetArt: () => ({}), discoveryIcon, themeInk, discoveryLayout,
    planetOf: label => ({id: stampEntry(label).planet, name: stampEntry(label).planet}),
    defineProps: () => props, defineEmits: () => (...args) => picked.push(args),
    onMounted() {}, onBeforeUnmount() {}, watch() {}, nextTick() {}
  });
  return {...api, props, picked};
}

test("空白星图只能手动开启示例，三组印章均无伪署名，返回时不写手记和筛选", () => {
  const map = stars(Object.freeze([]));
  assert.equal(map.tree.value.totalEntries, 0);
  assert.match(stage, /示例星图 · 不计入手记/);
  assert.match(stage, /@click="setPreview\(true\)"[^>]*>\s*看看示例星图/);
  assert.match(stage, /@click="setPreview\(false\)"[^>]*>\s*返回我的星图/);
  assert.match(stage, /v-if="!previewing" class="jnlam-dp-foot"/);
  map.setPreview(true);
  const {themes, totalAuthors, totalEntries} = map.tree.value;
  assert.equal(totalAuthors, 0);
  assert.equal(totalEntries, 6);
  assert.deepEqual(Array.from(themes, t => t.id).sort(), ["animal", "life", "plant"]);
  for (const theme of themes) {
    assert.equal(theme.authorCount, 0);
    for (const entry of theme.entries) {
      assert.equal(entry.summary, stampEntry(entry.id).fact);
      assert.ok(!entry.author && !entry.url);
      assert.match(entry.thumb, /^data:image\/svg\+xml/);
      map.panelEntry.value = entry;
      map.onPanelPick();
    }
  }
  map.mode.value = "branch";
  map.setPreview(false);
  assert.equal(map.mode.value, "overview");
  assert.equal(map.panelEntry.value, null);
  assert.equal(map.tree.value.totalEntries, 0);
  assert.deepEqual(map.props.entries, []);
  assert.deepEqual(map.picked, []);
});

test("真实星图保留无署名发现但不将其计为答主，有记录时筛空也不替换成示例", () => {
  const entries = [{label: "蜜蜂", author: "甲"}, {label: "企鹅"}, {label: "指南针", author: "甲"}, {label: "银杏叶"}];
  const map = stars(entries);
  const {themes, totalEntries, totalAuthors} = map.tree.value;
  assert.equal(totalEntries, 4);
  assert.equal(totalAuthors, 1);
  assert.equal(map.themeSummary(themes.find(t => t.id === "animal")), "1 位答主 · 2 篇发现");
  assert.equal(map.themeSummary(themes.find(t => t.id === "plant")), "0 位答主 · 1 篇发现");
  map.panelEntry.value = entries[0];
  map.onPanelPick();
  assert.deepEqual(map.picked, [["pick", entries[0]]]);
  map.props.activeAuthor = "乙";
  map.setPreview(true);
  assert.equal(map.previewing.value, false);
  assert.equal(map.tree.value.totalEntries, 0);
});
