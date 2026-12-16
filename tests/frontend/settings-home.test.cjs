const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const vue = fs.readFileSync(path.join(__dirname, "../../pointatlas-home/src/components/SettingsDialog.vue"), "utf8");
const script = vue.match(/<script setup>([\s\S]+?)<\/script>/)[1].replace(/^import .*$/gm, "");

for (const [label, view] of [["打开示例首页", "sample"], ["全屏相机", "camera"], ["体验完整示例", "offline"]]) {
  test("家长设置点击“" + label + "”后先关闭弹窗再切回探索页，仅发送临时切换事件", async () => {
    const state = {userMode: "parent", settings: true};
    const actions = [];
    const context = vm.createContext({
      state, __HOME_BUILD__: {}, document: {}, ref: value => ({value}),
      onMounted() {}, onBeforeUnmount() {}, useEscape() {}, restPrefs: () => ({}),
      openPage(page) { actions.push([page, state.settings]); },
      nextTick: async () => {},
      CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init.detail; } },
      window: {dispatchEvent(event) { actions.push([event.type, event.detail.view]); }}
    });
    vm.runInContext(script, context);
    const group = vue.match(/<template v-if="state.userMode === 'parent'">[\s\S]*?演示首页<\/span>([\s\S]*?)<\/div>/)[1];
    const handler = group.match(new RegExp('@click="([^"]+)">' + label + '</button>'))[1];
    await vm.runInContext(handler, context);
    assert.deepEqual(actions, [["explore", false], ["pointatlas:show-home", view]]);
    assert.deepEqual(state, {userMode: "parent", settings: false});
  });
}
