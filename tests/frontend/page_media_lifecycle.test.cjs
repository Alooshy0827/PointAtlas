/**
 * R12/R13 前端回归：动画按钮状态 + 页面版本隔离。
 *
 * 直接用 Node 的 vm 执行 frontend/index.html 里的脚本，DOM/fetch/定时器
 * 全部用最小替身；不启动浏览器、不发真实请求。
 *
 * 运行：node --test tests/frontend/*.test.cjs
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const HTML = path.join(__dirname, '..', '..', 'frontend', 'index.html');

function makeEl() {
  const classes = new Set();
  return {
    style: { display: '', backgroundImage: '', setProperty() {} },
    classList: {
      add: (...c) => c.forEach(x => classes.add(x)),
      remove: (...c) => c.forEach(x => classes.delete(x)),
      toggle: c => (classes.has(c) ? classes.delete(c) : classes.add(c)),
      contains: c => classes.has(c),
    },
    disabled: false,
    textContent: '',
    innerHTML: '',
    className: '',
    checked: false,
    src: '',
    title: '',
    paused: true,
    readyState: 0,
    videoWidth: 0,
    videoHeight: 0,
    pause() { this.paused = true; },
    play() { this.paused = false; return Promise.resolve(); },
    load() {},
    setAttribute(name, value) { this[name] = String(value); },
    removeAttribute(name) { if (name === 'src') this.src = ''; },
    appendChild() {},
    contains() { return false; },
    addEventListener() {},
    removeEventListener() {},
    getContext() {
      return { drawImage() {}, getImageData() { return { data: new Uint8Array(4) }; } };
    },
    toBlob(cb) { cb({ size: 3, type: 'image/jpeg' }); },
    toDataURL() { return 'data:image/jpeg;base64,x'; },
    width: 0,
    height: 0,
  };
}

function createHarness(overrides = {}) {
  const els = new Map();
  const getEl = id => {
    if (!els.has(id)) els.set(id, makeEl());
    return els.get(id);
  };
  const timers = new Map();
  let timerSeq = 0;
  const fetchCalls = [];
  let fetchImpl = async () => ({
    ok: true, status: 200, json: async () => ({}),
  });

  const context = {
    console,
    Date,
    JSON,
    Math,
    Promise,
    Object,
    Array,
    String,
    Number,
    RegExp,
    Error,
    Uint8Array,
    Blob: class { constructor() {} },
    FormData: class { append() {} },
    AbortController,
    MediaRecorder: class {},
    navigator: {
      mediaDevices: {
        getUserMedia: async () => ({ getTracks: () => [] }),
      },
    },
    localStorage: { getItem: () => null, setItem() {} },
    document: {
      getElementById: getEl,
      createElement: () => makeEl(),
      addEventListener() {},
      documentElement: { style: { setProperty() {} } },
    },
    setTimeout: (fn, ms) => {
      timerSeq += 1;
      timers.set(timerSeq, { fn, ms });
      return timerSeq;
    },
    clearTimeout: id => timers.delete(id),
    setInterval: () => { timerSeq += 1; return timerSeq; },
    clearInterval: () => {},
    ...overrides,
    fetch: (url, opts) => {
      fetchCalls.push(url);
      return fetchImpl(url, opts);
    },
  };
  context.globalThis = context;
  context.window = context;
  context.devicePixelRatio = 1;
  context.addEventListener = () => {};
  vm.createContext(context);

  const html = fs.readFileSync(HTML, 'utf8');
  const match = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].find(([, body]) => body.includes("function captureAndRecognize("));
  if (!match) throw new Error('frontend/index.html 没有脚本');
  const hook = `
    globalThis.__t = {
      capture: captureAndRecognize, adoptLivePage, loadBookVideo,
      applyVideo, updateVideoButton, startMediaPolling, stopMediaPolling,
      pollVideoStatus, pickVideoUrl,
      get pageVersion(){ return pageVersion; },
      set pageVersion(v){ pageVersion = v; },
      get currentPageId(){ return currentPageId; },
      set currentPageId(v){ currentPageId = v; },
      set stream(v){ stream = v; },
      get videoState(){ return videoState; },
      set videoState(v){ videoState = v; },
      set videoReason(v){ videoReason = v; },
    };
  `;
  vm.runInContext(match[1] + hook, context);

  return {
    t: context.__t,
    els: {
      get: getEl,
      regen: getEl('regenVideoBtn'),
      label: getEl('regenVideoLabel'),
      video: getEl('videoPlayer'),
      camera: getEl('cameraVideo'),
      playStory: getEl('playStoryBtn'),
    },
    fetchCalls,
    setFetch(fn) { fetchImpl = fn; },
    timers,
  };
}

const tick = () => new Promise(resolve => setImmediate(resolve));

function pageResponse(pageId, story = 'x') {
  return {
    ok: true,
    status: 200,
    json: async () => ({ page_id: pageId, content: { story }, cached: false }),
  };
}

function statusResponse(extra = {}) {
  return {
    ok: true,
    status: 200,
    json: async () => ({ audio_ready: false, video_state: 'idle', ...extra }),
  };
}

function readyForCamera(h) {
  h.t.stream = { getTracks: () => [] };
  h.els.camera.readyState = 4;
  h.els.camera.videoWidth = 120;
  h.els.camera.videoHeight = 90;
}

test('首次识别成功即可生成动画，点击发送 POST（R12）', async () => {
  const h = createHarness();
  readyForCamera(h);
  h.setFetch(async url => {
    if (url === '/api/page') return pageResponse('pA');
    if (url === '/api/status/pA') return statusResponse();
    if (url === '/api/page/pA/video') {
      return { ok: true, status: 200, json: async () => ({ pending: true, state: 'queued' }) };
    }
    return statusResponse();
  });

  await h.t.capture('manual');
  assert.equal(h.t.currentPageId, 'pA');
  assert.equal(h.els.regen.disabled, false, '识别成功后就应允许生成动画');
  assert.equal(h.els.label.textContent, '生成动画');

  await h.els.regen.onclick();
  assert.ok(h.fetchCalls.includes('/api/page/pA/video'), '点击必须真的发 POST');
  assert.equal(h.t.videoState, 'queued');
  assert.equal(h.els.regen.disabled, true, '排队/生成中禁止重复提交');
  h.t.stopMediaPolling();
});

test('旧页响应不能覆盖新页视频（R13）', async () => {
  const h = createHarness();
  h.t.currentPageId = 'pA';
  h.t.pageVersion = 1;
  assert.equal(h.t.applyVideo('/outputs/a.mp4', 1, 'pA'), true);
  const oldSrc = h.els.video.src;

  h.t.currentPageId = 'pB';
  h.t.pageVersion = 2;
  assert.equal(h.t.applyVideo('/outputs/a.mp4', 1, 'pA'), false);
  assert.equal(h.els.video.src, oldSrc, '旧页视频不得写入新页播放器');

  // A→B→A：page_id 又变回 A，但第一次 A 的版本仍必须失效
  h.t.currentPageId = 'pA';
  h.t.pageVersion = 3;
  assert.equal(h.t.applyVideo('/outputs/a-old.mp4', 1, 'pA'), false);
  assert.equal(h.t.applyVideo('/outputs/a-new.mp4', 3, 'pA'), true);
});

test('WAV 降级地址不交给视频播放器（R12）', () => {
  const h = createHarness();
  h.t.currentPageId = 'pA';
  h.t.pageVersion = 1;
  h.els.video.src = '/outputs/old.mp4';
  assert.equal(h.t.applyVideo('/outputs/pA.wav', 1, 'pA'), false);
  assert.equal(h.els.video.src, '/outputs/old.mp4');
});

test('json() 未返回时切页，旧结果不得应用（R13）', async () => {
  const h = createHarness();
  readyForCamera(h);
  let resolveFetch;
  let resolveJson;
  h.setFetch(url => {
    if (url === '/api/page') {
      return new Promise(r => { resolveFetch = r; });
    }
    return statusResponse();
  });

  const p = h.t.capture('manual');
  await tick();
  // 用户已切到新页面（新识别意图）
  h.t.pageVersion += 1;
  h.t.currentPageId = 'pB';
  h.els.regen.disabled = false;
  h.els.label.textContent = '生成动画';

  resolveFetch({
    ok: true, status: 200,
    json: () => new Promise(r => { resolveJson = r; }),
  });
  await tick();
  resolveJson({ page_id: 'pA', content: { story: '旧页' }, cached: false });
  await p;

  assert.equal(h.t.currentPageId, 'pB', '旧 A 的结果不能把当前页改回去');
  assert.equal(h.els.label.textContent, '生成动画');
  assert.equal(h.els.regen.disabled, false);
});

test('多次识别乱序返回：最后发起的有效识别获胜（R13）', async () => {
  const h = createHarness();
  readyForCamera(h);
  const pending = [];
  h.setFetch(url => {
    if (url === '/api/page') return new Promise(r => pending.push(r));
    return statusResponse();
  });

  const p1 = h.t.capture('manual');
  await tick();
  const p2 = h.t.capture('manual');
  await tick();

  pending[1](pageResponse('pB', '第二页'));
  await p2;
  pending[0](pageResponse('pA', '第一页'));
  await p1;

  assert.equal(h.t.currentPageId, 'pB', '后发起的识别必须获胜');
  h.t.stopMediaPolling();
});

test('失败的旧请求不覆盖新页按钮（R13）', async () => {
  const h = createHarness();
  readyForCamera(h);
  let rejectFetch;
  h.setFetch(url => {
    if (url === '/api/page') {
      return new Promise((resolve, reject) => { rejectFetch = reject; });
    }
    return statusResponse();
  });

  const p = h.t.capture('manual');
  await tick();
  h.t.pageVersion += 1;
  h.t.currentPageId = 'pB';
  h.els.regen.disabled = false;
  h.els.label.textContent = '生成动画';

  rejectFetch(new Error('network down'));
  await p;

  assert.equal(h.t.currentPageId, 'pB');
  assert.equal(h.els.regen.disabled, false, '旧请求失败不能禁用新页按钮');
  assert.equal(h.els.label.textContent, '生成动画');
});

test('unsupported 终态禁用按钮并保留原因（R12）', () => {
  const h = createHarness();
  h.t.currentPageId = 'pA';
  h.t.pageVersion = 1;
  h.t.videoState = 'unsupported';
  h.t.videoReason = '页图分辨率不足';
  h.t.updateVideoButton('pA');
  assert.equal(h.els.regen.disabled, true);
  assert.equal(h.els.label.textContent, '动画暂不可用');
  assert.equal(h.els.regen.title, '页图分辨率不足');
});

test('服务器本地磁盘路径永远不进 video.src（F07）', async () => {
  const h = createHarness();
  h.t.currentPageId = 'pA';
  h.t.pageVersion = 1;
  assert.equal(h.t.pickVideoUrl({ video_path: 'C:\\out\\pA_video.mp4' }), '');
  assert.equal(h.t.pickVideoUrl({ video_path: '/Users/x/pA_video.mp4' }), '');
  assert.equal(h.t.pickVideoUrl({
    video_path: 'C:\\out\\pA_video.mp4', url: '/outputs/pA_video.mp4',
  }), '/outputs/pA_video.mp4');

  h.setFetch(async url => {
    if (url === '/api/page/pA/video') {
      return { ok: true, status: 200, json: async () => ({
        video_path: 'C:\\out\\pA_video.mp4',
        url: '/outputs/pA_video.mp4',
      }) };
    }
    return statusResponse();
  });
  await h.els.regen.onclick();
  assert.equal(h.els.video.src, '/outputs/pA_video.mp4');
  assert.ok(!String(h.els.video.src).includes('C:'));
});

test('轮询 ready 后恢复按钮（F08）', async () => {
  const h = createHarness();
  h.t.currentPageId = 'pA';
  h.t.pageVersion = 1;
  h.t.videoState = 'running';
  h.t.updateVideoButton('pA');
  assert.equal(h.els.regen.disabled, true);

  h.setFetch(async () => statusResponse({
    video_state: 'ready', video_path: '/outputs/pA_video.mp4',
  }));
  h.t.startMediaPolling(1, 'pA');
  await tick();
  await tick();

  assert.equal(h.t.videoState, 'ready');
  assert.equal(h.els.regen.disabled, false, 'ready 后按钮必须可用');
  assert.equal(h.els.label.textContent, '重新生成动画');
  assert.equal(h.els.video.src, '/outputs/pA_video.mp4');
  h.t.stopMediaPolling();
});

function micHarness(getUserMedia) {
  class Recorder {
    state = 'inactive';
    mimeType = 'audio/mp4';
    start() { this.state = 'recording'; }
    stop() {
      this.state = 'inactive';
      queueMicrotask(() => {
        this.ondataavailable({ data: new Blob(['voice'], { type: this.mimeType }) });
        this.onstop();
      });
    }
  }
  return createHarness({
    Blob, FormData, MediaRecorder: Recorder, navigator: { mediaDevices: { getUserMedia } },
  });
}

test('书页和整书录音各自在停止时释放麦克风，上传本轮录音', async () => {
  const tracks = [];
  const h = micHarness(async () => {
    const track = { stopped: false, stop() { this.stopped = true; } };
    tracks.push(track);
    return { getTracks: () => [track] };
  });
  const received = [];
  h.setFetch(async (url, opts) => {
    if (url === '/api/qa' || url === '/api/videos/book1/interact') {
      const audio = opts.body.get('audio');
      received.push([url, audio.name, await audio.text()]);
    }
    return statusResponse();
  });
  h.t.currentPageId = 'pA';
  for (const book of [false, true]) {
    if (book) h.t.loadBookVideo({ video_id: 'book1', video_url: '/outputs/book.mp4' });
    const mic = h.els.get('micBtn');
    await mic.onclick();
    assert.equal(mic.classList.contains('recording'), true);
    await mic.onclick();
    await tick();
    assert.equal(tracks.at(-1).stopped, true);
    assert.equal(mic.classList.contains('recording'), false);
  }
  assert.equal(tracks.length, 2);
  assert.deepEqual(received, [
    ['/api/qa', 'q.m4a', 'voice'], ['/api/videos/book1/interact', 'q.m4a', 'voice'],
  ]);
});

test('麦克风授权返回之前或录音途中换页，不把旧语音发给新页', async () => {
  for (const pending of [true, false]) {
    let grant;
    const track = { stopped: false, stop() { this.stopped = true; } };
    const h = micHarness(() => new Promise(resolve => {
      grant = () => resolve({ getTracks: () => [track] });
    }));
    h.t.currentPageId = 'pA';
    const mic = h.els.get('micBtn');
    const start = mic.onclick();
    if (!pending) { grant(); await start; }
    h.t.adoptLivePage({ page_id: 'pB', state: 'S2' });
    if (pending) grant();
    await start;
    await tick();
    assert.equal(track.stopped, true);
    assert.equal(mic.classList.contains('recording'), false);
    assert.equal(h.fetchCalls.includes('/api/qa'), false);
  }
});
