const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const read = name => fs.readFileSync(path.join(__dirname, "../..", name), "utf8");

test("多层弹窗按 Escape 只关闭最上层，跳过常驻的隐藏面板，卸载后解除监听", () => {
  const window = new EventTarget();
  const closed = [];
  const cleanup = [];
  const ctx = vm.createContext({
    window,
    onMounted: callback => callback(),
    onBeforeUnmount: callback => cleanup.push(callback),
  });
  vm.runInContext(read("pointatlas-home/src/lib/useEscape.js")
    .replace(/^import .*$/gm, "").replace("export function", "function"), ctx);
  const escape = () => {
    const event = Object.assign(new Event("keydown", { cancelable: true }), { key: "Escape" });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  };

  ctx.useEscape(() => closed.push("手记"));
  ctx.useEscape(() => closed.push("周报"), { enabled: () => false });
  ctx.useEscape(() => closed.push("外链"));
  assert.ok(escape());
  assert.deepEqual(closed, ["外链"]);
  cleanup.pop()();
  ctx.useEscape(() => closed.push("家长验证"));
  assert.ok(escape());
  assert.deepEqual(closed, ["外链", "家长验证"]);
  cleanup.pop()();
  assert.ok(escape());
  assert.deepEqual(closed, ["外链", "家长验证", "手记"]);
  while (cleanup.length) cleanup.pop()();
  assert.equal(escape(), false);
});

test("看整张图按钮本身达到触控高度，不能再用绝对定位热区盖住同排相机按钮", () => {
  const css = read("frontend/assets/explore.css");
  assert.match(css, /\.full-view\s*\{[^}]*min-height:\s*44px/);
  assert.doesNotMatch(css, /\.full-view::after\s*\{[^}]*position:\s*absolute/);
});
