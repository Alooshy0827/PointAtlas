const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "../..");
const html = fs.readFileSync(path.join(root, "frontend/explore.html"), "utf8");
const css = fs.readFileSync(path.join(root, "frontend/assets/explore.css"), "utf8");
const js = fs.readFileSync(path.join(root, "frontend/assets/explore.js"), "utf8");

test("底栏单行保留语音/输入与发送，相册、翻转镜头和实时返回迁至画面区下端", () => {
  const controls = html.slice(html.indexOf('<nav class="controls"'), html.indexOf("</nav>", html.indexOf('<nav class="controls"')));
  const stageTools = html.slice(html.indexOf('id="stage-tools"'), html.indexOf("</div>", html.indexOf('id="stage-tools"')));
  const positions = [
    controls.indexOf('id="voice-dock"'),
    controls.indexOf('id="question-form"'),
    controls.indexOf('id="ask"')
  ];
  assert.ok(positions.every(pos => pos >= 0));
  assert.deepEqual([...positions].sort((a, b) => a - b), positions);
  assert.ok(!controls.includes('id="resume-live"'), "实时返回已迁至画面区下端 #stage-tools");
  assert.ok(!controls.includes('id="btn-album"'), "相册上传已迁至画面区左下角 #stage-tools");
  assert.ok(!controls.includes('id="btn-flip"'), "翻转镜头已迁至画面区左下角 #stage-tools");
  assert.ok(stageTools.includes('id="btn-album"') && stageTools.includes('id="btn-flip"'), "#stage-tools 应并排承载相册和翻转镜头");
  assert.ok(stageTools.includes('id="resume-live"'), "#stage-tools 应承载实时返回按钮");
  assert.equal(controls.match(/id="typing-toggle"/g)?.length, 1);
  assert.match(controls, /id="typing-toggle"[^>]*aria-controls="question-form"/);
  assert.match(html, /placeholder="有什么想问看山吗～"/);
});

test("语音态为蓝色长胶囊，文字态原位收成麦克风圆钮，发送固定在右侧", () => {
  assert.match(css, /\.dock\s*\{[\s\S]*?flex-flow:\s*row wrap;[\s\S]*?border-radius:\s*999px/);
  assert.match(css, /\.dock \.voice-dock \.voice-hero\s*\{[\s\S]*?flex:\s*1 1 auto;[\s\S]*?background:\s*linear-gradient/);
  assert.match(css, /\.dock:has\(\.question-form\[data-collapsed="false"\]\) \.voice-dock \.voice-hero\s*\{[\s\S]*?width:\s*40px;[\s\S]*?border-radius:\s*50%/);
  assert.match(css, /\.dock #ask\s*\{[\s\S]*?order:\s*3;[\s\S]*?border-radius:\s*50%/);
});

test("手机端保留长语音胶囊和文案，不再缩成圆形", () => {
  assert.match(css, /@media \(max-width: 600px\)[\s\S]*?\.dock \.voice-dock \.voice-hero\s*\{[\s\S]*?flex:\s*1 1 auto;[\s\S]*?width:\s*auto/);
  assert.match(css, /@media \(max-width: 600px\)[\s\S]*?\.dock \.voice-dock \.voice-hero-copy\s*\{\s*display:\s*flex/);
  assert.match(js, /\? "松开发送…"[\s\S]*?:\s*transcribing \? "正在转写…" : "按住语音问看山"/);
  assert.match(html, />按住语音问看山</);
  assert.ok(!html.includes("voice-hero-eq"), "语音胶囊右侧波形已经移除");
});

test("语音采用按住触发，松开发送，轻点切到文字输入", () => {
  assert.match(js, /HOLD_TO_TALK_MS/);
  assert.match(js, /addEventListener\("pointerdown", beginMicPress\)/);
  assert.match(js, /addEventListener\("pointerup", event => endMicPress\(event, false\)\)/);
  assert.match(js, /if \(!press\.held\) \{\s*enterTextFromMicTap\(\);/);
});

test("语音态保留独立的 44px 键盘触控区，文字态按 hidden 隐藏", () => {
  assert.match(css, /\.controls > \.kbd-toggle\s*\{[^}]*width: 44px; height: 44px;/);
  assert.match(css, /#controls > #typing-toggle:not\(\[hidden\]\)\s*\{[^}]*display: inline-grid;[^}]*flex: 0 0 44px;/);
});
