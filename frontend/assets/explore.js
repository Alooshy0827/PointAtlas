"use strict";

(() => {
  const IMAGE_MIMES = ["image/jpeg", "image/png", "image/webp"];
  const MOOD_META = {
    ready:   {pose: "/assets/kanshan-line-front.png",   status: "北极狐探索伙伴 · 等你指一指"},
    loading: {pose: "/assets/kanshan-line-side.png",    status: "正在摆好图片…"},
    looking: {pose: "/assets/kanshan-line-profile.png", status: "凑近细看中 · 正在查知乎"},
    story:   {pose: "/assets/kanshan-line-front.png",   status: "找到一段知乎亲历故事"},
    science: {pose: "/assets/kanshan-line-front.png",   status: "找到一条知乎科普发现"},
    curious: {pose: "/assets/kanshan-line-side.png",    status: "歪头想一想 · 可以换个点或改名称"},
    stopped: {pose: "/assets/kanshan-line-front.png",   status: "歇一下 · 随时可以再指"},
    error:   {pose: "/assets/kanshan-line-side.png",    status: "暂时没连上，再试一次吧"}
  };
  const GREETINGS = [
    "点一下画面，我立刻飞过去看！",
    "按住我可以带我到别处哦～",
    "换一张你拍的照片也行！",
    "好奇的话，点好还能继续追问我～"
  ];

  const MEMORY_STORAGE_KEY = "pointatlas.companion.memory.v1";
  const ASR_TARGET_RATE = 16000;
  const ASR_MAX_MS = 15000;

  function encodeWav16k(chunks, inputSampleRate) {
    let total = 0;
    for (const chunk of chunks) total += chunk.length;
    const merged = new Float32Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      merged.set(chunk, offset);
      offset += chunk.length;
    }
    const rate = inputSampleRate > 0 ? inputSampleRate : ASR_TARGET_RATE;
    const ratio = rate / ASR_TARGET_RATE;
    const outLength = Math.max(1, Math.round(merged.length / ratio));
    const pcm = new Int16Array(outLength);
    for (let i = 0; i < outLength; i++) {
      const pos = i * ratio;
      const idx = Math.floor(pos);
      const frac = pos - idx;
      const a = merged[Math.min(idx, merged.length - 1)] || 0;
      const b = merged[Math.min(idx + 1, merged.length - 1)] || a;
      const sample = Math.max(-1, Math.min(1, a + (b - a) * frac));
      pcm[i] = sample < 0 ? Math.round(sample * 0x8000) : Math.round(sample * 0x7fff);
    }
    const buffer = new ArrayBuffer(44 + pcm.length * 2);
    const view = new DataView(buffer);
    const writeStr = (off, str) => {
      for (let i = 0; i < str.length; i++) view.setUint8(off + i, str.charCodeAt(i));
    };
    writeStr(0, "RIFF");
    view.setUint32(4, 36 + pcm.length * 2, true);
    writeStr(8, "WAVE");
    writeStr(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, ASR_TARGET_RATE, true);
    view.setUint32(28, ASR_TARGET_RATE * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeStr(36, "data");
    view.setUint32(40, pcm.length * 2, true);
    for (let i = 0; i < pcm.length; i++) view.setInt16(44 + i * 2, pcm[i], true);
    return new Blob([buffer], {type: "audio/wav"});
  }

  function imageArea(box, imageWidth, imageHeight) {
    if (!(box.width > 0 && box.height > 0 && imageWidth > 0 && imageHeight > 0)) return null;
    const scale = Math.min(box.width / imageWidth, box.height / imageHeight);
    const width = imageWidth * scale;
    const height = imageHeight * scale;
    return {left: box.left + (box.width - width) / 2, top: box.top + (box.height - height) / 2, width, height};
  }

  function imagePoint(area, clientX, clientY) {
    if (!area) return null;
    const x = (clientX - area.left) / area.width;
    const y = (clientY - area.top) / area.height;
    return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? {x, y} : null;
  }

  function safeSourceUrl(value) {
    try {
      const url = new URL(value);
      if (url.protocol !== "https:" || url.username || url.password || url.port) return "";
      if (url.hostname === "zhihu.com" || url.hostname.endsWith(".zhihu.com")) return url.href;
    } catch {}
    return "";
  }

  function imageError(file) {
    if (!file || !IMAGE_MIMES.includes(file.type)) return "请选择 JPG、PNG 或 WebP 格式的图片。";
    if (!file.size || file.size > 8 * 1024 * 1024) return "请选择 8 MB 以内的非空图片。";
    return "";
  }

  // An image replacement and each point, question or stop invalidate earlier work.
  function makeClock() {
    let version = 0;
    let selection = 0;
    const snapshot = () => ({version, selection});
    return {
      image() { version++; selection = 0; return snapshot(); },
      point() { selection++; return snapshot(); },
      current(stamp) { return stamp.version === version && stamp.selection === selection; },
      snapshot
    };
  }

  function validRegion(region) {
    if (!Array.isArray(region) || region.length !== 4) return null;
    const [x, y, w, h] = region.map(Number);
    if (![x, y, w, h].every(Number.isFinite)) return null;
    if (w <= 0.01 || h <= 0.01 || w * h >= 0.65) return null;
    if (x < 0 || y < 0 || x >= 1 || y >= 1) return null;
    return [x, y, Math.min(w, 1 - x), Math.min(h, 1 - y)];
  }

  // Only dispatch complete frames. Keep the tail for the next decoded byte chunk.
  function parseSseEvents(buffer) {
    const events = [];
    const frames = buffer.split(/(?:\r\n|\r(?!\n)|\n){2}/);
    const remainder = frames.pop();
    for (const frame of frames) {
      let event = "message";
      const data = [];
      for (const line of frame.split(/\r\n|\r|\n/)) {
        const field = /^(event|data): ?(.*)$/.exec(line);
        if (field?.[1] === "event") event = field[2];
        if (field?.[1] === "data") data.push(field[2]);
      }
      if (data.length) events.push({event, data: JSON.parse(data.join("\n"))});
    }
    return {events, remainder};
  }

  function requestError(status, detail) {
    const error = new Error(typeof detail === "string" ? detail : "暂时没能连上探索服务，请再试一次。");
    error.status = status;
    return error;
  }

  async function readPointStream(reader, isCurrent, progress) {
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      while (isCurrent()) {
        const {done, value} = await reader.read();
        if (!isCurrent()) return;
        buffer += decoder.decode(value, {stream: !done});
        const {events, remainder} = parseSseEvents(buffer);
        buffer = remainder;
        for (const {event, data} of events) {
          if (!isCurrent()) return;
          if (event === "result") return data;
          if (event === "error") throw requestError(data.status, data.detail);
          progress(event, data);
        }
        if (done) throw new TypeError("探索连接提前结束了。");
      }
    } finally {
      // A terminal frame is enough, even if a proxy keeps the connection open.
      Promise.resolve(reader.cancel?.()).catch(() => {});
      reader.releaseLock?.();
    }
  }

  function wrapNoteText(ctx, text, width, limit = Infinity) {
    const lines = [];
    let line = "";
    for (const char of text.trim()) {
      if (char === "\n" || (line && ctx.measureText(line + char).width > width)) {
        lines.push(line);
        if (lines.length === limit) {
          while (line && ctx.measureText(line + "…").width > width) line = Array.from(line).slice(0, -1).join("");
          lines[lines.length - 1] = line + "…";
          return lines;
        }
        line = "";
      }
      if (char !== "\n") line += char;
    }
    if (line) lines.push(line);
    return lines;
  }

  // 手绘纸感手记：纸底、白纸、细黑描边、双色顶条、编号图钉。
  function downloadNotes(subject, seal, notes) {
    const canvas = document.createElement("canvas");
    const link = document.createElement("a");
    const ctx = typeof canvas.getContext === "function" && canvas.getContext("2d");
    if (!ctx || typeof canvas.toDataURL !== "function" || typeof link.click !== "function" || !("download" in link)) {
      return "这个浏览器暂不支持保存 PNG 手记，可以截屏留念。";
    }
    const padding = 44;
    const width = 820;
    const contentWidth = width - 2 * padding;
    const matPad = 14;
    const photoHeight = Math.min(410, Math.max(200, contentWidth * subject.naturalHeight / subject.naturalWidth));
    const photo = imageArea({left: padding + matPad, top: 112 + matPad,
      width: contentWidth - 2 * matPad, height: photoHeight - 2 * matPad},
      subject.naturalWidth, subject.naturalHeight);
    if (!photo) return "图片还在准备中，稍后再保存手记吧。";

    const rows = [];
    const dividers = [];
    let y = 112 + photoHeight + 44;
    function addLines(text, font, lineHeight, color, limit) {
      ctx.font = font;
      for (const line of wrapNoteText(ctx, text, contentWidth, limit)) {
        rows.push({line, font, y, color});
        y += lineHeight;
      }
    }
    for (const [index, note] of notes.entries()) {
      if (index > 0) {
        dividers.push(y - 16);
        y += 10;
      }
      addLines((index + 1) + ". " + note.detail, "bold 23px sans-serif", 32,
        note.mode === "story" ? "#b15d4c" : "#6f7fa8");
      addLines(note.text, "19px sans-serif", 28, "#3c3a35", 3);
      const credit = [note.author, note.title && "《" + note.title + "》"].filter(Boolean).join(" · ");
      if (credit) addLines("知乎 · " + credit, "16px sans-serif", 24, "#5d7350");
      y += 22;
    }
    const totalHeight = Math.ceil(y + padding + 20);
    canvas.setAttribute("width", String(width));
    canvas.setAttribute("height", String(totalHeight));
    // 纸底与白纸（细黑描边用四条细线拼出）
    ctx.fillStyle = "#e9e7e1";
    ctx.fillRect(0, 0, width, totalHeight);
    ctx.fillStyle = "#1c1b19";
    ctx.fillRect(18, 18, width - 36, totalHeight - 36);
    ctx.fillStyle = "#fffdf7";
    ctx.fillRect(19, 19, width - 38, totalHeight - 38);
    // 顶部双色条：灰蓝 + 砖红
    const ribbon = Math.round((width - 38) * 0.72);
    ctx.fillStyle = "#6f7fa8";
    ctx.fillRect(19, 19, ribbon, 6);
    ctx.fillStyle = "#b15d4c";
    ctx.fillRect(19 + ribbon, 19, width - 38 - ribbon, 6);
    // 标题与刘看山印章
    ctx.fillStyle = "#1c1b19";
    ctx.font = "30px KuaiLe, sans-serif";
    ctx.fillText("指间万象 · 我的发现手记", padding, 66);
    ctx.fillStyle = "#6f6b62";
    ctx.font = "15px sans-serif";
    ctx.fillText("刘看山的自然发现手记 · 每一条发现都有知乎真实出处", padding, 92);
    if (seal.complete !== false && seal.naturalWidth > 0 && seal.naturalHeight > 0) {
      const stamp = imageArea({left: width - padding - 68, top: 30, width: 68, height: 70},
        seal.naturalWidth, seal.naturalHeight);
      ctx.drawImage(seal, stamp.left, stamp.top, stamp.width, stamp.height);
    }
    // 浅纸衬底 + 细黑描边的照片
    ctx.fillStyle = "#f7f5ef";
    ctx.fillRect(padding, 112, contentWidth, photoHeight);
    ctx.fillStyle = "#1c1b19";
    ctx.fillRect(photo.left - 5, photo.top - 5, photo.width + 10, 1);
    ctx.fillRect(photo.left - 5, photo.top + photo.height + 4, photo.width + 10, 1);
    ctx.fillRect(photo.left - 5, photo.top - 5, 1, photo.height + 10);
    ctx.fillRect(photo.left + photo.width + 4, photo.top - 5, 1, photo.height + 10);
    ctx.fillStyle = "#fffdf7";
    ctx.fillRect(photo.left - 4, photo.top - 4, photo.width + 8, photo.height + 8);
    ctx.drawImage(subject, photo.left, photo.top, photo.width, photo.height);
    // 编号图钉：彩色环 + 白纸芯 + 墨色数字
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = "bold 16px sans-serif";
    for (const [index, note] of notes.entries()) {
      const x = photo.left + note.x * photo.width;
      const py = photo.top + note.y * photo.height;
      ctx.fillStyle = note.mode === "story" ? "#b15d4c" : "#6f7fa8";
      ctx.beginPath();
      ctx.arc(x, py, 14, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#fffdf7";
      ctx.beginPath();
      ctx.arc(x, py, 11, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#1c1b19";
      ctx.fillText(String(index + 1), x, py);
    }
    // 分隔线与手记正文
    ctx.fillStyle = "#e9e7e1";
    for (const dy of dividers) ctx.fillRect(padding, dy, contentWidth, 1);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    for (const row of rows) {
      ctx.fillStyle = row.color;
      ctx.font = row.font;
      ctx.fillText(row.line, padding, row.y);
    }
    ctx.fillStyle = "#e9e7e1";
    ctx.fillRect(padding, totalHeight - 52, contentWidth, 1);
    ctx.fillStyle = "#8c877c";
    ctx.font = "14px sans-serif";
    ctx.fillText("由「指间万象 · PointAtlas」本地生成 · 知乎黑客松 S3", padding, totalHeight - 30);
    const png = canvas.toDataURL("image/png");
    if (!png.startsWith("data:image/png")) return "这次没能生成 PNG 手记，可以再试一次。";
    link.setAttribute("href", png);
    link.setAttribute("download", "指间万象-我的发现手记.png");
    link.click();
    return "";
  }

  function start() {
    const el = id => document.getElementById(id);
    const clock = makeClock();
    const call = el("call");
    const subject = el("subject");
    const emptyEl = el("empty");
    const surface = el("surface");
    const marker = el("marker");
    const regionBox = el("region-box");
    const regionTag = el("region-tag");
    const pins = el("photo-pins");
    const saveNote = el("save-note");
    const qaThread = el("qa-thread");
    const stage = el("stage");
    const photo = el("photo");
    const cam = el("cam");
    const guide = el("guide");
    const drawerHandle = el("drawer-handle");
    const avatar = el("avatar");
    const kanshanBody = el("kanshan-body");
    const whisperEl = el("kanshan-whisper");
    const floatToggle = el("float-toggle");
    const retry = el("retry");
    const stop = el("stop");
    const question = el("question");
    const speechButton = el("read-aloud");
    const uploadError = el("upload-error");
    const island = el("island");
    const peekText = el("peek-text");
    const peekMore = el("peek-more");
    const note = el("note");
    const hintEl = el("stage-hint");
    const canUseCustomVoice = speechButton.getAttribute("data-remote-tts") === "true"
      && typeof window.Audio === "function" && typeof AbortController === "function";
    const cameraApi = typeof navigator !== "undefined" && navigator.mediaDevices
      && typeof navigator.mediaDevices.getUserMedia === "function" ? navigator.mediaDevices : null;
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const micButton = el("mic");
    const typingToggle = el("typing-toggle");
    const canRecordAsr = micButton.getAttribute("data-remote-asr") === "true"
      && !!cameraApi && typeof AudioCtx === "function";
    const memoryToggle = el("memory-toggle");
    const memoryPanel = el("memory-panel");
    const memoryNavBtn = el("btn-memory");
    const speechApi = window.SpeechRecognition || window.webkitSpeechRecognition || null;
    // 计时器在受限环境里可能不存在，统一走这两个入口。
    const later = (fn, ms) => typeof setTimeout === "function" ? setTimeout(fn, ms) : 0;
    const cancelLater = id => { if (id && typeof clearTimeout === "function") clearTimeout(id); };

    let tokenPromise;
    let imageController;
    let pointController;
    let currentFile = null;
    let previewUrl = "";
    let ready = false;
    let point = null;
    let keyboardPoint = null;
    let currentRegion = null;
    let frameBase = null;   // 画面未上移时在舞台里的位置
    let appliedPan = 0;     // 当前上移了多少像素
    let panDelta = 0;       // 这一轮布局里上移量变了多少（给刘看山跟着挪位用）
    let currentLabel = "";
    let notes = [];
    let nextNoteOrder = 1;
    let noteButtons = [];
    let conversation = [];
    let busy = false;
    let typingOpen = false;
    let speakEnabled = canUseCustomVoice;
    let speechNeedsGesture = false;
    let playbackContext = null;
    let remoteSpeech = null;
    let responseText = "";
    let responseGuide = "";
    let responseSelection = null;
    let recording = false;
    let recorder = null;
    let recordTimer = 0;
    let micAttempt = 0;
    let openingMic = false;
    let asrController = null;
    let transcribing = false;
    let pendingVoiceAsk = null;
    let memoryOpen = false;
    let memoryState = null;
    let memoryWelcome = "";
    let memoryEpoch = 0;
    let zoomed = false;
    let retryAction = null;
    let editingName = false;
    let missingName = false;
    let correctedName = "";
    let currentMood = "ready";
    let whisperTimer = null;
    let hopTimer = null;
    let greetIndex = 0;
    let followEnabled = true;

    // ── 通话式背景层：实时摄像头 / 冻结帧 / 静态图 ───────────────
    let mode = "still";          // still | camera
    let frozen = false;          // camera 模式下当前帧已冻结
    let frameFromCamera = false; // 后端当前这张图是不是摄像头抓的
    let stream = null;
    let facing = "environment";
    let capturing = false;
    let cameraAttempt = 0;
    let cameraFailed = false;  // 摄像头没打开：没有画面时显示空状态

    // ── 灵动岛与提示 ───────────────────────────────────────────
    // intro 首屏标题 · idle 只剩状态与控制 · busy 进度卡 · bubble 小气泡 · sheet 讲稿纸
    let islandState = "intro";
    let heroSeen = false; // 首屏大标题只在第一次点选前出现
    let bubbleTimer = 0;
    let talking = 0;
    let narrating = false;
    let talkingSpans = [];
    let toastTimer = 0;

    // ── 刘看山的位置：停靠在岛右端，点选后跑到点击处 ────────────
    let mascotAway = false;
    let mascotPinned = false; // 用户亲手拖过，先停在外面
    let mascotPos = null;
    let mascotTarget = null;  // 点击处的屏幕坐标
    let moveTimer = 0;
    let homeTimer = 0;

    function toast(text, duration = 3200) {
      cancelLater(toastTimer);
      toastTimer = 0;
      uploadError.textContent = text || "";
      uploadError.hidden = !text;
      if (text) toastTimer = later(() => toast(""), duration);
    }

    // 提示行只在需要你动手时出现（冻结、重试、键盘点选、放大），平时不占岛面。
    const ACTIONABLE = /回到实时|重试|回车|放大/;
    function syncNote() {
      note.hidden = busy || !ACTIONABLE.test(hintEl.textContent || "");
    }

    function setHint(text) {
      hintEl.textContent = text;
      syncNote();
    }

    // ── 刘看山小窗 ─────────────────────────────────────────────
    function setWhisper(text, duration = 3000) {
      if (whisperTimer && typeof clearTimeout === "function") clearTimeout(whisperTimer);
      whisperTimer = null;
      if (!text) {
        whisperEl.textContent = "";
        avatar.setAttribute("data-whisper-open", "false");
        return;
      }
      whisperEl.textContent = text;
      avatar.setAttribute("data-whisper-open", "true");
      if (duration > 0 && typeof setTimeout === "function") {
        whisperTimer = setTimeout(() => {
          avatar.setAttribute("data-whisper-open", "false");
        }, duration);
      }
    }

    function triggerHop() {
      if (hopTimer && typeof clearTimeout === "function") clearTimeout(hopTimer);
      avatar.setAttribute("data-hop", "true");
      play3d("hop");
      if (typeof setTimeout === "function") {
        hopTimer = setTimeout(() => avatar.setAttribute("data-hop", "false"), 420);
      }
    }

    function renderFloatToggle() {
      floatToggle.setAttribute("aria-pressed", String(followEnabled));
      floatToggle.textContent = followEnabled ? "飘动" : "安静";
      floatToggle.title = followEnabled ? "刘看山正在随你飘动，点击可改为安静停靠" : "点击让刘看山恢复飘动";
      avatar.setAttribute("data-float", String(followEnabled));
    }

    floatToggle.addEventListener("click", () => {
      followEnabled = !followEnabled;
      renderFloatToggle();
      triggerHop();
      setWhisper(followEnabled ? "我又可以到处飘啦！" : "好，我安安静静陪着你～", 2400);
    });

    // ── 刘看山：停靠在岛右端，点选后跑到点击处 ───────────────────
    function mascotSize() {
      return avatar.offsetWidth || 92;
    }

    // 停靠位：岛的右上角，脚踩在岛的边线上。
    function homeSpot() {
      const box = island.getBoundingClientRect();
      const size = mascotSize();
      return {x: box.left + box.width - size - 10, y: box.top - size + 16};
    }

    function placeMascot(x, y) {
      mascotPos = {x, y};
      avatar.style.transform = "translate(" + Math.round(x) + "px, " + Math.round(y) + "px)";
    }

    function parkMascot() {
      if (mascotAway) return;
      const spot = homeSpot();
      placeMascot(spot.x, spot.y);
    }

    function runTo(x, y, facing) {
      const from = mascotPos || homeSpot();
      const size = mascotSize();
      const rightward = x + size / 2 >= from.x + size / 2;
      avatar.setAttribute("data-facing", facing || (rightward ? "right" : "left"));
      avatar.setAttribute("data-moving", "true");
      placeMascot(x, y);
      cancelLater(moveTimer);
      const far = Math.hypot(x - from.x, y - from.y);
      moveTimer = later(() => {
        avatar.setAttribute("data-moving", "false");
        // 跑到点击处站定：抬手指向圈出来的那一块
        if (mascotAway && mascotTarget) play3d(pointShot());
      }, Math.min(900, Math.max(280, far * 0.9)));
    }

    // 跑到点击处：站在点的左边、脚边；左边放不下就站右边；被岛挡住时让到岛的外侧或上沿。
    function standSpot(clientX, clientY) {
      const size = mascotSize();
      const vw = typeof window !== "undefined" && typeof window.innerWidth === "number" ? window.innerWidth : 1280;
      const vh = typeof window !== "undefined" && typeof window.innerHeight === "number" ? window.innerHeight : 800;
      const box = island.getBoundingClientRect();
      const left = box.left - 8;
      const right = box.left + box.width + 8;
      const top = box.top - 8;
      let x = clientX - size - 24;
      if (x < 8) x = clientX + 24;
      let y = clientY - size + 20;
      x = Math.max(8, Math.min(vw - size - 8, x));
      y = Math.max(64, Math.min(vh - size - 8, y));
      if (x + size > left && x < right && y + size > top) {
        if (right + size <= vw - 8) x = right + 4;
        else if (left - size >= 8) x = left - size - 4;
        else y = Math.max(64, top - size - 4);
      }
      return {x, y};
    }

    function mascotGoTo(clientX, clientY) {
      if (typeof clientX !== "number" || typeof clientY !== "number") return;
      cancelLater(homeTimer);
      homeTimer = 0;
      mascotTarget = {x: clientX, y: clientY};
      mascotAway = true;
      mascotPinned = false;
      avatar.setAttribute("data-away", "true");
      const spot = standSpot(clientX, clientY);
      runTo(spot.x, spot.y);
    }

    // 岛的尺寸变了（展开成讲稿纸、收成气泡）：停靠位跟着走，在外面讲的要给它让位。
    function relocateMascot() {
      if (!mascotAway) {
        parkMascot();
        return;
      }
      if (mascotPinned || !mascotTarget) return;
      const spot = standSpot(mascotTarget.x, mascotTarget.y);
      if (!mascotPos || spot.x !== mascotPos.x || spot.y !== mascotPos.y) runTo(spot.x, spot.y);
    }

    // 讲完或回到实时：跑回岛里。
    function mascotHome() {
      cancelLater(homeTimer);
      homeTimer = 0;
      mascotTarget = null;
      if (!mascotAway && !mascotPinned) {
        parkMascot();
        return;
      }
      mascotAway = false;
      mascotPinned = false;
      avatar.setAttribute("data-away", "false");
      const spot = homeSpot();
      runTo(spot.x, spot.y);
    }

    function scheduleHome(delay = 2400) {
      cancelLater(homeTimer);
      homeTimer = later(mascotHome, delay);
    }

    function pointToClient(position) {
      if (!position) return null;
      const area = isLive() ? imageArea(cam.getBoundingClientRect(), cam.videoWidth, cam.videoHeight) : actualArea();
      if (!area) return null;
      return {x: area.left + position.x * area.width, y: area.top + position.y * area.height};
    }

    // 小窗：可拖到任意位置；点一下打招呼；拖动后紧跟的那次点击不算。
    function initFloating() {
      let drag = null;
      let suppressUntil = 0;
      kanshanBody.addEventListener("pointerdown", event => {
        if (event.button && event.button !== 0) return;
        const rect = avatar.getBoundingClientRect();
        drag = {x: event.clientX, y: event.clientY, left: rect.left, top: rect.top, moved: false};
      });
      window.addEventListener("pointermove", event => {
        if (!drag) return;
        const dx = event.clientX - drag.x;
        const dy = event.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx, dy) <= 6) return;
        if (!drag.moved) {
          drag.moved = true;
          avatar.setAttribute("data-dragging", "true");
          setWhisper("起飞啦～", 0);
        }
        const rect = avatar.getBoundingClientRect();
        const maxX = typeof window.innerWidth === "number" ? window.innerWidth - rect.width - 8 : Infinity;
        const maxY = typeof window.innerHeight === "number" ? window.innerHeight - rect.height - 8 : Infinity;
        const x = Math.max(8, Math.min(maxX, drag.left + dx));
        const y = Math.max(8, Math.min(maxY, drag.top + dy));
        if (Math.abs(dx) > 2) avatar.setAttribute("data-facing", dx < 0 ? "left" : "right");
        avatar.setAttribute("data-away", "true");
        mascotAway = true;
        placeMascot(x, y);
      });
      const finishDrag = () => {
        if (!drag) return;
        const moved = drag.moved;
        drag = null;
        avatar.setAttribute("data-dragging", "false");
        if (moved) {
          suppressUntil = Date.now() + 400;
          mascotPinned = true;
          setWhisper("我就飘在这儿陪你～", 2200);
        }
      };
      window.addEventListener("pointerup", finishDrag);
      window.addEventListener("pointercancel", finishDrag);

      kanshanBody.addEventListener("click", () => {
        if (Date.now() < suppressUntil) return;
        triggerHop();
        play3d(busy ? "scratch" : "wave");
        if (busy) {
          setWhisper("别急，我正在翻知乎找线索～", 2200);
        } else if (currentMood === "story" || currentMood === "science") {
          setWhisper("点下面可以展开知乎原文哦！", 2600);
        } else {
          const line = GREETINGS[greetIndex % GREETINGS.length];
          greetIndex++;
          setWhisper(line, 2600);
        }
      });
    }

    // ── 刘看山 3D ─────────────────────────────────────────────
    // 状态跟着正式页走：八种情绪、讲述、忙碌、跑动、拖拽、朝向；没有 WebGL 就保留线稿。
    let mascot3d = null;
    let quietFor = 0;

    function play3d(name) {
      if (mascot3d) mascot3d.play(name);
    }

    // 指向圈选处的那只手：站在点的左边抬右手，站在右边抬左手。
    function pointShot() {
      if (!mascotTarget || !mascotPos) return "point";
      return mascotPos.x + mascotSize() / 2 > mascotTarget.x ? "pointLeft" : "point";
    }

    function readMascot3d() {
      const flag = name => avatar.getAttribute(name) === "true";
      return {
        mood: currentMood,
        speaking: flag("data-speaking"),
        busy: flag("data-busy"),
        moving: flag("data-moving"),
        away: mascotAway,
        dragging: flag("data-dragging"),
        facing: flag("data-facing") ? "left" : "right",
        asleep: quietFor > 26
      };
    }

    function startMascot3d() {
      const canvas = el("kanshan-3d");
      if (!canvas || typeof window.requestAnimationFrame !== "function" || typeof document.createElement !== "function") return;
      let loading;
      try {
        loading = import("./mascot3d.js");
      } catch {
        return;
      }
      Promise.resolve(loading).then(loaded => {
        const mascot = loaded.createMascot(canvas, {size: Math.round(canvas.clientWidth) || 92});
        if (!mascot) return;
        mascot3d = mascot;
        avatar.setAttribute("data-mascot", "3d");
        let last = typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now();
        let lastSize = 0;
        const frame = now => {
          const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
          last = now;
          const size = Math.round(canvas.clientWidth);
          if (size > 0 && size !== lastSize) { mascot.setSize(size); lastSize = size; }
          // 一直没人理它就打个盹；你一点它、它一动就醒，醒来先伸个懒腰。
          const quiet = currentMood === "ready" && !busy && !remoteSpeech?.playing && !narrating && !mascotAway
            && avatar.getAttribute("data-whisper-open") !== "true";
          quietFor = quiet ? quietFor + dt : 0;
          mascot.setState(readMascot3d());
          mascot.step(dt);
          mascot.render();
          window.requestAnimationFrame(frame);
        };
        window.requestAnimationFrame(frame);
      }).catch(() => {});
    }

    // ── 讲述正文 ───────────────────────────────────────────────
    function showNote(label, heading, body) {
      el("reply-label").textContent = label;
      el("reply-heading").textContent = heading;
      el("reply").textContent = body;
      el("peek-title").textContent = heading;
      el("peek-sub").textContent = label;
      peekText.textContent = body || "";
      stopTalking();
    }

    function stopTalking() {
      cancelLater(talking);
      talking = 0;
      narrating = false;
      for (const span of talkingSpans) span.classList?.remove?.("on");
      talkingSpans = [];
    }

    // 讲述时小窗出框放大，正文逐句高亮；可选朗读由 read() 负责。
    function narrate(text, totalDurationMs = 0) {
      stopTalking();
      if (!text || !text.trim()) return;
      const reply = el("reply");
      const parts = text.match(/[^。！？!?]+[。！？!?]?/g) || [text];
      const spans = parts.map(part => {
        const span = document.createElement("span");
        span.className = "sent";
        span.textContent = part;
        return span;
      });
      reply.replaceChildren();
      for (const span of spans) reply.append(span);
      talkingSpans = spans;
      narrating = true;
      avatar.setAttribute("data-speaking", "true");
      play3d(pointShot());
      const totalChars = Math.max(1, parts.reduce((sum, p) => sum + p.length, 0));
      const baseMs = totalDurationMs > 0 ? totalDurationMs : Math.max(3600, text.length * 165);
      let index = 0;
      const step = () => {
        for (const [i, span] of spans.entries()) span.classList?.toggle?.("on", i === index);
        const weight = parts[index].length / totalChars;
        const hold = Math.max(700, Math.round(baseMs * weight));
        index += 1;
        talking = index < spans.length
          ? later(step, hold)
          : later(() => { stopTalking(); actions(); if (!remoteSpeech) mascotHome(); }, 1000);
      };
      step();
    }

    function setMood(mood) {
      currentMood = mood;
      const info = MOOD_META[mood] || MOOD_META.ready;
      guide.setAttribute("data-mood", mood);
      stage.setAttribute("data-mood", mood);
      avatar.setAttribute("data-mood", mood);
      el("guide-status").textContent = info.status;
      avatar.setAttribute("data-pose", info.pose);
    }

    function renderTrail() {
      const bar = el("trail-bar");
      const list = el("trail-list");
      const caption = el("trail-caption");
      list.replaceChildren();
      pins.replaceChildren();
      noteButtons = [];
      saveNote.disabled = !notes.length;
      if (!notes.length) {
        bar.hidden = true;
        bar.setAttribute("data-empty", "none");
        return;
      }
      bar.hidden = false;
      bar.setAttribute("data-empty", "false");
      caption.textContent = "我在这张图上发现了";
      for (const note of notes) {
        const chip = document.createElement("button");
        const pin = document.createElement("button");
        chip.className = "chip";
        chip.textContent = note.detail;
        const revisit = () => {
          if (isLive()) setMode("camera", true);
          explore({x: note.x, y: note.y}, note.correctedName, {rename: !!note.correctedName});
        };
        for (const button of [pin, chip]) {
          button.setAttribute("type", "button");
          button.setAttribute("data-mode", note.mode);
          button.addEventListener("click", revisit);
        }
        list.append(chip);
        noteButtons.push({pin, chip, note});
      }
      // The trail shows recent visits first. The photo and PNG use discovery order.
      noteButtons.sort((a, b) => a.note.order - b.note.order);
      for (const [index, {pin, note}] of noteButtons.entries()) {
        pin.textContent = String(index + 1);
        pin.setAttribute("aria-label", "回访发现 " + (index + 1) + "，" + note.detail);
        pins.append(pin);
      }
      mark(keyboardPoint || point);
    }

    function rememberNote(data, source) {
      const previous = notes.find(note => note.x === point.x && note.y === point.y);
      const sameName = notes.find(note => note.detail === currentLabel);
      const entry = {detail: currentLabel, correctedName, order: previous?.order ?? sameName?.order ?? nextNoteOrder++,
        mode: data.mode || "science", x: point.x, y: point.y,
        text: responseText, author: source?.author || "", title: source?.title || "", url: source?.url || ""};
      notes = [entry, ...notes.filter(note => note !== previous && note !== sameName)].slice(0, 6);
      renderTrail();
    }

    function clearConversation() {
      conversation = [];
      qaThread.replaceChildren();
      qaThread.hidden = true;
    }

    function setDetail(detail) {
      if (conversation.length && conversation[0].detail !== detail) clearConversation();
      currentLabel = detail;
    }

    function recordTurn(message, author) {
      if (!message && !conversation.at(-1)?.message) conversation.pop();
      conversation.push({detail: currentLabel, message, text: responseText, author});
      conversation = conversation.slice(-4);
      qaThread.replaceChildren();
      qaThread.hidden = conversation.length < 2;
      if (qaThread.hidden) return;
      for (const item of conversation) {
        const row = document.createElement("li");
        if (item.message) {
          const prompt = document.createElement("p");
          prompt.className = "q";
          prompt.textContent = "我问 · " + item.message;
          row.append(prompt);
        }
        const answer = document.createElement("p");
        answer.className = "a";
        answer.textContent = "看山 · " + item.text;
        row.append(answer);
        if (item.author) {
          const credit = document.createElement("small");
          credit.textContent = "知乎作者 · " + item.author;
          row.append(credit);
        }
        qaThread.append(row);
      }
    }

    saveNote.addEventListener("click", () => {
      if (!notes.length) return;
      try {
        toast(downloadNotes(subject, el("kanshan"), noteButtons.map(item => item.note)));
      } catch {
        toast("暂时无法导出手记，可以截屏留念。");
      }
    });

    function hasLocalStorage() {
      try {
        return typeof window.localStorage !== "undefined" && window.localStorage !== null
          && typeof window.localStorage.getItem === "function";
      } catch {
        return false;
      }
    }

    function readStoredMemory() {
      if (!hasLocalStorage()) return null;
      try {
        const raw = window.localStorage.getItem(MEMORY_STORAGE_KEY);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        return parsed && typeof parsed === "object" ? parsed : null;
      } catch {
        return null;
      }
    }

    function writeStoredMemory(mem) {
      if (!hasLocalStorage()) return;
      try {
        if (!mem) {
          window.localStorage.removeItem(MEMORY_STORAGE_KEY);
          return;
        }
        window.localStorage.setItem(MEMORY_STORAGE_KEY, JSON.stringify({
          long_term: Array.isArray(mem.long_term) ? mem.long_term : [],
          persona: mem.persona || {}
        }));
      } catch {}
    }

    function renderMemory(mem) {
      memoryState = mem || memoryState;
      const persona = memoryState?.persona || {};
      const longTerm = Array.isArray(memoryState?.long_term) ? memoryState.long_term : [];
      const title = persona.title || "成长中的看山";
      const totalTurns = Number(persona.total_turns) || 0;
      const ratio = typeof persona.science_ratio === "number" ? persona.science_ratio : 50;
      const stylePref = persona.override_style || "auto";
      const pacePref = persona.override_pace || "auto";

      memoryToggle.textContent = longTerm.length ? (title + " · " + longTerm.length) : title;
      el("persona-title").textContent = title;
      el("memory-stats").textContent = "已互动 " + totalTurns + " 轮 · " + longTerm.length + " 张跨图记忆";
      el("persona-note").textContent = persona.trait_note || "理性知识与温暖故事均衡搭配，会用轻松适中的节奏引导你观察。";
      el("persona-science-bar").style.width = ratio + "%";

      for (const opt of ["auto", "science", "story", "balanced"]) {
        el("pref-style-" + opt).setAttribute("data-active", String(stylePref === opt));
      }
      for (const opt of ["auto", "active", "gentle", "quiet"]) {
        el("pref-pace-" + opt).setAttribute("data-active", String(pacePref === opt));
      }

      const list = el("memory-list");
      list.replaceChildren();
      el("memory-empty").hidden = longTerm.length > 0;
      for (const item of longTerm) {
        const li = document.createElement("li");
        li.textContent = item.summary || "";
        list.append(li);
      }
    }

    async function syncMemoryToServer(payload) {
      const epoch = memoryEpoch;
      try {
        const token = await sessionToken();
        const data = await post("/memory", {body: payload, token});
        if (epoch !== memoryEpoch) return null;
        if (data.memory) {
          renderMemory(data.memory);
          writeStoredMemory(data.memory);
        }
        if (typeof data.welcome === "string") memoryWelcome = data.welcome;
        return data;
      } catch {
        return null;
      }
    }

    async function refreshMemoryAfterSwitch() {
      if (!hasLocalStorage()) return null;
      const epoch = memoryEpoch;
      try {
        const token = await sessionToken();
        const res = await fetch("/api/explore/memory", {
          method: "GET",
          headers: {Authorization: "Bearer " + token},
          cache: "no-store"
        });
        if (!res.ok || epoch !== memoryEpoch) return null;
        const data = await res.json();
        if (epoch !== memoryEpoch) return null;
        if (data.memory) {
          renderMemory(data.memory);
          writeStoredMemory(data.memory);
        }
        if (typeof data.welcome === "string") memoryWelcome = data.welcome;
        return data;
      } catch {
        return null;
      }
    }

    function actions() {
      stop.hidden = !(busy || remoteSpeech || recording);
      retry.hidden = !retryAction;
      surface.disabled = !(ready || isLive());
      question.disabled = !(ready && point) || busy || transcribing;
      el("ask").disabled = question.disabled || !question.value.trim();
      micButton.disabled = canRecordAsr ? (!ready || busy || transcribing) : question.disabled;
      micButton.setAttribute("data-recording", String(recording));
      micButton.setAttribute("data-transcribing", String(transcribing));
      if (canRecordAsr) {
        micButton.setAttribute("aria-pressed", String(recording));
        el("mic-title").textContent = recording
          ? "正在听你说… 说完点一下"
          : transcribing ? "正在听清你说的话…" : "点一下，开口问刘看山";
        el("mic-sub").textContent = recording
          ? "放心慢慢说，说完再点一次发给看山"
          : transcribing ? "马上交给刘看山回答" : "直接说出你的好奇，不用打字";
      }
      el("guide-actions").hidden = el("retake-photo").hidden && el("zoom-detail").hidden && retry.hidden;
      syncTypingForm();
      const isAudible = !!remoteSpeech?.playing;
      guide.setAttribute("data-busy", String(busy || transcribing));
      guide.setAttribute("data-speaking", String(isAudible));
      avatar.setAttribute("data-busy", String(busy || transcribing));
      avatar.setAttribute("data-speaking", String(isAudible || narrating));
      stage.setAttribute("data-busy", String(busy));
      marker.setAttribute("data-busy", String(busy));
      syncNote();
    }

    function syncTypingForm() {
      const form = el("question-form");
      const hasVoice = !micButton.hidden;
      const expanded = !hasVoice || typingOpen || editingName || missingName;
      form.setAttribute("data-collapsed", String(!expanded));
      if (typingToggle) {
        typingToggle.hidden = !hasVoice;
        typingToggle.disabled = question.disabled;
        typingToggle.setAttribute("aria-pressed", String(typingOpen || editingName));
      }
    }

    function setNameInput(active) {
      editingName = active;
      el("question-form").setAttribute("data-editing-name", String(active));
      question.placeholder = active ? "输入你指的物品或部位名称" : "也可以在这里打字追问…";
      el("question-label").textContent = active ? question.placeholder : "关于这个细节，你还想问什么？";
      el("ask").setAttribute("aria-label", active ? "按这个名称探索" : "发送问题");
      el("name-detail").textContent = missingName ? "填写名称" : active ? "取消改名" : "改名称";
      syncTypingForm();
    }

    function clearEvidence() {
      el("options").replaceChildren();
      el("sources").replaceChildren();
      el("source-box").hidden = true;
      el("source-box").open = false;
      responseText = "";
      responseGuide = "";
      responseSelection = null;
      el("guide-nudge").textContent = "";
      el("guide-nudge").hidden = true;
      currentRegion = null;
      currentLabel = "";
      regionBox.hidden = true;
      el("retake-photo").hidden = true;
      el("zoom-detail").hidden = true;
      el("name-detail").hidden = true;
      missingName = false;
      typingOpen = false;
      setNameInput(false);
    }

    const SPEECH_SEGMENT_THRESHOLD = 72;

    function activateSpeechOutput() {
      if (typeof AudioCtx !== "function") return;
      try {
        if (!playbackContext || playbackContext.state === "closed") playbackContext = new AudioCtx();
        if (playbackContext.state !== "running") playbackContext.resume().catch(() => {});
      } catch {
        // Browsers without a usable AudioContext can still use the media element.
      }
    }

    // Keep the gesture synchronous, before fetching an image, answer, or speech.
    function activateOnGesture(event) {
      if (speakEnabled && event.isTrusted) activateSpeechOutput();
    }

    window.addEventListener("click", activateOnGesture, true);
    window.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") activateOnGesture(event);
    }, true);

    function bufferPlayer(context, buffer) {
      let source = null;
      return {
        duration: buffer.duration,
        play() {
          if (context.state !== "running") {
            const error = new Error("Audio context is suspended");
            error.name = "NotAllowedError";
            throw error;
          }
          source = context.createBufferSource();
          source.buffer = buffer;
          source.connect(context.destination);
          source.onended = () => {
            source.disconnect();
            source = null;
            this.onended?.();
          };
          source.start();
        },
        pause() {
          if (!source) return;
          source.onended = null;
          source.stop();
          source.disconnect();
          source = null;
        }
      };
    }

    function discardRemoteSpeech() {
      const active = remoteSpeech;
      if (!active) return;
      remoteSpeech = null;
      active.controller.abort();
      for (const player of active.audios || (active.audio ? [active.audio] : [])) {
        player.onended = player.onerror = null;
        player.pause();
      }
      for (const url of active.urls || (active.url ? [active.url] : [])) {
        if (url) URL.revokeObjectURL(url);
      }
    }

    function silence() {
      discardRemoteSpeech();
      actions();
    }

    function spokenReply() {
      return responseGuide ? (responseText + " " + responseGuide) : responseText;
    }

    async function readWithCustomVoice(text, stamp) {
      const active = {controller: new AbortController(), audio: null, url: "", audios: [], urls: [], playing: false};
      remoteSpeech = active;
      actions();
      el("speech-status").textContent = "正在准备看山的声音…";
      const current = () => remoteSpeech === active && clock.current(stamp);
      const finish = () => {
        if (!current()) return;
        stopTalking();
        discardRemoteSpeech();
        actions();
        mascotHome();
      };
      const fail = (error) => {
        if (!current()) return;
        discardRemoteSpeech();
        actions();
        if (error?.name === "NotAllowedError") {
          speechNeedsGesture = true;
          renderSpeechToggle();
          el("speech-status").textContent = "浏览器拦截了自动发声，点一下「播放朗读」即可重试。";
        } else {
          el("speech-status").textContent = "看山语音暂时不可用，可以先读文字。";
        }
        if (responseText.trim() && !narrating) narrate(responseText);
      };
      const fetchClip = async (token, segIdx) => {
        const body = segIdx === null ? stamp : {...stamp, segment: segIdx};
        const response = await request("/speech", {body, token, signal: active.controller.signal});
        if (!response.ok) throw new Error("custom voice unavailable");
        const total = Number(response.headers?.get?.("x-pointatlas-speech-segments") || 1);
        const chars = Number(response.headers?.get?.("x-pointatlas-speech-chars") || text.length);
        const wav = await response.blob();
        if (!current()) return null;
        const context = playbackContext;
        let audio = null;
        if (context?.state === "running") {
          try {
            const buffer = await context.decodeAudioData(await wav.arrayBuffer());
            audio = bufferPlayer(context, buffer);
          } catch {
            // Let the browser's media decoder try if Web Audio could not decode the clip.
          }
          if (!current()) return null;
        }
        let url = "";
        if (!audio) {
          url = URL.createObjectURL(wav);
          active.urls.push(url);
          audio = new window.Audio(url);
          audio.preload = "auto";
        }
        active.audios.push(audio);
        return {audio, url, total, chars};
      };
      try {
        const token = await sessionToken();
        if (!current()) return;
        const useSegments = text.length > SPEECH_SEGMENT_THRESHOLD;
        const first = await fetchClip(token, useSegments ? 0 : null);
        if (!first || !current()) return;
        const totalSegments = useSegments && Number.isFinite(first.total) && first.total > 1 ? first.total : 1;
        // Prefetch subsequent segments in parallel so transitions are seamless.
        const prefetched = [];
        for (let i = 1; i < totalSegments; i++) {
          prefetched.push(fetchClip(token, i).catch(() => null));
        }
        const playStep = async (clip, idx) => {
          if (!current() || !clip) { finish(); return; }
          active.audio = clip.audio;
          active.url = clip.url;
          clip.audio.onended = () => {
            if (!current()) return;
            if (idx + 1 >= totalSegments) {
              finish();
              return;
            }
            prefetched[idx].then(nextClip => {
              if (!current()) return;
              if (!nextClip) { finish(); return; }
              playStep(nextClip, idx + 1).catch(error => {
                if (error?.name === "NotAllowedError") fail(error);
                else finish();
              });
            }, () => finish());
          };
          clip.audio.onerror = () => (idx === 0 ? fail() : finish());
          await clip.audio.play();
          if (!current()) return;
          if (idx === 0) {
            speechNeedsGesture = false;
            renderSpeechToggle();
            active.playing = true;
            el("speech-status").textContent = "";
            actions();
            if (responseText.trim()) {
              const seg0Ms = Number.isFinite(clip.audio.duration) && clip.audio.duration > 0
                ? clip.audio.duration * 1000 : 0;
              const estTotal = (totalSegments > 1 && seg0Ms > 0 && clip.chars > 0)
                ? seg0Ms * (text.length / clip.chars) : seg0Ms;
              const share = text.length > 0 ? Math.min(1, responseText.length / text.length) : 1;
              narrate(responseText, estTotal > 0 ? Math.round(estTotal * share) : 0);
            }
          }
        };
        await playStep(first, 0);
      } catch (error) {
        fail(error);
      }
    }

    function read(text) {
      if (!speakEnabled || !canUseCustomVoice || !text.trim()) return;
      silence();
      if (responseSelection && clock.current(responseSelection)) {
        readWithCustomVoice(text, responseSelection);
      }
    }

    function renderSpeechToggle() {
      speechButton.disabled = !canUseCustomVoice;
      const playingEnabled = speakEnabled && !speechNeedsGesture;
      speechButton.setAttribute("aria-pressed", String(playingEnabled));
      if (speechNeedsGesture) {
        speechButton.setAttribute("aria-label", "播放朗读");
        speechButton.title = "点击播放当前讲解";
      } else {
        speechButton.setAttribute("aria-label", !canUseCustomVoice ? "仅文字" : speakEnabled ? "关声音" : "开声音");
        speechButton.title = !canUseCustomVoice ? "当前未开启看山定制语音" : speakEnabled ? "关闭自动朗读" : "听刘看山朗读";
      }
    }

    speechButton.addEventListener("click", () => {
      if (!canUseCustomVoice) return;
      speakEnabled = speechNeedsGesture || !speakEnabled;
      speechNeedsGesture = false;
      renderSpeechToggle();
      if (speakEnabled) {
        activateSpeechOutput();
        read(spokenReply());
      } else {
        silence();
      }
    });

    // ── 背景层 ─────────────────────────────────────────────────
    function isLive() {
      return mode === "camera" && !frozen;
    }

    function actualArea() {
      if (isLive()) return null;
      return imageArea(subject.getBoundingClientRect(), subject.naturalWidth, subject.naturalHeight);
    }

    function mark(position) {
      const area = actualArea();
      const parent = photo.getBoundingClientRect();
      pins.hidden = !area;
      for (const {pin, chip, note} of noteButtons) {
        const active = currentLabel ? currentLabel === note.detail : point?.x === note.x && point?.y === note.y;
        pin.setAttribute("data-active", String(active));
        chip.setAttribute("data-active", String(active));
        if (area) {
          pin.style.left = (area.left - parent.left + note.x * area.width) + "px";
          pin.style.top = (area.top - parent.top + note.y * area.height) + "px";
        }
      }
      if (!position || !area) {
        marker.hidden = true;
        regionBox.hidden = true;
        return;
      }
      marker.style.left = (area.left - parent.left + position.x * area.width) + "px";
      marker.style.top = (area.top - parent.top + position.y * area.height) + "px";
      marker.hidden = false;
      if (currentRegion && !keyboardPoint) {
        const [rx, ry, rw, rh] = currentRegion;
        regionBox.style.left = (area.left - parent.left + rx * area.width) + "px";
        regionBox.style.top = (area.top - parent.top + ry * area.height) + "px";
        regionBox.style.width = (rw * area.width) + "px";
        regionBox.style.height = (rh * area.height) + "px";
        regionTag.textContent = currentLabel;
        regionTag.hidden = !currentLabel;
        regionBox.hidden = false;
      } else {
        regionBox.hidden = true;
      }
    }

    function setZoom(position) {
      zoomed = !!position;
      stage.setAttribute("data-zoomed", String(zoomed));
      if (position) subject.style.transformOrigin = (position.x * 100) + "% " + (position.y * 100) + "%";
      subject.style.transform = zoomed ? "scale(2.5)" : "";
      photo.style.overflow = zoomed ? "hidden" : "";
      el("full-view").hidden = !zoomed;
      mark(keyboardPoint || point);
    }

    el("retake-photo").addEventListener("click", () => {
      if (frozen && frameFromCamera && !!stream) {
        el("resume-live").fire?.("click");
        if (typeof el("resume-live").click === "function") el("resume-live").click();
        return;
      }
      const useCamera = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
      const picker = el(useCamera ? "camera" : "upload");
      if (typeof picker.click === "function") picker.click();
    });
    el("zoom-detail").addEventListener("click", () => {
      if (!ready || !point) return;
      setZoom(point);
      el("zoom-detail").hidden = true;
      setHint("画面放大了，再点一次你想看的地方");
      surface.focus();
    });
    el("full-view").addEventListener("click", () => {
      setZoom(null);
      el("zoom-detail").hidden = !missingName;
      setHint("点一下画面里的细节");
      surface.focus();
    });
    el("name-detail").addEventListener("click", () => {
      if (!missingName) {
        question.value = "";
        setNameInput(!editingName);
        actions();
      }
      question.focus();
    });

    // 摄像头与静态图共用一个画框：摄像头铺满（cover），静态图完整显示（contain）。
    // 岛展开后如果会挡住圈选处，就把画面整体上移，刚好让圈选处露在岛上方；收起时回位。
    function layoutFrame() {
      const box = stage.getBoundingClientRect();
      const live = isLive();
      const width = live ? cam.videoWidth : subject.naturalWidth;
      const height = live ? cam.videoHeight : subject.naturalHeight;
      if (!(box.width > 0 && box.height > 0 && width > 0 && height > 0)) return;
      const scale = mode === "camera" ? Math.max(box.width / width, box.height / height) : Math.min(box.width / width, box.height / height);
      frameBase = {top: (box.height - height * scale) / 2, height: height * scale};
      photo.style.width = (width * scale) + "px";
      photo.style.height = (height * scale) + "px";
      photo.style.left = ((box.width - width * scale) / 2) + "px";
      const next = panOffset(box.top);
      panDelta = next - appliedPan;
      appliedPan = next;
      photo.style.top = (frameBase.top - appliedPan) + "px";
    }

    // 圈选框（或点选处）底边到岛顶的距离不足 24px 时，才上移画面；画面底边不会移到岛顶之上。
    function panOffset(stageTop) {
      if (!frameBase) return 0;
      const islandBox = island.getBoundingClientRect();
      if (!(islandBox.height > 0)) return 0;
      let focusBottom = null;
      if (currentRegion) focusBottom = currentRegion[1] + currentRegion[3];
      else if (point) focusBottom = point.y + 0.04;
      if (focusBottom === null) return 0;
      const frameBottom = stageTop + frameBase.top + frameBase.height;
      const need = stageTop + frameBase.top + focusBottom * frameBase.height + 24 - islandBox.top;
      if (!(need > 0)) return 0;
      return Math.max(0, Math.min(need, frameBottom - islandBox.top));
    }

    // 没有摄像头画面、也没选图：显示空状态和快捷入口，镜头打开或选图后立即隐去。
    function syncEmpty() {
      emptyEl.hidden = !(mode === "still" && !currentFile && !stream);
    }

    function showMedia() {
      call.setAttribute("data-mode", mode);
      call.setAttribute("data-frozen", String(frozen));
      photo.setAttribute("data-show", isLive() ? "cam" : "still");
      const flipLabel = cameraApi ? "翻转镜头" : "拍实物";
      el("btn-flip").setAttribute("aria-label", flipLabel);
      el("btn-flip").title = flipLabel;
      // 冻结期间始终给出回到实时画面的入口，别让用户猜怎么恢复镜头。
      const canResume = frozen && frameFromCamera && !!stream;
      el("resume-live").hidden = !canResume;
      el("frozen-badge").hidden = !canResume;
      syncEmpty();
      syncNote();
    }

    function setMode(nextMode, nextFrozen) {
      mode = nextMode;
      frozen = !!nextFrozen;
      showMedia();
      layoutFrame();
      mark(keyboardPoint || point);
    }

    function stopCamera() {
      cameraAttempt++;
      if (!stream) return;
      for (const track of stream.getTracks?.() || []) track.stop?.();
      stream = null;
      cam.srcObject = null;
    }

    function enterLive(explicit) {
      if (!explicit && (busy || point)) {
        toast("摄像头已就绪，点翻转镜头图标可切到实时画面。");
        return;
      }
      collapseIsland();
      mascotHome();
      setMode("camera", false);
      setMood("ready");
      setHint("点一下画面里好奇的东西");
      toast("实时画面 · 点一下好奇的东西");
      actions();
    }

    async function startCamera(switchFacing = false, explicit = true) {
      if (!cameraApi) {
        cameraFailed = true;
        showMedia();
        toast("这个环境不支持实时摄像头，点「拍实物」选一张图吧。");
        return;
      }
      if (stream && !switchFacing) {
        enterLive(explicit);
        return;
      }
      stopCamera();
      const attempt = cameraAttempt;
      let next = null;
      try {
        next = await cameraApi.getUserMedia({video: {facingMode: {ideal: facing}}, audio: false});
        if (attempt !== cameraAttempt) {
          for (const track of next.getTracks?.() || []) track.stop?.();
          return;
        }
        stream = next;
        cam.srcObject = next;
        await cam.play?.();
        if (attempt !== cameraAttempt) return;
        cameraFailed = false;
        enterLive(explicit);
      } catch {
        if (next) for (const track of next.getTracks?.() || []) track.stop?.();
        if (attempt !== cameraAttempt) return;
        stream = null;
        cameraFailed = true;
        if (isLive()) setMode("still", false);
        showMedia();
        toast("摄像头没打开。点相册或拍实物选一张图也可以。");
      }
    }

    // 把当前这一帧抓成 JPEG，作为新的探索图片交给后端。
    async function captureFrame() {
      const width = cam.videoWidth;
      const height = cam.videoHeight;
      if (!(width > 0 && height > 0)) return null;
      const canvas = document.createElement("canvas");
      const scale = Math.min(1, 1600 / Math.max(width, height));
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      const ctx = canvas.getContext?.("2d");
      if (!ctx || typeof canvas.toBlob !== "function") return null;
      ctx.drawImage(cam, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.9));
      if (!blob) return null;
      return typeof File === "function"
        ? new File([blob], "camera.jpg", {type: "image/jpeg"})
        : Object.assign(blob, {name: "camera.jpg"});
    }

    function resumeLive() {
      if (mode !== "camera" || !frozen) return;
      if (!stream) {
        setMode("still", false);
        return;
      }
      setMode("camera", false);
      setHint("点一下画面里好奇的东西");
      actions();
    }

    // 冻结期间在提示里补一句怎么回到镜头。
    function idleHint(base) {
      return frozen && frameFromCamera && stream ? base + " · 点岛里的环形箭头回到实时" : base;
    }

    // 显式回到实时画面：只有这个入口会恢复镜头，收起讲述不再偷偷恢复。
    function backToLive() {
      if (!frozen) return;
      collapseIsland();
      resumeLive();
      mascotHome();
      if (isLive()) {
        setMood("ready");
        toast("已回到实时画面 · 点一下好奇的东西");
      } else {
        toast("摄像头没在运行，点翻转镜头图标重新打开。");
      }
    }
    el("resume-live").addEventListener("click", backToLive);
    document.addEventListener?.("keydown", event => {
      if (event.key === "Escape" && frozen) backToLive();
    });

    el("btn-flip").addEventListener("click", () => {
      if (!cameraApi) {
        el("camera").click?.();
        return;
      }
      facing = facing === "environment" ? "user" : "environment";
      startCamera(true, true);
    });
    el("btn-album").addEventListener("click", () => el("upload").click?.());

    // ── 灵动岛：五种形态 ───────────────────────────────────────
    // intro 首屏标题 · idle 只剩状态与控制 · busy 进度卡 · bubble 小气泡 · sheet 讲稿纸
    function setIslandState(next) {
      if (islandState !== next) {
        islandState = next;
        island.setAttribute("data-state", next);
      }
      const expanded = next === "sheet";
      guide.setAttribute("data-open", String(expanded));
      drawerHandle.setAttribute("aria-expanded", String(expanded));
      peekMore.textContent = expanded ? "收起" : "展开";
      if (next !== "bubble") {
        cancelLater(bubbleTimer);
        bubbleTimer = 0;
      }
      // 岛变高 / 变矮时，画面要不要上移、圈选处会不会被挡住，都要重新算。
      layoutChanged();
    }

    // 有结果：先弹两行小气泡，停一下再展开成讲稿纸。
    function showBubble() {
      guide.setAttribute("data-empty", "false");
      setIslandState("bubble");
      cancelLater(bubbleTimer);
      bubbleTimer = later(() => {
        if (islandState === "bubble") setIslandState("sheet");
      }, 2200);
    }

    function showSheet() {
      guide.setAttribute("data-empty", "false");
      setIslandState("sheet");
    }

    function collapseIsland() {
      stopTalking();
      silence();
      setIslandState(busy ? "busy" : "idle");
    }

    function toggleGuide() {
      if (islandState === "sheet") {
        stopTalking();
        setIslandState("bubble");
      } else {
        showSheet();
      }
    }

    // 把手：点一下在「小气泡 ↔ 讲稿纸」之间切换（键盘也能用），上下滑动也能切换。
    let handleDrag = null;
    let handleSwipedUntil = 0;
    drawerHandle.addEventListener("pointerdown", event => {
      handleDrag = {y: event.clientY, moved: false};
    });
    drawerHandle.addEventListener("pointermove", event => {
      if (!handleDrag) return;
      if (Math.abs(event.clientY - handleDrag.y) > 6) handleDrag.moved = true;
    });
    const endHandleDrag = event => {
      if (!handleDrag) return;
      const dy = event.clientY - handleDrag.y;
      const moved = handleDrag.moved;
      handleDrag = null;
      if (!moved) return;
      handleSwipedUntil = Date.now() + 400;
      if (dy < -30) showSheet();
      else if (dy > 30) {
        stopTalking();
        setIslandState("bubble");
      }
    };
    drawerHandle.addEventListener("pointerup", endHandleDrag);
    drawerHandle.addEventListener("pointercancel", () => { handleDrag = null; });
    drawerHandle.addEventListener("click", () => {
      if (Date.now() < handleSwipedUntil) return;
      toggleGuide();
    });

    // ── 后端契约 ───────────────────────────────────────────────
    function stopVoiceCapture(discard = false) {
      cancelLater(recordTimer);
      recordTimer = 0;
      if (discard) {
        micAttempt += 1;
        openingMic = false;
        if (asrController) {
          asrController.abort();
          asrController = null;
        }
        transcribing = false;
      }
      const active = recorder;
      recorder = null;
      recording = false;
      actions();
      if (!active) return null;
      try { active.processor.disconnect(); } catch {}
      try { active.source.disconnect(); } catch {}
      try { active.stream.getTracks().forEach(track => track.stop()); } catch {}
      try { active.ctx.close?.(); } catch {}
      if (discard || !active.chunks.length) return null;
      return {wav: encodeWav16k(active.chunks, active.sampleRate), stamp: active.stamp, point: active.point};
    }

    async function sendVoiceBlob(capture) {
      const wavBlob = capture?.wav || capture;
      const voiceStamp = capture?.stamp || clock.snapshot();
      const voicePoint = capture?.point ?? point;
      if (!wavBlob || !ready || !clock.current(voiceStamp)) return;
      if (asrController) asrController.abort();
      const controller = typeof AbortController === "function" ? new AbortController() : null;
      asrController = controller;
      transcribing = true;
      el("speech-status").textContent = "正在听清你说的话…";
      setWhisper("让我听听你问了什么…", 0);
      actions();
      try {
        const token = await sessionToken();
        if (asrController !== controller || !clock.current(voiceStamp) || !ready) return;
        const form = new FormData();
        form.append("audio", wavBlob, "question.wav");
        const data = await post("/asr", {body: form, token, signal: controller?.signal});
        if (asrController !== controller || !clock.current(voiceStamp) || !ready) return;
        const spoken = (data.text || "").trim();
        const emotion = (data.emotion || "").trim();
        el("speech-status").textContent = "";
        if (!spoken) {
          setWhisper("刚才声音有点轻，靠近麦克风再说一次吧～", 2800);
          return;
        }
        question.value = spoken;
        if (voicePoint) {
          explore(voicePoint, spoken, {rename: editingName, emotion});
        } else {
          pendingVoiceAsk = {text: spoken, emotion};
          explore({x: 0.5, y: 0.5});
        }
      } catch (error) {
        if (asrController !== controller || controller?.signal?.aborted || !clock.current(voiceStamp)) return;
        el("speech-status").textContent = errorText(error);
        setWhisper("刚才没听清，可以直接打字或再说一次～", 2800);
      } finally {
        if (asrController === controller) {
          asrController = null;
          transcribing = false;
          actions();
        }
      }
    }

    async function toggleVoiceAsk() {
      if (!canRecordAsr || !ready || busy || transcribing) return;
      if (recording) {
        const captured = stopVoiceCapture(false);
        if (captured?.wav) await sendVoiceBlob(captured);
        return;
      }
      if (openingMic) return;
      silence();
      const myAttempt = ++micAttempt;
      const startStamp = clock.snapshot();
      const startPoint = point;
      openingMic = true;
      let audioStream = null;
      try {
        audioStream = await cameraApi.getUserMedia({
          audio: {channelCount: 1, echoCancellation: true, noiseSuppression: true}
        });
        if (myAttempt !== micAttempt || !clock.current(startStamp) || !ready || busy || transcribing) {
          audioStream?.getTracks?.().forEach(track => track.stop?.());
          return;
        }
        const ctx = new AudioCtx();
        const source = ctx.createMediaStreamSource(audioStream);
        const processor = ctx.createScriptProcessor(4096, 1, 1);
        const chunks = [];
        processor.onaudioprocess = event => {
          if (!recording) return;
          const channel = event.inputBuffer.getChannelData(0);
          chunks.push(new Float32Array(channel));
        };
        source.connect(processor);
        processor.connect(ctx.destination);
        recorder = {
          stream: audioStream, ctx, source, processor, chunks,
          sampleRate: ctx.sampleRate || 48000, stamp: startStamp, point: startPoint
        };
        recording = true;
        el("speech-status").textContent = "正在听你说话…说完再点一下按钮";
        setWhisper("我在认真听哦，说完点一下停止～", 0);
        actions();
        recordTimer = later(() => {
          if (recording) toggleVoiceAsk();
        }, ASR_MAX_MS);
      } catch {
        audioStream?.getTracks?.().forEach(track => track.stop?.());
        if (myAttempt === micAttempt) {
          stopVoiceCapture(true);
          el("speech-status").textContent = "没能打开麦克风，可以检查权限或直接打字提问。";
        }
      } finally {
        if (myAttempt === micAttempt) openingMic = false;
      }
    }

    function sessionToken() {
      if (!tokenPromise) {
        tokenPromise = post("/session", {}).then(data => {
          if (!data.token) throw new Error("未能开启探索，请再试一次。");
          const stored = readStoredMemory();
          if (stored) {
            const epoch = memoryEpoch;
            post("/memory", {body: stored, token: data.token}).then(res => {
              if (epoch !== memoryEpoch) return;
              if (res?.memory) {
                renderMemory(res.memory);
                writeStoredMemory(res.memory);
              }
              if (typeof res?.welcome === "string") memoryWelcome = res.welcome;
            }).catch(() => {});
          }
          return data.token;
        }).catch(error => {
          tokenPromise = null;
          throw error;
        });
      }
      return tokenPromise;
    }

    function request(path, {body, token, signal}) {
      const headers = {};
      if (token) headers.Authorization = "Bearer " + token;
      if (body && !(typeof FormData === "function" && body instanceof FormData)) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(body);
      }
      if (typeof fetch !== "function") throw new Error("这个浏览器暂时无法连接探索服务。");
      return fetch("/api/explore" + path, {method: "POST", body, signal, headers, cache: "no-store"});
    }

    async function readJson(res) {
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw requestError(res.status, data.detail);
      return data;
    }

    async function post(path, options) {
      return readJson(await request(path, options));
    }

    function showProgress(event, data) {
      if (event === "stage" && data.stage === "vision_queue") {
        showNote("等待看图", "你的图片排好队了。", "轮到你时，我会看看你指的地方。");
        setHint("等看山看图");
        setWhisper("你的图片排好队了。", 0);
      } else if (event === "stage" && data.stage === "vision") {
        showNote("正在识图", "正在辨认你指的这一处细节…", "");
        setHint("正在辨认你指的这一处细节…");
        setWhisper("让我凑近看看这里…", 0);
      } else if (event === "recognized") {
        setDetail(data.detail || "");
        currentRegion = validRegion(data.region);
        mark(point);
        layoutChanged();
        showNote("已认出细节", currentLabel, "正在去知乎翻找写过它的作者和原文…");
        setHint("已认出细节 · " + currentLabel);
        setWhisper("认出来啦，是「" + currentLabel + "」！我去知乎翻翻…", 0);
      } else if (event === "searching") {
        showNote("正在查知乎", currentLabel, "检索词 · " + data.query);
        setHint("正在查知乎");
        setWhisper("我在知乎找「" + data.query + "」…", 0);
      } else if (event === "matched") {
        showNote("已找到出处", data.title, data.author ? "正在读知乎作者「" + data.author + "」的原文。" : "正在读这篇知乎原文。");
        setHint("已找到出处");
        setWhisper(data.author ? "找到了，听听" + data.author + "怎么说！" : "找到写过它的原文啦！", 0);
      } else return;
      el("guide-status").textContent = el("stage-hint").textContent;
    }

    async function requestPoint(options, stamp) {
      if (typeof TextDecoder === "function" && typeof ReadableStream === "function") {
        const res = await request("/point/stream", options);
        if (!clock.current(stamp)) return;
        if (res.status !== 404 && res.status !== 405) {
          if (!res.ok) return readJson(res);
          const type = res.headers?.get?.("content-type") || "";
          if (type.toLowerCase().includes("text/event-stream") && typeof res.body?.getReader === "function") {
            return readPointStream(res.body.getReader(), () => clock.current(stamp), showProgress);
          }
        }
      }
      return post("/point", options);
    }

    function errorText(error) {
      return error instanceof TypeError ? "连接中断了，检查网络后可以再试一次。" : error.message;
    }

    function invalidatePoint() {
      if (pointController) pointController.abort();
      pointController = null;
      busy = false;
      retryAction = null;
      stopVoiceCapture(true);
      silence();
    }

    async function loadImage(file, restoring = false, fromCamera = restoring && frameFromCamera) {
      if (!file) return;
      const hadDiscoveries = notes.length > 0 || (memoryState?.photo_turns || 0) > 0;
      const stamp = clock.image();
      if (imageController) imageController.abort();
      imageController = typeof AbortController === "function" ? new AbortController() : null;
      const signal = imageController?.signal;
      ready = false;
      currentFile = file;
      correctedName = "";
      pendingVoiceAsk = null;
      if (fromCamera) {
        frameFromCamera = true;
      } else {
        stopCamera();
        frameFromCamera = false;
      }
      if (!restoring) {
        notes = [];
        nextNoteOrder = 1;
        clearConversation();
        if (!fromCamera) {
          collapseIsland();
          mascotHome();
          guide.setAttribute("data-empty", "true");
          call.setAttribute("data-explored", "false");
        }
      }
      el("speech-status").textContent = "";
      invalidatePoint();
      clearEvidence();
      keyboardPoint = point = null;
      renderTrail();
      setZoom(null);
      setMode(fromCamera ? "camera" : "still", fromCamera);
      question.value = "";
      marker.hidden = true;
      setMood("loading");
      setWhisper("");
      el("formats").hidden = !!file;
      subject.setAttribute("alt", "你选来探索的图片");
      el("file-name").textContent = fromCamera ? "摄像头 · 当前帧" : file.name;
      setHint("正在准备图片…");
      showNote("准备中", "一起看看这张图。", "等图片准备好，就可以指给我看。");
      actions();
      try {
        if (previewUrl && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(previewUrl);
        previewUrl = "";
        if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
          throw new Error("这个浏览器无法预览选中的图片，换一个浏览器试试。");
        }
        previewUrl = URL.createObjectURL(file);
        subject.setAttribute("src", previewUrl);
        const token = await sessionToken();
        if (!clock.current(stamp)) return;
        if (typeof FormData !== "function") throw new Error("这个浏览器无法上传探索图片。");
        const form = new FormData();
        form.append("version", String(stamp.version));
        form.append("file", file, file.name);
        let data;
        try {
          data = await post("/image", {body: form, token, signal});
        } catch (error) {
          if (error.status !== 401 || !clock.current(stamp)) throw error;
          tokenPromise = null;
          const fresh = await sessionToken();
          if (!clock.current(stamp)) return;
          data = await post("/image", {body: form, token: fresh, signal});
        }
        if (!clock.current(stamp)) return;
        if (data.version !== stamp.version) throw new Error("这张图还没准备好，请重试。");
        if (typeof subject.decode === "function") {
          try {
            await subject.decode();
          } catch {
            throw new Error("浏览器没能显示这张图片，可以换一张 JPG 或 PNG。");
          }
        }
        if (!clock.current(stamp)) return;
        if (hadDiscoveries && !restoring) {
          await refreshMemoryAfterSwitch();
          if (!clock.current(stamp)) return;
        }
        ready = true;
        layoutFrame();
        mark(keyboardPoint || point);
        setMood("ready");
        if (!fromCamera) setIslandState(heroSeen ? "idle" : "intro");
        if (!fromCamera) setWhisper(memoryWelcome ? "我记得上次的发现哦，指给我看新图吧！" : "拍好啦！快指给我看看你对哪儿好奇～", 2800);
        setHint("点一下画面里好奇的东西");
        showNote("准备好了", "你发现了什么？", memoryWelcome || "拍得歪一点也没关系！点一下画面里让你好奇的地方。");
      } catch (error) {
        if (!clock.current(stamp)) return;
        if (error.status === 401) tokenPromise = null;
        retryAction = () => loadImage(currentFile, restoring, fromCamera);
        setMood("error");
        setWhisper("哎呀，没加载成功…", 2600);
        setHint("可以重试，或换一张图");
        showNote("图片未就绪", "再试着打开这张图。", errorText(error));
        showSheet();
      } finally {
        if (clock.current(stamp)) {
          syncEmpty();
          actions();
        }
      }
    }

    function chooseImage(file) {
      const error = imageError(file);
      if (error) {
        toast(error);
        return;
      }
      toast("");
      loadImage(file);
    }

    function showSources(data) {
      const rows = el("sources");
      const validSources = (Array.isArray(data.sources) ? data.sources : [])
        .filter(source => source && safeSourceUrl(source.url) && source.title);
      if (!data.query && !validSources.length) return;
      const addText = text => {
        const line = document.createElement("p");
        line.textContent = text;
        rows.append(line);
      };
      if (data.query) addText("知乎检索词 · " + data.query);
      for (const source of validSources) {
        const link = document.createElement("a");
        link.href = safeSourceUrl(source.url);
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = source.title + " ↗";
        rows.append(link);
        addText(source.author ? "作者 · " + source.author : "作者信息未提供");
        if (source.excerpt || source.evidence) addText("原文线索 · " + (source.excerpt || source.evidence));
      }
      if (validSources.length && data.narration === "zhida") {
        addText("这段讲述由知乎直答根据原文生成。");
      } else if (validSources.length && data.narration === "qwen") {
        addText("这段追问对话由刘看山结合知乎原文生成。");
      } else if (validSources.length && data.narration === "excerpt") {
        addText("本次讲述采用原文摘述。");
      }
      const first = validSources[0];
      el("source-credit").textContent = first ? ["知乎原文", first.author].filter(Boolean).join(" · ") : "";
      el("source-heading").textContent = first ? first.title : "查看本次检索词";
      el("source-box").hidden = false;
      return first;
    }

    function cleanDisplayText(raw, data) {
      const text = String(raw || "");
      if (!text || data.status !== "ok" || data.narration === "attribution") return text;
      const validSources = Array.isArray(data.sources) ? data.sources.filter(s => s && s.author) : [];
      if (!validSources.length) return text;
      let cleaned = text;
      const esc = s => String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const pats = [...new Set(validSources.map(s => esc(String(s.author).trim())).filter(Boolean)), "[^，。！？：:\\s]{1,32}"];
      for (const pat of pats) {
        cleaned = cleaned.replace(new RegExp("结合知乎作者" + pat + "的(?:解释|分享)来说[，,：:]\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "(?:这样解释|写过这样一段经历|说的是原文里的那张照片)[。.]?\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "在《[^《》]{1,45}》里讲了这样一个例子[。.]?\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "介绍过(?:一件叫《[^《》]{1,30}》的作品|这样一个例子)[。.]?\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "写道[：:]\\s*“([^”]+)”[。.]?", "g"), "$1。");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "写道[：:]\\s*", "g"), "");
      }
      cleaned = cleaned.replace(/在(?:这位)?作者(?:讲的|提到的|写到的)?这个例子里[，,]?/g, "在这个例子里，");
      cleaned = cleaned.replace(/原文把([^，。！？]{1,8})比作/g, "有人把$1比作");
      cleaned = cleaned.replace(/原文(?:里|中)?(?:说|写道|提到|讲到|写着)[，,：:]?\s*/g, "");
      let seenAuthor = false;
      cleaned = cleaned.replace(/(?<![创原合写编知乎])(?:这位)?作者/g, () => {
        if (!seenAuthor) { seenAuthor = true; return "有位朋友"; }
        return "这位朋友";
      });
      return cleaned.trim() || text;
    }

    function present(data, questionText) {
      const detail = data.detail || "这个细节";
      const unclearHeading = data.photo_quality === "dark" ? "光线有点暗"
        : data.photo_quality === "blurry" ? "画面有点模糊" : "可以再指近一点";
      const labels = {
        ok: [data.mode === "story" ? "知乎 · 亲历故事" : "知乎 · 知识发现", detail],
        unclear: ["还没看清", unclearHeading],
        no_match: ["暂无合适出处", detail],
        unavailable: ["检索暂时不可用", detail]
      };
      if (!labels[data.status]) throw new Error("这次探索未能完成，可以再试一次。");
      const displayBody = cleanDisplayText(data.text || "", data);
      showNote(...labels[data.status], displayBody);
      responseText = displayBody;
      responseGuide = (data.guide || "").trim();
      const guideNudge = el("guide-nudge");
      guideNudge.textContent = responseGuide;
      guideNudge.hidden = !responseGuide;
      responseSelection = {version: data.version, selection: data.selection};
      currentRegion = data.status === "unclear" ? null : validRegion(data.region);
      setDetail(data.status === "ok" ? detail : data.detail || "");
      mark(point);
      layoutChanged();
      const source = showSources(data);
      if (currentLabel && (data.status === "ok" || data.status === "no_match")) {
        recordTurn(questionText, source?.author);
      }
      function addOption(label, questionText) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "pill small";
        button.textContent = label;
        button.addEventListener("click", () => explore(point, questionText));
        el("options").append(button);
      }
      function addDrillOption(subDetail, subQuery) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "pill small drill";
        button.textContent = subDetail.includes(detail) ? ("看看「" + subDetail + "」") : ("看看上面的「" + subDetail + "」");
        button.addEventListener("click", () => explore(point, subQuery || subDetail, {rename: true}));
        el("options").append(button);
      }
      missingName = data.status === "unclear";
      setNameInput(missingName);
      el("name-detail").hidden = false;
      el("zoom-detail").hidden = !missingName || zoomed;
      el("retake-photo").hidden = !(missingName || data.status === "no_match"
        || data.photo_quality === "dark" || data.photo_quality === "blurry");
      if (data.sub_detail && (data.status === "ok" || data.status === "no_match")) {
        addDrillOption(data.sub_detail, data.sub_detail_query || data.sub_detail);
      }
      if (data.status === "ok") {
        setMood(data.mode === "story" ? "story" : "science");
        triggerHop();
        play3d("happy");
        setWhisper(data.mode === "story" ? "找到一段知乎故事！" : "发现一条有趣知识！", 2800);
        rememberNote(data, source);
        const followups = Array.isArray(data.followups) && data.followups.length
          ? data.followups
          : [data.mode === "story" ? "它有什么用？" : "有人讲过它的故事吗？"];
        for (const item of followups) addOption(item, item);
      } else if (data.status === "unavailable") {
        setMood("error");
        setWhisper("知乎暂时连不上啦…", 2600);
      } else {
        setMood("curious");
        setWhisper(data.photo_quality === "dark" ? "光线有点暗，换亮一点重拍吧～"
          : data.photo_quality === "blurry" ? "画面有点糊，稳住镜头重拍吧～"
          : missingName ? "换个角度重拍，或放大再指吧～" : "换个角度拍拍全身，或换一处点点看～", 3000);
      }
      setHint(idleHint("也可以指指别的细节"));
      if (data.memory) {
        renderMemory(data.memory);
        writeStoredMemory(data.memory);
      } else if (data.status === "ok" && hasLocalStorage()) {
        refreshMemoryAfterSwitch();
      }
      if (pendingVoiceAsk) {
        const queued = pendingVoiceAsk;
        pendingVoiceAsk = null;
        if (data.status === "ok" && point) {
          explore(point, queued.text, {emotion: queued.emotion});
          return;
        }
        question.value = queued.text;
      }
      // 讲稿纸已经展开着（追问）就不再退回小气泡。
      if (islandState !== "sheet") showBubble();
      const deferNarrate = speakEnabled && canUseCustomVoice && !!spokenReply().trim();
      if (data.status === "ok" && responseText.trim() && !deferNarrate) narrate(responseText);
      else if (data.status !== "ok" && !deferNarrate) scheduleHome(2600);
      read(spokenReply());
    }

    async function explore(position, message = "", {rename = false, retryStamp = null, mayRestore = true, emotion = ""} = {}) {
      if (!ready || !position) return;
      if (!message) correctedName = "";
      const nameToRestore = rename ? message : correctedName;
      const stamp = retryStamp && clock.current(retryStamp) ? retryStamp : clock.point();
      if (point && (rename || point.x !== position.x || point.y !== position.y)) clearConversation();
      // 新指一处时岛先收成进度卡，让画面重新露出来；冻结帧保持不动。
      stopTalking();
      setIslandState("busy");
      invalidatePoint();
      clearEvidence();
      point = position;
      keyboardPoint = null;
      call.setAttribute("data-explored", "true");
      heroSeen = true;
      mark(point);
      const spot = pointToClient(position);
      if (spot) mascotGoTo(spot.x, spot.y);
      layoutChanged();
      setMood("looking");
      setWhisper(message ? "让我查查这个问题…" : "我飞过来仔细瞧瞧…", 0);
      question.value = "";
      busy = true;
      pointController = typeof AbortController === "function" ? new AbortController() : null;
      const signal = pointController?.signal;
      const body = {...stamp, ...point, interaction: "direct", question: message, request_id: stamp.version + "-" + stamp.selection};
      if (rename) body.rename = true;
      if (emotion) body.emotion = emotion;
      if (zoomed) body.zoomed = true;
      if (frameFromCamera) body.live_capture = true;
      setHint("看山正在细看这里…");
      showNote("探索中", "让我看看。", "我先看你指的位置，再找能解释它的知乎内容。");
      actions();
      try {
        const token = await sessionToken();
        if (!clock.current(stamp)) return;
        const data = await requestPoint({body, token, signal}, stamp);
        if (!clock.current(stamp)) return;
        if (data.version !== stamp.version || data.selection !== stamp.selection) throw new Error("这次没能对上你指的位置，请重试。");
        if (rename) correctedName = data.status === "unclear" ? "" : message;
        if (data.status === "unavailable") retryAction = () => explore(position, message, {rename});
        present(data, rename ? "" : message);
      } catch (error) {
        if (!clock.current(stamp) || signal?.aborted) return;
        // If the HTTP response was lost, the server may already have completed it.
        retryAction = () => explore(position, message, {rename, retryStamp: error instanceof TypeError ? stamp : null});
        if (error.status === 401) {
          tokenPromise = null;
          if (mayRestore) {
            // A sleeping tab can outlive its private server session. Reload the
            // chosen image, preserving a child's correction at that exact point.
            await loadImage(currentFile, true);
            const fresh = clock.snapshot();
            if (!ready || fresh.version !== stamp.version + 1 || fresh.selection !== 0) return;
            await explore(position, nameToRestore, {rename: !!nameToRestore, mayRestore: false});
            if (message && !rename && !missingName && ready && clock.current({version: fresh.version, selection: 1})) {
              question.value = message;
              actions();
            }
            return;
          }
          ready = false;
          retryAction = () => loadImage(currentFile, true);
        }
        setMood("error");
        setHint(idleHint("可以重试，或指一处新细节"));
        setWhisper(error.status === 409 ? "这个位置变了，再指给我看吧～" : "这次没查完，再试一次吧～", 2600);
        showNote("未能完成", "再找一次？", errorText(error));
        showSheet();
        scheduleHome(2600);
      } finally {
        if (clock.current(stamp)) { busy = false; actions(); }
      }
    }

    stop.addEventListener("click", () => {
      const stamp = clock.point();
      const wasBusy = busy;
      invalidatePoint();
      if (wasBusy) {
        clearEvidence();
        missingName = true;
        setNameInput(true);
        el("name-detail").hidden = false;
        el("zoom-detail").hidden = zoomed;
        setMood("stopped");
        setWhisper("好，先歇一小会儿～", 2400);
        showNote("已停止", "我们歇一下。", "想继续时，再指一处，或填一个想了解的名称。");
        setHint(idleHint("点一下画面里的细节"));
        showSheet();
        mascotHome();
      }
      actions();
      if (tokenPromise && ready) tokenPromise.then(token => post("/stop", {body: stamp, token})).catch(() => {});
    });

    // 点选：实时画面先冻结当前帧并上传，再按这一帧指位置；冻结帧和静态图直接指。
    async function onSurfaceClick(event) {
      const keyboardClick = event.detail === 0 && !event.clientX && !event.clientY;
      if (capturing) return;
      const area = isLive()
        ? imageArea(cam.getBoundingClientRect(), cam.videoWidth, cam.videoHeight)
        : actualArea();
      const position = keyboardClick ? (keyboardPoint || point || {x: 0.5, y: 0.5}) : imagePoint(area, event.clientX, event.clientY);
      if (!position) return;
      if (isLive()) {
        capturing = true;
        try {
          const before = clock.snapshot();
          const liveAttempt = cameraAttempt;
          const file = await captureFrame();
          if (!isLive() || liveAttempt !== cameraAttempt || !clock.current(before)) return;
          if (!file) {
            toast("这一帧没抓到，再点一次试试。");
            return;
          }
          const error = imageError(file);
          if (error) {
            toast(error);
            return;
          }
          await loadImage(file, false, true);
          const now = clock.snapshot();
          if (!ready || now.version !== before.version + 1 || now.selection !== 0) return;
        } finally {
          capturing = false;
        }
      }
      explore(position);
    }
    surface.addEventListener("click", onSurfaceClick);
    surface.addEventListener("keydown", event => {
      const moves = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
      if (!Object.hasOwn(moves, event.key)) return;
      event.preventDefault();
      const [dx, dy] = moves[event.key];
      const prev = keyboardPoint || point || {x: 0.5, y: 0.5};
      const step = event.shiftKey ? 0.01 : 0.05;
      const area = actualArea();
      if (!area) return;
      const visible = surface.getBoundingClientRect();
      const clamp = (n, low, high) => Math.min(Math.min(1, high), Math.max(Math.max(0, low), n));
      keyboardPoint = {
        x: clamp(prev.x + dx * step, (visible.left - area.left) / area.width, (visible.left + visible.width - area.left) / area.width),
        y: clamp(prev.y + dy * step, (visible.top - area.top) / area.height, (visible.top + visible.height - area.top) / area.height)
      };
      mark(keyboardPoint);
      setHint("按回车探索选中位置");
    });
    function layoutChanged() {
      layoutFrame();
      mark(keyboardPoint || point);
      // 画面上移 / 回位时，点击处跟着挪，刘看山才不会站在原地发呆。
      if (panDelta && mascotAway && !mascotPinned && mascotTarget) {
        mascotTarget = {x: mascotTarget.x, y: mascotTarget.y - panDelta};
      }
      relocateMascot();
    }
    if (typeof ResizeObserver === "function") {
      new ResizeObserver(layoutChanged).observe(subject);
      // 岛的宽高在弹簧变化时：画面要不要上移、刘看山的停靠位，都跟着走。
      new ResizeObserver(layoutChanged).observe(island);
      // 刘看山自己放大 / 缩小时（讲述出框、回到岛里），站位也要重新算。
      new ResizeObserver(relocateMascot).observe(avatar);
    }
    window.addEventListener("resize", layoutChanged);
    window.addEventListener("orientationchange", layoutChanged);
    subject.addEventListener("load", layoutChanged);
    subject.addEventListener("transitionend", layoutChanged);
    cam.addEventListener("loadedmetadata", layoutChanged);

    function useChosenFile(event) {
      const file = event.target.files[0];
      if (file) chooseImage(file);
      event.target.value = "";
    }
    el("upload").addEventListener("change", useChosenFile);
    el("camera").addEventListener("change", useChosenFile);
    stage.addEventListener("dragenter", event => { event.preventDefault(); el("drag-indicator").hidden = false; });
    stage.addEventListener("dragover", event => { event.preventDefault(); el("drag-indicator").hidden = false; });
    stage.addEventListener("dragleave", event => {
      if (!stage.contains?.(event.relatedTarget)) el("drag-indicator").hidden = true;
    });
    stage.addEventListener("drop", event => {
      event.preventDefault();
      el("drag-indicator").hidden = true;
      chooseImage(event.dataTransfer.files[0]);
    });
    question.addEventListener("input", actions);
    el("question-form").addEventListener("submit", event => {
      event.preventDefault();
      const value = question.value.trim();
      if (value && !question.disabled) {
        const rename = editingName;
        typingOpen = false;
        explore(point, value, {rename});
      }
    });
    if (typingToggle) {
      typingToggle.addEventListener("click", () => {
        if (editingName) {
          setNameInput(false);
          typingOpen = false;
        } else {
          typingOpen = !typingOpen;
        }
        actions();
        if (typingOpen && !question.disabled) question.focus();
      });
    }
    retry.addEventListener("click", () => { if (retryAction) retryAction(); });

    // ── 语音提问（优先 Qwen ASR，降级浏览器 SpeechRecognition） ──
    const mic = micButton;
    mic.hidden = !(canRecordAsr || !!speechApi);
    syncTypingForm();
    let recognition = null;
    mic.addEventListener("click", () => {
      if (canRecordAsr) {
        toggleVoiceAsk();
        return;
      }
      const status = el("speech-status");
      if (!speechApi) {
        status.textContent = "这个浏览器不支持语音识别，请用文字提问。";
        return;
      }
      if (recognition) {
        try { recognition.stop(); } catch {}
        return;
      }
      try {
        recognition = new speechApi();
      } catch {
        status.textContent = "语音识别初始化失败，请用文字提问。";
        return;
      }
      recognition.lang = "zh-CN";
      recognition.interimResults = true;
      recognition.continuous = false;
      recognition.onstart = () => {
        mic.setAttribute("aria-pressed", "true");
        status.textContent = "正在听…";
      };
      recognition.onresult = event => {
        const results = event.results || [];
        let text = "";
        for (let i = 0; i < results.length; i++) text += results[i][0].transcript;
        question.value = text;
        actions();
      };
      recognition.onerror = event => {
        status.textContent = event.error === "not-allowed"
          ? "没有麦克风权限，请用文字提问。"
          : "语音识别暂时不可用（" + event.error + "），请用文字提问。";
      };
      recognition.onend = () => {
        recognition = null;
        mic.setAttribute("aria-pressed", "false");
        if (status.textContent === "正在听…") status.textContent = "";
      };
      try {
        recognition.start();
      } catch {
        recognition = null;
        status.textContent = "语音识别启动失败，请用文字提问。";
      }
    });

    // ── 养成与记忆面板交互 ─────────────────────────────────────
    function setMemoryOpen(open) {
      memoryOpen = !!open;
      memoryPanel.hidden = !memoryOpen;
      memoryToggle.setAttribute("aria-pressed", String(memoryOpen));
      memoryToggle.setAttribute("aria-expanded", String(memoryOpen));
      memoryNavBtn.setAttribute("aria-pressed", String(memoryOpen));
    }
    memoryToggle.addEventListener("click", () => setMemoryOpen(!memoryOpen));
    memoryNavBtn.addEventListener("click", () => {
      if (islandState !== "sheet") {
        showSheet();
        setMemoryOpen(true);
      } else {
        setMemoryOpen(!memoryOpen);
      }
    });
    for (const style of ["auto", "science", "story", "balanced"]) {
      el("pref-style-" + style).addEventListener("click", async () => {
        const res = await syncMemoryToServer({override_style: style});
        if (res) {
          const msg = style === "science" ? "好呀，接下来多给你讲清晰的原理和知识！"
            : style === "story" ? "好呀，接下来多给你讲温暖好玩的故事～"
            : style === "balanced" ? "好呀，知识和故事均衡搭配给你听！"
            : "好呀，我会随着我们的对话慢慢养成专属风格～";
          setWhisper(msg, 2800);
        }
      });
    }
    for (const pace of ["auto", "active", "gentle", "quiet"]) {
      el("pref-pace-" + pace).addEventListener("click", async () => {
        const res = await syncMemoryToServer({override_pace: pace});
        if (res) {
          const msg = pace === "active" ? "收到！接下来我多抛有趣小问题陪你聊～"
            : pace === "quiet" ? "好呀，我轻声安静地陪你慢慢看图。"
            : pace === "gentle" ? "收到，用轻松适中的节奏陪你探索～"
            : "好呀，提问频次会跟着你的习惯自动调整！";
          setWhisper(msg, 2800);
        }
      });
    }
    el("memory-clear").addEventListener("click", async () => {
      memoryEpoch += 1;
      writeStoredMemory(null);
      memoryWelcome = "";
      renderMemory({long_term: [], persona: {}});
      await syncMemoryToServer({reset: true});
      setWhisper("记忆已经清空啦，我们重新开始探险！", 2600);
    });

    // 无摄像头空状态下的快捷示范图体验（仅用户主动点击时加载）
    async function tryBuiltInSample(filename) {
      try {
        const res = await fetch("/assets/" + filename);
        if (!res.ok) throw new Error("示范图暂时无法打开");
        const blob = await res.blob();
        blob.name = filename;
        chooseImage(blob);
      } catch {
        toast("示范图加载失败，可以点相册选一张图。");
      }
    }
    el("try-coffee").addEventListener("click", () => tryBuiltInSample("sample-coffee.png"));
    el("try-ticket").addEventListener("click", () => tryBuiltInSample("sample-ticket.png"));

    // ── 通话计时 ───────────────────────────────────────────────
    const timer = el("timer");
    let seconds = 0;
    if (typeof setInterval === "function") {
      setInterval(() => {
        seconds += 1;
        timer.textContent = String(Math.floor(seconds / 60)).padStart(2, "0") + ":" + String(seconds % 60).padStart(2, "0");
      }, 1000);
    }

    window.addEventListener("pagehide", () => {
      stopVoiceCapture(true);
      discardRemoteSpeech();
      stopCamera();
      if (mascot3d) mascot3d.dispose();
    });
    const initialMemory = readStoredMemory();
    if (initialMemory) renderMemory(initialMemory);
    renderSpeechToggle();
    renderFloatToggle();
    initFloating();
    startMascot3d();
    avatar.setAttribute("data-away", "false");
    avatar.setAttribute("data-moving", "false");
    avatar.setAttribute("data-facing", "right");
    setIslandState("intro");
    parkMascot();
    renderTrail();
    actions();
    showMedia();
    // 打开即进入通话：直接请求摄像头；被拒或没有摄像头就显示空状态，等你选一张图。
    startCamera(false, false);
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {imageArea, imagePoint, safeSourceUrl, imageError, makeClock, parseSseEvents, encodeWav16k};
  }
  if (typeof document !== "undefined") start();
})();
