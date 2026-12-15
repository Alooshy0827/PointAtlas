const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = relative => fs.readFileSync(path.join(root, relative), "utf8");

test("重页面与条件弹层按需加载，不进入首屏静态依赖", () => {
  const app = read("pointatlas-home/src/App.vue");
  assert.match(app, /import \{[^}]*defineAsyncComponent[^}]*\} from 'vue'/s);
  for (const component of [
    "JournalPage",
    "TreasureMapPage",
    "TopicOverlay",
    "JournalDetail",
    "TreasureSheet",
  ]) {
    assert.doesNotMatch(app, new RegExp(`import\\s+${component}\\s+from\\s+'\\./components/${component}\\.vue'`));
    assert.match(app, new RegExp(
      `const\\s+${component}\\s*=\\s*defineAsyncComponent\\(\\(\\)\\s*=>\\s*import\\('\\./components/${component}\\.vue'\\)\\)`
    ));
  }
});

test("消息栈由 DOM 变化驱动并合批，不再常驻 350ms 轮询", () => {
  const messageStack = read("pointatlas-home/src/components/MessageStack.vue");
  assert.doesNotMatch(messageStack, /setInterval\(\s*sync\s*,\s*350\s*\)/);
  assert.match(messageStack, /new MutationObserver\(scheduleSync\)/);
  assert.match(messageStack, /characterData:\s*true/);
  assert.match(messageStack, /requestAnimationFrame\(\(\)\s*=>/);
  assert.match(messageStack, /contentObserver\?\.disconnect\(\)/);
  assert.match(messageStack, /cancelAnimationFrame\(syncRaf\)/);
});
