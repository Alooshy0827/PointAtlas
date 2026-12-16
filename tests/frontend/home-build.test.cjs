const test = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { readFileSync, readdirSync } = require("node:fs");
const { join } = require("node:path");

const root = join(__dirname, "../..");
const home = join(root, "frontend/home");
const html = readFileSync(join(home, "index.html"), "utf8");

test("主页使用同源共享字体，入口失败时延迟展示帮助无需内联脚本", () => {
  assert.match(html, /href="\/assets\/kuai-le\.css"/);
  assert.match(readFileSync(join(root, "frontend/assets/kuai-le.css"), "utf8"), /@font-face/);
  assert.doesNotMatch(html, /<script\b(?![^>]*\bsrc=)/i);
  assert.match(html, /id="boot-help"/);
  assert.match(html, /#boot-help\s*\{[^}]*animation:[^}]*8s/);
});

test("主页入口引用本次构建的资源，页面脚本和样式没有多份散列版本", () => {
  const entries = readdirSync(join(home, "assets"));
  const bundles = new Set();
  for (const name of entries) {
    const part = /^(index|JournalDetail|JournalPage|SourceSticker|TopicOverlay|TreasureMapPage|TreasureSheet|treasure-share)-[\w-]{8}\.(js|css)$/.exec(name);
    if (!part) continue;
    const key = part[1] + "." + part[2];
    assert.ok(!bundles.has(key), "重复构建资源 " + key);
    if (part[1] === "index") assert.ok(html.includes("./assets/" + name), name);
    bundles.add(key);
  }
  assert.ok(bundles.has("index.js") && bundles.has("index.css"));
});

test("主页版本记录了构建时间和来源，干净构建落后于当前提交时提示检查", t => {
  const version = JSON.parse(readFileSync(join(home, "version.json"), "utf8"));
  assert.ok(Number.isFinite(Date.parse(version.build_time)));
  assert.ok(version.commit);
  let head;
  try {
    head = execFileSync("git", ["rev-parse", "--short", "HEAD"], {
      cwd: root, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"]
    }).trim();
  } catch {
    return; // 交接包允许缺少 Git。
  }
  if (version.commit !== head && !version.dirty) {
    t.diagnostic(`请检查主页构建版本 ${version.commit} 与当前提交 ${head} 的差异。需要更新时运行 npm run build:home。`);
  }
});
