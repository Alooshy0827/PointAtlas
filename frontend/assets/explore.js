"use strict";

(() => {
  const IMAGE_MIMES = ["image/jpeg", "image/png", "image/webp"];
  const MOOD_META = {
    ready:   {pose: "/assets/kanshan-line-front.png",   status: "北极狐探索伙伴 · 等你指一指"},
    loading: {pose: "/assets/kanshan-line-side.png",    status: "正在摆好图片…"},
    looking: {pose: "/assets/kanshan-line-profile.png", status: "凑近细看中 · 正在查知乎"},
    story:   {pose: "/assets/kanshan-line-front.png",   status: "找到一段知乎亲历故事"},
    science: {pose: "/assets/kanshan-line-front.png",   status: "找到一条知乎科普发现"},
    observation: {pose: "/assets/kanshan-line-front.png", status: "看山 · AI 看图观察"},
    companion: {pose: "/assets/kanshan-line-front.png", status: "看山小百科 · 第三方 AI 补充"},
    curious: {pose: "/assets/kanshan-line-side.png",    status: "歪头想一想 · 可以换个点或改名称"},
    stopped: {pose: "/assets/kanshan-line-front.png",   status: "歇一下 · 随时可以再指"},
    error:   {pose: "/assets/kanshan-line-side.png",    status: "暂时没连上，再试一次吧"},
    waiting: {pose: "/assets/kanshan-line-side.png",    status: "等你点一下授权，我就继续～"},
    scanning:{pose: "/assets/kanshan-line-side.png",    status: "正在扫描整张图的宝藏点…"}
  };
  const GREETINGS = [
    "点一下画面，我立刻飞过去看！",
    "按住我可以带我到别处哦～",
    "换一张你拍的照片也行！",
    "好奇的话，点好还能继续追问我～"
  ];

  const MEMORY_STORAGE_KEY = "pointatlas.companion.memory.v1";
  const ATLAS_STORAGE_KEY = "pointatlas.atlas.v1";
  const CAMERA_FACING_KEY = "pointatlas.camera.facing.v1";
  const PERSPECTIVE_HINT_KEY = "pointatlas.perspective-hint.v1";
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

  function safeSourceUrl(value, postOnly = false) {
    try {
      const url = new URL(value);
      if (url.protocol !== "https:" || url.username || url.password || url.port) return "";
      // 热榜可指向搜索页；正式依据只接受知乎回答或文章，不能把搜索、跳转或作者页标成原文。
      if (postOnly) {
        if (!["zhihu.com", "www.zhihu.com", "zhuanlan.zhihu.com"].includes(url.hostname)
          || !/^\/(?:(?:question\/\d+\/)?answer|p)\/\d+\/?$/.test(url.pathname)) return "";
        return url.origin + url.pathname;
      }
      if (url.hostname === "zhihu.com" || url.hostname.endsWith(".zhihu.com")) return url.href;
    } catch {}
    return "";
  }

  const EXTERNAL_LINK_BASE = "https://pointatlas.local/";
  // 任何离开当前站点的 HTTP(S) 链接（知乎原文/答主外链与第三方外链）都算外链；
  // 站内相对路径、同源地址、mailto/javascript 等不在此列。
  function isExternalLinkHref(value, base = EXTERNAL_LINK_BASE) {
    const raw = String(value || "").trim();
    if (!raw) return false;
    try {
      const url = new URL(raw, base || EXTERNAL_LINK_BASE);
      if (url.protocol !== "http:" && url.protocol !== "https:") return false;
      const baseUrl = new URL(base || EXTERNAL_LINK_BASE);
      return url.origin !== baseUrl.origin || /(?:^|\.)zhihu\.com$/i.test(url.hostname);
    } catch {
      return false;
    }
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

  // 照片只压缩上传副本。预览、手记和触点始终基于原图，示例文件须保持原始校验值。
  async function uploadCopy(file, signal) {
    const budget = 500000;
    if (file.size <= budget || signal?.aborted || typeof createImageBitmap !== "function") return file;
    let bitmap;
    try {
      bitmap = await createImageBitmap(file, {imageOrientation: "from-image"});
      const {width, height} = bitmap;
      if (signal?.aborted || width * height > 16000000 || Math.min(width, height) < 2) return file;
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");
      if (!ctx || !canvas.toBlob) return file;
      // 与服务端一致地等比缩放、透明处铺白。先试高质量，再按实测字节数降低尺寸。
      let scale = Math.min(1, 2048 / Math.max(width, height));
      for (const quality of [0.92, 0.86, 0.82, 0.78]) {
        if (signal?.aborted) return file;
        canvas.width = Math.max(2, Math.round(width * scale));
        canvas.height = Math.max(2, Math.round(height * scale));
        ctx.fillStyle = "#fff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
        if (!blob?.size || blob.type !== "image/jpeg") return file;
        if (blob.size <= budget) return new File([blob], "photo.jpg", {type: blob.type});
        scale *= Math.sqrt(budget / blob.size);
      }
    } catch {
      // 旧浏览器不支持解码或画布内存不足时交给原有上传流程处理。
    } finally {
      bitmap?.close();
    }
    return file;
  }

  function requestError(status, detail, retryAfter) {
    const error = new Error(typeof detail === "string" ? detail : "暂时没能连上探索服务，请再试一次。");
    error.status = status;
    error.retryAfter = retryAfter;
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
          const painted = progress(event, data);
          if (painted?.then) await painted;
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
    ctx.fillText("刘看山的自然发现手记 · 知乎内容附有署名，AI 补充仅供参考", padding, 92);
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
    const homeClient = document.currentScript?.pointAtlasClient;
    let restricted = false;
    // 锁住真正的设备、上传和提问入口，CSS 只负责隐藏不可用的控件。
    function setExploreRestricted(locked) {
      if (restricted === locked) return;
      restricted = locked;
      if (locked) {
        call.setAttribute("data-example-only", "true");
        if (pendingCameraGate) pendingCameraGate.deny();
        stopBrowserRecognition(true);
        dropMicStream();
        // 复核暂不可用时只暂停已上传的照片，保留版本、选点、草稿和对话。
        // 切换到固定示例仍走 startExample 的快照和恢复路径。
        if (ready && currentFile && !isLive() && !isExample() && !inspiration) {
          stopCamera();
          hideMediaGate();
          const resume = busy ? pendingRetry : null;
          stopCurrentTurn();
          if (resume) {
            retryAction = resume;
            retry.textContent = "继续刚才的问题";
            showNote("探索已暂停", "连接恢复后可以继续", "点下方按钮重试这一轮，也可以换个地方点。");
          }
          showMedia();
          actions();
          return;
        }
        if (homeClient) homeClient.controls.useSamples();
        else {
          clock.image();
          imageController?.abort();
          stopCamera();
          hideMediaGate();
        }
        invalidatePoint();
        question.value = "";
        el("upload").value = el("camera").value = "";
      } else {
        call.removeAttribute("data-example-only");
      }
      actions();
    }
    // Vue owns the shared session when embedded. The standalone page also
    // works against older static deployments without the lifecycle module.
    let pageSession = null;
    const lifecycle = !homeClient && document.currentScript?.src
      ? import("/assets/page-session.mjs").then(mod => {
          pageSession = mod.pageSession("explore", "/api/explore");
          return mod;
        }).catch(() => null)
      : null;
    let pageGone = false;
    const call = el("call");
    // 脚本启动前图片可能已加载失败。只回退一次，避免备用图也失败时循环。
    for (const image of document.querySelectorAll?.("img[data-fallback-src]") || []) {
      const fallback = () => { image.src = image.dataset.fallbackSrc; };
      if (!image.complete) image.addEventListener("error", fallback, {once: true});
      else if (!image.naturalWidth) fallback();
    }
    const subject = el("subject");
    const emptyEl = el("empty");
    const surface = el("surface");
    const marker = el("marker");
    const halo = el("region-halo");
    const pins = el("photo-pins");
    const saveNote = el("save-note");
    const qaThread = el("qa-thread");
    const stage = el("stage");
    const photo = el("photo");
    const cam = el("cam");
    // 背景填充用的同一路画面：放大模糊后铺在画面外的那圈空白里
    const camBackdrop = el("cam-backdrop");
    const subjectBackdrop = el("subject-backdrop");
    const guide = el("guide");
    const drawerHandle = el("drawer-handle");
    const avatar = el("avatar");
    const kanshanBody = el("kanshan-body");
    const whisperEl = el("kanshan-whisper");
    const floatToggle = el("float-toggle");
    const retry = el("retry");
    const offlineDiscovery = el("offline-discovery");
    const demoVideo = el("demo-video");
    const offlineHint = el("offline-hint");
    const exampleJournal = el("example-journal");
    const stop = el("stop");
    const stopProgressRow = stop.parentElement;
    const stopTitleRow = el("name-detail").parentElement;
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
    const flipButton = el("btn-flip");
    const canRecordAsr = micButton.getAttribute("data-remote-asr") === "true"
      && !!cameraApi && typeof AudioCtx === "function";
    const memoryToggle = el("memory-toggle");
    const memoryPanel = el("memory-panel");
    const memorySubIsland = el("memory-island");
    const settingsBtn = el("btn-settings");
    // 设置入口搬进顶栏了：独立探索页是顶栏里那一颗（id=btn-settings），主页 /home/ 是 TopBar.vue 那一颗——
    // 后者不在 #call 里，主页注入时带不过来，只带 data-settings-trigger。
    // 两处都收进来统一绑，主页那边 el("btn-settings") 取不到也不会抛错。
    const settingsTriggers = () => {
      const found = [];
      if (typeof document.querySelectorAll === "function") {
        const list = document.querySelectorAll("[data-settings-trigger]");
        for (let i = 0; list && i < list.length; i++) found.push(list[i]);
      }
      if (settingsBtn && found.indexOf(settingsBtn) === -1) found.push(settingsBtn);
      return found;
    };
    const speechApi = window.SpeechRecognition || window.webkitSpeechRecognition || null;
    // 计时器在受限环境里可能不存在，统一走这两个入口。
    const later = (fn, ms) => typeof setTimeout === "function" ? setTimeout(fn, ms) : 0;
    const cancelLater = id => { if (id && typeof clearTimeout === "function") clearTimeout(id); };
    // 讲述中逐帧跟位的句柄（看山跟着圆框连续滑过去，不一格一格地跳）
    let followId = 0;
    // 帧回调：没有 rAF 的环境（单测）退化成 16ms 定时器
    const requestFrame = fn => (typeof requestAnimationFrame === "function" ? requestAnimationFrame(fn) : later(fn, 16));
    const cancelFrame = id => { if (id && typeof cancelAnimationFrame === "function") cancelAnimationFrame(id); };
    // 逐帧插值用的时钟：优先 performance.now()（亚毫秒、不受改系统时间影响），没有就退回 Date.now()
    const nowMs = () => (typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now());
    // 「减少动态效果」：系统开了之后，蹦跳、跑动、3D 待机这些位移/缩放动作一律直接到位，不做弧线和循环。
    // CSS 侧有 @media (prefers-reduced-motion) 把 transition / animation 关掉；这里管 JS 逐帧那一半。
    const reduceMotion = () => {
      try {
        return typeof window !== "undefined" && typeof window.matchMedia === "function"
          && window.matchMedia("(prefers-reduced-motion: reduce)").matches === true;
      } catch {
        return false;
      }
    };
    const cancelFollow = () => {
      if (followId && typeof cancelAnimationFrame === "function") cancelAnimationFrame(followId);
      followId = 0;
    };

    let tokenPromise;
    let activeSessionToken = "";
    let frameToken = "";
    let releasedFrame = false;
    let imageController;
    let pointController;
    let currentFile = null;
    // 只把主动选择示例时取回的这个 Blob 标为演示。相册里的同名照片仍走实时探索。
    let exampleFile = null;
    let exampleEntry = null;
    let previousPhoto = null;
    function isExample() { return !!exampleFile && currentFile === exampleFile; }
    let inspiration = "";
    let previewUrl = "";
    let ready = false;
    let point = null;
    let keyboardPoint = null;
    let currentRegion = null;
    let haloAnim = null;
    let morphed = false;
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
    let questionComposing = false;
    let speakEnabled = canUseCustomVoice;
    let speechNeedsGesture = false;
    let playbackContext = null;
    let remoteSpeech = null;
    let responseText = "";
    let responseVisualNote = "";  // 朗读或重绘正文时也要区分照片观察与可引用的解释。
    let responseGuide = "";
    let responseSelection = null;
    let recording = false;
    let recorder = null;
    let recordTimer = 0;
    let micPress = null;
    let lastMicGestureAt = 0;
    const HOLD_TO_TALK_MS = 220;
    let micAttempt = 0;
    let openingMic = false;
    let asrController = null;
    let transcribing = false;
    let pendingVoiceAsk = null;
    let memoryOpen = false;
    let memoryState = null;
    let atlasItems = [];
    let activePerspectives = [];
    let perspectiveRequest = null;
    let pendingPerspectiveId = "";   // 正在等服务端把这位答主的讲稿写出来的那张卡
    let photoHotspots = [];
    let marquee = null;                // 抠图描边跑马灯（demo）：只有带 ?marquee=1 才加载，见文件末尾
    let visitedHotspots = new Set();
    let hotspotRequest = null;
    let activeQuiz = null;
    let quizRequest = null;
    let lastZhihuQuestion = "";
    let lastZhihuQuestionUrl = "";
    let lastSourceAuthor = "";
    let lastChildQuestion = "";
    let lastExploreMode = "science";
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

    // ── 聊天线程呈现层（叠加在现有讲述流程之上，不重写讲述管线）────────────
    // 桌面端左栏整列变成对话记录：用户每次动作是右侧气泡；看山的引导语/讲稿只在
    // 「下一次用户动作开始前」快照成上一轮的两条左侧历史消息，当前轮仍由
    // .nudge-card + .sheet-card 实时显示，不在这里复制。刷新后从空白对话开始。
    const chatThread = document.createElement("div");
    chatThread.className = "chat-thread";
    chatThread.id = "chat-thread";
    const chatHead = document.createElement("div");
    chatHead.className = "chat-thread-head";
    const chatTitle = document.createElement("strong");
    chatTitle.className = "chat-thread-title";
    chatTitle.textContent = "对话记录";
    const chatClose = document.createElement("button");
    chatClose.type = "button";
    chatClose.className = "pill small chat-close";
    chatClose.id = "chat-close";
    chatClose.textContent = "返回";
    chatHead.append(chatTitle, chatClose);
    const chatList = document.createElement("ol");
    chatList.className = "chat-list";
    chatList.id = "chat-list";
    chatThread.append(chatList);

    // 线程容器与「对话记录」头都插到 .island-inner 的最前面（#hero 之前）。
    // 头是 .island-inner 的直接子节点（不放在 .chat-thread 里）：手机全屏时它 sticky 钉在顶部，
    // 而 .chat-thread 用 margin-top:auto 把消息区压到滚动区底部，两者互不干扰。
    // 测试桩 / 主页注入没有 .island-inner 时只保留游离节点，不报错。
    const chatIslandInner = typeof document.querySelector === "function"
      ? document.querySelector(".island-inner") : null;
    if (chatIslandInner) {
      // 插到第一个子节点位置（#hero 之前）；firstChild 可能是空白文本节点，照样作为锚点。
      const chatHero = el("hero");
      const chatReference = chatIslandInner.firstChild || chatHero;
      if (typeof chatIslandInner.insertBefore === "function" && chatReference) {
        chatIslandInner.insertBefore(chatThread, chatReference);
        chatIslandInner.insertBefore(chatHead, chatThread);
      } else if (typeof chatIslandInner.prepend === "function") {
        chatIslandInner.prepend(chatThread);
        chatIslandInner.prepend(chatHead);
      } else if (typeof chatIslandInner.append === "function") {
        chatIslandInner.append(chatHead);
        chatIslandInner.append(chatThread);
      }
    }

    // 手机端「对话」浮标：作为 #island 最后一个子节点追加，CSS 用绝对定位钉在岛顶右上角，
    // 不参与布局。没有任何消息时保持 hidden（手机默认界面与原来像素级一致）。
    const chatToggle = document.createElement("button");
    chatToggle.type = "button";
    chatToggle.className = "chat-toggle";
    chatToggle.id = "chat-toggle";
    chatToggle.setAttribute("aria-expanded", "false");
    chatToggle.setAttribute("aria-controls", "chat-thread");
    // 与 explore.css 的双栏条件一致。手机横屏和矮窗口也用单栏对话。
    const twoColumns = window.matchMedia?.("(min-width: 900px) and (min-height: 560px)");
    const isMobileViewport = () => twoColumns ? !twoColumns.matches
      : window.innerWidth < 900 || window.innerHeight < 560;
    chatToggle.hidden = !isMobileViewport();
    const chatToggleSvg = (() => {
      let svg;
      if (typeof document.createElementNS === "function") {
        svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", "M4 5.5h16v11H9l-5 4z");
        svg.append(path);
      } else {
        svg = document.createElement("svg");
        const path = document.createElement("path");
        path.setAttribute("d", "M4 5.5h16v11H9l-5 4z");
        svg.append(path);
      }
      svg.setAttribute("class", "chat-toggle-ico");
      svg.setAttribute("viewBox", "0 0 24 24");
      svg.setAttribute("aria-hidden", "true");
      return svg;
    })();
    const chatToggleLabel = document.createElement("span");
    chatToggleLabel.className = "chat-toggle-label";
    chatToggleLabel.textContent = "对话";
    chatToggle.append(chatToggleSvg, chatToggleLabel);
    if (island && typeof island.append === "function") island.append(chatToggle);

    let chatRound = 0;                 // 第几轮，从 1 开始；清空时归零
    let chatPendingPoint = null;       // 未命名的点选。主页等认出名字才创建气泡，独立页沿用占位节点。
    let chatVoiceDraft = false;        // 浏览器 SpeechRecognition 转写后走表单提交时，标记为 voice

    function chatUnread(unread) {
      chatToggle.setAttribute("data-unread", String(unread));
      chatToggle.setAttribute("aria-label", unread ? "对话，有新回复" : "对话");
    }

    // 双栏和全屏对话由 .island-inner 滚动历史。桌面照片的长回答在 #sheet 中阅读。
    // 以实际剩余空间为准，扣除手机吸顶栏、上下内边距与卡片阴影，避免滚到底后标题被遮住。
    function fitResultCard() {
      if (island.getAttribute("data-state") !== "sheet") return;
      const headHeight = chatHead.offsetHeight;
      const room = chatIslandInner.clientHeight - headHeight - 18;
      // 标题、操作和出处由 flex 分配空间，外层只需留出最后一条提问的高度。
      const last = chatList.lastElementChild;
      const gap = homeClient && !inspiration && twoColumns?.matches && last?.getAttribute("data-role") === "user"
        ? Math.min(86, Math.max(0, guide.getBoundingClientRect().top - last.getBoundingClientRect().top)) : 0;
      guide.style.setProperty("--question-room", Math.ceil(gap) + "px");
      guide.style.setProperty("--chat-head-height", headHeight + "px");
      if (room > 0) guide.style.setProperty("--result-room", room + "px");
      // 矮屏下标题与证据链可能占满整张卡，让卡片整体滚动，保证正文仍能读到。
      guide.toggleAttribute("data-scroll-card", room < 330);
    }

    function resetResultScroll() {
      const body = el("sheet");
      body.scrollTop = 0;
      if (body.parentElement) body.parentElement.scrollTop = 0;
    }

    // 仅移动正文；直接 scrollIntoView 也可能连带滚动外层对话，把头像和标题顶出去。
    function scrollResultTo(target) {
      if (!homeClient || inspiration || !twoColumns?.matches || !target) return false;
      const body = el("sheet");
      if (!body?.clientHeight || guide.hasAttribute("data-scroll-card")) return false;
      body.scrollTop += target.getBoundingClientRect().top - body.getBoundingClientRect().top - 4;
      return true;
    }

    // 流式讲稿和卡片会长高，保持跟随；用户手动上翻看历史时不抢滚动。
    let chatStickBottom = true;
    function chatScrollAtBottom() {
      if (!chatIslandInner) return true;
      return chatIslandInner.scrollHeight - chatIslandInner.scrollTop - chatIslandInner.clientHeight < 96;
    }
    function followCurrentTurn(force) {
      // 展开的依据、历史、题目和提问草稿由点击定位，列表增高时别再抢走阅读位置。
      const photoSheet = homeClient && !inspiration && island.getAttribute("data-state") === "sheet";
      if (!force && photoSheet &&
          (el("receipt-toggle")?.getAttribute("aria-expanded") === "true" ||
           el("history-toggle")?.getAttribute("aria-expanded") === "true" ||
           el("quiz-card")?.hidden === false || el("zhihu-ask-card")?.hidden === false)) return;
      // 手机全屏的纸卡跟整列一起滚。短回答仍贴底，长回答最多滚到标题刚好露在吸顶栏下面。
      if (photoSheet && !twoColumns?.matches && call.getAttribute("data-chat-full") === "true") {
        const card = el("sheet").parentElement;
        if (card?.getClientRects?.().length) {
          const top = chatIslandInner.getBoundingClientRect().top + chatHead.offsetHeight;
          const start = chatIslandInner.scrollTop + card.getBoundingClientRect().top - top - 4;
          const bottom = chatIslandInner.scrollHeight - chatIslandInner.clientHeight;
          chatIslandInner.scrollTop = Math.max(0, Math.min(start, bottom));
          return;
        }
      }
      // 双栏照片里，证据链展开再收起会改变总高度。保留本轮问题和头像的阅读位置，
      // 不让底部内容把正在落地、讲述的看山推到滚动区外。
      if (photoSheet && twoColumns?.matches) {
        const card = el("guide-nudge-card");
        if (card?.getClientRects?.().length) {
          const top = chatIslandInner.getBoundingClientRect().top;
          const y = card.getBoundingClientRect().top;
          const last = chatList.lastElementChild;
          const questionY = last?.getAttribute("data-role") === "user" ? last.getBoundingClientRect().top : y;
          const anchor = Math.max(y - 86, questionY);
          chatIslandInner.scrollTop = Math.max(0, chatIslandInner.scrollTop + anchor - top - 4);
          return;
        }
      }
      chatIslandInner.scrollTop = chatIslandInner.scrollHeight;
    }
    function chatScrollBottom(force) {
      if (!chatIslandInner) return;
      if (force) chatStickBottom = true;
      if (!chatStickBottom && !force) return;
      followCurrentTurn(force);
      if (typeof requestFrame === "function") {
        requestFrame(() => {
          if (force || chatStickBottom) followCurrentTurn(force);
        });
      }
    }
    // 只在「桌面双栏」或「手机对话全屏」下接管跟随；手机默认单轮界面保持原有滚动模型。
    function chatFollowEnabled() {
      if (twoColumns?.matches) return true;
      return !!(call && call.getAttribute && call.getAttribute("data-chat-full") === "true");
    }
    if (chatIslandInner && typeof MutationObserver === "function") {
      let chatFollowQueued = false;
      const chatScheduleFollow = () => {
        if (chatFollowQueued) return;
        chatFollowQueued = true;
        const run = () => {
          chatFollowQueued = false;
          if (!chatFollowEnabled()) {
            guide.removeAttribute("data-scroll-card");
            return;
          }
          fitResultCard();
          // 首屏 intro 还没有任何消息时不强制滚，避免把垂直居中的 hero 顶走。
          if (!chatList.children.length && island && island.getAttribute("data-state") === "intro") return;
          // 不能用「当前 scrollTop 距底多远」反推 stick：流式增量 / 卡片展开会在同一帧让
          // scrollHeight 暴涨，瞬间距离超过阈值就把 stick 翻成 false，之后再也不跟随（表现为
          // 最新一轮停在视口下方、被裁掉）。stick 只由「用户滚动」和「新动作 force」改变；
          // 内容变化时只要 stick 为真就贴底，chatScrollBottom 内部会读最新 scrollHeight。
          chatScrollBottom(false);
        };
        if (typeof requestFrame === "function") requestFrame(run);
        else setTimeout(run, 16);
      };
      try {
        const chatObserver = new MutationObserver(chatScheduleFollow);
        // 线程内任何文本/节点增删（用户气泡、快照、流式讲稿、选项、卡片）都触发跟随。
        chatObserver.observe(chatIslandInner, { childList: true, subtree: true, characterData: true });
        // 岛状态切到 sheet/busy 时卡片展开，补一次跟随。
        if (island) chatObserver.observe(island, { attributes: true, attributeFilter: ["data-state"] });
        // 布局型长高（讲稿卡展开、图片加载、字体换页）不一定改文本/节点，用 ResizeObserver 补一刀。
        if (typeof ResizeObserver === "function") {
          const chatResize = new ResizeObserver(chatScheduleFollow);
          chatResize.observe(chatThread);
          chatResize.observe(chatIslandInner);
          chatResize.observe(chatHead);
          const chatGuideNode = document.getElementById("guide");
          if (chatGuideNode) chatResize.observe(chatGuideNode);
        }
      } catch {}
      // stick 状态的唯一权威更新入口：
      // 1) 真实用户输入（滚轮 / 触摸滑动 / 键盘翻页 / 滚动条拖拽）后的短窗口内，按当前位置更新，
      //    这样用户上翻看历史会暂停跟随、滚回底部会恢复；
      // 2) 其余 scroll 事件（程序滚底、#guide 收缩时浏览器把 scrollTop clamp 到旧 max、滚动锚定）
      //    只在「确实贴底」时恢复跟随，绝不能仅凭位置把 stick 翻 false——流式增长途中收缩→clamp→
      //    异步 scroll 回调读到已暴涨的新 scrollHeight，距底会瞬间超过阈值，误判成用户上翻而永久停跟。
      let chatUserInputAt = 0;
      const chatMarkUserInput = () => { chatUserInputAt = Date.now(); };
      chatIslandInner.addEventListener("wheel", chatMarkUserInput, { passive: true, capture: true });
      chatIslandInner.addEventListener("touchmove", chatMarkUserInput, { passive: true, capture: true });
      chatIslandInner.addEventListener("keydown", (e) => {
        if (["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].indexOf(e.key) !== -1) {
          chatMarkUserInput();
        }
      }, { capture: true });
      // 滚动条拖拽：pointerdown 落在滚动容器自身（内容点击 target 是子节点）；拖拽中持续刷新窗口。
      chatIslandInner.addEventListener("pointerdown", (e) => {
        if (e.target === chatIslandInner) chatMarkUserInput();
      }, { passive: true, capture: true });
      chatIslandInner.addEventListener("pointermove", (e) => {
        if (e.buttons && e.target === chatIslandInner) chatMarkUserInput();
      }, { passive: true, capture: true });
      chatIslandInner.addEventListener("scroll", () => {
        // 手机全屏的跟随位置是本轮开头。手动滑到文末后，朗读高亮不应把它拉回开头。
        if (Date.now() - chatUserInputAt < 220) {
          chatStickBottom = chatScrollAtBottom() && call.getAttribute("data-chat-full") !== "true";
        } else if (chatScrollAtBottom()) {
          chatStickBottom = true;
        }
      }, { passive: true });
    }

    function chatAppendMessage(role, kind, text, round, label) {
      const li = document.createElement("li");
      li.className = "chat-msg";
      li.setAttribute("data-role", role);
      li.setAttribute("data-kind", kind);
      li.setAttribute("data-round", String(round));
      if (role === "kanshan") {
        const avatar = document.createElement("span");
        avatar.className = "chat-avatar";
        avatar.setAttribute("aria-hidden", "true");
        const img = document.createElement("img");
        img.setAttribute("src", "/assets/kanshan-line-front.png");
        img.setAttribute("alt", "");
        img.setAttribute("draggable", "false");
        // 线稿没加载出来就换彩色版顶上：alt 是空的，裂图不显示，只剩一个白圆圈，看着像脸没了
        if (typeof img.addEventListener === "function") {
          img.addEventListener("error", () => {
            if (img.getAttribute("data-fallback") === "true") return;
            img.setAttribute("data-fallback", "true");
            img.setAttribute("src", "/assets/kanshan-front.png");
          });
        }
        avatar.append(img);
        li.append(avatar);
      }
      const bubble = document.createElement("div");
      bubble.className = "chat-bubble";
      // 名字标签与实时「刘看山」气泡同款：复用 .nudge-kicker（字号/颜色/字重都不另造），
      // 放在气泡内正文上方，相对气泡的位置与 .nudge-body 里的 kicker 一致。
      if (role === "kanshan" && label) {
        const kicker = document.createElement("span");
        kicker.className = "nudge-kicker";
        kicker.textContent = String(label);
        bubble.append(kicker);
      }
      const p = document.createElement("p");
      p.className = "chat-text";
      p.textContent = String(text == null ? "" : text);
      bubble.append(p);
      li.append(bubble);
      chatList.append(li);
      return p;
    }

    // 答主名字与头像列当前高亮同源：activePerspectives 里 active 的那一枚；
    // 取不到再退回当前来源作者 lastSourceAuthor / 来源胶囊文本。快照时取一次，
    // 之后名字作为文本冻结在历史消息里，切换视角或自动播放推进都不改旧消息。
    function chatCurrentAuthor() {
      if (isExample()) {
        const name = citeSources[0]?.author;
        return name ? "示例 · 资料来自 " + name : "示例 · 刘看山";
      }
      if (currentMood === "observation") return MOOD_META.observation.status;
      if (currentMood === "companion") return "第三方 AI 补充";
      // 讲解的作者没有看过用户的照片，回看时也要把两部分的来源分清。
      const creditName = name => responseVisualNote ? "AI 看图 · 讲解参考 " + name : name;
      try {
        const list = Array.isArray(activePerspectives) ? activePerspectives : [];
        const active = list.find(row => row && row.active);
        if (active && active.author) return creditName(String(active.author).trim());
      } catch {}
      try {
        if (lastSourceAuthor) return creditName(String(lastSourceAuthor).trim());
      } catch {}
      try {
        const credit = (el("source-credit")?.textContent || "").trim();
        if (credit) {
          const tail = credit.split("·").map(s => s.trim()).filter(Boolean).pop();
          if (tail && tail !== "知乎原文" && tail !== "知乎·知识发现") return creditName(tail);
        }
      } catch {}
      return "";
    }

    function currentVisionNotice() {
      return guide.getAttribute("data-point-unclear") === "true" && guide.getAttribute("data-offline-offer") === "true"
        ? (el("reply").textContent || "").trim() : "";
    }

    // 连续无名点选没有用户气泡分隔。只在当前卡正显示同一提示时，暂时隐藏紧挨着的快照。
    function dedupeVisionNotice() {
      const last = chatList.lastElementChild;
      if (last?.hasAttribute("data-vision-notice")) {
        last.hidden = last.getAttribute("data-vision-notice") === currentVisionNotice();
      }
    }

    // 一轮结束 = 下一次用户动作开始前：此刻 #guide-nudge / #reply 还是上一轮的内容，
    // 快照成 data-kind="guide" + "reply" 两条历史消息，编号沿用刚结束的那一轮。
    function chatSnapshotPrevious() {
      if (chatRound <= 0) return;
      const guideText = (el("guide-nudge")?.textContent || "").trim();
      const replyText = (el("reply")?.textContent || "").trim();
      const notice = currentVisionNotice();
      const last = chatList.lastElementChild;
      if (last?.hasAttribute("data-vision-notice")) {
        last.hidden = false;
        if (last.getAttribute("data-vision-notice") === notice) return;
      }
      if (currentMood === "stopped" || guide.getAttribute("data-point-unclear") === "true" || guide.getAttribute("data-lookup-outcome")) {
        // 停止或未识别的提示没有知乎答主。合并这一轮的卡片和引导，供下一轮回看。
        const history = [...new Set([replyText, guideText].filter(Boolean))].join(" ");
        if (history) chatAppendMessage("kanshan", "guide", history, chatRound, "刘看山");
        if (notice && history === notice) chatList.lastElementChild.setAttribute("data-vision-notice", notice);
        return;
      }
      // guide 是看山的引导语，名字固定「刘看山」；reply 是当前答主的讲稿，名字取快照这一刻的答主。
      const author = chatCurrentAuthor();
      if (guideText) chatAppendMessage("kanshan", "guide", guideText, chatRound, "刘看山");
      if (replyText) chatAppendMessage("kanshan", "reply", replyText, chatRound, author || "答主");
    }

    const pointPlaceholder = text => !text || /^这里[。.]?$/.test(text);

    // 只处理程序生成的空点位。键入或说出的“这里”也是用户原话。
    function chatUserAction(kind, text) {
      chatUnread(false);
      chatSnapshotPrevious();
      chatRound += 1;
      const display = String(text == null ? "" : text).trim();
      const unnamed = kind === "point" && pointPlaceholder(display);
      const textEl = homeClient && unnamed ? null
        : chatAppendMessage("user", kind, unnamed ? "这里" : display, chatRound);
      chatPendingPoint = unnamed ? {textEl} : null;
      if (chatToggle) chatToggle.hidden = !isMobileViewport();
      chatScrollBottom(true);
      return textEl;
    }

    // 点照片落点时名称要等识别结果：present() 里 currentLabel / #reply-heading 落地后补全。
    const CHAT_GENERIC_HEADINGS = new Set([
      "你发现了什么？", "一起看看这张图。", "让我看看。", "再找一次？",
      "这个细节", "还没看清", "光线有点暗", "画面有点模糊", "可以再指近一点"
    ]);
    function chatRecognizedPointName() {
      if (missingName) return "";
      const fromVar = String(currentLabel || "").trim();
      if (fromVar) return fromVar;
      const heading = String(el("reply-heading")?.textContent || "").trim();
      if (heading && !CHAT_GENERIC_HEADINGS.has(heading)) return heading;
      return "";
    }
    function chatFinalizePointName() {
      if (!chatPendingPoint) return;
      const name = chatRecognizedPointName();
      if (name && !pointPlaceholder(name) && !CHAT_GENERIC_HEADINGS.has(name)) {
        if (chatPendingPoint.textEl) chatPendingPoint.textEl.textContent = name;
        else chatAppendMessage("user", "point", name, chatRound);
        chatScrollBottom(true);
      }
      chatPendingPoint = null;
    }

    // 换图 / 回到实时画面：线程清空重开，轮次归零，浮标重新隐藏。
    function chatClear() {
      chatUnread(false);
      chatList.replaceChildren();
      chatRound = 0;
      chatPendingPoint = null;
      chatVoiceDraft = false;
      if (chatToggle) chatToggle.hidden = !isMobileViewport();
    }

    function openChat() {
      chatUnread(false);
      resetResultScroll();
      if (call) call.setAttribute("data-chat-full", "true");
      chatToggle.setAttribute("aria-expanded", "true");
      if (typeof requestFrame === "function") {
        requestFrame(() => { chatScrollBottom(true); });
      }
    }
    chatToggle.addEventListener("click", openChat);
    chatClose.addEventListener("click", () => {
      if (call) call.removeAttribute("data-chat-full");
      chatToggle.setAttribute("aria-expanded", "false");
      if (typeof exitTalking === "function") exitTalking();
      if (typeof requestFrame === "function") {
        requestFrame(() => { layoutFrame(); publishToolsRect(); parkMascot(); });
      }
    });

    // ── 通话式背景层：实时摄像头 / 冻结帧 / 静态图 ───────────────
    let mode = "still";          // still | camera
    let frozen = false;          // camera 模式下当前帧已冻结
    let frameFromCamera = false; // 后端当前这张图是不是摄像头抓的
    let stream = null;
    let facing = readCameraFacing();
    let capturing = false;
    let cameraAttempt = 0;
    let openingCamera = false;
    let grantedMicStream = null;  // 手动选择开启麦克风后，留给下一次语音提问。

    // ── 灵动岛与提示 ───────────────────────────────────────────
    // intro 首屏标题 · idle 只剩状态与控制 · busy 进度卡 · bubble 小气泡 · sheet 讲稿纸
    let islandState = "intro";
    let heroSeen = false; // 首屏大标题只在第一次点选前出现
    let bubbleTimer = 0;
    let nudgeOutTimer = 0;   // 收起时「刘看山」那条的出场动画：播完才真正隐藏
    let talking = 0;
    let narrating = false;
    let talkingSpans = [];
    const RESTORED_DRAFT_NOTICE = "图片已恢复，刚才的问题还没发出。点发送就能继续问。";
    let toastTimer = 0;

    // ── 刘看山的位置：停靠在岛右端，点选后跑到点击处 ────────────
    let mascotAway = false;
    let mascotPinned = false; // 用户亲手拖过，先停在外面
    let mascotDrag = null;
    let mascotPos = null;
    let mascotTarget = null;  // 点击处的屏幕坐标
    let moveTimer = 0;
    let landTimer = 0;
    let homeTimer = 0;

    function toast(text, duration = 3200) {
      cancelLater(toastTimer);
      toastTimer = 0;
      uploadError.textContent = text || "";
      uploadError.hidden = !text;
      if (text) toastTimer = later(() => toast(""), duration);
    }

    // 横幅与家长门禁共用健康检查结果，避免每个页面单独轮询。
    const netBanner = el("net-banner");
    let netIssue = "";
    function setNet(kind) {
      if (!netBanner) return;
      netIssue = kind;
      netBanner.hidden = !kind;
      const child = call.getAttribute("data-user-mode") !== "parent";
      netBanner.textContent = !kind ? "" : kind === "offline"
        ? (child ? "网络断了，请家长帮忙看看。" : "网络断了，请检查网络连接。")
        : (child ? "服务暂时连不上，请家长帮忙看看。" : "服务暂时连不上，请稍后再试。");
    }
    window.addEventListener("offline", () => setNet("offline"));
    window.addEventListener("pointatlas:health", event => {
      if (typeof navigator !== "undefined" && navigator.onLine === false) setNet("offline");
      else setNet(event.detail?.ok ? "" : "service");
    });

    // 提示行只在需要你动手时出现（冻结、重试、键盘点选、放大），平时不占岛面。
    const ACTIONABLE = /回实时|回到实时|重试|回车|放大/;
    function syncNote() {
      note.hidden = busy || !ACTIONABLE.test(hintEl.textContent || "");
    }

    function setHint(text) {
      hintEl.textContent = text;
      syncNote();
    }

    // ── 刘看山小窗 ─────────────────────────────────────────────
    // 气泡别跑出屏幕：它右对齐挂在看山头顶，看山一停在画面左边/上边，半句话就被屏幕裁掉了。
    // 量出越界的差值写进 --whisper-dx / --whisper-dy（CSS 里用负 margin 把它推回来）。
    function clampWhisper() {
      const el = whisperEl;
      if (!el || !el.style || typeof el.style.setProperty !== "function") return;
      if (avatar.getAttribute("data-whisper-open") !== "true") return;
      if (typeof el.getBoundingClientRect !== "function") return;
      const vw = window.innerWidth || 0, vh = window.innerHeight || 0;
      if (!vw || !vh) return;
      el.style.setProperty("--whisper-dx", "0px");
      el.style.setProperty("--whisper-dy", "0px");
      if (typeof el.removeAttribute === "function") { el.removeAttribute("data-below"); el.removeAttribute("data-side"); }
      let r = el.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const m = 8;   // 离屏幕边留一口气
      // 头顶放不下（看山贴着屏幕上沿）：翻到脚下，别压在他脸上
      if (r.top < m && typeof el.setAttribute === "function") {
        if (avatar.getAttribute("data-talking") === "true") {
          // 讲述时圆框放大，头顶常常就贴着屏幕上沿：翻到脚下会压住脸和卡片正文，改放到圆框右侧
          el.setAttribute("data-side", "true");
          r = el.getBoundingClientRect();
          if (!r.width || !r.height) return;
          if (r.right > vw - m) {   // 右边也放不下（很少见）：还是翻到脚下
            el.removeAttribute("data-side");
            el.setAttribute("data-below", "true");
            r = el.getBoundingClientRect();
            if (!r.width || !r.height) return;
          }
        } else {
          el.setAttribute("data-below", "true");
          r = el.getBoundingClientRect();
          if (!r.width || !r.height) return;
        }
      }
      let dx = 0, dy = 0;
      if (r.left < m) dx = m - r.left;
      else if (r.right > vw - m) dx = vw - m - r.right;
      if (r.top < m) dy = m - r.top;
      else if (r.bottom > vh - m) dy = vh - m - r.bottom;
      if (dx) el.style.setProperty("--whisper-dx", Math.round(dx) + "px");
      if (dy) el.style.setProperty("--whisper-dy", Math.round(dy) + "px");
    }
    // 气泡只在「位置真的变了」的时候夹一次：开气泡、placeMascot、layoutChanged、看他落定（transitionend）。
    // 不再开着气泡每帧量——飞行途中那一下可能短暂出屏，代价是每帧多两次 getBoundingClientRect。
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
      clampWhisper();
      if (duration > 0 && typeof setTimeout === "function") {
        whisperTimer = setTimeout(() => {
          avatar.setAttribute("data-whisper-open", "false");
        }, duration);
      }
    }
    // 看他落定那一刻再夹一次：回弹、飘动这些靠 CSS 过渡走的位移不走 placeMascot
    if (typeof avatar.addEventListener === "function") {
      avatar.addEventListener("transitionend", event => {
        if (event && event.propertyName && event.propertyName !== "transform") return;
        clampWhisper();
      });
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

    // 停靠位：有「看山想问」那张卡时，家就是他头像框里；没有卡就站在岛左上角
    // （头像框在左边，站在左侧时进出框的位移最短，衔接最顺）。
    function frameBox() {
      const slot = frameEl();
      return slot && slot.getClientRects().length ? slot.getBoundingClientRect() : null;
    }
    function islandStandSpot() {
      const box = island.getBoundingClientRect();
      const size = mascotSize();
      // 横屏矮视口底部要避开工具条：留出更大的安全距离。
      const foot = window.innerWidth >= 640 && window.innerHeight <= 559 ? 70 : 14;
      if (isMobileViewport() && islandState === "sheet" && call.getAttribute("data-chat-full") !== "true") {
        // 根据讲稿的实际位置停在底部工具区，横屏时跟随左侧照片。
        const frame = stage.getBoundingClientRect();
        if (frame.right <= box.left) return {x: frame.left + 10, y: Math.min(frame.bottom - size - 6, window.innerHeight - size - foot)};
        if (window.innerHeight >= 560) return {x: box.left + 6, y: box.bottom};
      }
      const rawY = box.top - size + 6;
      // 桌面双栏下 .island 紧贴 52px 顶栏（rawY < 62 会被顶栏吃掉）：
      // 改为站在左栏内、底部输入条上方安全位置，避免被顶栏裁切或压住左上角控件。
      if (box.top > 0 && rawY < 62) {
        const dockEl = el("dock");
        const dockTop = dockEl ? dockEl.getBoundingClientRect().top : 0;
        const vh = typeof window !== "undefined" && typeof window.innerHeight === "number" ? window.innerHeight : 860;
        // 失败态 #note 也可能顶上来：按上方可见元素动态算安全位置，别让看山把它压住。
        const topOf = n => n && n.getClientRects?.().length ? n.getBoundingClientRect().top : Infinity;
        const stackTop = Math.min(topOf(el("note")), topOf(el("dock-above")), dockTop || Infinity);
        const safeY = Number.isFinite(stackTop) && stackTop > 160 ? Math.max(68, stackTop - size - 10) : Math.max(68, Math.round(vh * 0.45));
        return {x: Math.max(16, box.left + 16), y: safeY};
      }
      const vhNow = typeof window !== "undefined" && typeof window.innerHeight === "number" ? window.innerHeight : 860;
      const clampedY = box.height <= 4 ? Math.min(vhNow - size - foot, rawY) : rawY;
      return {x: box.left + 6, y: clampedY};
    }
    function homeSpot() {
      const rect = frameBox();
      const size = mascotSize();
      if (rect) return {x: rect.left + (rect.width - size) / 2, y: rect.top + (rect.height - size) / 2};
      return islandStandSpot();
    }
    // 3D 站在外面（没进框）时站哪儿：岛左上角——和「框不在时」同一个位置，框在不在他都站这儿
    function outSpot() {
      return islandStandSpot();
    }
    // 起跳位：优先站在岛的左外侧、跟头像框齐高；左边实在放不下（双栏下岛贴着左边缘），
    // 就站到框的正上方（离框最近，蹦下去就是一小段弧）。
    // 位置一律按「框」算：早先拿窗口宽高去夹，结果每次都被钉到屏幕角上，看着像先跑到角上再跳回来。
    function approachSpot() {
      const rect = frameBox();
      const size = mascotSize();
      if (!rect) return homeSpot();
      const box = island.getBoundingClientRect();
      const side = box.left - size * 0.62;
      if (side >= 6) return {x: side, y: rect.top + rect.height / 2 - size * 0.86};
      return {x: rect.left + (rect.width - size) / 2, y: Math.max(6, rect.top - size + 8)};
    }

    function placeMascot(x, y) {
      mascotPos = {x, y};
      showMascot();
      avatar.style.transform = "translate(" + Math.round(x) + "px, " + Math.round(y) + "px)";
      // 不是拖拽带过来的位移（回家、跑去点位、跟随）：不再「站稳」，恢复原来的呼吸感
      if (avatar.getAttribute("data-dragging") !== "true") avatar.removeAttribute("data-stand");
      clampWhisper();   // 他挪了，气泡跟着挪：别让它被屏幕裁掉
    }

    // ── 看山的家 = 「看山想问」左边那个头像框 ─────────────────
    // 同一时刻画面上只能有一只看山：在家时缩在框里、大只的那个收起来；
    // 出门问问题时空框、大只的那个在外面跑，回来再缩进框里。
    let mascotInFrame = false;   // 大只的那个是否已经停进框里
    let frameHead = false;       // 框里那颗脑袋是否亮着（出门时灭、缩进去之后才亮）
    let diving = false;          // 正在蓄力/蹦进框：期间布局变化别插手中断
    let leavingUntil = 0;        // 刚出门：这段时间内别把他又塞回框里
    let diveTimer = 0;
    let diveToken = 0;           // 蹦进框的帧循环凭据：作废后还在排队的帧回调自己收摊
    let pendingRun = 0;          // 「从框里长出来再跑」的延迟起跑
    let pendingSpot = null;
    let awaitReveal = 0;
    let liveHold = false;        // 2D 正在缩下去：这 200ms 还留着它，别一刀切掉
    let pendingReveal = null;    // 等他入框之后才把两张卡一起弹出来
    let popPlaying = false;      // 两张卡正在「弹出来」：这一拍只许播一次
    let landedAt = 0;            // 上一次落进框的时刻：刚落定时别因为一次抖动就把他又拽出门
    let homeWhenSheet = false;   // 把「回家」排到讲稿纸展开之后
    // 设置卡和主内容框互斥：打开设置时头像框会跟着主内容一起收起来。
    // 这期间看山不能因为「框没了 / 框又回来了」被改状态（3D 被切成 2D、站在外面的被按进框里），
    // 所以打开那一刻先记下他在干什么，收起时照着分类恢复。
    let settingsHold = false;    // 设置打开期间：冻结看山的状态机
    let mascotHold = null;       // 打开设置那一刻的状态：{inFrame: 缩在框里(2D), talking: 正在圆框里用 3D 讲}
    let stayOut = false;         // 从设置回来时他本来就是 3D 站在外面：保持站在外面，别按进框里
    let talkingHome = false;     // 讲述中：头像框放大出卡，框里交给 3D 说话
    let talkingOut = false;      // 讲完的交接正在进行（3D 跟着圆框缩 → 交叉渐变）：这期间别让 parkMascot 插一脚
    let talkRestWidth = 32;      // 本轮头像原宽。照片对话里它固定，旧布局会在讲话时放大。
    let talkToken = 0;           // 上一轮的淡出、超时回调不能收走新一轮角色
    let artScale = 1;            // 3D 画布当前被 CSS 放大 / 缩小了多少：缓冲尺寸按它给，放大时才不糊
    const CHARGE_MS = 115;
    // 卡在 DOM 里就算（busy / 气泡态卡整体隐藏时它没有 rects，状态仍要记着）
    function frameEl() {
      if (typeof document === "undefined" || typeof document.querySelector !== "function") return null;
      return document.querySelector(".nudge-avatar");
    }
    function frameShown() {
      const slot = frameEl();
      return !!(slot && slot.getClientRects().length);
    }
    // 3D 画布是 position:fixed，不受 .island-inner 滚动裁剪；讲述时把 pip 按滚动视口
    // （吸顶「对话记录」栏下方）动态裁一刀，滚出面板的部分自然消失，不会悬在面板外。
    function clearTalkClip() {
      if (avatar.style && avatar.style.clipPath) avatar.style.clipPath = "";
    }
    function clipTalkingToScrollport(ring) {
      const inner = chatIslandInner;
      if (!inner || typeof inner.getBoundingClientRect !== "function") { clearTalkClip(); return; }
      const cs = typeof getComputedStyle === "function" ? getComputedStyle(inner) : null;
      if (!cs || cs.overflowY === "visible") { clearTalkClip(); return; }
      const box = inner.getBoundingClientRect();
      if (!box || !box.width || !box.height) { clearTalkClip(); return; }
      const head = chatHead && typeof chatHead.getClientRects === "function" && chatHead.getClientRects().length
        ? chatHead.getBoundingClientRect() : null;
      const clipTop = Math.max(box.top, head ? head.bottom : box.top);
      // 放大后的圆框可能在 pip 外面（画布底部对齐）。此时 inset 必须保留负值，
      // 否则滚到边缘时会按 pip 的上沿切掉整张脸，而不是按聊天区域的上沿裁剪。
      if (ring.bottom <= clipTop || ring.top >= box.bottom || ring.right <= box.left || ring.left >= box.right) {
        avatar.style.clipPath = "inset(50%)";
        return;
      }
      const rec = avatar.getBoundingClientRect();
      const insets = [clipTop - rec.top, rec.right - box.right, rec.bottom - box.bottom, box.left - rec.left];
      avatar.style.clipPath = "inset(" + insets.map(px => px.toFixed(1) + "px").join(" ") + ")";
    }
    // 卡重新出现/隐藏时把「框里的脑袋」同步回来，别出现两只看山
    function syncFrameLive() {
      const slot = frameEl();
      const inFrame = mascotInFrame ? "true" : "false";
      if (avatar.getAttribute("data-inframe") !== inFrame) avatar.setAttribute("data-inframe", inFrame);
      if (slot) {
        const live = (frameHead || liveHold) ? "true" : "false";
        if (slot.getAttribute("data-live") !== live) slot.setAttribute("data-live", live);
        // 2D 收起来了：下次再亮时照常从框底浮上来（交叉渐变只用于讲完那一次交接）
        if (live === "false" && slot.hasAttribute("data-xfade")) slot.removeAttribute("data-xfade");
      }
    }
    // 答案还没领回来（他在跑、在蹦、还没落进框）：正文／追问／小票先不露面，
    // 等他归位、两张卡弹出的同一拍再一起出现（见 revealCards）
    function bodyWait(on) {
      if (typeof document === "undefined" || typeof document.querySelector !== "function") return;
      const card = document.querySelector(".sheet-card");
      if (!card) return;
      const next = on ? "wait" : "in";
      if (card.getAttribute("data-body") !== next) card.setAttribute("data-body", next);
      if (!on) setHistoryFold(false);   // 正文显形这一拍：追问的历史先折起来（证据链已经收拢，不再需要那一层）
      syncVisionFloat(on);             // 2026-12-14 vision-float：等待期把进度卡+链状态挂到看山脚下（仅桌面双栏）
    }

    // ── 2026-12-15 出处追踪面板（原 vision-float 升级）────────────────────
    // 等待期把 p.reply-meta 搬进工作台顶部（进度条 / 停止按钮仍用原节点）；
    // 四列卡片按 SSE 真实阶段更新：收集 → 识别 → 知乎检索 → 标注出处。
    // 桌面为横向 Sankey 流线卡片；手机端由 CSS 直接铺成窗口。
    let vfActive = false;
    let vfWanted = false;
    let vfTimer = 0;
    let vfBar = null;
    let vfMirror = null;
    let vfMeta = null;
    let vfMetaParent = null;
    let vfMetaNext = null;
    let vfLink = null;
    let vfLinkLine = null;
    let vfLinkDot = null;
    let vfTitle = null;
    let vfStatus = null;
    let vfMd5 = null;
    let vfMetaSlot = null;
    let vfCards = {collect: [], recognize: [], search: [], verify: []};
    let vfStageState = {collect: "done", recognize: "pending", search: "pending", verify: "pending"};
    let vfSearchCount = 0;
    let vfLastMd5 = "";
    // 等待时逐拍显示真实进度。结果到达即清空剩余动画，避免盖住讲述。
    let vfVisualQueue = [];
    let vfVisualTimer = 0;
    let vfLastVisualAt = 0;
    let vfPortNodes = new Map();
    const VF_STEP_MS = 1500;

    const VF_STAGE_LABELS = {
      collect: "收集",
      recognize: "识别",
      search: "知乎检索",
      verify: "标注出处"
    };
    const VF_LINK_ROUTES = {
      collect: [
        {from: 0, to: 0, ay: .35, by: .35, arch: -10},
        {from: 1, to: 0, ay: .30, by: .72, arch: -6},
        {from: 1, to: 1, ay: .70, by: .55, arch: 8}
      ],
      recognize: [
        {from: 0, to: 0, ay: .35, by: .35, arch: -8},
        {from: 0, to: 0, ay: .65, by: .65, arch: 8},
        {from: 1, to: 1, ay: .35, by: .35, arch: -8},
        {from: 1, to: 1, ay: .65, by: .65, arch: 8}
      ],
      search: [
        {from: 0, to: 0, ay: .35, by: .35, arch: -7},
        {from: 1, to: 1, ay: .35, by: .35, arch: -6},
        {from: 1, to: 1, ay: .65, by: .65, arch: 9}
      ],
      verify: [
        {from: 0, to: 2, ay: .72, by: .35, arch: -9},
        {from: 1, to: 2, ay: .88, by: .68, arch: 7}
      ]
    };
    const VF_LINK_NEXT = {collect: "recognize", recognize: "search", search: "verify", verify: "verify"};
    const VF_TRACK_ROUTES = [
      {fromStage: "collect", from: 0, toStage: "verify", to: 2, ay: .25, by: .25},
      {fromStage: "collect", from: 1, toStage: "verify", to: 1, ay: .75, by: .75},
      {fromStage: "recognize", from: 0, toStage: "verify", to: 0, ay: .25, by: .25},
      {fromStage: "collect", from: 0, toStage: "search", to: 0, ay: .75, by: .75},
      {fromStage: "recognize", from: 1, toStage: "verify", to: 2, ay: .50, by: .50},
      {fromStage: "search", from: 0, toStage: "verify", to: 1, ay: .50, by: .50}
    ];

    function vfSetStatus(text, state) {
      if (vfStatus) {
        vfStatus.textContent = text;
        vfStatus.setAttribute?.("data-state", state || "running");
      }
    }

    function vfSetTitle(text) {
      if (vfTitle && text) vfTitle.textContent = text;
    }

    function vfNormalizeCards(stage) {
      const list = Array.isArray(vfCards[stage]) ? vfCards[stage] : [];
      if (!list.length) {
        const placeholders = {
          collect: [{title: "当前画面", meta: "已锁定取景画面", state: "done"}],
          recognize: [
            {title: "等待识图", meta: "图片进入队列后开始辨认", state: "pending"},
            {title: "识别结果", meta: "认出后显示细节名称", state: "pending"}
          ],
          search: [
            {title: "等待检索", meta: "将用认出结果查找知乎内容", state: "pending"},
            {title: "知乎候选", meta: "命中后列出原文与答主", state: "pending"}
          ],
          verify: [
            {title: "等待出处", meta: "找到合适的原文后附上链接", state: "pending"},
            {title: "出处编号", meta: "根据作者、标题和链接生成", state: "pending"}
          ]
        };
        vfCards[stage] = placeholders[stage];
      }
      // 每列只保留最近 4 张，避免连续多轮检索把窗口无限撑高。
      if (vfCards[stage].length > 4) vfCards[stage] = vfCards[stage].slice(-4);
      return vfCards[stage];
    }

    function vfRenderStage(stage) {
      const box = el("vf-col-" + stage);
      if (!box) return;
      const cards = vfNormalizeCards(stage);
      if (typeof box.replaceChildren === "function") box.replaceChildren();
      else if (Array.isArray(box.children)) box.children.length = 0;
      for (const item of cards) {
        const card = document.createElement("div");
        card.className = "vf-card";
        card.setAttribute("data-state", item.state || "pending");
        const title = document.createElement("span");
        title.className = "vf-card-title";
        title.textContent = item.title || "";
        const meta = document.createElement("span");
        meta.className = "vf-card-meta";
        meta.textContent = item.meta || "";
        card.append(title, meta);
        box.append(card);
      }
      let section = box.parentNode || null;
      if (!section || !section.classList?.contains?.("vf-col")) {
        try { section = vfBar?.querySelector?.(`[data-vf-stage="${stage}"]`) || section; } catch {}
      }
      if (section?.setAttribute) section.setAttribute("data-state", vfStageState[stage] || "pending");
    }

    function vfRenderStageSections() {
      for (const stage of Object.keys(vfCards)) {
        const col = el("vf-col-" + stage);
        let section = null;
        try { section = col?.closest?.(".vf-col") || col?.parentNode; } catch {}
        if (section?.setAttribute) section.setAttribute("data-state", vfStageState[stage] || "pending");
        vfRenderStage(stage);
      }
      vfRefreshBands();
    }

    function vfClearLinks() {
      const bar = vfBar || el("vision-float");
      if (!bar || typeof bar.querySelectorAll !== "function") return;
      let groups = [];
      try { groups = Array.from(bar.querySelectorAll(".vf-link-group.is-on")); } catch { groups = []; }
      for (const group of groups) group.classList?.remove?.("is-on");
      let portLayer = null;
      try { portLayer = bar.querySelector(".vf-port-layer"); } catch { portLayer = null; }
      if (portLayer?.replaceChildren) portLayer.replaceChildren();
      else if (portLayer && typeof portLayer.removeChild === "function") {
        while (portLayer.firstChild) portLayer.removeChild(portLayer.firstChild);
      }
      vfPortNodes.clear();
      const flow = vfBar ? el("vf-flow") : null;
      if (flow && Number.isFinite(Number(flow.offsetWidth))) void flow.offsetWidth;
    }

    // 相邻两列按从上到下的顺序配对。同一张卡需要分流或汇合时才错开端点。
    function vfAdjacentRoutes(left, right) {
      if (!left || !right) return [];
      const count = Math.max(left, right);
      const result = Array.from({length: count}, (_, i) => ({
        from: Math.floor(i * left / count), to: Math.floor(i * right / count)
      }));
      for (const [key, axis] of [["from", "ay"], ["to", "by"]]) {
        for (const route of result) {
          const siblings = result.filter(item => item[key] === route[key]);
          route[axis] = .5 + (siblings.indexOf(route) - (siblings.length - 1) / 2) * .65 / siblings.length;
        }
      }
      return result;
    }

    function vfLayoutLinks() {
      if (!vfBar || typeof vfBar.querySelectorAll !== "function") return;
      const flow = el("vf-flow");
      if (!flow || typeof flow.getBoundingClientRect !== "function") return;
      const flowRect = flow.getBoundingClientRect();
      if (!flowRect || !(flowRect.width > 0 && flowRect.height > 0)) return;
      let svg = null;
      try { svg = flow.querySelector(".vf-flow-lines"); } catch { svg = null; }
      if (svg?.setAttribute) svg.setAttribute("viewBox", `0 0 ${Math.round(flowRect.width)} ${Math.round(flowRect.height)}`);
      let portLayer = null;
      try { portLayer = flow.querySelector(".vf-port-layer"); } catch { portLayer = null; }
      if (portLayer?.setAttribute) portLayer.setAttribute("viewBox", `0 0 ${Math.round(flowRect.width)} ${Math.round(flowRect.height)}`);

      const rectsByStage = {};
      for (const stage of Object.keys(VF_LINK_NEXT)) {
        let box = null;
        try { box = flow.querySelector("#vf-col-" + stage); } catch { box = null; }
        let cards = [];
        try { cards = box && typeof box.querySelectorAll === "function" ? Array.from(box.querySelectorAll(".vf-card")) : []; }
        catch { cards = []; }
        rectsByStage[stage] = cards
          .map(card => card && typeof card.getBoundingClientRect === "function" ? card.getBoundingClientRect() : null)
          .filter(rect => rect && rect.width > 0 && rect.height > 0);
      }

      let groups = [];
      try { groups = Array.from(vfBar.querySelectorAll(".vf-link-group")); } catch { groups = []; }
      const ensurePort = (kind, cx, cy, path, key, active) => {
        if (!portLayer || typeof document === "undefined" || typeof document.createElementNS !== "function") return;
        let port = vfPortNodes.get(key);
        if (!port) {
          port = document.createElementNS("http://www.w3.org/2000/svg", "circle");
          port.setAttribute("class", "vf-port vf-port-" + kind);
          const rawWidth = parseFloat(path.style?.getPropertyValue?.("--vf-width") || "14px") || 14;
          port.setAttribute("r", Math.max(3.6, Math.min(4.8, rawWidth * .2)).toFixed(1));
          const delay = path.style?.getPropertyValue?.("--vf-delay") || "0ms";
          const duration = path.style?.getPropertyValue?.("--vf-duration") || "1.15s";
          port.style?.setProperty?.("--vf-delay", delay);
          port.style?.setProperty?.("--vf-duration", duration);
          port.style?.setProperty?.(
            "--vf-port-color",
            path.classList?.contains?.("is-violet") ? "#756ee8"
              : path.classList?.contains?.("is-slate") ? "#6682ea" : "#4f73e8"
          );
          vfPortNodes.set(key, port);
          portLayer.append(port);
        }
        port.setAttribute("cx", cx.toFixed(1));
        port.setAttribute("cy", cy.toFixed(1));
        if (active) port.classList?.add?.("is-on");
        else port.classList?.remove?.("is-on");
      };

      const applyRoute = (path, route, defaultFrom, defaultTo, portKey = "", active = false) => {
        if (!path || !route) return;
        const fromStage = route.fromStage || defaultFrom;
        const toStage = route.toStage || defaultTo;
        const fromCards = rectsByStage[fromStage] || [];
        const toCards = rectsByStage[toStage] || [];
        if (!fromCards.length || !toCards.length) return;
        const a = fromCards[route.from % fromCards.length];
        const b = toCards[route.to % toCards.length];
        const sx = Math.max(0, a.right - flowRect.left - 2);
        const sy = Math.max(0, a.top - flowRect.top) + a.height * route.ay;
        const tx = Math.min(flowRect.width, b.left - flowRect.left + 2);
        const ty = Math.max(0, b.top - flowRect.top) + b.height * route.by;
        const span = Math.max(34, Math.abs(tx - sx));
        const wideLayout = typeof window !== "undefined" && Number(window.innerWidth) >= 900;
        // 接点处水平出入，控制点不超过两列间距的一半，窄列也不会出现折返。
        const bend = homeClient ? (tx - sx) * .5 : wideLayout ? Math.max(48, span * .72) : Math.max(52, span * .5);
        const baseArch = Number.isFinite(Number(route.arch)) ? Number(route.arch) : 0;
        const arch = baseArch * (wideLayout ? 1.35 : 1);
        const c1y = homeClient ? sy : sy + (ty - sy) * .16 + arch;
        const c2y = homeClient ? ty : sy + (ty - sy) * .84 + arch;
        path.setAttribute?.(
          "d",
          `M${sx.toFixed(1)} ${sy.toFixed(1)} C${(sx + bend).toFixed(1)} ${c1y.toFixed(1)} ${(tx - bend).toFixed(1)} ${c2y.toFixed(1)} ${tx.toFixed(1)} ${ty.toFixed(1)}`
        );
        if (portKey) {
          ensurePort("start", sx, sy, path, portKey + ":start", active);
          ensurePort("end", tx, ty, path, portKey + ":end", active);
        }
      };

      for (const group of groups) {
        const key = group.getAttribute?.("data-vf-link") || "";
        const next = VF_LINK_NEXT[key];
        const routes = homeClient
          ? vfAdjacentRoutes(rectsByStage[key]?.length, key === next ? 0 : rectsByStage[next]?.length)
          : VF_LINK_ROUTES[key];
        if (!routes) continue;
        let paths = [];
        try { paths = Array.from(group.querySelectorAll(".vf-line")); } catch { paths = []; }
        const active = !!group.classList?.contains?.("is-on");
        // 每列最多四张；按实际数量补齐或撤下连接，不能循环复用同一对起点和终点。
        if (homeClient && paths.length && paths.length < routes.length) {
          while (paths.length < routes.length) {
            const extra = paths[0].cloneNode(false);
            group.append(extra);
            paths.push(extra);
          }
        }
        paths.forEach((path, index) => {
          if (homeClient && index >= routes.length) {
            path.removeAttribute("d");
            for (const end of ["start", "end"]) vfPortNodes.get(key + ":" + index + ":" + end)?.classList.remove("is-on");
            return;
          }
          applyRoute(
            path,
            routes[index % routes.length],
            key,
            VF_LINK_NEXT[key] || "verify",
            key + ":" + index,
            active
          );
        });
      }

      if (homeClient) return;
      let tracks = [];
      try { tracks = Array.from(flow.querySelectorAll(".vf-track")); } catch { tracks = []; }
      tracks.forEach((path, index) => {
        applyRoute(
          path,
          VF_TRACK_ROUTES[index % VF_TRACK_ROUTES.length],
          "collect",
          "verify"
        );
      });
    }

    function vfRefreshBands() {
      const bar = vfBar || el("vision-float");
      if (!bar || typeof bar.querySelectorAll !== "function") return;
      let groups = [];
      try { groups = Array.from(bar.querySelectorAll(".vf-link-group")); } catch { groups = []; }
      if (!groups.length) return;
      // 四组流线跟着真实阶段逐组出现；组内每条线再由 CSS --vf-delay 错开绘制。
      const reached = {
        collect: vfStageState.recognize !== "pending",
        recognize: vfStageState.search !== "pending",
        search: vfStageState.verify !== "pending",
        verify: vfStageState.verify === "done" || vfStageState.verify === "warn"
      };
      for (const group of groups) {
        const key = group.getAttribute?.("data-vf-link") || "";
        const on = !!reached[key];
        if (on) group.classList?.add?.("is-on");
        else group.classList?.remove?.("is-on");
      }
      vfLayoutLinks();
    }

    function vfRenderAll() {
      if (!vfActive) return;
      vfSetStatus(
        vfStatus?.textContent || "查找中",
        vfStatus?.getAttribute?.("data-state") || "running"
      );
      vfRenderStageSections();
      vfSyncChain();
    }

    function vfCardStateDone(stage, exceptLast = false) {
      const list = vfCards[stage] || [];
      const end = exceptLast ? Math.max(0, list.length - 1) : list.length;
      for (let i = 0; i < end; i += 1) {
        if (list[i].state === "running" || list[i].state === "pending") list[i].state = "done";
      }
    }

    function vfAddCard(stage, card) {
      if (!Array.isArray(vfCards[stage])) vfCards[stage] = [];
      // 同一列里还有占位 / 运行中卡片时，先把旧的运行态收成 done。
      vfCardStateDone(stage);
      if (!vfCards[stage].length && stage !== "collect") vfCards[stage] = [];
      vfCards[stage].push(card);
      if (vfCards[stage].length > 4) vfCards[stage] = vfCards[stage].slice(-4);
      if (vfActive) {
        vfRenderStage(stage);
        vfRefreshBands();
      }
    }

    function vfReplaceStage(stage, cards, state) {
      vfCards[stage] = Array.isArray(cards) ? cards : [];
      if (state) vfStageState[stage] = state;
      if (vfActive) {
        vfRenderStage(stage);
        vfRefreshBands();
      }
    }

    function vfResetPlayback() {
      cancelLater(vfVisualTimer);
      vfVisualTimer = 0;
      vfVisualQueue = [];
      vfLastVisualAt = 0;
      vfSearchCount = 0;
      vfLastMd5 = "";
      if (vfBar?.removeAttribute) vfBar.removeAttribute("data-leaving");
      vfClearLinks();
    }

    function vfKickPlayback() {
      if (!vfActive || vfVisualTimer || !vfVisualQueue.length) return;
      const wait = vfLastVisualAt ? Math.max(0, VF_STEP_MS - (Date.now() - vfLastVisualAt)) : 0;
      if (wait > 0) {
        vfVisualTimer = later(() => { vfVisualTimer = 0; vfKickPlayback(); }, wait);
        return;
      }
      const item = vfVisualQueue.shift();
      vfLastVisualAt = Date.now();
      vfApplyProgress(item.event, item.data);
      vfVisualTimer = later(() => { vfVisualTimer = 0; vfKickPlayback(); }, 0);
    }

    function vfCancelPlayback() {
      if (vfActive) vfUnmount();
    }

    function vfBeginRun(fileLabel, position) {
      vfResetPlayback();
      const example = isExample();
      // 示例与普通照片复用同一悬浮框，换图时同步还原列标题和无障碍名称。
      for (const [key, name] of [["recognize", example ? "对照位置" : "识别"], ["search", example ? "留存资料" : "知乎检索"]]) {
        const section = el("vf-col-" + key)?.parentNode;
        const label = section?.querySelector?.("h4 span")?.lastChild;
        if (label?.nodeType === 3) label.nodeValue = name;
        section?.setAttribute?.("aria-label", name);
      }
      const label = String(fileLabel || "当前画面").trim() || "当前画面";
      const px = position && Number.isFinite(Number(position.x)) ? Math.round(Number(position.x) * 100) : 50;
      const py = position && Number.isFinite(Number(position.y)) ? Math.round(Number(position.y) * 100) : 50;
      vfCards = {
        collect: [
          {title: "当前画面", meta: label, state: "done"},
          {title: "点击位置", meta: `画面坐标 ${px}% · ${py}%`, state: "done"}
        ],
        recognize: [
          {title: "等待识图", meta: "正在准备辨认你指的这一处", state: "running"},
          {title: "识别结果", meta: "认出后显示细节名称", state: "pending"}
        ],
        search: [
          {title: "等待检索", meta: "将用认出结果查找知乎内容", state: "pending"},
          {title: "知乎候选", meta: "命中后列出原文与答主", state: "pending"}
        ],
        verify: [
          {title: "等待出处", meta: "找到合适的原文后附上链接", state: "pending"},
          {title: "出处编号", meta: "根据作者、标题和链接生成", state: "pending"}
        ]
      };
      if (example) {
        vfCards.recognize = [{title: "对照示例照片", meta: "看看你指的是哪一处", state: "running"}];
        vfCards.search = [{title: "留存资料", meta: "按画面细节对照已保存的资料", state: "pending"}];
        vfCards.verify = [{title: "查看依据", meta: "展示资料标题、作者和片段", state: "pending"}];
      } else if (inspiration) {
        vfCards.collect = [{title: "奇妙问题", meta: inspiration, state: "done"}];
        vfCards.recognize = [{title: "确定主题", meta: "从卡片读取问题", state: "running"}];
        vfCards.search[0].meta = "将按问题查找知乎内容";
      }
      vfStageState = {collect: "done", recognize: "running", search: "pending", verify: "pending"};
      // 上一轮退场后 refs 已清空；新一轮开始要先直接重置 DOM 标题/状态，
      // 否则挂载瞬间会沿用上一轮的「已附出处」。
      const titleEl = vfTitle || el("vf-title");
      const statusEl = vfStatus || el("vf-status");
      const md5El = vfMd5 || el("vf-md5");
      if (titleEl) titleEl.textContent = example ? "探索示例 · 对照留存资料"
        : inspiration ? "查找问题的知乎来源" : "根据画面线索查找知乎原文";
      if (statusEl) {
        statusEl.textContent = example ? "对照中" : "查找中";
        statusEl.setAttribute?.("data-state", "running");
      }
      if (md5El) {
        md5El.hidden = true;
        md5El.textContent = "";
      }
      if (vfActive) vfRenderAll();
    }

    function vfApplyProgress(event, data) {
      if (!event) return;
      if (isExample()) {
        const step = exampleStep(event, data);
        if (!step) return;
        if (event === "stage") {
          vfCards.collect = [
            {title: "探索会话已验证", meta: "本地服务已核对示例照片", state: "done"},
            vfCards.collect[1]
          ];
        }
        const stage = step.kind === "hit" ? "verify" : step.kind === "search" ? "search" : "recognize";
        const done = step.kind === "known";
        if (stage === "verify") {
          vfStageState.search = "done";
          vfCardStateDone("search");
        }
        const state = done ? "done" : "running";
        vfCards[stage] = [{title: step.label, meta: step.value, state}];
        vfStageState[stage] = state;
        vfSetTitle("探索示例 · " + step.label);
        if (vfActive) vfRenderStageSections();
        return;
      }
      if (event === "stage" && data.stage === "vision_queue") {
        vfReplaceStage("recognize", [{title: "排队中", meta: "图片正在等待识别队列", state: "running"}], "running");
        vfStageState.collect = "done";
        vfSetTitle("图片已进入识别队列");
        return;
      }
      if (event === "stage" && data.stage === "vision") {
        vfStageState.collect = "done";
        vfReplaceStage("recognize", [{title: "正在看图", meta: "辨认你指的位置与局部细节", state: "running"}], "running");
        vfSetTitle("正在辨认画面中的细节");
        return;
      }
      if (event === "recognized") {
        const detail = String(data.detail || currentLabel || "这个细节").trim();
        vfCards.recognize = inspiration ? [{title: "问题主题", meta: detail, state: "done"}] : [
          {title: "完成识图", meta: "已辨认你指的位置", state: "done"},
          {title: "认出细节", meta: detail, state: "done"}
        ];
        vfStageState.recognize = "done";
        vfStageState.search = "running";
        vfCards.search = [
          {title: "生成检索词", meta: inspiration ? "正在整理问题关键词" : "正在把画面线索转成知乎问题", state: "running"},
          {title: "等待检索", meta: "即将检索知乎相关内容", state: "pending"}
        ];
        vfSetTitle(`已认出「${detail}」，开始检索知乎`);
        if (vfActive) { vfRenderStage("recognize"); vfRenderStage("search"); vfRefreshBands(); }
        return;
      }
      if (event === "searching") {
        vfSearchCount += 1;
        vfCards.search = vfCards.search.filter(item => item.title !== "等待检索");
        vfCardStateDone("search");
        vfCards.search.push({
          title: "检索 " + chainMark(vfSearchCount),
          meta: String(data.query || "").trim() || "按已认出的线索搜索知乎",
          state: "running"
        });
        vfStageState.search = "running";
        vfSetTitle(`正在检索知乎${data.query ? "：" + data.query : ""}`);
        if (vfActive) { vfRenderStage("search"); vfRefreshBands(); }
        return;
      }
      if (event === "matched") {
        vfCardStateDone("search");
        vfStageState.search = "done";
        vfStageState.verify = "running";
        const who = [data.title, data.author].filter(Boolean).join(" · ") || "找到匹配的知乎内容";
        vfCards.verify = [
          {title: "候选原文", meta: who, state: "done"},
          {title: "整理讲述", meta: "正在阅读候选原文片段", state: "running"}
        ];
        vfSetTitle(`正在阅读候选原文：${data.title || "匹配内容"}`);
        if (vfActive) { vfRenderStage("search"); vfRenderStage("verify"); vfRefreshBands(); }
        return;
      }
      if (event === "fallback") {
        vfCardStateDone("search");
        vfStageState.search = "done";
        vfStageState.verify = "warn";
        vfCards.verify = [
          {title: "暂无合适原文", meta: "这次没有可引用的知乎片段", state: "warn"},
          {title: "第三方 AI 补充", meta: "这段讲解由第三方 AI 生成", state: "warn"}
        ];
        vfSetTitle("暂未找到合适的原文，先听 AI 补充");
        vfSetStatus("小百科补充", "warn");
        if (vfActive) { vfRenderStage("search"); vfRenderStage("verify"); vfRefreshBands(); }
      }
    }

    function vfProgress(event, data) {
      if (!event) return;
      if (!vfActive || isExample()) {
        vfApplyProgress(event, data);
        return;
      }
      vfVisualQueue.push({event, data});
      vfKickPlayback();
    }

    function vfSourceMd5(data) {
      if (!data || typeof data !== "object") return "";
      const source = data.source && typeof data.source === "object" ? data.source : {};
      const direct = [
        data.source_md5, data.sourceMd5, data.md5, data.trace_md5, data.fingerprint,
        data.source_fingerprint, source.md5, source.source_md5, source.fingerprint
      ].find(value => typeof value === "string" && value.trim());
      return direct ? direct.trim() : "";
    }

    function vfAllowedInMode() {
      const callEl = el("call");
      const attr = callEl?.getAttribute?.("data-user-mode")
        || (typeof document !== "undefined" ? document.documentElement?.getAttribute?.("data-user-mode") : "");
      if (attr) return attr === "parent";
      try { return readUserMode() === "parent"; } catch { return false; }
    }

    function vfApplyComplete(data) {
      const status = data?.status || "";
      if (isExample()) {
        const source = responseSources(data)[0];
        const state = source ? "done" : "warn";
        const text = source ? "可点“看依据”对照留存片段" : "这次没有对应的留存片段";
        vfCards.verify = [{
          title: source ? "示例 · 留存资料" : "暂无示例依据",
          meta: source ? [source.title, source.author].filter(Boolean).join(" · ") : text,
          state
        }];
        vfStageState.verify = state;
        vfSetTitle(text);
        vfSetStatus(source ? "已附资料" : "暂无资料", state);
        if (vfActive) vfRenderStageSections();
        return;
      }
      const md5 = vfSourceMd5(data);
      if (md5) {
        vfLastMd5 = md5;
        if (vfMd5) {
          vfMd5.textContent = "出处编号 · MD5 " + md5;
          vfMd5.hidden = false;
        }
      }
      const hasSource = data?.mode !== "companion" && Array.isArray(data?.sources)
        && data.sources.some(item => item?.title && safeSourceUrl(item.url, true));
      if (data.visual_issue) {
        vfStageState = {collect: "done", recognize: "warn", search: "idle", verify: "idle"};
        const reason = data.visual_issue === "privacy" ? "保护隐私" : "这次没看清";
        vfCards.recognize = [{title: reason, meta: data.text, state: "warn"}];
        vfSetTitle(reason);
        vfSetStatus(reason, "warn");
      } else if (status === "ok" && data.narration === "visual_observation") {
        vfStageState = {collect: "done", recognize: "done", search: "idle", verify: "done"};
        vfCards.verify = [{title: "看图观察", meta: "根据当前照片回答，没有引用文章", state: "done"}];
        vfSetTitle("根据当前照片回答");
        vfSetStatus("看图观察", "done");
      } else if (status === "ok" && hasSource) {
        vfCardStateDone("verify");
        if (!vfCards.verify.length) vfCards.verify = [];
        const authorTitle = Array.isArray(data.perspectives) && data.perspectives.find(item => item && item.active)
          ? [data.perspectives.find(item => item.active).author, data.perspectives.find(item => item.active).title].filter(Boolean).join(" · ")
          : "";
        vfCards.verify.push({
          title: "已附知乎出处",
          meta: [md5 ? "MD5 " + md5 : "可打开原文对照", authorTitle].filter(Boolean).join(" · "),
          state: "done"
        });
        vfStageState = {collect: "done", recognize: "done", search: "done", verify: "done"};
        vfSetTitle("可点“看依据”对照原文片段");
        vfSetStatus("已附出处", "done");
      } else if (status === "no_match" || status === "ok") {
        vfStageState.verify = "warn";
        vfCards.verify = [
          {title: "暂无合适出处", meta: md5 ? "MD5 " + md5 : "这次没有找到合适的知乎原文", state: "warn"},
          {title: "换个问法", meta: "也可以再指一处细节", state: "warn"}
        ];
        vfSetTitle("没有找到合适的知乎出处");
        vfSetStatus("未命中", "warn");
      } else if (visionUnavailable(data)) {
        vfStageState.verify = "warn";
        vfCards.verify = [
          {title: "识图暂不可用", meta: "输入物品或部位的名字，继续探索", state: "warn"}
        ];
        vfSetTitle("告诉我它叫什么");
        vfSetStatus("等待填名", "warn");
      } else if (status === "unclear") {
        vfStageState.verify = "warn";
        vfCards.verify = [
          {title: "需要再指近一点", meta: data.detail || "还没看清你指的地方", state: "warn"},
          {title: "等待重新指选", meta: "放大后再指一次试试", state: "warn"}
        ];
        vfSetTitle("还没看清你指的细节");
        vfSetStatus("需要补充", "warn");
      } else if (status === "unavailable") {
        vfStageState.verify = "warn";
        vfCards.verify = [
          {title: "检索暂不可用", meta: "这次还没查到出处", state: "warn"},
          {title: "稍后重试", meta: "可以再试一次", state: "warn"}
        ];
        vfSetTitle("检索暂时不可用");
        vfSetStatus("暂不可用", "error");
      }
      if (vfActive) {
        vfRenderStage("verify");
        vfRenderStageSections();
      }
    }

    function vfComplete(data) {
      // 未返回来源时不补造检索、命中或出处标注事件。正文与出处卡接管结果展示。
      vfApplyComplete(data);
      syncVisionFloat(false);
    }

    // 过程窗口打开时，看山的这句话留在图下方；没说话时显示最新一拍。
    function vfSyncChain() {
      if (!vfMirror || typeof document === "undefined") return;
      const speech = avatar.getAttribute("data-whisper-open") === "true" && whisperEl.textContent?.trim();
      const nodes = !speech && el("chain")?.querySelectorAll?.("li.chain-node");
      const last = nodes && nodes[nodes.length - 1];
      let text = speech || "";
      if (last) {
        const lab = last.querySelector ? last.querySelector(".chain-label") : null;
        const val = last.querySelector ? last.querySelector(".chain-value") : null;
        const l = lab && lab.textContent ? lab.textContent.trim() : "";
        const v = val && val.textContent ? val.textContent.trim() : "";
        text = [l, v].filter(Boolean).join(" · ");
        if (!text && last.textContent) text = last.textContent.replace(/\s+/g, " ").trim();
      }
      if (!text && vfLastMd5) text = "出处编号 · MD5 " + vfLastMd5;
      if (speech) vfMirror.setAttribute("data-speaker", "kanshan");
      else vfMirror.removeAttribute("data-speaker");
      if (vfMirror.textContent !== text) vfMirror.textContent = text;
      vfMirror.hidden = !text;
      if (vfActive) vfPosition();
    }

    // 大工作台用 CSS 固定居中 / 手机铺满；只有点击点落在窗口外时才补一条细连接线。
    function vfPosition() {
      if (!vfActive || !vfBar || vfBar.hidden || !point) return;
      const anchor = pointToClient(point);
      const area = actualArea();
      if (!anchor || !area) return;
      const rect = typeof vfBar.getBoundingClientRect === "function" ? vfBar.getBoundingClientRect() : null;
      if (!rect || !(rect.width > 0 && rect.height > 0)) {
        if (vfLink) vfLink.hidden = true;
        return;
      }
      const vw = window.innerWidth || 0;
      const inside = anchor.x >= rect.left && anchor.x <= rect.right && anchor.y >= rect.top && anchor.y <= rect.bottom;
      if (inside || vw < 900) {
        if (vfLink) vfLink.hidden = true;
        return;
      }
      // 从窗口最近边出发，连到点击坐标。
      const ccx = rect.left + rect.width / 2;
      const ccy = rect.top + rect.height / 2;
      const dx = anchor.x - ccx;
      const dy = anchor.y - ccy;
      let sx = ccx, sy = ccy;
      if (Math.abs(dx) / Math.max(1, rect.width / 2) >= Math.abs(dy) / Math.max(1, rect.height / 2)) {
        sx = dx >= 0 ? rect.right : rect.left;
        sy = ccy;
      } else {
        sx = ccx;
        sy = dy >= 0 ? rect.bottom : rect.top;
      }
      if (vfLinkLine) vfLinkLine.setAttribute("d", `M${sx.toFixed(1)} ${sy.toFixed(1)} L${anchor.x.toFixed(1)} ${anchor.y.toFixed(1)}`);
      if (vfLinkDot) {
        vfLinkDot.setAttribute("cx", anchor.x.toFixed(1));
        vfLinkDot.setAttribute("cy", anchor.y.toFixed(1));
      }
      if (vfLink) vfLink.hidden = false;
    }

    function vfMount() {
      if (vfActive) return;
      const bar = el("vision-float");
      if (!bar || typeof document === "undefined" || typeof document.querySelector !== "function") return;
      if (!point || !pointToClient(point)) return;
      const meta = document.querySelector(".reply-meta");
      if (!meta || !meta.parentNode) return;
      vfActive = true;
      vfBar = bar;
      vfMirror = el("vision-float-chain");
      vfTitle = el("vf-title");
      vfStatus = el("vf-status");
      vfMd5 = el("vf-md5");
      vfMetaSlot = el("vf-meta-slot");
      vfLink = el("vision-float-link");
      vfLinkLine = el("vision-float-link-line");
      vfLinkDot = el("vision-float-link-dot");
      vfMeta = meta;
      vfMetaParent = meta.parentNode;
      vfMetaNext = meta.nextSibling;
      // 进度行进入工作台自己的槽位，不再覆盖标题。
      if (vfMetaSlot && typeof vfMetaSlot.appendChild === "function") vfMetaSlot.appendChild(meta);
      else if (bar.firstChild) bar.insertBefore(meta, bar.firstChild);
      else bar.appendChild(meta);
      if (call && call.setAttribute) call.setAttribute("data-vision-float", "true");
      bar.hidden = false;
      if (bar.setAttribute) bar.setAttribute("data-active", "true");
      if (bar.removeAttribute) bar.removeAttribute("data-leaving");
      vfClearLinks();
      vfRenderAll();
      vfKickPlayback();
      vfPosition();
      later(() => { if (vfActive) vfPosition(); }, 0);
      later(() => { if (vfActive) vfPosition(); }, 180);
      if (typeof setInterval === "function") {
        if (vfTimer) clearInterval(vfTimer);
        vfTimer = setInterval(vfSyncChain, 220);
      }
    }

    function vfUnmount() {
      if (!vfActive) return;
      vfActive = false;
      cancelLater(vfVisualTimer);
      vfVisualTimer = 0;
      vfVisualQueue = [];
      vfLastVisualAt = 0;
      if (vfTimer) { clearInterval(vfTimer); vfTimer = 0; }
      // 把 p.reply-meta 原样放回 #guide-text（原 nextSibling 还在就插它前面，否则追加）
      if (vfMeta && vfMetaParent) {
        if (vfMetaNext && vfMetaNext.parentNode === vfMetaParent && typeof vfMetaParent.insertBefore === "function") {
          vfMetaParent.insertBefore(vfMeta, vfMetaNext);
        } else if (typeof vfMetaParent.appendChild === "function") {
          vfMetaParent.appendChild(vfMeta);
        }
      }
      if (call && call.removeAttribute) call.removeAttribute("data-vision-float");
      if (vfBar) {
        vfBar.hidden = true;
        if (vfBar.removeAttribute) vfBar.removeAttribute("data-active");
        if (vfBar.removeAttribute) vfBar.removeAttribute("data-leaving");
        vfBar.style.left = "";
        vfBar.style.top = "";
        vfBar.style.width = "";
        vfBar.style.transform = "";
      }
      if (vfLink) vfLink.hidden = true;
      if (vfLinkLine) vfLinkLine.removeAttribute?.("d");
      vfMeta = null; vfMetaParent = null; vfMetaNext = null; vfMirror = null; vfBar = null;
      vfTitle = null; vfStatus = null; vfMd5 = null; vfMetaSlot = null;
      vfLink = null; vfLinkLine = null; vfLinkDot = null;
    }

    // bodyWait(true/false) 是「进入等待 / 正文显形」的唯一收口；这里对账挂载。
    function syncVisionFloat(on) {
      // 家长专属：儿童态保留原有探索讲述，不展示出处追踪流程动画。
      if (!vfAllowedInMode()) {
        vfWanted = false;
        if (vfActive) vfUnmount();
        return;
      }
      vfWanted = !!on;
      if (vfWanted) {
        vfMount();
        return;
      }
      vfUnmount();
    }
    // 视口变化时只重新对齐连接线，不做跟随看山的逐帧移动。
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("resize", () => { if (vfActive) { vfLayoutLinks(); vfPosition(); } });
      window.addEventListener("orientationchange", () => { if (vfActive) { vfLayoutLinks(); vfPosition(); } });
    }
    // ── 来源证据链 ────────────────────────────────────────────────
    // 把后端推来的真实进度画成一条看得懂的链：看图 → 认出 → 检索（可能多轮）→ 找到原文 → 读原文。
    // 口径：每一拍至少给 1 秒看清；仅展示真实事件和本轮采用的原文。正文不等待动画。
    const CHAIN_MIN_MS = 1000;
    const CHAIN_VISIBLE = 2;     // 卡片就那么高：只留最新两条，更早的收成上面一行「前面还有 N 步」
    const CHAIN_MARKS = "①②③④⑤⑥⑦⑧⑨⑩";
    const chainMark = n => CHAIN_MARKS[n - 1] || "(" + n + ")";
    const chainNode = (kind, label, value) => ({kind, label, value: String(value || "")});
    let chainSteps = [];        // 已经亮出来的节点
    let chainQueue = [];        // 还没轮到的事件
    let chainTimer = 0;
let chainDoneTimer = 0;   // 链收拢后那 300ms 的收尾定时器：换落点时要能撤掉
    let chainLastAt = 0;        // 上一拍亮出来的时刻
    let chainStatus = "";
    let chainSealed = false;    // 答案已到手：不再接新节点
    let chainCollapsed = false; // 已经收拢成一行
    let chainOpen = false;      // 用户点开了「前面还有 N 步」
    let chainSearches = 0;
    let chainOnDone = null;     // 收拢完再做的事（正文显形）
    let citeSources = [];       // 这次真正用到的知乎原文，按 ①②③ 编号

    function chainHas(kind) {
      return chainSteps.some(step => step.kind === kind) || chainQueue.some(step => step.kind === kind);
    }

    function chainReset() {
      cancelLater(chainTimer);
      chainTimer = 0;
      cancelLater(chainDoneTimer);
      chainDoneTimer = 0;
      chainSteps = [];
      chainQueue = [];
      chainLastAt = 0;
      chainStatus = "";
      chainSealed = false;
      chainCollapsed = false;
      chainOpen = false;
      chainSearches = 0;
      chainOnDone = null;
      citeSources = [];
      const box = el("chain");
      if (box) {
        if (typeof box.replaceChildren === "function") box.replaceChildren();
        box.hidden = true;
        if (typeof box.setAttribute === "function") {
          box.setAttribute("data-state", "idle");
          box.setAttribute("data-open", "false");
        }
      }
      const more = el("chain-more");
      if (more) { more.hidden = true; more.textContent = ""; }
    }

    function chainPush(node) {
      if (chainSealed || !node) return;
      chainQueue.push(node);
      chainPump();
    }

    // 一拍一拍地放：上一拍没看够 1 秒就等着
    function chainPump() {
      if (chainTimer) return;
      if (!chainQueue.length) { chainMaybeFinish(); return; }
      const wait = chainLastAt ? Math.max(0, CHAIN_MIN_MS - (Date.now() - chainLastAt)) : 0;
      if (wait > 0) { chainTimer = later(chainPump, wait); return; }
      chainShow(chainQueue.shift());
      chainTimer = later(() => { chainTimer = 0; chainPump(); }, CHAIN_MIN_MS);
    }

    function chainMaybeFinish() {
      if (!chainSealed || chainQueue.length || chainCollapsed) return;
      if (chainTimer) return;
      const left = chainLastAt ? CHAIN_MIN_MS - (Date.now() - chainLastAt) : 0;
      if (left > 0) { chainTimer = later(() => { chainTimer = 0; chainMaybeFinish(); }, left); return; }
      chainCollapse();
    }

    function chainShow(node) {
      chainLastAt = Date.now();
      chainSteps.push(node);
      const box = el("chain");
      if (!box || typeof document === "undefined" || typeof document.createElement !== "function") return;
      const li = document.createElement("li");
      li.className = "chain-node";
      li.setAttribute("data-kind", node.kind);
      li.setAttribute("data-live", "true");
      const dot = document.createElement("span");
      dot.className = "chain-dot";
      const body = document.createElement("span");
      body.className = "chain-body";
      const label = document.createElement("span");
      label.className = "chain-label";
      label.textContent = node.label;
      const value = document.createElement("span");
      value.className = "chain-value";
      value.textContent = node.value;
      body.append(label);
      body.append(value);
      li.append(dot);
      li.append(body);
      const kids = box.children || [];
      const prev = kids.length ? kids[kids.length - 1] : null;
      if (prev && typeof prev.setAttribute === "function") prev.setAttribute("data-live", "false");
      box.append(li);
      box.hidden = false;
      if (typeof box.setAttribute === "function") box.setAttribute("data-state", "playing");
      chainWindow();
    }

    // 卡片就这么高：只留最新两条，更早的卷起来，在上面留一行「前面还有 N 步」（点一下全展开）
    function chainWindow() {
      const box = el("chain");
      if (!box || !box.children) return;
      const nodes = Array.from(box.children).filter(kid => kid && kid.className === "chain-node");
      let hidden = 0;
      for (let i = nodes.length - 1, shown = 0; i >= 0; i -= 1) {
        const kid = nodes[i];
        if (typeof kid.setAttribute !== "function") continue;
        if (shown < CHAIN_VISIBLE) { shown += 1; kid.setAttribute("data-old", "false"); }
        else { hidden += 1; kid.setAttribute("data-old", "true"); }
      }
      const more = el("chain-more");
      if (!more) return;
      more.hidden = hidden === 0 || chainCollapsed;
      if (!hidden) return;
      const text = chainOpen ? "收起前面的步骤" : "前面还有 " + hidden + " 步 · 点开看全部";
      if (more.textContent !== text) {
        more.textContent = text;
        if (typeof more.offsetWidth === "number") {   // 数字变了就轻轻弹一下
          more.setAttribute("data-bump", "false");
          void more.offsetWidth;
          more.setAttribute("data-bump", "true");
        }
      }
    }

    const chainMore = el("chain-more");
    if (chainMore && typeof chainMore.addEventListener === "function") {
      chainMore.addEventListener("click", () => {
        chainOpen = !chainOpen;
        const box = el("chain");
        if (box && typeof box.setAttribute === "function") box.setAttribute("data-open", String(chainOpen));
        chainWindow();
      });
    }

    // 2026-12-14 来源行合并：原来标题条右边那枚胶囊（来源标签 ● 知乎原文 · 答主）并进底部这一行，
    // 整行变成直达知乎原文的链接，最右侧一枚小外链图标。标题条不再放胶囊（CSS 里 display:none）。
    // 当前答主与链接取头像列高亮那一枚（active），没有 perspectives 时退回来源便签 / citeSources。
    function chainCreditInfo() {
      if (isExample()) {
        const source = citeSources[0];
        return {author: source?.author || "", url: safeSourceUrl(source?.url, true), mode: "示例"};
      }
      let author = "";
      let url = "";
      try {
        const item = typeof activePerspectiveItem === "function" ? activePerspectiveItem() : null;
        if (item) {
          author = String(item.author || "").trim();
          url = item.url ? safeSourceUrl(item.url, true) : "";
        }
      } catch {}
      if (!author) {
        const credit = (el("source-credit")?.textContent || "").trim();   // 「知乎原文 · 答主」
        if (credit) author = credit.split("·").map(part => part.trim()).filter(Boolean).pop() || "";
      }
      if (!url && citeSources.length) url = safeSourceUrl(citeSources[0].url, true);
      const mode = (el("source-mode")?.textContent || "").trim();          // 「知乎 · 知识发现 / 知乎 · 亲历故事」
      return { author, url, mode };
    }

    function chainSummary() {
      if (isExample()) return citeSources.length ? "示例 · 留存资料" : "示例 · 暂无对应资料";
      // 收拢后只留「来源」这一句：原来把「认出「X」→ 检索 N 次 → 原文标题 · 答主」整条铺开，
      // 和卡顶的标题说的是同一件事，还把这一行撑得又长又灰。
      // 检索次数留着——它是「真的去查过」的证据。查到出处时，胶囊那串字的来源标签接在箭头后面，
      // 「知乎原文 · 答主」由 buildChainSumNode 接着画。
      const parts = [];
      const searches = chainSteps.filter(step => step.kind === "search").length;
      if (chainStatus === "unavailable") return searches ? "检索未完成 · 已尝试 " + searches + " 次" : "这次查询未完成";
      if (!searches && chainStatus === "unclear") return "来源 · 尚未检索";
      if (searches) parts.push("检索 " + searches + " 次");
      const credit = chainCreditInfo();
      // 候选文章可能在核对时被淘汰，不能作为最终出处。
      if (credit.mode === MOOD_META.observation.status) return credit.mode;
      if (credit.url && credit.mode) parts.push(credit.mode);
      else if (chainHas("fallback")) parts.push("第三方 AI 补充");
      else if (!credit.url) parts.push("暂无合适原文");
      if (!parts.length) {
        const known = chainSteps.find(step => step.kind === "known");
        if (known && known.value) parts.push("认出「" + known.value + "」");
      }
      return "来源 · " + (parts.join(" → ") || "已查完");
    }

    const CHAIN_LINK_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>';

    // 收拢后的那一行：li.chain-sum > a.chain-sum-link（没有原文链接时是 span）
    //   > span.chain-sum-text + span.chain-sum-dot + span.chain-sum-credit + span.chain-sum-icon
    function buildChainSumNode() {
      const sum = document.createElement("li");
      sum.className = "chain-sum";
      const credit = chainCreditInfo();
      const link = document.createElement(credit.url ? "a" : "span");
      link.className = "chain-sum-link";
      if (credit.url) {
        link.href = credit.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.title = "打开知乎原文";
      }
      const text = document.createElement("span");
      text.className = "chain-sum-text";
      text.textContent = chainSummary();
      link.append(text);
      if (credit.author) {
        const dot = document.createElement("span");
        dot.className = "chain-sum-dot";
        dot.setAttribute("aria-hidden", "true");
        const who = document.createElement("span");
        who.className = "chain-sum-credit";
        who.textContent = isExample() ? credit.author : "知乎原文 · " + credit.author;
        link.append(dot);
        link.append(who);
      }
      if (credit.url) {
        const icon = document.createElement("span");
        icon.className = "chain-sum-icon";
        icon.setAttribute("aria-hidden", "true");
        icon.innerHTML = CHAIN_LINK_ICON;
        link.append(icon);
      }
      sum.append(link);
      return sum;
    }

    // 切答主 / 新一轮出处到手后，把已经收拢的那一行按当前答主重画（名字与链接都要跟着换）。
    function refreshChainSummaryRow() {
      if (!chainCollapsed) return;
      const box = el("chain");
      if (!box || !box.children || typeof document === "undefined" || typeof document.createElement !== "function") return;
      const kids = Array.from(box.children);
      const old = kids.find(kid => kid && kid.className === "chain-sum");
      if (!old) return;
      const fresh = buildChainSumNode();
      if (typeof box.replaceChild === "function") { box.replaceChild(fresh, old); return; }
      // 测试替身没有 replaceChild：按原位置换掉
      const index = kids.indexOf(old);
      box.children.splice(index, 1);
      box.children.splice(Math.min(index, box.children.length), 0, fresh);
    }

    function chainCollapse() {
      chainCollapsed = true;
      const more = el("chain-more");
      if (more) more.hidden = true;
      const box = el("chain");
      if (box && chainSteps.length && typeof document !== "undefined" && typeof document.createElement === "function") {
        box.append(buildChainSumNode());
        if (typeof box.setAttribute === "function") box.setAttribute("data-state", "done");
      }
      const done = chainOnDone;
      chainOnDone = null;
      cancelLater(chainDoneTimer);
      chainDoneTimer = done ? later(() => { chainDoneTimer = 0; done(); }, 300) : 0;   // 等「收拢」这一下走完，正文再显形
    }

    // 链还没播完：正文再等一等
    function chainPending() {
      return !chainCollapsed && (chainSteps.length > 0 || chainQueue.length > 0);
    }

    function revealBody() {
      // 2026-12-15：主内容框与正文不再排队等证据链逐拍收拢。
      // 答案一到就立刻显形；证据链仍在卡片底部按真实进度继续播放。
      bodyWait(false);
    }

    // 同一条 SSE 事件在讲述区、过程条和家长进度框里用相同的示例措辞。
    function exampleStep(event, data) {
      if (data?.example !== "eaves") return null;
      if (event === "stage") return chainNode("vision", "对照照片", "看看你指的是哪一处");
      if (event === "recognized") return chainNode("known", "示例细节", data.detail);
      if (event === "searching") return chainNode("search", "翻看留存资料", data.query || currentLabel);
      if (event === "matched") return chainNode("hit", "留存出处", [data.title, data.author].filter(Boolean).join(" · "));
      return null;
    }

    function chainFromEvent(event, data) {
      if (isExample()) return exampleStep(event, data);
      if (event === "stage" && data.stage === "vision_queue") return chainNode("queue", "排队", "等图片排好队");
      if (event === "stage" && data.stage === "vision") return chainNode("vision", "看图", "正在辨认这一处");
      if (event === "recognized") return chainNode("known", inspiration ? "主题" : "认出", data.detail || "");
      if (event === "searching") {
        chainSearches += 1;
        return chainNode("search", "检索 " + chainMark(chainSearches), data.query || "");
      }
      if (event === "matched") return chainNode("hit", "候选原文", [data.title, data.author].filter(Boolean).join(" · "));
      if (event === "fallback") return chainNode("fallback", "AI 补充", "没找到合适的原文，由第三方模型先讲讲");
      return null;
    }

    // 答案到手：补上缺的那几拍（缓存命中 = 没有检索也没有 matched），然后封口；
    // 链继续播完并收拢，但正文此时已经独立显形，不再被链条阻塞。
    function chainSeal(data) {
      if (chainSealed) return;
      chainStatus = data?.status || "";
      if (isExample()) {
        const source = responseSources(data)[0];
        if (source && !chainHas("hit")) chainPush(chainNode("hit", "留存出处", source.title));
        if (source) chainPush(chainNode("read", "对照片段", citeEvidence(source).slice(0, 48)));
      } else if (data && data.status === "ok") {
        if (data.narration === "visual_observation") {
          chainPush(chainNode("read", "看图观察", "根据当前照片回答"));
        } else if (data.mode === "companion") {
          if (!chainHas("fallback")) chainPush(chainNode("fallback", "AI 补充", "没找到合适的原文，由第三方模型先讲讲"));
        } else {
          const sources = Array.isArray(data.sources) ? data.sources.filter(s => s && safeSourceUrl(s.url, true) && s.title) : [];
          if (!chainHas("hit") && sources.length) chainPush(chainNode("hit", "知乎原文", sources[0].title));
          const clue = sources.map(s => s.evidence || s.excerpt).find(Boolean);
          if (clue) chainPush(chainNode("read", "读原文", String(clue).slice(0, 48)));
        }
      }
      chainSealed = true;
      chainPump();
    }

    // ── 句子角标 ①②③：点一下，高亮对应的出处 ──────────────────────
    function citeEvidence(source) {
      return String((source && (source.evidence || source.excerpt)) || "");
    }
    function citeGrams(text) {
      const clean = String(text || "").replace(/[\s，。！？、：；,.:;!?“”"'‘’（）()《》\-—…]/g, "");
      const set = new Set();
      for (let i = 0; i + 1 < clean.length; i += 1) set.add(clean.slice(i, i + 2));
      return set;
    }
    function citeScore(sentence, evidence) {
      const a = citeGrams(sentence);
      if (!a.size) return 0;
      const b = citeGrams(evidence);
      let hit = 0;
      for (const gram of a) if (b.has(gram)) hit += 1;
      return hit / a.size;
    }
    // 这一句该挂哪个角标：只有一篇原文时整段都出自它；多篇时按与原文线索的重合度挑
    function citeFor(sentence) {
      if (!citeSources.length) return 0;
      if (citeSources.length === 1) return 1;
      let best = 0;
      let bestScore = 0;
      citeSources.forEach((source, i) => {
        const score = citeScore(sentence, citeEvidence(source));
        if (score > bestScore) { bestScore = score; best = i + 1; }
      });
      return bestScore >= 0.18 ? best : 0;
    }
    // 正文按句拆成 span.sent（讲述时逐句高亮用），顺手把角标挂上去
    function buildReply(text, visualNote = "") {
      const reply = el("reply");
      const parts = String(text || "").match(/[^。！？!?]+[。！？!?]?/g) || [String(text || "")];
      const spans = parts.map(part => {
        const span = document.createElement("span");
        span.className = "sent";
        span.textContent = part;
        return span;
      });
      if (typeof reply.replaceChildren === "function") reply.replaceChildren();
      for (const span of spans) reply.append(span);
      let firstCited = 0;
      if (visualNote && text.startsWith(visualNote)) {
        let remaining = visualNote.length;
        while (remaining > 0 && firstCited < spans.length) remaining -= spans[firstCited++].textContent.length;
      }
      attachCitations(spans.slice(firstCited));
      return spans;
    }
    function attachCitations(spans) {
      if (!citeSources.length || typeof document === "undefined" || typeof document.createElement !== "function") return;
      for (const span of spans) {
        const n = citeFor(span.textContent);
        if (!n) continue;
        const mark = document.createElement("button");
        mark.type = "button";
        mark.className = "cite";
        mark.setAttribute("data-n", String(n));
        mark.setAttribute("data-mark", chainMark(n));
        mark.setAttribute("aria-label", "查看出处 " + n);
        mark.title = "看这条出处";
        mark.addEventListener("click", () => highlightSource(n));
        span.append(mark);   // 角标本身没有文字（由 CSS ::before 画），不污染正文文本
      }
    }
    let evidenceScrollTop = null;
    function setEvidenceOpen(open) {
      const box = el("source-box");
      if (open && !box?.open && homeClient && !inspiration && twoColumns?.matches) {
        evidenceScrollTop = el("sheet").scrollTop;
      }
      if (!open) evidenceScrollTop = null;
      if (box) box.open = open;
      const toggle = el("receipt-toggle");
      if (toggle) {
        toggle.setAttribute("aria-expanded", String(open));
        toggle.textContent = open ? "收起依据" : "看依据";
      }
    }
    el("receipt-toggle")?.addEventListener("click", () => {
      if (el("source-box")?.open) {
        // 从句末引用展开时，收起回到原句；从来源卡展开时，回到卡片。
        const previous = evidenceScrollTop;
        setEvidenceOpen(false);
        if (previous != null && twoColumns?.matches) el("sheet").scrollTop = previous;
      } else highlightSource(1);
    });

    function highlightSource(n) {
      cancelPerspectiveAutoplay();
      if (isMobileViewport() && !chatFollowEnabled()) openChat();
      const box = el("source-box");
      if (box) box.hidden = false;
      setEvidenceOpen(true);
      const rows = el("sources");
      let firstMatch;
      if (rows && rows.children) {
        for (const row of rows.children) {
          if (!row || typeof row.setAttribute !== "function") continue;
          const mine = typeof row.getAttribute === "function" && row.getAttribute("data-n") === String(n);
          if (mine && !firstMatch) firstMatch = row;
          row.setAttribute("data-hl", String(!!mine));
        }
      }
      if (scrollResultTo(n === 1 ? el("source-receipt") : firstMatch)) return;
      const pop = typeof document !== "undefined" && typeof document.querySelector === "function" ? document.querySelector(".source-pop") : null;
      if (pop && typeof pop.scrollIntoView === "function") pop.scrollIntoView({block: "nearest"});
    }

    // 他落进框的那一刻，两张卡（看山想问 + 正文）与框里的 2D 脑袋同时出现
    // 注意：这里的入場动画只许放一次。布局抖动（弹簧、ResizeObserver）会把 parkMascot 反复叫进来，
    // 每叫一次就重挂一次 data-pop，动画从 0% 重播（opacity .35）——两张卡就会「一直闪」。
    function revealCards() {
      const returning = !!(guide && typeof guide.getAttribute === "function" && guide.getAttribute("data-return") === "true");
      const fired = pendingReveal;
      if (!returning && !fired && !popPlaying) return;   // 已经弹过了，别重播
      if (guide && typeof guide.removeAttribute === "function") guide.removeAttribute("data-return");
      revealBody();               // 链还没播完就再等等：链条先收拢，正文再显形
      if (returning && !popPlaying && guide && typeof guide.setAttribute === "function") {
        popPlaying = true;
        guide.setAttribute("data-pop", "true");
        later(() => {
          popPlaying = false;
          if (guide && typeof guide.removeAttribute === "function") guide.removeAttribute("data-pop");
        }, 460);
      }
      pendingReveal = null;
      if (fired) fired();
    }
    // 讲稿卡直接出，不再等他；他自己往回跑（见 present 里的 mascotHome 排期）
    function revealSheet() {
      cancelLater(awaitReveal);
      awaitReveal = 0;
      if (guide && guide.getAttribute("data-await") === "true") guide.setAttribute("data-await", "false");
    }
    // 回家：跑到框边 → 蓄力下压 → 蹦成一条弧线缩进框里 → 框里那颗脑袋才亮
    // fromHere：他已经站在外面了，别再先挪到起跳位，直接从脚下起跳
    function enterFrame(fromHere = false) {
      if (leavingUntil && Date.now() < leavingUntil) return;   // 刚出门，别拽回来
      if (talkingOut) return;          // 讲完的交接正在跑：3D 还在跟着圆框缩，别把 2D 头提前亮出来
      if (talkingHome) {           // 正在框里讲：只跟着框走，别把 3D 换成 2D
        frameHead = false;
        syncFrameLive();
        if (frameShown()) {
          const spot = talkSpot();
          if (spot) placeMascot(spot.x, spot.y);
        }
        return;
      }
      mascotAway = false;
      mascotPinned = false;
      avatar.setAttribute("data-away", "false");
      avatar.setAttribute("data-moving", "false");
      const slot = frameEl();
      if (!slot) {                 // 根本没这张卡（首屏）：退回岛左上角站着
        mascotInFrame = false;
        frameHead = false;
        avatar.setAttribute("data-home", "false");
        if (compactResultOpen()) {
          settleCompactMascot(false);
        } else {
          const spot = islandStandSpot();   // 双栏下岛贴着顶栏，原来的 box.top - size 会把他顶到屏幕外
          placeMascot(spot.x, spot.y);
        }
        revealCards();
        return;
      }
      if (mascotInFrame) {         // 已经在框里：跟着框走，不重播入框动作
        if (diving) return;        // 正在蹦进去，别打断
        frameHead = !narrating;    // 马上要开讲：别先亮 2D 头再换 3D，那一换就是闪
        syncFrameLive();
        if (!landedAt) landedAt = Date.now();
        if (frameShown()) placeMascot(homeSpot().x, homeSpot().y);
        revealCards();
        if (narrating) enterTalking();
        return;
      }
      mascotInFrame = true;
      diving = true;
      frameHead = false;           // 缩进去之前框是空的
      syncFrameLive();
      cancelLater(diveTimer);
      diveToken += 1;               // 上一趟蹦进框（如果还在跑）作废
      leaveToken += 1;              // 出门的「顶上来」还没播完的话也作废，别和这一趟抢身体缩放
      avatar.setAttribute("data-home", "false");
      if (!frameShown()) {
        // 框没显示（实时画面 / 首屏 / 气泡 / 忙）：没框可进，就站在岛左上角。
        // 原来这一支也走「直接落进框里」——data-home=true 会把整只看山藏掉，而框不在时
        // 框里那颗 2D 脑袋也不显示，他就这么凭空消失，要等下一次收卡才回来。
        mascotInFrame = false;
        diving = false;
        avatar.setAttribute("data-charge", "false");
        syncFrameLive();
        if (compactResultOpen()) settleCompactMascot(false);
        else {
          const spot = homeSpot();
          placeMascot(spot.x, spot.y);
        }
        revealCards();
        return;
      }
      if (!reduceMotion()) {
        if (homeClient) setWhisper("");
        if (!fromHere) {
          const stand = approachSpot();
          placeMascot(stand.x, stand.y);
        }
        avatar.setAttribute("data-charge", "true");
        diveTimer = later(() => {
          avatar.setAttribute("data-charge", "false");
          hopIntoFrame();
        }, CHARGE_MS);
      } else {
        // 减少动态效果：不起跳、不走弧线，直接落进框里
        diving = false;
        avatar.setAttribute("data-charge", "false");
        if (frameShown()) { const spot = homeSpot(); placeMascot(spot.x, spot.y); }
        avatar.setAttribute("data-home", "true");
        frameHead = !narrating || !mascot3d;
        syncFrameLive();
        revealCards();
        if (narrating) enterTalking();
      }
    }

    function clearFlight() {
      avatar.setAttribute("data-charge", "false");
      avatar.setAttribute("data-diving", "false");
      avatar.removeAttribute("data-viewport-clipped");
      clearTalkClip();
      kanshanBody.style.transformOrigin = "";
      kanshanBody.style.transform = "";
      kanshanBody.style.transition = "";
      kanshanBody.style.opacity = "";
      const cv = el("kanshan-3d");
      if (cv) cv.style.clipPath = "";
      avatar.style.transition = "";
    }

    // 整段只移动一个锚点。3D 以头像遮罩中心为锚，线稿以身体中心为锚。
    function hopIntoFrame() {
      const token = ++diveToken;
      avatar.style.transition = "none";
      avatar.setAttribute("data-diving", "true");
      kanshanBody.style.transition = "none";
      kanshanBody.style.transform = "none";
      const cv = mascot3d && el("kanshan-3d");
      const canvas = cv && cv.getBoundingClientRect();
      const box = avatar.getBoundingClientRect();
      const dx = box.width / 2;
      const dy = canvas?.height ? canvas.top - box.top + canvas.height * TALK_MASK_CY / 168 : box.height / 2;
      const start = {x: box.left + dx, y: box.top + dy};
      const ring = frameBox();
      const distance = ring ? Math.hypot(ring.left + ring.width / 2 - start.x, ring.top + ring.height / 2 - start.y) : 0;
      const duration = Math.max(320, Math.min(650, 280 + distance * 0.45));
      const lift = Math.min(76, distance * 0.13, Math.max(0, start.y - 90));
      kanshanBody.style.transformOrigin = "50% " + dy + "px";
      const began = nowMs();
      const step = () => {
        if (token !== diveToken) return;
        const target = frameBox();
        if (!target) {
          diving = mascotInFrame = false;
          clearFlight();
          syncFrameLive();
          revealCards();
          parkMascot();
          return;
        }
        const t = Math.min(1, (nowMs() - began) / duration);
        // 起落速度均为零，后半程渐慢，落到头像时加速度也归零。
        const u = 1 - (1 - t) ** 3 * (1 + 3 * t);
        const x = start.x + (target.left + target.width / 2 - start.x) * u;
        const y = start.y + (target.top + target.height / 2 - start.y) * u - 4 * lift * u * (1 - u);
        const endScale = canvas?.height ? portraitScale(target) * 168 / canvas.height : target.width / (box.width || 92);
        const scale = 1 + (endScale - 1) * u;
        placeMascot(x - dx, y - dy);
        kanshanBody.style.transform = "scale(" + scale.toFixed(4) + ")";
        // 只收拢画布的裁剪范围，保持身体比例，最后一帧与圆框讲话态重合。
        if (cv) {
          const radius = TALK_MASK_RADIUS + 100 * Math.min(1, (1 - u) * 2.6);
          cv.style.clipPath = "circle(" + radius.toFixed(2) + "px at 50% " + TALK_MASK_CY + "px)";
        }
        if (t < 1) { diveTimer = requestFrame(step); return; }
        diving = false;
        diveTimer = 0;
        clearFlight();
        avatar.setAttribute("data-home", "true");
        frameHead = !narrating || !mascot3d;
        landedAt = Date.now();
        syncFrameLive();
        revealCards();
        if (narrating) enterTalking(true);
      };
      diveTimer = requestFrame(step);
    }

    // 出门：框里那颗 2D 先缩到框底不见了，同一位置的 3D 再从头「顶」上来，然后跑走
    let leaveToken = 0;          // 出门动作的凭据：还没播完就又被叫回框里时，这些定时器自己作废
    function leaveFrame(immediate = false) {
      avatar.removeAttribute("data-viewport-clipped");
      clearTalkClip();
      // 人已经在外面：框里那颗 2D 灭掉，大只的必须留着给人看见（data-home 不能停在 true）
      if (!mascotInFrame) {
        frameHead = false;
        avatar.setAttribute("data-home", "false");
        syncFrameLive();
        return;
      }
      if (talkingOut) {
        talkToken++;
        talkingOut = false;
        cancelFollow();
        avatar.removeAttribute("data-talking");
        const cv = el("kanshan-3d");
        if (cv) { cv.style.transition = ""; cv.style.opacity = ""; cv.style.transform = ""; }
        artScale = 1;
      }
      if (diving) {
        // 飞行中改点就从画面当前位置转向，不跳到尚未抵达的头像框。
        ++diveToken;
        cancelLater(diveTimer);
        diving = mascotInFrame = frameHead = false;
        clearFlight();
        syncFrameLive();
        avatar.setAttribute("data-home", "false");
        return;
      }
      if (immediate || reduceMotion()) {
        mascotInFrame = false;
        diving = false;
        frameHead = false;
        leavingUntil = 0;
        cancelLater(diveTimer);
        diveToken += 1;
        diveTimer = 0;
        avatar.setAttribute("data-home", "false");
        syncFrameLive();
        if (frameShown()) {
          const spot = homeSpot();
          avatar.style.transition = "none";
          placeMascot(spot.x, spot.y);
          avatar.style.transition = "";
        }
        return;
      }
      const hadHead = frameHead;
      const rect = frameBox();
      const size = mascotSize();
      const token = ++leaveToken;
      mascotInFrame = false;
      diving = false;
      frameHead = false;
      leavingUntil = Date.now() + 760;      // 出门动作期间别被 layoutChanged 拽回去
      cancelLater(diveTimer);
      diveToken += 1;               // 蹦进框还在跑的话就此作废
      diveTimer = 0;
      const slot = frameEl();
      if (hadHead && slot) {                // 2D 往框底沉下去，180ms 内它还亮着
        liveHold = true;
        slot.setAttribute("data-sink", "true");
        later(() => {
          liveHold = false;
          const now = frameEl();
          if (now) now.removeAttribute("data-sink");
          syncFrameLive();
        }, 185);
      }
      syncFrameLive();
      // 2D 沉下去那 180ms 里 3D 先别露头，免得同一处出现两只
      if (frameShown()) {
        const spot = homeSpot();
        avatar.style.transition = "none";
        placeMascot(spot.x, spot.y);
        avatar.style.transition = "";
      }
      // 框还在（哪怕这一问已经清空）：多留一会儿，让「沉下去 → 顶上来」这一整段都看得见
      if (guide) {
        guide.setAttribute("data-leaving", "true");
        later(() => { if (guide) guide.setAttribute("data-leaving", "false"); }, 760);
      }
      // 3D 从框口顶上来：起手就是框口那么大（框宽 / 看山宽），正好接住刚沉下去的 2D，
      // 再顶出一点回弹，最后站成原尺寸
      const s0 = rect && size ? Math.max(0.14, Math.min(0.34, rect.width / size)) : 0.26;
      const riseAt = hadHead ? 185 : 0;
      later(() => {
        if (token !== leaveToken) return;       // 出门还没播完就又被叫回框里了：让位给蹦进框
        avatar.setAttribute("data-diving", "true");
        avatar.setAttribute("data-home", "false");
        avatar.style.transition = "none";
        kanshanBody.style.transition = "none";
        kanshanBody.style.transform = "scale(" + s0.toFixed(3) + ")";
        kanshanBody.style.opacity = "1";
        if (typeof avatar.offsetHeight === "number") void avatar.offsetHeight;
        kanshanBody.style.transition = "transform 300ms var(--spring) 40ms";
        kanshanBody.style.transform = "translateY(-6px) scale(1.06)";
        later(() => {
          if (token !== leaveToken) return;
          kanshanBody.style.transition = "transform 230ms var(--ease-quick)";
          kanshanBody.style.transform = "";
        }, 340);
        later(() => { if (token !== leaveToken) return; kanshanBody.style.transition = ""; avatar.style.transition = ""; }, 620);
        later(() => { if (token !== leaveToken) return; avatar.setAttribute("data-diving", "false"); }, 340);
      }, riseAt);
    }

    // 讲述时的圆框：框放大到卡片外面，框里换成 3D 说话，讲完再回到 2D
    // 与 .mascot-3d 的 168px 画布和圆形遮罩共用同一套坐标。
    const TALK_MASK_CY = 51.9;
    const TALK_MASK_RADIUS = 51.4;
    function portraitScale(ring) {
      return Math.min(ring.width, ring.height) * 0.94 / (2 * TALK_MASK_RADIUS);
    }
    function talkSpot(ring = frameBox()) {
      if (!ring) return null;
      // 画布底部与 avatar 底边重合。不要用上帧的 transform 反推位置。
      const scale = portraitScale(ring);
      return {
        x: ring.left + ring.width / 2 - (avatar.offsetWidth || 146) / 2,
        y: ring.top + ring.height / 2 + (168 - TALK_MASK_CY) * scale - (avatar.offsetHeight || 146)
      };
    }

    function alignPortrait(cv, ring) {
      if (!ring || !ring.width) return false;
      avatar.removeAttribute("data-viewport-clipped");
      artScale = portraitScale(ring);
      cv.style.transform = "translateX(-50%) scale(" + artScale.toFixed(4) + ")";
      const at = talkSpot(ring);
      placeMascot(at.x, at.y);
      clipTalkingToScrollport(ring);
      return true;
    }

    function followTalk(alreadyShown) {
      const cv = el("kanshan-3d");
      if (!cv) return;
      let shown = false;
      cancelFollow();
      avatar.style.transition = "none";
      cv.style.transition = "none";
      const follow = () => {
        followId = 0;
        if (!talkingHome || settingsHold) return;
        const ring = frameBox();
        if (ring && ring.width) {
          alignPortrait(cv, ring);
          // 刚飞进框时延续同一张画布。只有从静态头像开讲时才需要淡入。
          if (!shown) {
            shown = true;
            frameHead = false;
            syncFrameLive();
            avatar.setAttribute("data-home", "false");
            avatar.setAttribute("data-away", "false");
            if (!alreadyShown && !reduceMotion()) {
              cv.style.opacity = "0";
              void cv.offsetHeight;
              cv.style.transition = "opacity 160ms ease-out";
              cv.style.opacity = "1";
            }
          }
        } else {
          // 框暂时看不见（被滚出滚动区或本轮气泡收起）：先把 3D 藏起来，继续等它回来。
          avatar.setAttribute("data-viewport-clipped", "true");
        }
        followId = requestFrame(follow);
      };
      follow();
    }

    function enterTalking(landed = false) {
      if (talkingHome) return;
      if (!mascotInFrame || diving || !frameShown()) return;   // 他不在框里就先别放大框
      const slot = frameEl();
      const base = slot ? slot.getBoundingClientRect() : null; // 趁还没放大，先记下小框的位置
      talkRestWidth = base?.width || 32;
      talkToken++;
      talkingHome = true;
      talkingOut = false;       // 上一次交接还没收完就又开讲：交接作废
      avatar.style.transition = "none";   // 讲的时候不看位移过渡：对位要一眼到位，不能一路滑过去
      if (guide) guide.setAttribute("data-talking", "true");
      const card = el("guide-nudge-card");
      if (card) card.setAttribute("data-talking", "true");
      avatar.setAttribute("data-talking", "true");   // 3D 画布按圆框的量级放大（他人还在框里藏着，看不出跳变）
      avatar.removeAttribute("data-viewport-clipped");
      clearTalkClip();
      const cv3 = el("kanshan-3d");
      if (cv3) { cv3.style.transition = ""; cv3.style.opacity = ""; cv3.style.transform = ""; }   // 上一次交接还没收完就又开讲：先把画布还原
      // 画布在框里讲述期间只保留一个角色。
      frameHead = false;
      syncFrameLive();
      if (!mascot3d) {             // 没有 WebGL：外面那只是他自己，先收起来，别跟框里的 2D 撞成两只
        frameHead = true;
        syncFrameLive();
        avatar.setAttribute("data-home", "true");
        return;
      }
      // 重置出框时的缩放，之后只按头像的实际矩形定位。
      kanshanBody.style.transition = "none";
      kanshanBody.style.transform = "";
      if (typeof kanshanBody.offsetHeight === "number") void kanshanBody.offsetHeight;
      kanshanBody.style.transition = "";
      followTalk(landed);
    }
    function exitTalking() {
      if (!talkingHome) return;
      const token = ++talkToken;
      talkingHome = false;
      cancelFollow();
      const card = el("guide-nudge-card");
      const cv = el("kanshan-3d");
      const slot = frameEl();
      // 正文让位收回也走 transform：先挂 out 态（margin 一步回原位 + 位移动画 320ms），播完再摘掉
      const cardOut = () => {
        if (!card) return;
        card.setAttribute("data-talking", "out");
        later(function () {
          if (card.getAttribute("data-talking") === "out") card.removeAttribute("data-talking");
        }, 340);
      };
      // 收场：3D 收起来、画布样式清干净，2D 留在框里
      const finishOut = () => {
        if (token !== talkToken || talkingHome) return;
        talkingOut = false;
        // 只有他确实还在框里才把大只的藏起来；半路又出门了就必须留着 3D，
        // 否则大只的藏了、框里那颗 2D 也不亮，看山整只凭空消失（头像框变空白圆圈）
        avatar.setAttribute("data-home", mascotInFrame ? "true" : "false");
        avatar.removeAttribute("data-viewport-clipped");
        clearTalkClip();
        avatar.removeAttribute("data-talking");     // 画布恢复原尺寸（此时他已经被藏起来了，看不到跳变）
        avatar.removeAttribute("data-sink");
        avatar.style.transition = "";               // 恢复位移过渡（他待会儿还要跑动）
        if (cv) { cv.style.transition = ""; cv.style.opacity = ""; cv.style.transform = ""; }
        artScale = 1;
        frameHead = mascotInFrame;                    // 正常是留在框里；万一他半路又出门了，框里就别亮 2D
        syncFrameLive();
      };
      // 没有 WebGL：框里本来就是 2D，直接把圆框收回去
      if (!mascot3d) {
        cardOut();
        // 从桌面对话切回手机时，2D 看山也要退出讲述时的放大状态。
        avatar.removeAttribute("data-talking");
        avatar.removeAttribute("data-viewport-clipped");
        clearTalkClip();
        frameHead = true;
        syncFrameLive();
        avatar.style.transition = "";
        if (guide) guide.removeAttribute("data-talking");
        return;
      }
      // 交接两拍：
      // ① 圆框缩回原位，3D 逐帧锁在框心、跟着缩到 2D 脑袋的大小（不再「沉底再浮起」）
      // ② 落定后 3D 淡出、2D 原地淡入接上（交叉渐变）
      const big = slot && slot.getClientRects().length ? slot.getBoundingClientRect() : null;
      cardOut();
      if (guide) guide.removeAttribute("data-talking");
      if (!big || !cv || reduceMotion()) { finishOut(); return; }
      talkingOut = true;                            // 交接期间 parkMascot / enterFrame 都不许插手（否则 2D 头会提前亮）
      avatar.style.transition = "none";             // 位置逐帧自己算，别让位移过渡插一脚
      const began = nowMs();
      const shrink = () => {
        followId = 0;
        if (token !== talkToken || talkingHome) return;
        if (!mascotInFrame) { finishOut(); return; }   // 他半路又出门了：交接作废，直接收场
        const ring = slot.getClientRects().length ? slot.getBoundingClientRect() : null;
        if (!ring || !ring.width) { finishOut(); return; }
        alignPortrait(cv, ring);
        // 照片页头像尺寸固定。旧布局最多等一次 260ms 收缩，窗口变化也必须能交回线稿。
        if (ring.width > talkRestWidth + 1 && nowMs() - began < 320) {
          followId = requestFrame(shrink);
          return;
        }
        // 落定：3D 淡出，2D 原地淡入接上
        cv.style.transition = "opacity 220ms linear";
        cv.style.opacity = "0";
        slot.setAttribute("data-xfade", "true");
        frameHead = true;
        syncFrameLive();
        // 等淡出真的播完再收场（transitionend），兜一个定时器：过渡被系统掐掉时也不会把 3D 留在半透明
        let settled = false;
        const onEnd = event => { if (event.propertyName === "opacity") settle(); };
        const settle = () => {
          if (settled) return;
          settled = true;
          if (typeof cv.removeEventListener === "function") cv.removeEventListener("transitionend", onEnd);
          finishOut();
        };
        // 淡出时继续跟随滚动。用户在这 220ms 内上翻，也不会在原位置留下悬空的头像。
        const followFade = () => {
          if (settled || token !== talkToken || talkingHome) return;
          const ring = frameBox();
          if (!ring || !ring.width) { settle(); return; }
          alignPortrait(cv, ring);
          followId = requestFrame(followFade);
        };
        followId = requestFrame(followFade);
        if (typeof cv.addEventListener === "function") cv.addEventListener("transitionend", onEnd);
        later(settle, 320);
      };
      followId = requestFrame(shrink);
    }

    function parkMascot() {
      if (mascotAway) return;
      if (talkingHome) return;     // 正在框里讲：别打断他的圆框
      if (talkingOut) return;      // 讲完的交接正在跑：位置由交接自己逐帧算，别把他拽回停靠位
      // 正在跑（跑回框边、跑去点位）或正在蓄力/蹦：别在半路把他按进框里，
      // 否则会从很远处「飘」进框。到位之后 runTo 会自己接 enterFrame。
      if (diving) return;
      if (avatar.getAttribute("data-moving") === "true") return;
      if (pendingRun) return;
      if (stayOut && frameShown()) {
        // 从设置回来时他本来就是 3D 站在外面：原地待着，别把他按进框里换成 2D
        const spot = outSpot();
        placeMascot(spot.x, spot.y);
        return;
      }
      if (!frameShown()) {
        // 刚落定 500ms 内不要因为一次布局抖动就把「框明明还在」判成没了——
        // 否则会出现 parkMascot → leaveFrame → enterFrame → 再落框 的死循环（看山和两张卡一起闪）
        if (landedAt && Date.now() - landedAt < 500) return;
        // 卡被收起（首屏 / 气泡 / 忙）：大只的那个退回岛左上角站着，框里那颗脑袋收掉
        leaveFrame();
        if (compactResultOpen()) { settleCompactMascot(false); return; }
        const spot = homeSpot();
        placeMascot(spot.x, spot.y);
        return;
      }
      enterFrame();
    }

    function runTo(x, y, facing) {
      cancelLater(pendingRun);
      pendingRun = 0;
      pendingSpot = null;
      const from = mascotPos || homeSpot();
      const size = mascotSize();
      const rightward = x + size / 2 >= from.x + size / 2;
      avatar.setAttribute("data-facing", facing || (rightward ? "right" : "left"));
      avatar.setAttribute("data-moving", "true");
      // 位移时长跟距离挂钩，和「跑」的动画同一个节拍；不再用那 780ms 的通用过渡（那样是飘过去的）
      const far = Math.hypot(x - from.x, y - from.y);
      const calm = reduceMotion();          // 减少动态效果：不跑，直接站到位
      const dur = calm ? 0 : Math.min(900, Math.max(280, far * 0.9));
      avatar.style.transition = calm ? "none" : "transform " + Math.round(dur) + "ms cubic-bezier(.33,.66,.35,1)";
      placeMascot(x, y);
      // 尺寸变化（说话态 92→124）也跟着同一条过渡走，别只动位移
      cancelLater(moveTimer);
      moveTimer = later(() => {
        avatar.setAttribute("data-moving", "false");
        avatar.style.transition = "";
        // 归位落地：先压一下再站直，别硬生生停住
        avatar.setAttribute("data-land", "true");
        landTimer = later(() => avatar.setAttribute("data-land", "false"), 300);
        // 跑到点击处站定：抬手指向圈出来的那一块
        if (mascotAway && mascotTarget) play3d(pointShot());
        else {
          play3d("hop");
          // 跑回家了：在原地缩进那个头像框，缩完就把大只的藏起来
          if (!mascotAway) enterFrame();
        }
      }, dur);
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

    // ── 手机紧凑结果页：看山站在照片上选定处附近，没位置就藏起来 ──────────
    // 手机单栏展开讲稿后「看山想问」头像框整块收起（frameShown() 为 false），没有框可回。
    // 这时让他站到选中处旁边的空位（不压住选中的蓝框/落点）；照片里实在放不下就整只隐藏，
    // 别停在画面中间挡住内容。横竖屏或收起讲稿后布局一变会重新计算。
    function compactResultOpen() {
      return isMobileViewport() && islandState === "sheet"
        && call.getAttribute("data-chat-full") !== "true" && !frameShown();
    }
    function compactResultSpot() {
      const area = actualArea();
      const anchor = pointToClient(point);
      if (!area || !anchor || !(area.width > 0 && area.height > 0)) return null;
      const size = mascotSize();
      const margin = 4, gap = 10;
      const minX = area.left + margin, maxX = area.left + area.width - size - margin;
      const minY = area.top + margin, maxY = area.top + area.height - size - margin;
      if (maxX < minX || maxY < minY) return null;
      const region = currentRegion;
      let avoid = region && region.length === 4 && region[2] > 0 && region[3] > 0
        ? {left: area.left + region[0] * area.width, top: area.top + region[1] * area.height,
           width: region[2] * area.width, height: region[3] * area.height}
        : null;
      if (!avoid) avoid = {left: anchor.x - 16, top: anchor.y - 16, width: 32, height: 32};
      const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
      const free = (x, y) => x + size <= avoid.left - margin || x >= avoid.left + avoid.width + margin
        || y + size <= avoid.top - margin || y >= avoid.top + avoid.height + margin;
      const candidates = [
        [avoid.left + avoid.width + gap, anchor.y - size / 2],   // 选中区右侧
        [avoid.left - size - gap, anchor.y - size / 2],          // 左侧
        [anchor.x - size / 2, avoid.top + avoid.height + gap],   // 下方
        [anchor.x - size / 2, avoid.top - size - gap],           // 上方
        [anchor.x - size - gap, anchor.y - size * .8],
        [anchor.x + gap, anchor.y - size * .8]
      ];
      for (const [cx, cy] of candidates) {
        const x = clamp(cx, minX, maxX);
        const y = clamp(cy, minY, maxY);
        if (free(x, y)) return {x, y};
      }
      return null;
    }
    function hideMascot() {
      avatar.setAttribute("data-hide", "true");
    }
    function showMascot() {
      if (avatar.getAttribute("data-hide") === "true") avatar.removeAttribute("data-hide");
    }
    function settleCompactMascot(run = false) {
      const near = compactResultSpot();
      if (!near) { hideMascot(); return false; }
      showMascot();
      if (!run || (mascotPos && Math.hypot(near.x - mascotPos.x, near.y - mascotPos.y) < 40)) {
        placeMascot(near.x, near.y);
      } else {
        runTo(near.x, near.y);
      }
      return true;
    }

    // 同一处起跑请求去重：连点两下 / 布局回声，不要把「长出来」那 300ms 抢掉
    function requestRun(x, y) {
      if (pendingRun) return;   // 正等他「从框里长出来」，起跑由那一枪统一发起
      runTo(x, y);
    }

    function mascotGoTo(clientX, clientY, appearAtPoint = false) {
      if (typeof clientX !== "number" || typeof clientY !== "number") return;
      stayOut = false;          // 他要出门了：设置留下的「别进框」作废
      // 设置开着时若有在途探索把他叫出门，也先保留快照；关设置时 releaseMascotHold 见 mascotAway
      // 会直接放行，不会把他错误拽回框。
      if (!settingsHold) mascotHold = null;
      const wasHome = mascotInFrame && !diving && !reduceMotion();
      leaveFrame(appearAtPoint);
      cancelLater(homeTimer);
      homeTimer = 0;
      mascotTarget = {x: clientX, y: clientY};
      mascotAway = true;
      mascotPinned = false;
      avatar.setAttribute("data-away", "true");
      if (appearAtPoint) {
        // 初次点图时角色原本隐藏。直接从选点旁出现，避免从右栏的隐藏停靠位横穿照片。
        cancelLater(pendingRun);
        pendingRun = 0;
        pendingSpot = null;
        cancelLater(moveTimer);
        moveTimer = 0;
        avatar.setAttribute("data-moving", "false");
        avatar.style.transition = "none";
        const spot = standSpot(clientX, clientY);
        placeMascot(spot.x, spot.y);
        avatar.setAttribute("data-facing", spot.x < clientX ? "right" : "left");
        play3d(pointShot());
        if (!reduceMotion()) {
          avatar.animate?.([{translate: "0 12px", opacity: .65}, {translate: "0 0", opacity: 1}],
            {duration: 240, easing: "cubic-bezier(.2,.75,.3,1)"});
        }
        return;
      }
      // 刚从框里顶出来：等这一个动作走完再起跑，不然「顶出来」被跑动盖掉。
      // 期间 layoutChanged 会走 requestRun；落点没变就直接跳过，别抢跑。
      if (wasHome) {
        const spot = standSpot(clientX, clientY);
        cancelLater(pendingRun);
        pendingSpot = spot;
        pendingRun = later(() => {
          pendingRun = 0;
          pendingSpot = null;
          if (!mascotAway || !mascotTarget) return;
          const live = standSpot(mascotTarget.x, mascotTarget.y);
          runTo(live.x, live.y);
        }, 840);
        return;
      }
      const spot = standSpot(clientX, clientY);
      requestRun(spot.x, spot.y);
    }

    // 岛的尺寸变了（展开成讲稿纸、收成气泡）：停靠位跟着走，在外面讲的要给它让位。
    function relocateMascot() {
      if (!mascotAway) {
        if (talkingHome) {          // 框在长/在缩：3D 始终贴在框心
          if (!frameShown()) {
            // 设置打开：框是被设置卡收起来的，不是他讲完了——3D 原地等着，别被切成 2D
            if (settingsHold) return;
            // 同上：刚讲起来别被一次抖动判死，不然会 enterTalking ↔ exitTalking 反复（框一直闪）
            if (landedAt && Date.now() - landedAt < 500) return;
            exitTalking();
            parkMascot();
            return;
          }
          const spot = talkSpot();
          if (spot) placeMascot(spot.x, spot.y);
          return;
        }
        parkMascot();
        return;
      }
      if (mascotPinned) {
        // 旋转屏幕或缩窄窗口时，只把拖出可视区的部分移回来，不再跟随点选处。
        if (hasExplored && mascotPos && !mascotDrag && avatar.getAttribute("data-stand") === "true") {
          const next = boundedMascotPosition(mascotPos.x, mascotPos.y);
          if (next.x !== mascotPos.x || next.y !== mascotPos.y) {
            placeMascot(next.x, next.y);
            avatar.setAttribute("data-stand", "true");
          }
        }
        return;
      }
      if (!mascotTarget) return;
      if (diving) return;                                                      // 正要蹦进框：别再改道
      if (pendingReveal) return;   // 答案到手、正要回家：别再为岛让位，免得先跑右边再折回来
      if (compactResultOpen()) {
        settleCompactMascot(true);
        return;
      }
      const spot = standSpot(mascotTarget.x, mascotTarget.y);
      // 只挪一点点就算了，免得他在同一个位置左右蹭
      if (mascotPos && Math.hypot(spot.x - mascotPos.x, spot.y - mascotPos.y) < 40) return;
      requestRun(spot.x, spot.y);
    }

    // 站在外面时回家：不再先跑到「起跳位」，直接从脚下起跳落进框里。
    // 返回 true 表示这一趟已经安排好了，调用方别再 runTo。
    function jumpFromHere() {
      if (!frameShown() || !mascotPos) return false;
      if (talkingHome || talkingOut) return false;                 // 讲述 / 交接中：让原流程处理
      if (leavingUntil && Date.now() < leavingUntil) return false;  // 刚出门的动作还没播完
      cancelLater(pendingRun);
      pendingRun = 0;
      pendingSpot = null;
      cancelLater(moveTimer);
      moveTimer = 0;
      if (avatar.getAttribute("data-moving") === "true") {
        const here = avatar.getBoundingClientRect();
        avatar.style.transition = "none";
        placeMascot(here.left, here.top);
      }
      avatar.setAttribute("data-moving", "false");
      enterFrame(true);
      return true;
    }

    // 讲完或回到实时：跑回框边站定，再蓄力蹦进「看山想问」那个头像框。
    function mascotHome() {
      releaseMascotDrag();
      cancelLater(homeTimer);
      homeTimer = 0;
      const remaining = leavingUntil - Date.now();
      if (remaining > 0 && mascotAway && !reduceMotion()) {
        homeTimer = later(mascotHome, remaining + 16);
        return;
      }
      mascotTarget = null;
      stayOut = false;          // 明确叫他回家：设置留下的「别进框」作废
      // 设置卡开着时主内容框（含头像框）是 display:none：此刻若把 mascotHold 清掉，
      // 讲述在设置期间结束（narrate 收尾会调 mascotHome）后，关设置时 releaseMascotHold
      // 拿到 null 会直接 return，看山就停在「框隐藏时」算出的岛左上角兜底位、回不到圆框
      // （真机表现为停在框下方约 260px）。设置期间保留打开那一刻的快照，由关设置统一恢复。
      if (!settingsHold) mascotHold = null;
      if (compactResultOpen()) {
        // 手机紧凑结果页没有头像框可回：落到选中处旁边，没位置就藏起来。
        mascotAway = false;
        mascotPinned = false;
        avatar.setAttribute("data-away", "false");
        settleCompactMascot(true);
        revealCards();
        return;
      }
      if (!mascotAway && !mascotPinned) {
        if (mascotInFrame) { parkMascot(); return; }
        if (jumpFromHere()) return;
        const spot = approachSpot();
        runTo(spot.x, spot.y);
        return;
      }
      mascotAway = false;
      mascotPinned = false;
      avatar.setAttribute("data-away", "false");
      if (jumpFromHere()) return;
      const spot = approachSpot();
      runTo(spot.x, spot.y);
    }

    let stayInPlace = false;   // 实时画面这一轮：不做「收卡 → 跳回框里」那套，看山留在原地

    function scheduleHome(delay = 2400) {
      cancelLater(homeTimer);
      homeTimer = stayInPlace ? 0 : later(mascotHome, delay);
    }

    function pointToClient(position) {
      if (!position) return null;
      const area = isLive() ? imageArea(cam.getBoundingClientRect(), cam.videoWidth, cam.videoHeight) : actualArea();
      if (!area) return null;
      return {x: area.left + position.x * area.width, y: area.top + position.y * area.height};
    }

    // ── 摸头和寻宝提示只在待机时生效；结果页仍可拖动站在外面的看山 ──
    let hasExplored = false;

    function markExplored() {
      releaseMascotDrag();
      mascotPinned = false;
      avatar.removeAttribute("data-stand");
      if (hasExplored) return;
      hasExplored = true;
      avatar.setAttribute("data-locked", "true");
      // 拖拽留下的「停在外面」要收回来：回到正常工作位置
      mascotAway = false;
      avatar.setAttribute("data-away", "false");
      avatar.setAttribute("data-dragging", "false");
      parkMascot();
    }

    function isLocked() {
      return hasExplored || avatar.getAttribute("data-locked") === "true";
    }

    function canDragMascot() {
      if (busy || capturing || openingCamera || isLive() || settingsHold || currentMood === "waiting"
          || el("kanshan-3d")?.dataset?.startPose || mascotInFrame || talkingHome || talkingOut
          || diving || pendingRun || pendingReveal || (moveTimer && avatar.getAttribute("data-moving") === "true")) return false;
      return !isLocked() || (ready && point && !inspiration && call.getAttribute("data-explored") === "true");
    }

    function releaseMascotDrag() {
      if (!mascotDrag) return;
      const {pointerId} = mascotDrag;
      mascotDrag = null;
      avatar.setAttribute("data-dragging", "false");
      if (kanshanBody.hasPointerCapture?.(pointerId)) kanshanBody.releasePointerCapture(pointerId);
    }

    function boundedMascotPosition(x, y) {
      // 看山的头在小窗上方，用实际可见的画布或线稿计算边界。
      const node = avatar.getAttribute("data-mascot") === "3d"
        ? avatar.querySelector(".mascot-3d")
        : Array.from(avatar.querySelectorAll(".pose-img")).find(img => img.getClientRects().length && getComputedStyle(img).opacity !== "0");
      const pip = avatar.getBoundingClientRect();
      const vis = node?.getClientRects?.().length ? node.getBoundingClientRect() : pip;
      const offX = vis.left - pip.left;
      const offY = vis.top - pip.top;
      // 双栏待机时留在手账栏。已有结果时可以跨栏拖到照片上，避开顶栏。
      const box = !hasExplored && twoColumns?.matches ? island.getBoundingClientRect() : null;
      const left = box?.width ? box.left : 0;
      const top = box?.width ? box.top : hasExplored ? Math.max(0, stage.getBoundingClientRect().top) : 0;
      const right = box?.width ? Math.min(window.innerWidth, box.left + box.width) : window.innerWidth;
      return {
        x: Math.max(left + 8 - offX, Math.min(right - 8 - vis.width - offX, x)),
        y: Math.max(top + 8 - offY, Math.min(window.innerHeight - 8 - vis.height - offY, y))
      };
    }

    function initFloating() {
      let suppressUntil = 0;
      let petCount = 0;
      let petAt = 0;

      kanshanBody.addEventListener("pointerdown", event => {
        if (mascotDrag || event.isPrimary === false || (event.button && event.button !== 0) || !canDragMascot()) return;
        const rect = avatar.getBoundingClientRect();
        mascotDrag = {pointerId: event.pointerId, x: event.clientX, y: event.clientY, left: rect.left, top: rect.top, moved: false};
        // 抬手即使落在照片上，手势仍然属于看山。无捕获能力时沿用 window 监听。
        try { kanshanBody.setPointerCapture?.(event.pointerId); } catch {}
      });
      window.addEventListener("pointermove", event => {
        const drag = mascotDrag;
        if (!drag || event.pointerId !== drag.pointerId) return;
        if (!canDragMascot()) return releaseMascotDrag();
        const dx = event.clientX - drag.x;
        const dy = event.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx, dy) <= 6) return;
        if (!drag.moved) {
          drag.moved = true;
          cancelLater(homeTimer);
          homeTimer = 0;
          mascotPinned = true;
          mascotAway = true;
          avatar.removeAttribute("data-stand");
          avatar.setAttribute("data-dragging", "true");
          avatar.setAttribute("data-away", "true");
          if (!isLocked()) setWhisper("起飞啦～", 0);
        }
        const {x, y} = boundedMascotPosition(drag.left + dx, drag.top + dy);
        if (Math.abs(dx) > 2) avatar.setAttribute("data-facing", dx < 0 ? "left" : "right");
        placeMascot(x, y);
      });
      const finishDrag = event => {
        if (!mascotDrag || event.pointerId !== mascotDrag.pointerId) return;
        const moved = mascotDrag.moved;
        releaseMascotDrag();
        if (moved) {
          suppressUntil = Date.now() + 400;
          // 松手：停在落点并站稳（先落一下再站直，不再飘）
          avatar.setAttribute("data-stand", "true");
          avatar.setAttribute("data-land", "true");
          later(() => avatar.setAttribute("data-land", "false"), 320);
          if (!isLocked()) setWhisper("我就站在这儿陪你～", 2200);
        }
      };
      window.addEventListener("pointerup", finishDrag);
      window.addEventListener("pointercancel", finishDrag);
      kanshanBody.addEventListener("lostpointercapture", event => {
        if (event.target === kanshanBody) finishDrag(event);
      });

      kanshanBody.addEventListener("click", () => {
        if (isLocked()) return;                       // 已识别过：不做摸头反馈
        if (Date.now() < suppressUntil) return;
        const now = Date.now();
        petCount = now - petAt <= 2200 ? petCount + 1 : 1;
        petAt = now;
        if (petCount >= 3) {
          petCount = 0;
          triggerHop();
          play3d("pet");
          setWhisper("哈哈，好痒呀～", 2400);
          return;
        }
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

    // ── 待机寻宝提示：看山跑到画面区提醒一次，再回左栏原位 ──────────────
    // 胶囊本身由融合主页的 QuestBanner 渲染（.home .quest-banner），探索页只做两件事：
    // ① 把画面区的位置写进 :root 变量（--pa-photo-*），主页胶囊据此贴到画面上方；
    // ② 待机时读到胶囊里的提示，让看山跑到画面区提醒一次，再回左栏原位。
    let tipSeen = "";
    let tipPoll = 0;
    let tipReturn = 0;
    let tipAt = 0;              // 上一次站到胶囊旁边的时间：待机时隔一阵再提醒一次
    let tipAway = false;        // 这一趟是「去胶囊旁边提醒」：布局变了要跟着重新站位
    let photoRectKey = "";
    let toolsRectKey = "";
    const TIP_REPEAT_MS = 25000;

    function questTipText() {
      const strong = document.querySelector(".home .quest-banner:not(.is-celebrate) .quest-copy strong");
      if (!strong) return "";
      return (strong.textContent || "").replace(/^\s*寻宝\s*[：:]\s*/, "").trim();
    }

    // 站在画面区左上角：脚踩相框上沿，不压画面中心。
    // 融合主页的消息栈贴在看山右上方（3D 画布左上角 + 0.66w / 0.14h），站在胶囊旁边时
    // 这串气泡会盖住胶囊本身 —— 所以有胶囊时整体下移到胶囊下沿以下。
    function tipSpot() {
      const box = photo.getBoundingClientRect();
      const size = mascotSize();
      const vw = typeof window.innerWidth === "number" ? window.innerWidth : 1280;
      const vh = typeof window.innerHeight === "number" ? window.innerHeight : 800;
      const x = Math.round(box.left + 18);
      let y = Math.round(box.top - size + 34);
      const bannerEl = document.querySelector(".home .quest-banner:not(.is-celebrate)");
      if (bannerEl) {
        const b = bannerEl.getBoundingClientRect();
        if (b.height > 0) {
          let stackOffset = -12;                     // 没有 3D 画布时主页退到 .pip 右上角
          const cv = document.getElementById("kanshan-3d");
          if (cv) {
            const cr = cv.getBoundingClientRect();
            if (cr.height > 40) stackOffset = (cr.top - avatar.getBoundingClientRect().top) + cr.height * 0.14;
          }
          y = Math.max(y, Math.round(b.bottom + 8 - stackOffset));
        }
      }
      return {x: Math.max(8, Math.min(vw - size - 8, x)), y: Math.max(64, Math.min(vh - size - 8, y))};
    }

    function visitQuestTip(tip) {
      if (!tip) return;
      if (isLocked() || busy || diving || pendingRun || settingsHold) return;
      if (avatar.getAttribute("data-dragging") === "true") return;      // 用户正拖着他，别抢
      const box = photo.getBoundingClientRect();
      if (!(box.width > 0 && box.height > 0)) return;
      // 同一个任务只提醒一次太容易错过：待机时隔一阵再跑一趟
      if (tip === tipSeen && Date.now() - tipAt < TIP_REPEAT_MS) return;
      tipSeen = tip;
      tipAt = Date.now();
      tipAway = true;
      const spot = tipSpot();
      const wasHome = mascotInFrame;
      if (wasHome) leaveFrame();               // 还缩在框里：先顶出来再跑
      mascotAway = true;
      mascotPinned = true;                     // 钉住：布局一变别把他拽回左栏
      mascotTarget = {x: spot.x, y: spot.y};
      avatar.setAttribute("data-away", "true");
      // 主页自己刚发过一条任务消息时（.msg-stack 里有 .msg-item），只指个方向，别把同一句话再说一遍
      const homeMsg = !!document.querySelector(".home .msg-stack .msg-item");
      setWhisper(homeMsg ? "寻宝提示在这儿，出门找找看～" : "寻宝提示：" + tip + "，出门找找看～", 3400);
      cancelLater(tipReturn);
      tipReturn = later(() => {
        tipReturn = 0;
        tipAway = false;
        if (isLocked()) return;                // 这一趟里已经开始识别：markExplored 会把他收回去
        if (avatar.getAttribute("data-dragging") === "true") return;   // 用户把他拖走了：随他
        mascotHome();                          // 跑回左栏原位
      }, 3800);
      if (wasHome) {
        // 刚从框里顶出来：等「沉下去 → 顶上来」走完再起跑，别把出门动作盖掉
        cancelLater(pendingRun);
        pendingSpot = spot;
        pendingRun = later(() => {
          pendingRun = 0;
          pendingSpot = null;
          if (!mascotAway || !mascotTarget) return;
          const live = tipSpot();
          mascotTarget = {x: live.x, y: live.y};
          runTo(live.x, live.y);
        }, 840);
        return;
      }
      runTo(spot.x, spot.y);
    }

    function pollQuestTip() {
      tipPoll = later(pollQuestTip, 1500);
      if (isLocked()) return;
      const tip = questTipText();
      if (tip) visitQuestTip(tip);
    }

    // 画面区位置 → :root 变量；融合主页的寻宝胶囊据此贴到画面上方
    function publishPhotoRect() {
      const box = photo.getBoundingClientRect();
      if (!(box.width > 0 && box.height > 0)) return;
      const key = Math.round(box.left) + "," + Math.round(box.top) + "," + Math.round(box.width);
      if (key === photoRectKey) return;
      photoRectKey = key;
      const root = document.documentElement;
      if (!root || !root.style || typeof root.style.setProperty !== "function") return;
      root.style.setProperty("--pa-photo-left", Math.round(box.left) + "px");
      root.style.setProperty("--pa-photo-top", Math.round(box.top) + "px");
      root.style.setProperty("--pa-photo-width", Math.round(box.width) + "px");
      injectQuestBannerStyle();
    }

    // 画面区左下角那两个按钮（上传照片 / 反转镜头）跟着相框走：
    // 相框下面有空白就贴在相框下沿下方、贴相框左边；相框把舞台占满（没空白）时退到相框左下角里面；
    // 窄屏画面铺满、底栏压在上面时再往上让到底栏上沿。
    function publishToolsRect() {
      const tools = el("stage-tools");
      if (!tools) return;
      const stageBox = stage.getBoundingClientRect();
      const box = photo.getBoundingClientRect();
      const hasFrame = box.width > 0 && box.height > 0;
      let left = hasFrame ? box.left - stageBox.left : 12;
      let top;
      if (hasFrame) {
        const room = stageBox.bottom - box.bottom;          // 相框下面还剩多少空白
        top = room >= 60 ? box.bottom - stageBox.top + 14 : box.bottom - stageBox.top - 58;
      } else {
        top = stageBox.height - 64;
      }
      const dockEl = el("dock");
      const emptyVisible = emptyEl && !emptyEl.hidden && typeof emptyEl.getBoundingClientRect === "function";
      const islandBox = island && typeof island.getBoundingClientRect === "function" ? island.getBoundingClientRect() : null;
      const islandRight = islandBox ? (islandBox.right ?? (islandBox.left + islandBox.width)) : 0;
      const stageRight = stageBox.right ?? (stageBox.left + stageBox.width);
      const sideBySide = !!islandBox && islandBox.width > 0 &&
        (islandRight <= stageBox.left + 1 || islandBox.left >= stageRight - 1);
      if (!sideBySide) {
        // 20:9 手机相机主界面：工具钮固定在取景画面右下角；有紧凑识物卡时贴卡顶沿上方，收起聊天框时贴画面底部，与「对话」呼出钮平齐
        const dockVisible = !!(dockEl && typeof dockEl.getClientRects === "function" && dockEl.getClientRects().length);
        let visibleCount = 2;
        let toolsWidth = 0;
        try {
          const buttons = tools.querySelectorAll ? Array.from(tools.querySelectorAll("button:not([hidden])")) : [];
          const count = buttons.length;
          if (count > 0) visibleCount = count;
          // 「再拍一次」带文字后不再是 44px 圆钮，按实际宽度量，别把整排顶出右边缘。
          if (buttons.length) {
            toolsWidth = buttons.reduce((sum, b) => sum + (b.offsetWidth || 44), 0) + Math.max(0, count - 1) * 8;
          }
        } catch {}
        if (!toolsWidth) toolsWidth = visibleCount * 44 + Math.max(0, visibleCount - 1) * 8;
        left = Math.max(8, stageBox.width - toolsWidth - 12);
        if (islandBox && islandBox.height > 20 && islandBox.top > stageBox.top + 60) {
          top = islandBox.top - stageBox.top - 54;
        } else if (dockVisible) {
          top = dockEl.getBoundingClientRect().top - stageBox.top - 54;
        } else {
          top = stageBox.height - 56;
        }
      } else {
        if (dockEl && typeof dockEl.getClientRects === "function" && dockEl.getClientRects().length) {
          const d = dockEl.getBoundingClientRect();
          const toolsLeft = stageBox.left + left;
          const toolsRight = toolsLeft + (tools.offsetWidth || 144);
          const overlaps = d.right > toolsLeft && d.left < toolsRight;   // 底栏真的压在这些按钮上面
          if (d.height > 0 && overlaps && (!hasFrame || box.bottom > d.top)) {
            top = Math.min(top, d.top - stageBox.top - 52);
          }
        }
      }
      top = Math.max(8, Math.min(stageBox.height - 52, top));
      left = Math.max(8, left);
      const root = document.documentElement;
      if (!root || !root.style || typeof root.style.setProperty !== "function") return;
      // 主页紧凑结果页（point-result.css）把「对话」胶囊和工具排作为一整组水平居中：
      // 工具排以舞台中线为基准，再右移半个组合宽 —— (对话胶囊宽 + 8px 间距) / 2；
      // 对话胶囊稍后按实测左缘贴回工具排左侧 8px，整组中心就落在视口中线。
      // 桌面双栏 / 全屏对话 / 测试桩量不到宽度时偏移归零，不影响原有定位。
      const chatWidth = chatToggle && typeof chatToggle.offsetWidth === "number" ? chatToggle.offsetWidth : 0;
      const centerShift = chatWidth > 0 ? (chatWidth + 8) / 2 : 0;
      root.style.setProperty("--pa-tools-center-shift", centerShift + "px");
      const key = Math.round(left) + "," + Math.round(top);
      if (key !== toolsRectKey) {
        toolsRectKey = key;
        root.style.setProperty("--pa-tools-left", Math.round(left) + "px");
        root.style.setProperty("--pa-tools-top", Math.round(top) + "px");
      }
      if (typeof tools.offsetWidth === "number") void tools.offsetWidth;   // 先让新位置与居中偏移落进布局，再量给「对话」让位
      // 「对话」胶囊贴在工具排左侧：按工具排实测左缘写回 --pa-chat-right（相对岛右缘），
      // 这样「再拍一次」带文字变宽、或工具增减时，两者都不会挤在一起。
      try {
        const t = tools.getBoundingClientRect();
        const b = island && typeof island.getBoundingClientRect === "function" ? island.getBoundingClientRect() : null;
        if (t && t.width > 0 && b && b.width > 0) {
          const chatRight = Math.round(b.right - t.left + 8);
          if (chatRight > 0) root.style.setProperty("--pa-chat-right", chatRight + "px");
        }
      } catch {}
    }

    // 融合主页里把寻宝胶囊从「左栏顶部」挪到「画面区、摄像头画面上方」。
    // 只在两栏布局生效；变量没写出来之前不注入，胶囊保持主页原来的位置。
    function injectQuestBannerStyle() {
      if (document.getElementById("pa-quest-anchor")) return;
      if (!document.querySelector(".home")) return;      // 独立页没有主页胶囊
      const style = document.createElement("style");
      style.id = "pa-quest-anchor";
      style.textContent = [
        "@media (min-width: 900px) and (min-height: 560px) {",
        "  .home .quest-banner:not(.is-celebrate) {",
        "    top: auto;",
        "    bottom: calc(100vh - var(--pa-photo-top, 0px) + 10px);",
        "    left: calc(var(--pa-photo-left, 0px) + var(--pa-photo-width, 0px) / 2);",
        "    max-width: min(560px, calc(var(--pa-photo-width, 100vw) - 28px));",
        "  }",
        "}",
      ].join("\n");
      document.head.appendChild(style);
    }

    // ── 刘看山 3D ─────────────────────────────────────────────
    // 状态跟着正式页走：八种情绪、讲述、忙碌、跑动、拖拽、朝向；没有 WebGL 就保留线稿。
    let mascot3d = null;
    let quietFor = 0;
    let wakeGreetTimer = 0;
    let stopMascotLoop = null;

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
      const facing = avatar.getAttribute("data-facing") === "left" ? "left" : "right";
      let view = null;
      if (mascotAway && mascotTarget && mascotPos) {
        const dx = mascotTarget.x - (mascotPos.x + mascotSize() / 2);
        view = Math.max(-1.2, Math.min(1.2, dx / Math.max(180, mascotSize())));
      }
      return {
        mood: currentMood,
        speaking: flag("data-speaking"),
        busy: flag("data-busy"),
        moving: flag("data-moving"),
        away: mascotAway,
        dragging: flag("data-dragging"),
        facing,
        view,
        asleep: quietFor > 26,
        sitting: flag("data-sitting")
      };
    }

    function startMascot3d() {
      const canvas = el("kanshan-3d");
      if (mascot3d || !canvas || typeof window.requestAnimationFrame !== "function" || typeof document.createElement !== "function") return;
      if (typeof window.WebGL2RenderingContext !== "function") return;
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
        if (canvas.dataset?.startPose) play3d(canvas.dataset.startPose);
        let last = typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now();
        let lastSize = 0;
        // 画布尺寸缓存起来：渲染循环里每帧读 clientWidth，DOM 一脏就是一次强制同步布局。
        // 只在 ResizeObserver 回调里更新（没有 ResizeObserver 的环境才回退到每帧读）。
        let canvasSize = Math.round(canvas.clientWidth) || 0;
        if (typeof ResizeObserver === "function") {
          try {
            new ResizeObserver(entries => {
              const box = entries && entries[0] && entries[0].contentRect;
              const width = box ? Math.round(box.width) : 0;
              if (width > 0) canvasSize = width;
            }).observe(canvas);
          } catch {
            /* 观察不到就退回每帧读 */
          }
        }
        // 3D 渲染一旦坏掉（WebGL 上下文丢了 / 驱动抽风）就退回 2D 线稿：
        // data-mascot 一摘，.pose-img 重新显示，看山不会凭空消失。
        let broken = false;
        let frameId = 0;
        let stopLoop = null;
        const fallbackTo2d = () => {
          if (broken) return;
          broken = true;
          mascot3d = null;
          stopLoop?.();
          avatar.removeAttribute("data-mascot");
          avatar.removeAttribute("data-talking");
          if (cv3d) { cv3d.style.transition = ""; cv3d.style.opacity = ""; cv3d.style.transform = ""; }
        };
        const cv3d = el("kanshan-3d");
        if (cv3d && typeof cv3d.addEventListener === "function") {
          cv3d.addEventListener("webglcontextlost", event => {
            event?.preventDefault?.();
            fallbackTo2d();
          });
        }
        const frame = now => {
          frameId = 0;
          if (broken || mascot3d !== mascot || document.hidden) return;
          try {
            const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
            last = now;
            // 看山在头像框里时 3D 画布本来就被 CSS 隐藏，不为不可见画布继续出图。
            if (canvas.dataset?.startPose || avatar.getAttribute("data-home") !== "true") {
              // 缓冲按「显示尺寸」给：画布被 CSS 放大时（讲述态 1.4 倍）缓冲不跟上，画面就是被拉伸出来的糊。
              // 缩放过程里按 0.2 一档取整：别每帧重建缓冲（重建一次约 1ms，连着 26 帧会掉帧）。
              const shown = canvasSize || Math.round(canvas.clientWidth);
              const size = Math.round(shown * Math.max(0.2, Math.ceil(artScale * 5) / 5));
              if (size > 0 && size !== lastSize) { mascot.setSize(size); lastSize = size; }
              // 一直没人理它就打个盹；你一点它、它一动就醒，醒来先伸个懒腰。
              const quiet = currentMood === "ready" && !busy && !remoteSpeech?.playing && !narrating && !mascotAway
                && avatar.getAttribute("data-whisper-open") !== "true";
              const wasAsleep = quietFor > 26;
              quietFor = quiet ? quietFor + dt : 0;
              if (wasAsleep && !quiet) {
                cancelLater(wakeGreetTimer);
                wakeGreetTimer = later(() => {
                  wakeGreetTimer = 0;
                  if (!mascot3d) return;
                  play3d("wakeGreet");
                  setWhisper("唔…我醒啦！", 2400);
                }, 1700);
              }
              mascot.setState(canvas.dataset?.startPose
                ? {mood: "ready", speaking: false, busy: false, moving: false, away: false,
                   dragging: false, facing: "right", view: canvas.dataset.startPose === "point" ? 0.5 : 0.12,
                   asleep: false, sitting: false}
                : readMascot3d());
              mascot.step(reduceMotion() ? 0 : dt);   // 减少动态效果：时间不往前走，停在静态站姿
              mascot.render();
            }
          } catch {
            fallbackTo2d();   // 渲染抛错：循环就此停掉，别让它静默卡死在一张空白画布上
            return;
          }
          if (!broken && mascot3d === mascot && !document.hidden) frameId = window.requestAnimationFrame(frame);
        };
        const onVisibility = () => {
          if (document.hidden) {
            if (frameId) window.cancelAnimationFrame(frameId);
            frameId = 0;
          } else if (!broken && mascot3d === mascot && !frameId) {
            last = typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now();
            frameId = window.requestAnimationFrame(frame);
          }
        };
        const greetJournal = event => {
          if (!canvas.dataset?.startPose || reduceMotion()) return;
          const pose = event.detail?.pose;
          if (["wave", "happy", "salute"].includes(pose)) play3d(pose);
        };
        canvas.addEventListener?.("pointatlas:journal-greet", greetJournal);
        if (typeof document.addEventListener === "function") document.addEventListener("visibilitychange", onVisibility);
        stopLoop = () => {
          if (frameId) window.cancelAnimationFrame(frameId);
          frameId = 0;
          canvas.removeEventListener?.("pointatlas:journal-greet", greetJournal);
          if (typeof document.removeEventListener === "function") document.removeEventListener("visibilitychange", onVisibility);
          if (stopMascotLoop === stopLoop) stopMascotLoop = null;
        };
        stopMascotLoop = stopLoop;
        // 立刻同步画第一帧：别让画布「先显示、后出图」。data-mascot 一翻，2D 姿势图立刻
        // display:none，画布要等下一次 rAF 才出图（首帧还要编译着色器），中间那几帧看山是空的——
        // 第一次进入画面时看起来就是「他忽然消失了」。
        // 翻转和首帧在同一任务里做完，浏览器不会在中间插一帧。
        if (!document.hidden) try {
          frame(typeof performance !== "undefined" && typeof performance.now === "function" ? performance.now() : Date.now());
        } catch {
          frameId = window.requestAnimationFrame(frame);
        }
      }).catch(() => {});
    }

    // ── 讲述正文 ───────────────────────────────────────────────
    function showNote(label, heading, body) {
      clearTargetChoices();
      el("speech-retry").hidden = true;
      el("reply-label").textContent = label;
      el("reply-heading").textContent = heading;
      el("reply").textContent = body;
      resetResultScroll();
      el("peek-title").textContent = heading;
      el("peek-sub").textContent = label;
      el("source-mode").textContent = label;   // 来源标签并进标题条右边那枚胶囊里滚着播
      peekText.textContent = body || "";
      stopTalking();
    }

    function stopTalking() {
      cancelLater(talking);
      talking = 0;
      narrating = false;
      for (const span of talkingSpans) span.classList?.remove?.("on");
      talkingSpans = [];
      exitTalking();
    }

    // 讲述时小窗出框放大，正文逐句高亮；可选朗读由 read() 负责。
    function narrate(text, totalDurationMs = 0) {
      stopTalking();
      if (!text || !text.trim()) return;
      const parts = text.match(/[^。！？!?]+[。！？!?]?/g) || [text];
      const spans = buildReply(text, responseVisualNote);   // 句子 + 角标一起搭好
      talkingSpans = spans;
      narrating = true;
      avatar.setAttribute("data-speaking", "true");
      play3d(pointShot());
      enterTalking();              // 框放大出卡，框里换 3D 开口讲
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
          : later(() => { stopTalking(); actions(); if (!remoteSpeech && !stayInPlace && !mascotPinned) mascotHome(); }, 1000);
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
      const caption = el("trail-caption");
      // 足迹芯片的真实挂载点是跑马灯内层 #trail-set（HTML 结构 #trail-list > #trail-track > #trail-set，
      // 样式与 watchTicker 都按这一层工作）。node 单测的极简 DOM 桩不模拟嵌套，每个 id 是互不相关的
      // 独立节点、#trail-set 不在 #trail-list 内；那种环境下直接挂到 #trail-list，让测试读取的足迹容器
      // 在两种环境下都能拿到芯片。真实浏览器里 contains 为真，仍挂 #trail-set，跑马灯结构不变。
      const trailView = el("trail-list");
      const trailSet = el("trail-set");
      const list = trailView && trailSet && typeof trailView.contains === "function" && trailView.contains(trailSet)
        ? trailSet
        : (trailView || trailSet);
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
      // 原来这里还有一句「我在这张图上发现了」：它和卡顶的标题说的是同一件事，删掉，
      // 这一行只留发现本身（想回到某一处发现，点它的纸片即可）。
      caption.textContent = "";
      for (const note of notes) {
        const chip = document.createElement("button");
        const pin = document.createElement("button");
        chip.className = "chip";
        chip.textContent = note.detail;
        const revisit = () => {
          if (isLive()) setMode("camera", true);
          chatUserAction("point", note.detail || note.correctedName || "这里");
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

    // 手记按整段署名，混合回答只收录可归于原文的讲解。
    function journalText() {
      return responseVisualNote && responseText.startsWith(responseVisualNote)
        ? responseText.slice(responseVisualNote.length).replace(/^说到原因，/, "") : responseText;
    }

    function rememberNote(data, source) {
      if (inspiration) return;  // 灵感照常记入图鉴，但没有可标注的照片。
      const previous = notes.find(note => note.x === point.x && note.y === point.y);
      const sameName = notes.find(note => note.detail === currentLabel);
      const entry = {detail: currentLabel, correctedName, order: previous?.order ?? sameName?.order ?? nextNoteOrder++,
        mode: data.mode || "science", x: point.x, y: point.y,
        text: journalText(), author: source?.author || "", title: source?.title || "", url: source?.url || ""};
      notes = [entry, ...notes.filter(note => note !== previous && note !== sameName)].slice(0, 6);
      renderTrail();
    }

    function clearConversation() {
      conversation = [];
      qaThread.replaceChildren();
      qaThread.hidden = true;
      setHistoryFold(false);
    }

    // 追问时把「上一轮的东西」先折成一行：知乎圆桌、之前的问答、来源小票、发现轨迹都收起来，
    // 点一下再全展开。每轮正文显形时重新折上（见 bodyWait）。
    function setHistoryFold(open) {
      const card = typeof document !== "undefined" && typeof document.querySelector === "function"
        ? document.querySelector(".sheet-card") : null;
      const toggle = el("history-toggle");
      const previous = qaThread.children.length;
      if (!card || !toggle || previous < 1) {
        if (card && typeof card.removeAttribute === "function") card.removeAttribute("data-history");
        if (toggle) {
          toggle.hidden = true;
          toggle.setAttribute("aria-expanded", "false");
        }
        return;
      }
      armLayoutGuard();   // 折叠 / 展开会改岛高：先记下旧矩形
      card.setAttribute("data-history", open ? "open" : "folded");
      toggle.hidden = false;
      toggle.setAttribute("aria-expanded", String(open));
      toggle.textContent = open ? "收起历史" : ("展开历史 · 前面 " + previous + " 轮问答");
    }
    el("history-toggle")?.addEventListener("click", () => {
      const card = typeof document !== "undefined" && typeof document.querySelector === "function"
        ? document.querySelector(".sheet-card") : null;
      if (!card) return;
      const open = card.getAttribute("data-history") !== "open";
      setHistoryFold(open);
      if (open && homeClient && !inspiration && chatIslandInner && chatFollowEnabled()) {
        // 展开时同时保留「收起历史」和第一条问答；不滚动外面的主页。
        const toggle = el("history-toggle");
        if (scrollResultTo(toggle)) return;
        const top = chatIslandInner.getBoundingClientRect().top + chatHead.offsetHeight;
        chatIslandInner.scrollTop += toggle.getBoundingClientRect().top - top - 4;
      }
    });

    function setDetail(detail) {
      if (conversation.length && conversation[0].detail !== detail) clearConversation();
      currentLabel = detail;
    }

    function recordTurn(message, author, data) {
      if (!message && !conversation.at(-1)?.message) conversation.pop();
      const speaker = isExample() ? "探索示例" : data.narration === "visual_observation" ? MOOD_META.observation.status
        : data.mode === "companion" ? "第三方 AI 补充" : "看山";
      conversation.push({detail: currentLabel, message, text: responseText, author, speaker, mixed: !!data.visual_note});
      conversation = conversation.slice(-4);
      renderConversation();
    }

    function renderConversation(includeLatest = false) {
      // 正文已有当前轮。中断或失败时没有新正文，上一轮仍要能从历史回看。
      const history = includeLatest ? conversation : conversation.slice(0, -1);
      qaThread.replaceChildren();
      qaThread.hidden = !history.length;
      for (const item of history) {
        const row = document.createElement("li");
        if (item.message) {
          const prompt = document.createElement("p");
          prompt.className = "q";
          prompt.textContent = "我问 · " + item.message;
          row.append(prompt);
        }
        const answer = document.createElement("p");
        answer.className = "a";
        answer.textContent = item.speaker + " · " + item.text;
        row.append(answer);
        if (item.author) {
          const credit = document.createElement("small");
          credit.textContent = (isExample() ? "留存资料 · " : item.mixed ? "讲解参考 · 知乎作者 · " : "知乎作者 · ") + item.author;
          row.append(credit);
        }
        qaThread.append(row);
      }
    }

    saveNote.addEventListener("click", () => {
      if (!notes.length) return;
      try {
        toast(downloadNotes(subject, el("kanshan"), noteButtons.map(item => item.note)));
        play3d("write");
        setWhisper("手记导出好啦～", 2400);
      } catch {
        play3d("encourage");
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

    const MEMORY_DOMAIN_LABELS = {
      "city-engineering": "工程机关",
      "old-eaves": "古建人文",
      "plant-mechanisms": "植物生态",
      "micro-nature": "微观察自然"
    };

    function buildMemorySyncPayload(mem) {
      if (!mem || typeof mem !== "object") return null;
      const body = {};
      if (Array.isArray(mem.long_term)) body.long_term = mem.long_term;
      if (mem.persona && typeof mem.persona === "object" && !Array.isArray(mem.persona)) {
        body.persona = mem.persona;
      }
      if (Array.isArray(mem.treasure_history)) body.treasure_history = mem.treasure_history;
      if (mem.active_quest && typeof mem.active_quest === "object" && !Array.isArray(mem.active_quest)) {
        body.active_quest = mem.active_quest;
      }
      return Object.keys(body).length ? body : null;
    }

    function emitMemoryChange(mem) {
      try {
        if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
          window.dispatchEvent(new CustomEvent("pointatlas:memory", {
            detail: { memory: mem || { long_term: [], persona: {}, treasure_history: [], active_quest: null } }
          }));
        }
      } catch {}
    }

    function writeStoredMemory(mem, { silent = false } = {}) {
      if (!hasLocalStorage()) return;
      try {
        if (!mem) {
          window.localStorage.removeItem(MEMORY_STORAGE_KEY);
          if (!silent) emitMemoryChange(null);
          return;
        }
        const existing = readStoredMemory() || {};
        const payload = {
          long_term: Array.isArray(mem.long_term) ? mem.long_term : [],
          persona: mem.persona || {},
          treasure_history: Array.isArray(mem.treasure_history)
            ? mem.treasure_history
            : (Array.isArray(existing.treasure_history) ? existing.treasure_history : []),
          active_quest: Object.prototype.hasOwnProperty.call(mem, "active_quest")
            ? (mem.active_quest || null)
            : (existing.active_quest || null)
        };
        window.localStorage.setItem(MEMORY_STORAGE_KEY, JSON.stringify(payload));
        if (!silent) emitMemoryChange(payload);
      } catch {}
    }

    function renderMemory(mem) {
      memoryState = mem || memoryState;
      const persona = memoryState?.persona || {};
      const longTerm = Array.isArray(memoryState?.long_term) ? memoryState.long_term : [];
      const treasures = Array.isArray(memoryState?.treasure_history) ? memoryState.treasure_history : [];
      const treasuresCount = Math.max(Number(persona.treasures_found) || 0, treasures.length);
      const title = persona.title || "成长中的看山";
      const totalTurns = Number(persona.total_turns) || 0;
      const ratio = typeof persona.science_ratio === "number" ? persona.science_ratio : 50;
      const stylePref = persona.override_style || "auto";
      const pacePref = persona.override_pace || "auto";

      const badgeCount = longTerm.length + treasuresCount;
      const navLabel = badgeCount ? (title + " · " + badgeCount) : title;
      if (memoryToggle) memoryToggle.textContent = navLabel;
      for (const trigger of settingsTriggers()) trigger.title = "设置 · " + navLabel;
      el("persona-title").textContent = title;
      el("memory-stats").textContent = "已互动 " + totalTurns + " 轮 · " + longTerm.length + " 张跨图记忆"
        + (treasuresCount ? (" · " + treasuresCount + " 处寻宝足迹") : "");
      el("persona-note").textContent = persona.trait_note || "理性知识与温暖故事均衡搭配，会用轻松适中的节奏引导你观察。";
      el("persona-science-bar").style.width = ratio + "%";

      const tagsBox = el("memory-interest-tags");
      if (tagsBox) {
        tagsBox.replaceChildren();
        const profile = memoryState?.interest_profile || persona || {};
        const domainMap = (profile.interest_domains && typeof profile.interest_domains === "object")
          ? profile.interest_domains : {};
        const ranked = Object.entries(domainMap)
          .filter(([, score]) => Number(score) > 0)
          .sort((a, b) => Number(b[1]) - Number(a[1]))
          .slice(0, 3);
        tagsBox.hidden = ranked.length === 0;
        ranked.forEach(([routeId], idx) => {
          const span = document.createElement("span");
          span.className = "memory-domain-chip" + (idx === 0 ? " is-top" : "");
          span.textContent = (idx === 0 ? "最爱：" : "") + (MEMORY_DOMAIN_LABELS[routeId] || routeId);
          tagsBox.append(span);
        });
      }

      for (const opt of ["auto", "science", "story", "balanced"]) {
        el("pref-style-" + opt).setAttribute("data-active", String(stylePref === opt));
      }
      for (const opt of ["auto", "active", "gentle", "quiet"]) {
        el("pref-pace-" + opt).setAttribute("data-active", String(pacePref === opt));
      }

      const treasureBox = el("memory-treasure-box");
      const treasureList = el("memory-treasure-list");
      if (treasureBox && treasureList) {
        treasureList.replaceChildren();
        treasureBox.hidden = treasures.length === 0;
        for (const t of treasures.slice(0, 6)) {
          const li = document.createElement("li");
          const name = document.createElement("span");
          name.textContent = "藏宝图点亮「" + (t.target || "") + "」";
          const route = document.createElement("span");
          route.className = "memory-treasure-route";
          route.textContent = MEMORY_DOMAIN_LABELS[t.route_id] || "自定义宝藏";
          li.append(name, route);
          treasureList.append(li);
        }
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

    async function refreshMemoryAfterSwitch(signal) {
      if (!hasLocalStorage()) return null;
      const epoch = memoryEpoch;
      try {
        const token = await sessionToken();
        if (signal?.aborted || epoch !== memoryEpoch) return null;
        const res = await fetch("/api/explore/memory", {
          method: "GET", signal,
          headers: {Authorization: "Bearer " + token},
          cache: "no-store"
        });
        if (!res.ok || signal?.aborted || epoch !== memoryEpoch) return null;
        const data = await res.json();
        if (signal?.aborted || epoch !== memoryEpoch) return null;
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

    // 手机讲稿只露出前几行，手记入口跟着标题。复用同一枚按钮和原有权限判断。
    function syncGuideActions() {
      const row = el("guide-actions");
      const journal = !!exampleJournal && !exampleJournal.hidden;
      const inTitle = journal && isMobileViewport();
      if (inTitle) {
        if (exampleJournal.parentNode !== drawerHandle.parentNode) drawerHandle.after(exampleJournal);
      } else if (exampleJournal?.parentNode && exampleJournal.parentNode !== row) {
        el("zoom-detail").before(exampleJournal);
      }
      const name = el("name-detail");
      row.hidden = el("zoom-detail").hidden && retry.hidden && (!offlineDiscovery || offlineDiscovery.hidden)
        && (!demoVideo || demoVideo.hidden)
        && !(journal && !inTitle) && !(name.parentNode === row && !name.hidden);
    }

    function actions() {
      stop.hidden = !(busy || remoteSpeech || recording);
      // 检索中跟随进度行。朗读和录音共用同一个按钮，留在可见的标题栏。
      const stopRow = !busy && !stop.hidden ? stopTitleRow : stopProgressRow;
      if (stopRow && stop.parentElement !== stopRow) stopRow.append(stop);
      if (!stop.hidden) stop.setAttribute("aria-label", busy ? "停止探索" : recording ? "停止录音" : "停止朗读");
      retry.hidden = !retryAction;
      surface.disabled = !!inspiration || !(ready || isLive());
      question.disabled = restricted || !(ready && point) || busy || transcribing;
      el("ask").disabled = question.disabled || questionComposing || !question.value.trim();
      micButton.disabled = restricted || (canRecordAsr ? (!ready || busy || transcribing) : question.disabled);
      // 语音条现在长在操作岛上：还没指出要看的地方时不占位置，免得摆一个点不动的入口。
      el("voice-dock").hidden = !point;
      micButton.setAttribute("data-recording", String(recording));
      micButton.setAttribute("data-transcribing", String(transcribing));
      if (canRecordAsr) {
        micButton.setAttribute("aria-pressed", String(recording));
        el("mic-title").textContent = recording
          ? "松开发送…"
          : transcribing ? "正在转写…" : "按住语音问看山";
        el("mic-sub").textContent = recording
          ? "放心慢慢说，说完再点一次发给看山"
          : transcribing ? "马上交给刘看山回答" : "直接说出你的好奇，不用打字";
      }
      const recovery = !restricted && call.getAttribute("data-user-mode") === "parent" && !busy
        && (!!retryAction || guide.getAttribute("data-offline-offer") === "true");
      const offerOffline = !!(recovery && !isExample() && homeClient?.openOffline && offlineDiscovery);
      if (demoVideo) {
        demoVideo.hidden = !recovery;
        if (!recovery) demoVideo.removeAttribute("href");
        else demoVideo.href = homeClient && document.baseURI
          ? new URL("demo/pointatlas.mp4", document.baseURI).href : "/home/demo/pointatlas.mp4";
      }
      const offerJournal = !!(!restricted && isExample() && exampleEntry && !busy && homeClient?.openExampleJournal);
      if (exampleJournal) exampleJournal.hidden = !offerJournal;
      if (offlineDiscovery) offlineDiscovery.hidden = !offerOffline;
      // 名称是这一步的主操作，示例只是另一条路。复用改名按钮和原来的键盘、语音输入。
      const naming = !!currentVisionNotice();
      const nameButton = el("name-detail");
      const actionRow = el("guide-actions");
      if (naming && nameButton.parentNode !== actionRow) actionRow.insertBefore?.(nameButton, offlineDiscovery);
      if (!naming && nameButton.parentNode === actionRow) el("drawer-handle").after(nameButton);
      if (offlineHint) offlineHint.hidden = !offerOffline || naming;
      syncGuideActions();
      const shareBtn = el("share-zhihu");
      if (shareBtn) shareBtn.disabled = !(notes.length > 0 || currentLabel);
      const radarBtn = el("radar-btn");
      if (radarBtn) {
        radarBtn.hidden = !!inspiration || !(ready && !isLive());
        radarBtn.disabled = !!hotspotRequest || busy;
        radarBtn.setAttribute("data-loading", String(!!hotspotRequest));
        radarBtn.setAttribute("data-active", String(photoHotspots.length > 0));
      }
      syncRadarQuickBtn();
      syncTypingForm();
      syncCameraFacingControls();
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
      // 嵌入主页时，麦克风和文字框一直并排。独立页仍支持原来的语音长条。
      const expanded = !!homeClient || !hasVoice || typingOpen || editingName || missingName;
      form.setAttribute("data-collapsed", String(!expanded));
      if (typingToggle) {
        // 文字框已在场时无需第二个打字入口。语音长条模式始终保留同排键盘键。
        typingToggle.hidden = expanded;
        typingToggle.disabled = question.disabled;
        typingToggle.setAttribute("aria-controls", "question-form");
        typingToggle.setAttribute("aria-expanded", String(expanded));
        typingToggle.setAttribute("aria-pressed", String(typingOpen || editingName));
      }
    }

    function readCameraFacing() {
      try {
        return window.localStorage?.getItem(CAMERA_FACING_KEY) === "user" ? "user" : "environment";
      } catch {
        return "environment";
      }
    }

    function syncCameraFacingControls() {
      for (const option of ["environment", "user"]) {
        el("pref-camera-" + option)?.setAttribute("data-active", String(facing === option));
      }
    }

    function setCameraFacing(nextFacing) {
      facing = nextFacing === "user" ? "user" : "environment";
      try { window.localStorage?.setItem(CAMERA_FACING_KEY, facing); } catch {}
      syncCameraFacingControls();
      if (stream && mode === "camera") startCamera(true);
      setWhisper(facing === "user" ? "已切到前置镜头。" : "已切到后置镜头。", 1800);
    }

    // 同一点位默认是追问。检索失败后，单独说出物品名表示纠正识别结果；
    // 真正的问题和“再试一次”等命令仍需保留当前物品及上次问题。
    function canReplaceTopic() {
      return !!homeClient && !isExample() && !inspiration && !!point
        && (!!guide.getAttribute("data-lookup-outcome") || currentMood === "error");
    }

    function submitsName(text) {
      if (editingName) return true;
      if (!canReplaceTopic()) return false;
      const term = text.replace(/[。.!！]+$/, "").trim();
      if (!/^[\u3400-\u9fffA-Za-z0-9０-９· ]{1,17}$/.test(term)) return false;
      if (/^(?:再|重新|重试|重来|继续|换个|换一|请|帮|给我|我想|告诉|介绍|解释|讲|说|看看|它|他|她|这个|那个|这里|可以|能不能|有没有|还有)/.test(term)) return false;
      return !/(?:为什么|为啥|什么|怎么|怎样|如何|哪|多少|多大|多久|谁|几种|几岁|有啥|啥用|作用|用途|原理|故事|历史|一下|[吗呢吧呀啊了]$)/.test(term);
    }

    function setNameInput(active) {
      editingName = active;
      el("question-form").setAttribute("data-editing-name", String(active));
      const replaceable = canReplaceTopic();
      const suggestion = homeClient && el("options")?.firstElementChild?.textContent;
      question.placeholder = active ? "输入你指的物品或部位名称"
        : replaceable ? "输入新名称，或继续追问" : suggestion ? "试试问：" + suggestion : "有什么想问看山吗～";
      el("question-label").textContent = active || replaceable ? question.placeholder : "关于这个细节，你还想问什么？";
      el("ask").setAttribute("aria-label", active ? "按这个名称探索" : "发送问题");
      el("name-detail").textContent = missingName ? "填写名称" : active ? "取消改名" : "改名称";
      syncTypingForm();
    }

    function clearEvidence() {
      exampleEntry = null;
      guide.removeAttribute("data-lookup-outcome");
      guide.removeAttribute("data-offline-offer");
      guide.removeAttribute("data-search-access-unavailable");
      retry.textContent = "再试一次";
      if (guide.getAttribute("data-point-unclear") === "true") {
        guide.removeAttribute("data-point-unclear");
        el("guide-nudge-card").hidden = false;
        const closeup = el("point-detail");
        if (closeup && !closeup.hidden) {
          closeup.hidden = true;
          closeup.width = 672; // 清掉上一轮的照片像素
        }
      }
      chainReset();
      clearTargetChoices();
      el("options").replaceChildren();
      const nudgeSide = document.querySelector?.(".nudge-side");
      if (nudgeSide) nudgeSide.scrollLeft = 0;
      el("sources").replaceChildren();
      el("source-credit").textContent = "";
      renderSourceReceipt(null);
      syncSourceBox();
      const zqEl = el("zhihu-question");
      if (zqEl) { zqEl.textContent = ""; zqEl.hidden = true; }
      const pWrap = el("perspectives-wrap");
      const pList = el("perspectives-list");
      if (pList) pList.replaceChildren();
      if (pWrap) pWrap.hidden = true;
      const avatars = el("perspective-avatars");
      if (avatars) { avatars.replaceChildren(); avatars.hidden = true; }
      activePerspectives = [];
      syncPerspectiveAuthorLabel();
      perspectiveRequest = null;
      pendingPerspectiveId = "";
      const askTrig = el("ask-zhihu-trigger");
      const askCard = el("zhihu-ask-card");
      // 这两颗现在各自独立（不再共用一个 quiz-bar 外壳）：新一轮开始先都收着，答案回来再按结果放出来
      if (askTrig) { askTrig.hidden = true; askTrig.textContent = "去知乎发问"; askTrig.setAttribute("data-highlight", "false"); }
      if (askCard) askCard.hidden = true;
      resetQuiz();
      lastZhihuQuestion = "";
      lastZhihuQuestionUrl = "";
      lastSourceAuthor = "";
      lastChildQuestion = "";
      responseText = "";
      responseVisualNote = "";
      responseGuide = "";
      responseSelection = null;
      el("guide-nudge").textContent = "";
      el("guide-nudge").hidden = true;
      currentRegion = null;
      clearHalo();
      currentLabel = "";
      el("zoom-detail").hidden = true;
      el("name-detail").hidden = true;
      missingName = false;
      typingOpen = false;
      setNameInput(false);
    }

    // 后端没有合适出处时的通用兜底句（与 guide 看山想问重复，命中就不重复展示）。
    const GENERIC_FALLBACKS = [
      "我找到的帖子还不足以解释你问的这一处",
      "这里还没有适合讲给你听的依据",
      "先指一处你想了解的细节吧",
      "我们只聊眼前这个物品吧",
      "刚才还没有找到能解释这里的帖子",
      "只凭这个细节，我还找不到合适的帖子",
      "这段原文还不足以回答这个问题",
      "我暂时连不上知乎"
    ];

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
      cancelLater(active.audioTimer);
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
      // 与服务端 split_speech_segments 保持同一顺序。
      return [responseText, responseGuide].filter(Boolean).join(" ");
    }

    // 到达即展示文字，声音只控制逐句高亮，不阻塞阅读。
    const FIRST_AUDIO_WAIT_MS = 6000;
    async function readWithCustomVoice(text, stamp, manual = false) {
      const active = {controller: new AbortController(), audio: null, url: "", audios: [], urls: [], playing: false};
      remoteSpeech = active;
      el("speech-retry").hidden = true;
      actions();
      el("speech-status").textContent = "正在准备看山的声音…";
      const current = () => remoteSpeech === active && clock.current(stamp);
      const finish = () => {
        if (!current()) return;
        stopTalking();
        discardRemoteSpeech();
        actions();
        if (!mascotPinned) mascotHome();
      };
      const fail = (error) => {
        if (!current()) return;
        discardRemoteSpeech();
        actions();
        el("speech-retry").hidden = false;
        if (error?.name === "NotAllowedError") {
          speechNeedsGesture = true;
          renderSpeechToggle();
          el("speech-status").textContent = "浏览器拦截了自动发声，点一下「播放朗读」即可重试。";
        } else {
          el("speech-status").textContent = "看山语音暂时不可用，可以先读文字。";
        }
        if (responseText.trim() && !narrating) narrate(responseText);
      };
      active.audioTimer = later(() => {
        if (!current() || active.playing) return;
        cancelPerspectiveAutoplay();
        fail();
        toast("声音还没准备好，先读文字吧。");
      }, manual ? 25000 : FIRST_AUDIO_WAIT_MS);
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
            cancelLater(active.audioTimer);
            active.playing = true;
            el("speech-status").textContent = "";
            actions();
            const seg0Ms = Number.isFinite(clip.audio.duration) && clip.audio.duration > 0
              ? clip.audio.duration * 1000 : 0;
            const estTotal = (totalSegments > 1 && seg0Ms > 0 && clip.chars > 0)
              ? seg0Ms * (text.length / clip.chars) : seg0Ms;
            const bodyMs = estTotal * responseText.length / Math.max(text.length, 1);
            if (responseText.trim()) narrate(responseText, Math.round(bodyMs));
          }
        };
        await playStep(first, 0);
      } catch (error) {
        fail(error);
      }
    }

    el("speech-retry")?.addEventListener("click", () => {
      if (!speakEnabled || !responseSelection || !clock.current(responseSelection) || remoteSpeech) return;
      activateSpeechOutput();
      cancelPerspectiveAutoplay();
      readWithCustomVoice(spokenReply(), responseSelection, true);
    });

    function read(text) {
      if (!speakEnabled || !canUseCustomVoice || !text.trim()) return;
      silence();
      if (responseSelection && clock.current(responseSelection)) {
        readWithCustomVoice(text, responseSelection);
      }
    }

    function renderSpeechToggle() {
      speechButton.disabled = !canUseCustomVoice;
      if (!speakEnabled) el("speech-retry").hidden = true;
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
      if (isLive() || inspiration) return null;
      return imageArea(subject.getBoundingClientRect(), subject.naturalWidth, subject.naturalHeight);
    }

    function hideHalo() {
      if (haloAnim) { haloAnim.cancel(); haloAnim = null; }
      halo.hidden = true;
    }

    // 新一轮点选 / 换图 / 叫停：光晕收掉，并允许下一次认出主体时再演一遍
    function clearHalo() {
      hideHalo();
      morphed = false;
    }

    // 认出主体：落点圆环化成暖光、撑到主体大小，再淡出把位置让给跑马灯。
    // 只演一次：recognized 带来 region 时就演，最终结果只在还没演过时才补演。
    function morphRegion() {
      if (morphed || !currentRegion || !point) return;
      const area = actualArea();
      if (!area || reduceMotion() || typeof halo.animate !== "function") return;
      const parent = photo.getBoundingClientRect();
      const [x, y, w, h] = currentRegion;
      const from = {
        left: (area.left - parent.left + point.x * area.width - 13) + "px",
        top: (area.top - parent.top + point.y * area.height - 13) + "px",
        width: "26px", height: "26px"
      };
      const to = {
        left: (area.left - parent.left + x * area.width) + "px",
        top: (area.top - parent.top + y * area.height) + "px",
        width: (w * area.width) + "px", height: (h * area.height) + "px"
      };
      morphed = true;
      if (haloAnim) haloAnim.cancel();
      halo.hidden = false;
      haloAnim = halo.animate([
        { ...from, opacity: 0, easing: "cubic-bezier(.24,.82,.28,1)" },
        { ...from, opacity: 1, offset: .08, easing: "cubic-bezier(.28,.72,.04,1)" },
        { ...to, opacity: .9, offset: .68, easing: "cubic-bezier(.24,.82,.28,1)" },
        { ...to, opacity: 0 }
      ], { duration: 700 });
      haloAnim.onfinish = () => { halo.hidden = true; haloAnim = null; };
    }

    function mark(position) {
      if (marquee) marquee.sync();      // 点选或布局变了：跑马灯按需重算（没变化就什么都不做）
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
        hideHalo();
        return;
      }
      marker.style.left = (area.left - parent.left + position.x * area.width) + "px";
      marker.style.top = (area.top - parent.top + position.y * area.height) + "px";
      marker.hidden = false;
    }

    function setZoom(position) {
      zoomed = !!position;
      stage.setAttribute("data-zoomed", String(zoomed));
      if (position) subject.style.transformOrigin = (position.x * 100) + "% " + (position.y * 100) + "%";
      subject.style.transform = zoomed ? "scale(2.5)" : "";
      photo.style.overflow = zoomed ? "hidden" : "";
      el("full-view").hidden = !zoomed;
      if (typeof publishToolsRect === "function") publishToolsRect();
      mark(keyboardPoint || point);
    }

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
      cancelPerspectiveAutoplay();
      if (isMobileViewport() && !chatFollowEnabled()) openChat();
      setEvidenceOpen(false);
      if (!missingName) {
        question.value = "";
        setNameInput(!editingName);
        actions();
      }
      question.focus();
    });

    // 摄像头与静态图共用一个画框，完整显示（contain）。
    // 照片区只占面板（岛）顶边以上的那一截：岛多高，照片区就少多高，两边不再互相压。
    // 原来是把整屏都给照片，再靠 panOffset 把画面整体上移去躲面板——于是卡片压在照片下沿和相框线上，
    // 加载态还会「掉」出一大块底色。现在照片区与面板区各占各的，画面不再上移。
    // 静态图是拍立得式相框：四周留边，照片缩小后居中，底下那截更宽（相纸下巴）。
    const FRAME_PAD = 12;
    const FRAME_CHIN = 26;
    const FRAME_GAP = 12;   // 相框底边到面板顶边的最小留白
    stage.style.setProperty("--frame-pad", FRAME_PAD + "px");
    stage.style.setProperty("--frame-chin", FRAME_CHIN + "px");
    function layoutFrame() {
      const box = stage.getBoundingClientRect();
      const live = isLive();
      const width = live ? cam.videoWidth : subject.naturalWidth;
      const height = live ? cam.videoHeight : subject.naturalHeight;
      if (!(box.width > 0 && box.height > 0 && width > 0 && height > 0)) return;
      const framed = mode !== "camera";
      const pad = framed ? FRAME_PAD : 0;
      const chin = framed ? FRAME_CHIN : 0;
      // 面板顶边在舞台里的位置；岛还没量出来（刚加载、测试替身）就按整屏算
      const islandBox = island.getBoundingClientRect();
      // 桌面与手机横屏下，左右并排的照片和讲稿互不遮挡。
      // 按实测矩形判断；仅上下堆叠时用面板顶边限制照片高度。
      const boxRight = box.right ?? (box.left + box.width);
      const islandRight = islandBox ? (islandBox.right ?? (islandBox.left + islandBox.width)) : 0;
      const sideBySide = !!islandBox && islandBox.width > 0 &&
        (islandRight <= box.left + 1 || islandBox.left >= boxRight - 1);
      const panelTop = !sideBySide && islandBox && islandBox.height > 0 ? islandBox.top : box.bottom;
      // 控件占用的高度由对应布局给出，留在取景范围之外；坐标仍按实测的原图矩形计算。
      const toolsSpace = typeof getComputedStyle === "function"
        ? parseFloat(getComputedStyle(stage).getPropertyValue("--tools-space")) || 0 : 0;
      const room = Math.max(0, Math.min(box.height, panelTop - box.top) - FRAME_GAP - toolsSpace);
      const availW = Math.max(1, box.width - pad * 2);
      const availH = Math.max(1, room - pad - chin);
      const scale = Math.min(availW / width, availH / height);
      frameBase = {top: pad + (availH - height * scale) / 2, height: height * scale};
      photo.style.width = (width * scale) + "px";
      photo.style.height = (height * scale) + "px";
      photo.style.left = (pad + (availW - width * scale) / 2) + "px";
      photo.style.top = frameBase.top + "px";
      // 不再上移：面板以下没有照片，圈选处不会被挡住。panDelta 留着给刘看山跟着挪位（恒为 0）
      panDelta = -appliedPan;
      appliedPan = 0;
      photo.style.transform = "";
    }

    // 没有摄像头画面、也没选图：显示空状态和快捷入口。
    // 待机（还没识别过任何东西）时手账栏不能空着：镜头打开也照常显示引导与「看山的奇妙问题」轮播，
    // 第一次识别开始（data-explored=true）后才收起来。
    function syncEmpty() {
      const noMedia = mode === "still" && !currentFile && !inspiration && !stream;
      call.setAttribute("data-no-media", String(noMedia));
      const livePreview = isLive() && stream;
      homeClient?.showStart?.(noMedia || !!livePreview, livePreview || null);
      const idle = call.getAttribute("data-explored") !== "true" && islandState === "idle";
      emptyEl.hidden = !(noMedia || idle);
      if (!emptyEl.hidden) el("empty-title").textContent = noMedia ? "选张照片，点一点" : "点点画面里好奇的地方";
    }

    function showMedia() {
      call.setAttribute("data-mode", mode);
      call.setAttribute("data-frozen", String(frozen));
      photo.setAttribute("data-show", isLive() ? "cam" : "still");
      const flipLabel = cameraApi ? (stream ? "反转镜头" : "打开相机") : "拍实物";
      if (flipButton) {
        flipButton.setAttribute("aria-label", flipLabel);
        flipButton.title = flipLabel;
      }
      // 冻结期间始终给出回到实时画面的入口，别让用户猜怎么恢复镜头。
      const canResume = frozen && frameFromCamera && !!(stream || (homeClient && cameraApi));
      el("resume-live").hidden = !canResume;
      el("frozen-badge").hidden = !canResume;
      syncEmpty();
      syncNote();
      publishToolsRect();   // 「再拍一次」显隐会改工具排宽度，重算「对话」让位与整组居中偏移
    }

    function setMode(nextMode, nextFrozen) {
      mode = nextMode;
      frozen = !!nextFrozen;
      showMedia();
      layoutFrame();
      publishToolsRect();
      mark(keyboardPoint || point);
    }

    function stopCamera() {
      cameraAttempt++;
      openingCamera = false;
      if (!stream) return;
      for (const track of stream.getTracks?.() || []) track.stop?.();
      stream = null;
      cam.srcObject = null;
      if (camBackdrop) camBackdrop.srcObject = null;
    }

    function enterLive() {
      if (isExample()) {
        clock.image();
        imageController?.abort();
        currentFile = null;
        ready = false;
        endExample();
      }
      if (frozen || point || keyboardPoint) clearFrozenExploration();
      if (inspiration) {
        clock.image();
        setInspiration("");
        ready = false;
      }
      collapseIsland();
      mascotHome();
      setMode("camera", false);
      setMood("ready");
      setHint("点一下画面里好奇的东西");
      toast("");
      actions();
    }

    // ── 麦克风 + 摄像头授权闸门 ────────────────────────────────
    // 相机和语音分别由对应手势触发。相机失败后可手动重试或明确选择同时开启两者。
    const micConstraint = () => ({channelCount: 1, echoCancellation: true, noiseSuppression: true});
    const inWeChat = () => {
      try {
        return typeof navigator !== "undefined" && /MicroMessenger/i.test(String(navigator.userAgent || ""));
      } catch {
        return false;
      }
    };
    function dropMicStream() {
      if (!grantedMicStream) return;
      try { for (const track of grantedMicStream.getTracks?.() || []) track.stop?.(); } catch {}
      grantedMicStream = null;
    }
    async function requestMicStream() {
      if (restricted) return;
      if (!cameraApi) return new Error("media unsupported");
      const attempt = ++micAttempt;
      const before = currentMood;
      setMood("waiting");
      try {
        const mic = await cameraApi.getUserMedia({audio: micConstraint()});
        if (attempt !== micAttempt || mediaDeferred || currentFile || inspiration) {
          for (const track of mic.getTracks?.() || []) track.stop?.();
          return null;
        }
        dropMicStream();
        grantedMicStream = mic;
        if (currentMood === "waiting") setMood(before === "waiting" ? "ready" : before);
        return null;
      } catch (error) {
        if (currentMood === "waiting") setMood(before === "waiting" ? "ready" : before);
        return error || new Error("microphone");
      }
    }
    const gateTipText = (wechat, errorName) => {
      if (errorName === "NotFoundError") return "这台设备没有可用摄像头，可以从相册选图或换设备。";
      if (errorName === "NotReadableError") return "摄像头可能正被其他应用占用，关掉占用它的应用再试，或从相册选图。";
      if (errorName === "NotSupportedError") return "当前浏览器不支持实时取景，可以从相册选图。";
      return wechat
        ? "点右上角「⋯」进入设置，允许需要的权限后再试。"
        : "可在浏览器的网站设置里允许访问，再点上面的按钮重试。";
    };

    // 「先不用」只记录暂缓提示，不能写入同意授权的 cookie。
    let mediaDeferred = false;
    try { mediaDeferred = /(?:^|;\s*)pa_media_deferred=1(?:;|$)/.test(document.cookie); } catch {}
    function showMediaGate(tip) {
      if (mediaDeferred || currentFile || inspiration) return;
      const gate = el("media-gate");
      if (!gate) return;
      gate.hidden = false;
      setMood("waiting");
      const textEl = el("media-gate-text");
      if (textEl) textEl.textContent = "拍照需要相机，语音提问才需要麦克风。也可以直接从相册选图。";
      const micBtn = el("media-gate-mic");
      if (micBtn) micBtn.hidden = false;
      const agreeBtn = el("media-gate-agree");
      if (agreeBtn) agreeBtn.hidden = false;
      const tipEl = el("media-gate-tip");
      if (tipEl) {
        tipEl.textContent = tip || "";
        tipEl.hidden = !tip;
      }
    }
    function hideMediaGate() {
      const gate = el("media-gate");
      if (gate) gate.hidden = true;
      if (currentMood === "waiting") setMood("ready");
    }
    async function requestMedia(kind, switchFacing = false, alreadyConfirmed = false) {
      if (restricted) return;
      if (!cameraApi) {
        showMediaGate("这个环境不支持麦克风和摄像头，直接点相册选一张图也能探索。");
        return;
      }
      if (kind !== "mic") {
        if (openingCamera) return;
        const error = await startCamera(switchFacing, true, alreadyConfirmed);
        if (error) {
          showMediaGate(gateTipText(inWeChat(), error?.name));
          return;
        }
        if (!stream || mediaDeferred || currentFile || inspiration) return;
      }
      if (kind !== "cam") {
        // 只有明确选择了麦克风才申请，拒绝时保留已经可用的相机画面。
        const error = await requestMicStream();
        if (mediaDeferred || currentFile || inspiration) return;
        if (error && kind === "mic") {
          showMediaGate(gateTipText(inWeChat()));
          return;
        }
      }
      if (!el("media-gate")?.hidden) play3d("salute");
      hideMediaGate();
    }

    // 每次准备开相机都提醒儿童。浏览器记住权限不代表孩子已经站稳。
    let pendingCameraGate = null;
    function beforeCamera() {
      if (homeClient?.beforeCamera) return homeClient.beforeCamera();
      if (!homeClient && readUserMode() !== "parent") {
        const gate = el("media-gate");
        if (!gate) return Promise.resolve(true);
        if (!pendingCameraGate) {
          let resolve;
          const promise = new Promise(r => { resolve = r; });
          pendingCameraGate = {
            promise,
            allow() {
              if (!pendingCameraGate) return;
              pendingCameraGate = null;
              hideMediaGate();
              resolve(true);
            },
            deny() {
              if (!pendingCameraGate) return;
              pendingCameraGate = null;
              hideMediaGate();
              toast("先不开相机，随时可从相册选图");
              resolve(false);
            },
          };
        }
        // 不受 mediaDeferred 早退影响：用户明确点了相机按钮。
        gate.hidden = false;
        setMood("waiting");
        const textEl = el("media-gate-text");
        if (textEl) textEl.textContent = "先在安全的地方站稳，只拍物品，避开人脸、姓名和住址。点画面才会拍下并上传这一张照片。";
        const tipEl = el("media-gate-tip");
        if (tipEl) { tipEl.textContent = ""; tipEl.hidden = true; }
        const micBtn = el("media-gate-mic");
        if (micBtn) micBtn.hidden = true;
        const agreeBtn = el("media-gate-agree");
        if (agreeBtn) agreeBtn.hidden = true;
        return pendingCameraGate.promise;
      }
      return true;
    }

    async function startCamera(switchFacing = false, quiet = false, skipConfirm = false) {
      if (restricted) return new Error("请家长确认后再打开相机");
      const previous = cameraAttempt;
      const allowed = skipConfirm ? true : beforeCamera();
      if (!(typeof allowed === "boolean" ? allowed : await allowed) || previous !== cameraAttempt) return null;
      if (stream && !switchFacing) {
        enterLive();
        return null;
      }
      stopCamera();
      const attempt = cameraAttempt;
      openingCamera = true;
      let next = null;
      try {
        next = await cameraApi.getUserMedia({video: {facingMode: {ideal: facing}}, audio: false});
        if (attempt !== cameraAttempt) {
          for (const track of next.getTracks?.() || []) track.stop?.();
          return null;
        }
        stream = next;
        cam.srcObject = next;
        await cam.play?.();
        if (attempt !== cameraAttempt) return null;
        if (camBackdrop) {
          camBackdrop.srcObject = next;
          camBackdrop.play?.().catch(() => {});
        }
        enterLive();
        return null;
      } catch (error) {
        if (next) for (const track of next.getTracks?.() || []) track.stop?.();
        if (attempt !== cameraAttempt) return null;
        stream = null;
        if (isLive()) setMode("still", false);
        showMedia();
        if (!quiet) toast("摄像头没打开。可以从相册选图。", 5000);
        return error || new Error("camera");
      } finally {
        if (attempt === cameraAttempt) openingCamera = false;
      }
    }

    // 把当前这一帧抓成 JPEG，作为新的探索图片交给后端。
    async function captureFrame() {
      try {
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
      } catch {
        return null;   // 帧没解码完 / 画布被污染：当作没抓到，让上层给提示
      }
    }

    function resumeLive() {
      if (mode !== "camera" || !frozen) return;
      clearFrozenExploration();
      if (!stream) {
        setMode("still", false);
        return;
      }
      setMode("camera", false);
      setHint("点一下画面里好奇的东西");
      actions();
    }

    // 离开上一张冻结帧：点位、轮廓、光晕、宝藏描边和放大都必须一起清掉。
    // 只清 marquee 不够：随后 mark() 会按旧 point 再 sync，立刻把上一幕画回实时画面。
    function clearFrozenExploration() {
      invalidatePoint();
      cancelLater(awaitReveal);
      awaitReveal = 0;
      pendingReveal = null;
      stayInPlace = false;
      cancelPerspectiveAutoplay();
      keyboardPoint = null;
      point = null;
      clearEvidence();
      clearConversation();
      chatClear();
      clearHotspots();
      setZoom(null);
      if (marquee && typeof marquee.clear === "function") marquee.clear();
    }

    // 冻结期间在提示里补一句怎么回到镜头。
    function idleHint(base) {
      return frozen && frameFromCamera && stream ? base + " · 点画面下方「实时」继续拍" : base;
    }

    // 显式回到实时画面：只有这个入口会恢复镜头，收起讲述不再偷偷恢复。
    async function backToLive() {
      if (!frozen) return;
      // 离页时已释放设备。通过正常开机入口重新提醒，成功后才替换冻结画面。
      if (!stream && frameFromCamera && homeClient?.controls?.openCamera) {
        if (!openingCamera) await homeClient.controls.openCamera();
        return;
      }
      const allowed = beforeCamera();
      if (!(typeof allowed === "boolean" ? allowed : await allowed) || !frozen) return;
      el("resume-live").setAttribute("data-emphasis", "false");
      collapseIsland();
      resumeLive();
      mascotHome();
      if (isLive()) {
        setMood("ready");
        toast("");
      } else {
        toast("摄像头没在运行，点相机图标重新打开。");
      }
    }
    el("resume-live").addEventListener("click", backToLive);
    document.addEventListener?.("keydown", event => {
      if (event.key !== "Escape") return;
      // 正在输入框里打字时按 Esc（关输入法候选、关弹层）不该把整轮探索清掉
      if (!memoryOpen && event.target?.closest?.("input,textarea,select,[contenteditable]")) return;
      // 外链提醒 / 确认开着时，Esc 只关这张卡，不穿透去清探索状态
      if (linkGateOpen) { event.preventDefault?.(); dismissLinkGate(); return; }
      // 设置面板开着时，Esc 先收设置
      if (memoryOpen) { event.preventDefault?.(); setMemoryOpen(false); return; }
      if (!frozen) return;
      backToLive();
    });

    if (flipButton) {
      flipButton.addEventListener("click", async () => {
        if (!cameraApi) {
          if (await beforeCamera()) el("camera").click?.();
          return;
        }
        if (openingCamera) return;
        // 第一次打开沿用偏好镜头。等新画面就绪后再清除原来的探索。
        if (stream) facing = facing === "environment" ? "user" : "environment";
        requestMedia("cam", !!stream);
      });
    }
    el("btn-album").addEventListener("click", () => el("upload").click?.());

    // ── 灵动岛：五种形态 ───────────────────────────────────────
    // intro 首屏标题 · idle 只剩状态与控制 · busy 进度卡 · bubble 小气泡 · sheet 讲稿纸
    function setIslandState(next) {
      const prev = islandState;
      if (islandState !== next) {
        armLayoutGuard();   // 先记下旧矩形，再改形态
        islandState = next;
        island.setAttribute("data-state", next);
        syncEmpty();        // 岛收成「什么都没显示」的待机态时，手账栏要把引导与轮播补回来
        // 岛的形态真的变了：设置留下的「别进框」和快照都作废，照常按新形态安置看山
        stayOut = false;
        // 但设置卡开着时主内容框（含头像框）是 display:none：后台异步形态切换（如答案回来的
        // revealCards→showSheet）若在此刻清掉快照，关设置时 releaseMascotHold 见 hold=null 会直接
        // return，看山就停在「框隐藏期间」算出的岛左上角兜底位、回不到圆框（真机约偏下 260px）。
        // 设置期间保留打开那一刻的快照，位置在关设置时由 releaseMascotHold 按当前几何重算。
        if (!settingsHold) mascotHold = null;
      }
      const expanded = next === "sheet";
      guide.setAttribute("data-open", String(expanded));
      drawerHandle.setAttribute("aria-expanded", String(expanded));
      peekMore.textContent = expanded ? "收起" : "展开";
      if (next !== "bubble") {
        cancelLater(bubbleTimer);
        bubbleTimer = 0;
      }
      // 收起时「刘看山」这一条要有个收回去的动作：先让它缩着淡出，播完才真正隐藏。
      // 期间头像框还在原位，看山不用跟着塌下去的岛一起跳。
      cancelLater(nudgeOutTimer);
      nudgeOutTimer = 0;
      if (prev === "sheet" && next !== "sheet") {
        guide.setAttribute("data-nudge-out", "true");
        nudgeOutTimer = later(() => {
          nudgeOutTimer = 0;
          guide.removeAttribute("data-nudge-out");
          layoutChanged();
        }, 240);
      } else {
        guide.removeAttribute("data-nudge-out");
      }
      syncRadarQuickBtn();
      // 岛变高 / 变矮时，画面要不要上移、圈选处会不会被挡住，都要重新算。
      layoutChanged();
      // 讲稿纸展开、头像框真的在画面上了，这时候才让他往回跑（避免框还在下面时就开跑）
      if (next === "sheet" && homeWhenSheet) {
        homeWhenSheet = false;
        cancelLater(homeTimer);
        homeTimer = later(mascotHome, 220);
      }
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
      syncSourceBox();   // 标题条这时才露出来，量得到胶囊宽度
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
      // 在已展开的手机讲稿上继续上滑，进入原有的完整对话。气泡上滑仍先展开讲稿。
      if (dy < -30 && islandState === "sheet" && isMobileViewport()) openChat();
      else if (dy < -30) showSheet();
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
        chatUserAction("voice", spoken);
        question.value = spoken;
        if (voicePoint) {
          explore(voicePoint, spoken, {rename: submitsName(spoken), emotion});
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

    async function startVoiceAsk(press = null) {
      if (restricted) return;
      if (!canRecordAsr || !ready || busy || transcribing || recording || openingMic) return;
      if (press && (press.cancelled || micPress !== press)) return;
      silence();
      const myAttempt = ++micAttempt;
      const startStamp = clock.snapshot();
      const startPoint = point;
      openingMic = true;
      let audioStream = null;
      try {
        // 若用户已手动开启麦克风，直接用现有流。录音结束后会停止这些轨道。
        const pre = grantedMicStream
          && (grantedMicStream.getAudioTracks?.() || []).some(track => track && track.readyState !== "ended")
          ? grantedMicStream : null;
        grantedMicStream = null;
        audioStream = pre || await cameraApi.getUserMedia({audio: micConstraint()});
        if (myAttempt !== micAttempt || !clock.current(startStamp) || !ready || busy || transcribing
            || (press && (press.cancelled || micPress !== press))) {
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
          if (typeof micButton.querySelectorAll === "function") {
            let sum = 0;
            for (let i = 0; i < channel.length; i += 8) sum += channel[i] * channel[i];
            const rms = Math.sqrt(sum / Math.max(1, channel.length / 8));
            const level = Math.min(1, rms * 9);
            const bars = micButton.querySelectorAll(".voice-hero-eq i");
            const weights = [0.65, 1.0, 0.9, 0.7];
            for (let b = 0; b < bars.length; b++) {
              const h = Math.round(4 + level * 12 * (weights[b] || 0.8));
              bars[b].style.height = h + "px";
            }
          }
        };
        source.connect(processor);
        processor.connect(ctx.destination);
        recorder = {
          stream: audioStream, ctx, source, processor, chunks,
          sampleRate: ctx.sampleRate || 48000, stamp: startStamp, point: startPoint
        };
        recording = true;
        if (press) press.recording = true;
        el("speech-status").textContent = "正在听你说话…松开即可发送";
        setWhisper("我在认真听哦，说完松开按钮就发给看山～", 0);
        actions();
        if (press?.released) {
          const captured = stopVoiceCapture(false);
          if (captured?.wav) await sendVoiceBlob(captured);
          return;
        }
        recordTimer = later(() => {
          if (recording) finishVoiceAsk();
        }, ASR_MAX_MS);
      } catch {
        audioStream?.getTracks?.().forEach(track => track.stop?.());
        if (myAttempt === micAttempt && !press?.cancelled) {
          stopVoiceCapture(true);
          el("speech-status").textContent = "没能打开麦克风，可以检查权限或直接打字提问。";
        }
      } finally {
        if (myAttempt === micAttempt) openingMic = false;
      }
    }

    async function finishVoiceAsk() {
      if (!recording) return;
      const captured = stopVoiceCapture(false);
      if (captured?.wav) await sendVoiceBlob(captured);
    }

    // 覆盖响应体和 SSE 读取，超时只取消发起这次请求的控制器。
    async function withDeadline(task, ms, controller) {
      let timer;
      const timeout = new Promise((_, reject) => {
        timer = later(() => {
          reject(requestError(408, "等得有点久了，请检查网络，再试一次。"));
          controller?.abort();
        }, ms);
      });
      try { return await Promise.race([task, timeout]); }
      finally { cancelLater(timer); }
    }

    function sessionToken() {
      if (pageGone) return Promise.reject(new DOMException("页面已离开", "AbortError"));
      if (homeClient) {
        tokenPromise = homeClient.getSession().then(({token, welcome}) => {
          if (activeSessionToken !== token) {
            activeSessionToken = token;
            memoryWelcome = welcome || "";
          }
          return token;
        });
        return tokenPromise;
      }
      if (!tokenPromise) {
        const begin = () => {
          if (pageGone) throw new DOMException("页面已离开", "AbortError");
          return post("/session", pageSession ? {body: pageSession.begin()} : {}, 12000);
        };
        const creating = (lifecycle ? lifecycle.then(begin) : begin()).then(data => {
          if (!data.token) throw new Error("未能开启探索，请再试一次。");
          if (tokenPromise !== creating) {
            sendRelease(data.token);
            throw new DOMException("页面已离开", "AbortError");
          }
          activeSessionToken = data.token;
          pageSession?.accepted();
          const stored = buildMemorySyncPayload(readStoredMemory());
          if (stored) {
            const epoch = memoryEpoch;
            post("/memory", {body: stored, token: data.token}).then(res => {
              if (epoch !== memoryEpoch || tokenPromise !== creating) return;
              if (res?.memory) {
                renderMemory(res.memory);
                writeStoredMemory(res.memory, { silent: true });
              }
              if (typeof res?.welcome === "string") memoryWelcome = res.welcome;
            }).catch(() => {});
          }
          return data.token;
        }).catch(error => {
          if (tokenPromise === creating) {
            if (!activeSessionToken && error.status >= 400 && error.status < 500) pageSession?.forget();
            pageSession?.leave(activeSessionToken, false);
            activeSessionToken = "";
            tokenPromise = null;
          }
          throw error;
        });
        tokenPromise = creating;
      }
      return tokenPromise;
    }

    function invalidateSession(token) {
      if (!token || token !== activeSessionToken) return;
      homeClient?.invalidateSession(token);
      pageSession?.forget();
      activeSessionToken = "";
      tokenPromise = null;
    }

    function releaseSession() {
      pageGone = true;
      releasedFrame = !!currentFile && !inspiration;
      frameToken = "";
      const token = activeSessionToken;
      activeSessionToken = "";
      tokenPromise = null;
      if (pageSession) pageSession.leave(token);
      else if (token && !homeClient) sendRelease(token);
    }

    function sendRelease(token) {
      try {
        if (typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function"
            && typeof Blob === "function") {
          const body = new Blob([JSON.stringify({token})], {type: "application/json"});
          if (navigator.sendBeacon("/api/explore/session/release", body)) return;
        }
      } catch {}
      if (typeof fetch !== "function") return;
      try {
        fetch("/api/explore/session", {
          method: "DELETE",
          headers: {Authorization: "Bearer " + token},
          cache: "no-store",
          keepalive: true
        }).catch(() => {});
      } catch {}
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
      if (!res.ok) throw requestError(res.status, data.detail, res.headers?.get?.("Retry-After"));
      return data;
    }

    async function post(path, options, timeout = 0) {
      if (!timeout) return readJson(await request(path, options));
      const controller = typeof AbortController === "function" ? new AbortController() : null;
      const response = request(path, {...options, signal: controller?.signal});
      return withDeadline(response.then(readJson), timeout, controller);
    }

    function showProgress(event, data) {
      const node = chainFromEvent(event, data);
      if (isExample()) {
        if (!node) return;
        if (event === "recognized") {
          setDetail(data.detail || "");
          currentRegion = validRegion(data.region);
          mark(point);
          morphRegion();
          layoutChanged();
        }
        showNote("探索示例", node.label, node.value);
        setHint("示例 · " + node.label);
        setWhisper(event === "recognized" ? "一起看看「" + currentLabel + "」吧！" : node.label + "…", 0);
      } else if (event === "stage" && data.stage === "vision_queue") {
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
        morphRegion();
        layoutChanged();
        const status = inspiration ? "问题主题" : "已认出细节";
        showNote(status, currentLabel, "正在去知乎翻找写过它的作者和原文…");
        setHint(status + " · " + currentLabel);
        setWhisper(inspiration ? "我去查查「" + currentLabel + "」…" : "认出来啦，是「" + currentLabel + "」！我去知乎翻翻…", 0);
      } else if (event === "searching") {
        showNote("正在查知乎", currentLabel, "检索词 · " + data.query);
        setHint("正在查知乎");
        setWhisper("我在知乎找「" + data.query + "」…", 0);
      } else if (event === "matched") {
        showNote("正在读原文片段", data.title, data.author ? "正在读知乎作者「" + data.author + "」写的原文片段。" : "正在读这篇知乎文章的片段。");
        setHint("正在读原文片段");
        setWhisper(data.author ? "我在读" + data.author + "写的文章，看看能不能解答你的问题。" : "我再看看这篇文章能不能解释你的问题。", 0);
      } else if (event === "fallback") {
        showNote("看山小百科", currentLabel, "这次没找到合适的知乎原文，先听听第三方 AI 的补充…");
        setHint("看山小百科补充中");
        setWhisper("知乎里还没找到这段，我先用小百科给你讲讲～", 0);
      } else return;
      if (node) chainPush(node);
      // 后端一识别完（recognized）就收起「查找出处」面板：后续知乎检索在卡片内继续，不让人误以为识别很慢。
      if (event === "recognized") syncVisionFloat(false);
      vfProgress(event, data);
      el("guide-status").textContent = el("stage-hint").textContent;
      // 本地资料通常一帧内全部返回。只把已收到的示例事件依次展示，在线请求不等待。
      if (isExample() && data.example === "eaves") {
        return new Promise(resolve => later(resolve, event === "matched" ? 1100 : 860));
      }
    }

    async function requestPoint(options, stamp) {
      if (typeof TextDecoder === "function" && typeof ReadableStream === "function") {
        const res = await request("/point/stream", options);
        if (!clock.current(stamp) || options.signal?.aborted) return;
        if (res.status !== 404 && res.status !== 405) {
          if (!res.ok) return readJson(res);
          const type = res.headers?.get?.("content-type") || "";
          if (type.toLowerCase().includes("text/event-stream") && typeof res.body?.getReader === "function") {
            return readPointStream(res.body.getReader(), () => clock.current(stamp) && !options.signal?.aborted, showProgress);
          }
        }
      }
      return post("/point", options);
    }

    function errorText(error) {
      if (error.status === 429) {
        const seconds = Number(error.retryAfter);
        const wait = Number.isFinite(seconds) && seconds > 0 ? "请约 " + Math.ceil(seconds) + " 秒后" : "请稍等片刻";
        return "现在一起探索的人有点多，" + wait + "再试一次。";
      }
      if (typeof navigator !== "undefined" && navigator.onLine === false) return "网络断开了。连上网络后，请再试一次。";
      if (error.status === 408 || error.status === 504 || error.name === "TimeoutError") {
        return "这次等得有点久，还没收到结果。请稍后再试一次。";
      }
      if (error instanceof TypeError) return "连接中断了，检查网络后可以再试一次。";
      return /[\u3400-\u9fff]/.test(error.message || "") ? error.message : "暂时连不上探索服务，请稍后再试一次。";
    }

    // 弹窗由主页统一处理。只传故障类别，不把图片、用户问题或接口错误带出舞台。
    function reportServiceIssue(kind) {
      if (!homeClient || call.getAttribute("data-user-mode") !== "child" || typeof CustomEvent !== "function") return;
      window.dispatchEvent?.(new CustomEvent("pointatlas:service-issue", {detail: {kind}}));
    }

    function reportConnectionFailure(error) {
      // 换图、取消、无效输入和限流都有各自的恢复方法，不当作功能缺失。
      if ([408, 429, 504].includes(error.status) || error.name === "TimeoutError") return;
      if (error instanceof TypeError || error.status >= 500 || [401, 403, 404, 405].includes(error.status)) {
        reportServiceIssue("unreachable");
      }
    }

    function invalidatePoint() {
      if (uploadError.textContent === RESTORED_DRAFT_NOTICE) toast("");
      if (pointController) pointController.abort();
      pointController = null;
      pendingRetry = null;
      busy = false;
      retryAction = null;
      stopVoiceCapture(true);
      silence();
    }

    function setExampleTools(active) {
      if (active) call.setAttribute("data-example", "eaves");
      else call.removeAttribute("data-example");
      for (const id of ["exit-example", "example-ready"]) {
        const node = el(id);
        if (node) node.hidden = !active;
      }
      const original = el("photo-ready");
      if (original) original.hidden = active;
    }

    function endExample() {
      if (!exampleFile) return;
      bodyWait(false);
      setWhisper("");
      exampleFile = previousPhoto = exampleEntry = null;
      setExampleTools(false);
    }

    async function startExample() {
      if (!homeClient || busy || isExample()) return;
      const before = clock.snapshot();
      const attempt = cameraAttempt;
      const res = await fetch("/assets/sample-eaves.jpg");
      if (!res.ok) throw new Error("sample unavailable");
      const file = await res.blob();
      if (imageError(file)) throw new Error("invalid sample");
      if (!clock.current(before) || attempt !== cameraAttempt || isLive() || homeClient.canStartExample?.() === false) return;
      if (currentFile && !inspiration) {
        previousPhoto = {
          file: currentFile, fromCamera: frameFromCamera, point, draft: question.value, correctedName,
          chat: Array.from(chatList.children), chatRound, notes, nextNoteOrder, conversation,
          currentLabel, editingName, missingName, retryAction, mood: currentMood,
          lookup: guide.getAttribute("data-lookup-outcome"), unclear: guide.getAttribute("data-point-unclear"),
          searchAccess: guide.hasAttribute("data-search-access-unavailable"),
          offer: guide.getAttribute("data-offline-offer"), label: el("reply-label").textContent,
          title: el("peek-title").textContent, body: el("reply").textContent, nudge: el("guide-nudge").textContent
        };
      }
      file.name = "sample-eaves.jpg";
      exampleFile = file;
      setExampleTools(true);
      await loadImage(file);
    }

    function restorePreviousPhoto(saved) {
      frameToken = "";
      releasedFrame = ready = true;
      notes = saved.notes;
      nextNoteOrder = saved.nextNoteOrder;
      chatList.replaceChildren(...saved.chat);
      chatRound = saved.chatRound;
      conversation = saved.conversation;
      renderConversation(saved.mood === "stopped" || saved.mood === "error");
      point = saved.point;
      question.value = saved.draft;
      correctedName = saved.correctedName;
      setDetail(saved.currentLabel);
      setMood(saved.mood);
      renderTrail();
      layoutFrame();
      if (!point) { setIslandState("idle"); return; }
      call.setAttribute("data-explored", "true");
      if (saved.lookup) {
        guide.setAttribute("data-lookup-outcome", saved.lookup);
        retry.textContent = saved.lookup === "unavailable" ? "重新查询" : "再找一次";
      }
      if (saved.offer) guide.setAttribute("data-offline-offer", saved.offer);
      if (saved.unclear) {
        guide.setAttribute("data-point-unclear", saved.unclear);
        el("guide-nudge-card").hidden = true;
        drawPointDetail();
      }
      retryAction = saved.retryAction;
      missingName = saved.missingName;
      setNameInput(saved.editingName);
      el("name-detail").hidden = false;
      setHint("继续探索原来的照片");
      showGuide(saved.nudge);
      showNote(saved.label, saved.title, saved.body);
      dedupeVisionNotice();
      if (saved.searchAccess) {
        guide.setAttribute("data-search-access-unavailable", "true");
        syncSearchAccessNote();
      }
      mark(point);
      bodyWait(false);
      showSheet();
      chatScrollBottom(true);
    }

    el("exit-example")?.addEventListener("click", () => {
      if (!isExample()) return;
      const saved = restricted ? null : previousPhoto;
      if (saved) loadImage(saved.file, false, saved.fromCamera, saved);
      else homeClient.controls.useSamples();
    });
    exampleJournal?.addEventListener("click", () => {
      if (!restricted && isExample() && exampleEntry && !busy) homeClient.openExampleJournal({...exampleEntry});
    });

    async function loadImage(file, restoring = false, fromCamera = restoring && frameFromCamera, resume = null) {
      if (restricted && (!exampleFile || file !== exampleFile)) return;
      if (!file) return;
      if (exampleFile && file !== exampleFile) endExample();
      hideMediaGate();
      const hadDiscoveries = notes.length > 0 || (memoryState?.photo_turns || 0) > 0;
      const stamp = clock.image();
      if (imageController) imageController.abort();
      imageController = typeof AbortController === "function" ? new AbortController() : null;
      const uploadController = imageController;
      const signal = uploadController?.signal;
      ready = false;
      setInspiration("");
      currentFile = file;
      releasedFrame = false;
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
        clearHotspots();
        clearConversation();
        if (!fromCamera) {
          // 新一轮选图（非 restore、非摄像头抓帧）：聊天线程随岛一起清空重开、轮次归零。
          chatClear();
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
      el("meta-line").hidden = !!file;
      subject.setAttribute("alt", "你选来探索的图片");
      el("file-name").textContent = fromCamera ? "摄像头 · 当前帧" : file.name;
      syncSourceBox();
      setHint("正在准备图片…");
      showNote("准备中", "一起看看这张图。", "等图片准备好，就可以指给我看。");
      actions();
      let token;
      let uploading = false;
      try {
        if (previewUrl && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(previewUrl);
        previewUrl = "";
        if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
          throw new Error("这个浏览器无法预览选中的图片，换一个浏览器试试。");
        }
        previewUrl = URL.createObjectURL(file);
        subject.setAttribute("src", previewUrl);
        if (subjectBackdrop) subjectBackdrop.setAttribute("src", previewUrl);
        if (resume) {
          // 只恢复本地画面。下一次主动提问才按已有的会话恢复流程重传。
          if (typeof subject.decode === "function") await subject.decode();
          if (clock.current(stamp)) restorePreviousPhoto(resume);
          return;
        }
        const imagePath = isExample() ? "/image?example=eaves" : "/image";
        uploading = true;
        token = await sessionToken();
        if (!clock.current(stamp)) return;
        if (typeof FormData !== "function") throw new Error("这个浏览器无法上传探索图片。");
        const form = new FormData();
        form.append("version", String(stamp.version));
        const upload = isExample() ? file : await uploadCopy(file, signal);
        if (!clock.current(stamp) || signal?.aborted) return;
        form.append("file", upload, upload.name);
        let data;
        try {
          data = await withDeadline(post(imagePath, {body: form, token, signal}), 25000, uploadController);
        } catch (error) {
          if (error.status !== 401 || !clock.current(stamp)) throw error;
          invalidateSession(token);
          token = await sessionToken();
          if (!clock.current(stamp)) return;
          data = await withDeadline(post(imagePath, {body: form, token, signal}), 25000, uploadController);
        }
        if (!clock.current(stamp)) return;
        uploading = false;
        if (data.version !== stamp.version) throw new Error("这张图还没准备好，请重试。");
        if (isExample() && data.example !== "eaves") throw new Error("本地服务暂时不支持这张示例，请更新服务后再试。");
        if (typeof subject.decode === "function") {
          try {
            await subject.decode();
          } catch {
            throw new Error("浏览器没能显示这张图片，可以换一张 JPG 或 PNG。");
          }
        }
        if (!clock.current(stamp)) return;
        if (hadDiscoveries && !restoring && !isExample()) {
          // 同步记忆慢时也能继续点图。超时后忽略迟到的旧记忆。
          const sync = typeof AbortController === "function" ? new AbortController() : null;
          await withDeadline(refreshMemoryAfterSwitch(sync?.signal), 3000, sync).catch(() => {});
          if (!clock.current(stamp)) return;
        }
        frameToken = token;
        ready = true;
        layoutFrame();
        mark(keyboardPoint || point);
        setMood("ready");
        if (!fromCamera) setIslandState(heroSeen ? "idle" : "intro");
        if (isExample()) {
          setHint("点一点屋檐上的小兽");
          setWhisper("点点屋檐上的小兽吧！", 2800);
          showNote("示例探索", "点一点屋檐上的小兽", "使用留存资料，不计入个人进度。");
          if (!restoring) scanHotspots();
          return;
        }
        if (!fromCamera) setWhisper(memoryWelcome ? "我记得上次的发现哦，指给我看新图吧！" : "点点你想了解的地方吧！", 2800);
        setHint("点一下画面里好奇的东西");
        showNote("准备好了", "你发现了什么？", memoryWelcome || "拍得歪一点也没关系！点一下画面里让你好奇的地方。");
      } catch (error) {
        if (!clock.current(stamp)) return;
        if (error.status === 401) invalidateSession(token);
        retryAction = () => loadImage(currentFile, restoring, fromCamera);
        setMood("error");
        setWhisper(error.status === 429 ? "稍等一下再试吧。" : "哎呀，没加载成功…", 2600);
        setHint(restricted ? "可以重试，或请家长帮忙。" : "可以重试，或换一张图");
        showNote("图片未就绪", "再试着打开这张图。", restricted ? "示例暂时打不开。请稍后重试，或请家长检查服务。" : errorText(error));
        showSheet();
        if (uploading) reportConnectionFailure(error);
      } finally {
        if (clock.current(stamp)) {
          syncEmpty();
          actions();
        }
      }
    }

    function chooseImage(file) {
      if (restricted) return;
      const error = imageError(file);
      if (error) {
        toast(error, 5000);
        return;
      }
      toast("");
      loadImage(file);
    }

    // 标题条右边那枚胶囊只在真的查到知乎原文出处（source-credit 非空）时出现；
    // 图片文件名只是调试信息，不单独占胶囊——no_match / 停止 / 换图清证据后整枚收起。
    function syncSourceBox() {
      const box = el("source-box");
      if (!box) return;
      const credit = (el("source-credit")?.textContent || "").trim();
      box.hidden = !credit;
      // 查到出处时胶囊里只留「来源标签 · 知乎原文 · 答主」——图片文件名是调试信息，
      // 放在这里只会把这枚胶囊撑到放不下、永远在滚、末尾永远露半截字符。
      box.classList.toggle("has-credit", !!credit);
      // 「收起」要钉在标题条最右：胶囊（连同它和标题之间那条 8px 的缝）占了多宽，它就往外退多宽；
      // 胶囊整枚收起时不用退。标题条还藏着时量不到，先沿用上一次的宽度
      const head = el("guide-head-bar");
      const width = box.hidden ? 0 : box.offsetWidth + 8;
      if (head && (width || box.hidden)) head.style.setProperty("--source-box-take", width + "px");
    }

    // 唯一允许无链接的来源是本轮屋檐示例内、有作者和片段的留存资料。
    // 普通照片仍须给出合法的知乎 HTTPS 链接。
    function responseSources(data) {
      if (!Array.isArray(data?.sources) || data.mode === "companion" || data.narration === "visual_observation") return [];
      const example = isExample();
      return data.sources.filter(source => {
        if (!source?.title) return false;
        if (!example) return !source.example && !!safeSourceUrl(source.url, true);
        return data.example === "eaves" && data.status === "ok" && source.example === "eaves"
          && String(source.author || "").trim() && citeEvidence(source).trim()
          && (!source.url || !!safeSourceUrl(source.url, true));
      });
    }

    function renderSourceReceipt(source, companion = false) {
      setEvidenceOpen(false);
      const receipt = el("source-receipt");
      if (!receipt) return;
      const example = source?.example === "eaves";
      const url = safeSourceUrl(source?.url, true);
      receipt.hidden = !source && !companion;
      const provenance = el("receipt-provenance");
      if (provenance) provenance.hidden = !example || !!url;
      el("receipt-kind").textContent = example ? "示例 · 留存资料"
        : companion ? "这次没找到合适的知乎原文，以上由第三方 AI 补充。" : "知乎原文";
      const author = el("receipt-author");
      const title = el("receipt-title");
      author.hidden = !source?.author;
      author.textContent = source?.author ? "@" + source.author : "";
      title.hidden = !source;
      title.textContent = source ? source.title + (url ? " ↗" : "") : "";
      // 仅在有合法地址时生成可点击的外链，沿用全局儿童提醒和家长确认。
      const authorUrl = example ? safeSourceUrl(source.author_url) : perspectiveAuthorHomeUrl(source);
      for (const [link, href] of [[author, source?.author && authorUrl], [title, url]]) {
        if (href) link.href = href;
        else link.removeAttribute("href");
        // 复用原卡片中的 a 元素；无链接的留存信息用普通文字，换回实时结果时恢复链接样式。
        link.style.textDecoration = example && !href ? "none" : "";
        link.style.color = example && !href ? "inherit" : "";
      }
      el("receipt-toggle").hidden = !source;
    }

    function showSources(data) {
      const rows = el("sources");
      rows.replaceChildren();
      const validSources = responseSources(data);
      citeSources = validSources;
      renderSourceReceipt(validSources[0], data.mode === "companion");
      // 只有真的找到了知乎原文才展开这张便签；只翻到检索词就不占地方了。
      if (!validSources.length) {
        el("source-credit").textContent = "";
        syncSourceBox();
        return null;
      }
      let index = 0;
      const tag = row => {
        if (row && typeof row.setAttribute === "function") {
          row.setAttribute("data-n", String(index));
          row.setAttribute("data-hl", "false");
        }
        return row;
      };
      const addText = text => {
        const line = document.createElement("p");
        line.textContent = text;
        rows.append(line);
        return line;
      };
      for (const source of validSources) {
        index += 1;
        const url = safeSourceUrl(source.url, true);
        if (url) {
          const link = document.createElement("a");
          link.href = url;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          link.textContent = source.title + " ↗";
          rows.append(tag(link));
        } else {
          tag(addText(source.title));
        }
        tag(addText(source.author ? "作者 · " + source.author : "作者信息未提供"));
        if (source.excerpt || source.evidence) {
          tag(addText((source.example ? "留存片段 · " : "原文线索 · ") + (source.excerpt || source.evidence)));
        }
      }
      const first = validSources[0];
      if (first.example === "eaves") {
        addText("本示例依据项目留存的知乎截图整理。");
        if (["eaves-name.png", "eaves-use.png"].includes(first.snapshot)) {
          const proof = document.createElement("img");
          proof.className = "example-proof";
          proof.alt = first.author + "《" + first.title + "》留存截图";
          proof.loading = "lazy";
          proof.src = "/assets/" + first.snapshot;
          rows.append(proof);
        }
      } else if (validSources.length && data.narration === "zhida") {
        addText("这段讲述由知乎直答根据所列原文片段生成。");
      } else if (validSources.length && data.narration === "qwen") {
        addText("这段讲述由通义千问根据所列知乎原文片段生成。");
      } else if (validSources.length && data.narration === "excerpt") {
        addText("本次讲述采用原文摘述。");
      }
      el("source-credit").textContent = [first.example ? "留存资料" : "知乎原文", first.author].filter(Boolean).join(" · ");
      el("source-heading").textContent = first ? first.title : "查看本次检索词";
      syncSourceBox();
      refreshChainSummaryRow();   // 出处比收拢晚到时，按新出处把来源行重画一遍
      return first;
    }

    function cleanDisplayText(raw, data) {
      const text = String(raw || "");
      if (!text || data.status !== "ok" || data.narration === "attribution") return text;
      const validSources = Array.isArray(data.sources) ? data.sources.filter(s => s && s.author) : [];
      if (!validSources.length) return text;
      let cleaned = text;
      const esc = s => String(s).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      const pats = [...new Set(validSources.map(s => esc(String(s.author).trim())).filter(Boolean))];
      for (const pat of pats) {
        cleaned = cleaned.replace(new RegExp("结合知乎作者" + pat + "的(?:解释|分享)来说[，,：:]\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "(?:这样解释|写过这样一段经历|说的是原文里的那张照片)[。.]?\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "在《[^《》]{1,45}》里讲了这样一个例子[。.]?\\s*", "g"), "");
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "介绍过(?:一件叫《[^《》]{1,30}》的作品|这样一个例子)[。.]?\\s*", "g"), "");
        cleaned = cleaned.replace(
          new RegExp("知乎作者" + pat + "写道[：:]\\s*“([\\s\\S]+)”[。.]?\\s*$"),
          (_, body) => (/[。！？!?]$/.test(body) ? body : body + "。")
        );
        cleaned = cleaned.replace(new RegExp("知乎作者" + pat + "写道[：:]\\s*", "g"), "");
      }
      cleaned = cleaned.replace(/在(?:这位)?作者(?:讲的|提到的|写到的)?这个例子里[，,]?/g, "在这个例子里，");
      cleaned = cleaned.replace(/原文把([^，。！？]{1,8})比作/g, "有人把$1比作");
      cleaned = cleaned.replace(/原文(?:里|中)?(?:说|写道|提到|讲到|写着)[，,：:]?\s*/g, "");
      let seenAuthor = false;
      cleaned = cleaned.replace(/(?<!知乎)(?<![创原合著改译写编])(?:这位)?作者(?=说|写|提到|讲|分享|介绍|解释|回忆|认为|发现|举例|告诉|在|觉得)/g, () => {
        if (!seenAuthor) { seenAuthor = true; return "有位朋友"; }
        return "这位朋友";
      });
      return cleaned.trim() || text;
    }

    function clearTargetChoices() {
      const choices = el("confirm-targets");
      if (choices) {
        choices.hidden = true;
        choices.replaceChildren();
      }
    }
    function renderResponseOptions(data, detail) {
      clearTargetChoices();
      el("options").replaceChildren();
      // 候选是本轮识别的一部分，主页直接列在问题下方，普通追问仍归输入栏。
      const confirming = data.status === "clarify";
      const choices = homeClient && confirming && el("confirm-targets");
      const target = confirming && {stamp: clock.snapshot(), position: point};
      function addOption(label, questionText, spot) {
        // 首屏的标签最多 3 颗：再多这一行就得滚动，一滚动就会克隆出第二份、左边那颗还会被裁掉半截。
        const box = choices || el("options");
        if (box.children.length >= 3) return;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "pill small";
        button.textContent = label;
        button.addEventListener("click", () => {
          if (target && (busy || box.hidden || !clock.current(target.stamp))) return;
          if (spot) {
            chatUserAction("point", button.textContent);
            explore({x: spot.x, y: spot.y});
          } else {
            chatUserAction("followup", button.textContent);
            explore(target ? target.position : point, questionText);
          }
        });
        box.append(button);
      }
      function addDrillOption(subDetail, subQuery) {
        const box = el("options");
        if (box.children.length >= 3) return;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "pill small drill";
        button.textContent = subDetail.includes(detail) ? ("看看「" + subDetail + "」") : ("看看上面的「" + subDetail + "」");
        button.addEventListener("click", () => {
          chatUserAction("followup", button.textContent);
          explore(point, subQuery || subDetail, {rename: true});
        });
        box.append(button);
      }
      if (data.sub_detail && (data.status === "ok" || data.status === "no_match")) {
        addDrillOption(data.sub_detail, data.sub_detail_query || data.sub_detail);
      }
      if (isExample() && Array.isArray(data.followups)) {
        data.followups.forEach((item, i) => addOption(item, item, data.hotspots?.[i]));
      } else if (data.status === "ok") {
        const followups = Array.isArray(data.followups) && data.followups.length
          ? data.followups
          : [data.mode === "story" ? "它有什么用？" : "有人讲过它的故事吗？"];
        for (const item of followups) addOption(item, item);
      } else if (data.status === "clarify" && Array.isArray(data.options)) {
        const labels = data.options.filter(o => typeof o === "string").map(o => o.trim()).filter(o => o && o.length <= 200);
        for (const option of new Set(labels)) addOption(option, option);
        if (choices) choices.hidden = !choices.children.length;
      }
      if (homeClient) {
        // 主页的建议放在输入框里，保留原按钮的换点和改名行为。
        setNameInput(editingName);
      } else pickRestTag();
    }

    function showGuide(text) {
      responseGuide = (text || "").trim();
      const guideNudge = el("guide-nudge");
      guideNudge.textContent = responseGuide;
      guideNudge.hidden = !responseGuide;
    }

    // 只从当前已定格的照片取局部，帮助孩子描述自己指到的细节。离图边近时移动取景框，保留真实指点位置。
    function drawPointDetail() {
      const canvas = el("point-detail");
      if (!canvas?.getContext || !point || !subject.naturalWidth || !subject.naturalHeight || inspiration) return;
      canvas.hidden = true;
      const {width: w, height: h} = canvas;
      const {naturalWidth: iw, naturalHeight: ih} = subject;
      const scale = Math.min(iw / w, ih / h) * 0.48;
      const sx = Math.max(0, Math.min(iw - w * scale, point.x * iw - w * scale / 2));
      const sy = Math.max(0, Math.min(ih - h * scale, point.y * ih - h * scale / 2));
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      try {
        ctx.drawImage(subject, sx, sy, w * scale, h * scale, 0, 0, w, h);
        ctx.beginPath();
        ctx.arc((point.x * iw - sx) / scale, (point.y * ih - sy) / scale, 33, 0, 2 * Math.PI);
        ctx.strokeStyle = "rgba(14, 42, 67, .5)";
        ctx.lineWidth = 9;
        ctx.stroke();
        ctx.lineWidth = 5;
        ctx.strokeStyle = "#fff";
        ctx.stroke();
        canvas.hidden = false;
      } catch { /* 切换照片时图片可能已卸载，仍保留文字与输入。 */ }
    }

    function visionUnavailable(data) {
      if (data?.status !== "unclear") return false;
      if (typeof data.vision_unavailable === "boolean") return data.vision_unavailable;
      // 兼容尚未带错误码的服务端。这两种情况均不能靠放大或重拍解决。
      return /^(?:这台设备的本机识图功能|设备上的细节识别模型)暂时不可用。/.test(data.text || "");
    }

    function searchAccessBody() {
      return call.getAttribute("data-user-mode") === "parent"
        ? "暂时无法验证知乎搜索授权。"
        : "知乎搜索暂时无法使用，请家长帮忙看看。";
    }

    function syncSearchAccessNote() {
      if (!guide.hasAttribute("data-search-access-unavailable")) return;
      const heading = call.getAttribute("data-user-mode") === "parent" ? "先看示例吧" : "请家长帮忙看看";
      el("peek-title").textContent = el("reply-heading").textContent = heading;
      el("reply").textContent = peekText.textContent = responseText = searchAccessBody();
    }

    // Keep the selected part as the dialogue key while showing its owner in the same title.
    function discoveryTitle(data, detail) {
      const owner = data.object_name;
      return owner && !detail.includes(owner) && !owner.endsWith(detail) ? owner + "的" + detail : detail;
    }

    function present(data, questionText, memEpoch, renamed = false) {
      const detail = data.detail || "这个细节";
      const rejectedName = homeClient && renamed && data.status === "unclear";
      const noVision = visionUnavailable(data);
      const needsName = rejectedName || noVision;
      const unclearHeading = isExample() ? "点一下屋檐上的小兽" : data.photo_quality === "dark" ? "光线有点暗"
        : data.photo_quality === "blurry" ? "画面有点模糊" : "可以再指近一点";
      const okLabel = isExample() ? "探索示例 · 留存资料" : data.mode === "story" ? "知乎 · 亲历故事"
        : data.narration === "visual_observation" ? MOOD_META.observation.status
        : data.mode === "companion" ? "看山小百科 · 第三方 AI 补充"
        : "知乎 · 知识发现";
      const labels = {
        ok: [okLabel, discoveryTitle(data, detail)],
        unclear: rejectedName ? ["没认出这个名称", "换个物品名试试"]
          : needsName ? ["识图暂不可用", "告诉我它叫什么"] : ["还没看清", unclearHeading],
        no_match: data.visual_issue ? ["看图观察", data.visual_issue === "privacy" ? "保护隐私" : "这次没看清"]
          : ["暂无合适出处", detail],
        unavailable: ["检索暂时不可用", detail],
        clarify: ["想确认一下", data.detail || "选择物品"]
      };
      if (!labels[data.status]) throw new Error("这次探索未能完成，可以再试一次。");
      const lookupIssue = !!homeClient && !isExample() && !data.visual_issue && (data.status === "unavailable" || data.status === "no_match");
      if (needsName || lookupIssue) guide.setAttribute("data-offline-offer", "true");
      // 需要看图确认或保护隐私时留在原处。单纯检索失败仍随回答回到头像框。
      stayInPlace = !!inspiration || !!data.visual_issue || data.status === "unclear" || data.status === "clarify";
      let displayBody = cleanDisplayText(data.text || "", data);
      if (data.status === "clarify") displayBody ||= "选一个名字，或者直接告诉我你指的是什么。";
      showGuide(needsName || lookupIssue ? "" : data.guide);
      // 区分服务不可用和已经检索但无匹配。保留超时、问题范围等确切原因，不把技术提示当作答主发言。
      if (lookupIssue) {
        const failed = data.status === "unavailable";
        // 追问返回的 detail 仍是原点位的物品名。仅在本轮确实按该名称查询时引用它。
        const named = !questionText && !pointPlaceholder(data.detail)
          && (!renamed || correctedName.includes(data.detail));
        const subjectName = named ? "「" + data.detail + "」" : "这次提问";
        guide.setAttribute("data-lookup-outcome", data.status);
        retry.textContent = failed ? "重新查询" : "再找一次";
        if (failed && data.search_access_unavailable) {
          guide.setAttribute("data-search-access-unavailable", "true");
          displayBody = searchAccessBody();
        } else if (failed && (!displayBody || displayBody.includes("暂时连不上知乎"))) {
          displayBody = named ? "暂时没能从知乎取回" + subjectName + "的资料。稍后可以直接重试。"
            : "这次没能从知乎取回资料。可以稍后重试，或换个问法。";
        } else if (!failed && (!displayBody || GENERIC_FALLBACKS.some(line => displayBody.includes(line)))) {
          displayBody = "还没有找到能解释" + subjectName + "的知乎原文。可以改个名字，或在下方换个问法。";
        }
      }
      // 初次点图没有识别出物体时，只显示结果卡。保留原引导供朗读及下一轮回看。
      const pointUnclear = homeClient && chatPendingPoint && !questionText && data.status === "unclear";
      if (pointUnclear) {
        if (noVision) displayBody = "暂时无法识图，输入物品名就能继续。";
        guide.setAttribute("data-point-unclear", "true");
        el("guide-nudge-card").hidden = true;
        drawPointDetail();
      }
      // 没有合适出处时，后端会同时给一句通用兜底和一句看山想问，两句话意思重复：
      // 只留更具体的那句看山的话，避免同一块区域说两遍。
      if (data.status !== "ok" && responseGuide
        && GENERIC_FALLBACKS.some(line => displayBody.includes(line))) {
        displayBody = "";
      }
      // 紧凑手机视图没有独立的「看山想问」，仍需一条可读的失败提示。
      showNote(...labels[data.status], displayBody || (pointUnclear || isMobileViewport() ? responseGuide : ""));
      dedupeVisionNotice();
      responseText = displayBody;
      responseVisualNote = data.visual_note || "";
      vfComplete(data);
      chainSeal(data);            // 答案到手：补上缺拍（原文 / 证据），封口等收拢
      responseSelection = {version: data.version, selection: data.selection};
      currentRegion = data.status === "unclear" ? null : validRegion(data.region);
      setDetail(data.status === "ok" ? detail : data.detail || "");
      mark(point);
      morphRegion();
      if (marquee && typeof marquee.setOutcome === "function") marquee.setOutcome(data);
      layoutChanged();
      const source = showSources(data);
      lastZhihuQuestion = data.zhihu_question || "";
      lastZhihuQuestionUrl = data.zhihu_question_url || "";
      lastSourceAuthor = source?.author || "";
      if (data.visual_issue === "privacy") lastChildQuestion = "";
      else if (questionText && String(questionText).trim()) lastChildQuestion = String(questionText).trim();
      renderZhihuQuestion(lastZhihuQuestion, lastZhihuQuestionUrl);
      renderPerspectives(Array.isArray(data.perspectives) ? data.perspectives : []);
      if (data.status === "ok" && responseText.trim()) buildReply(responseText, responseVisualNote);   // 正文按句拆开并挂上 ①②③
      if (currentLabel && (data.status === "ok" || data.status === "no_match")) {
        recordTurn(questionText, source?.author, data);
      } else renderConversation(true);
      missingName = !isExample() && (data.status === "unclear" || data.status === "clarify");
      setNameInput(missingName);
      chatFinalizePointName();
      if (lookupIssue) {
        const heading = data.status === "unavailable" ? "这次没查完" : "没找到合适的原文";
        el("peek-title").textContent = heading;
        el("reply-heading").textContent = heading;
        syncSearchAccessNote();
      }
      el("name-detail").hidden = !!inspiration || isExample() || data.status === "clarify";
      el("zoom-detail").hidden = !missingName || data.status === "clarify" || needsName || zoomed;
      // 「换个角度重拍」不再单独占一行：需要重拍时强调底部操作岛里的「实时」按钮。
      const suggestRetake = !needsName && data.visual_issue !== "privacy" && (data.status === "unclear" || data.status === "no_match"
        || data.photo_quality === "dark" || data.photo_quality === "blurry");
      el("resume-live").setAttribute("data-emphasis", String(!!suggestRetake));
      renderResponseOptions(data, detail);
      // 先接收本轮记忆，再由 recordAtlasEntry 发出新发现，避免覆盖刚点亮的足迹。
      if (!isExample() && (memEpoch === undefined || memEpoch === memoryEpoch)) {
        if (data.memory) {
          renderMemory(data.memory);
          writeStoredMemory(data.memory);
        } else if (data.status === "ok" && hasLocalStorage()) {
          refreshMemoryAfterSwitch();
        }
      }
      const flyToAnswer = homeClient && !isMobileViewport() && !inspiration &&
        (data.status === "ok" || lookupIssue) && !stayInPlace && mascotAway && frameEl();
      if (data.status === "ok") {
        lastExploreMode = data.mode || "science";
        const isCompanion = data.mode === "companion";
        const isObservation = data.narration === "visual_observation";
        setMood(isObservation ? "observation" : isCompanion ? "companion" : data.mode === "story" ? "story" : "science");
        // 飞行已经包含起跳。再叠加模型内部的跳跃会把头顶抬出 WebGL 画布。
        if (!flyToAnswer) {
          triggerHop();
          play3d("happy");
          setWhisper(
            isExample() ? "可以点「看依据」对照示例资料。" : data.mode === "story" ? "找到一段知乎故事！"
              : isObservation ? "可以对照照片看看。"
              : isCompanion ? "没找到合适的原文，我先用小百科讲给你听～"
              : "发现一条有趣知识！",
            2800
          );
        }
        if (isExample()) {
          exampleEntry = {
            example: "eaves", label: detail, ts: Date.now(), summary: responseText,
            author: source?.author || "", title: source?.title || "", excerpt: source?.excerpt || source?.evidence || "",
            thumb: "/assets/sample-eaves.jpg", question: questionText || "", quizPassed: false
          };
        } else if (!isObservation) {
          // 看图回答留在对话里，保留这个点原来有出处的发现。
          rememberNote(data, source);
          recordAtlasEntry(detail, source, false, !followupInFlight);
        }
        if (source) addQuizButton();
        else if (isCompanion) showZhihuAskOnly();
      } else if (data.visual_issue) {
        setMood("curious");
        setWhisper(data.visual_issue === "privacy" ? "一起观察物品吧。" : "可以放大一点再指给我看。", 3000);
      } else if (data.status === "no_match") {
        setMood("curious");
        play3d("encourage");
        setWhisper(isExample() ? "试试下面的追问吧。" : inspiration ? "还没找到合适的原文，可以换个问法哦。"
          : call.getAttribute("data-user-mode") !== "parent" ? "换个角度再拍拍，或指指别的地方～"
          : "换个角度拍拍全身，或把这个问题带去知乎问问大家～", 3000);
        showZhihuAskOnly();
      } else if (data.status === "unavailable") {
        setMood("error");
        if (data.search_access_unavailable) el("guide-status").textContent = "知乎搜索暂时无法使用";
        setWhisper(lookupIssue ? "" : data.search_access_unavailable ? "知乎搜索暂时无法使用。" : "知乎暂时连不上啦…", 2600);
      } else if (data.status === "clarify") {
        setMood("curious");
        setWhisper(data.text || "你想了解的是哪一个？", 3000);
      } else {
        setMood("curious");
        play3d("encourage");
        setWhisper(pointUnclear && noVision ? "" : needsName ? "填个名字，我们接着找故事吧。"
          : data.photo_quality === "dark" ? "光线有点暗，换亮一点重拍吧～"
          : data.photo_quality === "blurry" ? "画面有点糊，稳住镜头重拍吧～"
          : missingName ? "换个角度重拍，或放大再指吧～" : "换个角度拍拍全身，或换一处点点看～", 3000);
      }
      setHint(needsName ? "填写物品或部位的名字" : inspiration ? "可以接着问，也可以换个问题" : idleHint("也可以指指别的细节"));
      // 流式请求也可能在 200 响应中超时。保留照片、重试和家长演示入口。
      const timedOut = data.status === "unavailable" && /超时|等得有点久|但讲解还没准备好/.test(data.text || "");
      if (!timedOut && !isExample() && noVision) reportServiceIssue("vision");
      else if (!timedOut && lookupIssue && data.status === "unavailable") reportServiceIssue("zhihu");
      if (pendingVoiceAsk) {
        const queued = pendingVoiceAsk;
        pendingVoiceAsk = null;
        if (data.status === "ok" && point) {
          explore(point, queued.text, {emotion: queued.emotion});
          return;
        }
        question.value = queued.text;
      }
      // 手机紧凑视图隐藏看山头像框，答案不用等回框动画，直接显示在照片下方。
      const compactResult = isMobileViewport() && !chatFollowEnabled();
      chatUnread(compactResult && !!displayBody);
      if (stayInPlace || compactResult) {
        cancelLater(homeTimer);
        homeTimer = 0;
        pendingReveal = null;
        showSheet();
        revealBody();
        if (!stayInPlace && mascotAway) mascotHome();
      } else if (flyToAnswer) {
        // 双栏照片先排好完整回答，头像保持在最终位置，避免落地后整张卡再从底部弹起。
        pendingReveal = null;
        showSheet();
        revealBody();
        chatScrollBottom(true);
        mascotHome();
      } else if (mascotAway && frameEl()) {
        cancelLater(homeTimer);
        homeTimer = 0;
        pendingReveal = () => showSheet();
        homeWhenSheet = false;
        if (guide && typeof guide.setAttribute === "function") guide.setAttribute("data-return", "true");   // 先把空的头像框亮出来，让「蹦回去」看得见
        mascotHome();
        // 兜底：路上被打断也得把答案给出来（换落点时 explore() 开头会撤掉这个定时器）
        cancelLater(revealTimer);
        revealTimer = later(() => { revealTimer = 0; if (pendingReveal) revealCards(); }, 2600);
      } else {
        pendingReveal = null;
        if (islandState !== "sheet") showBubble();
        revealBody();             // 他没出门：用不着等归位，链收拢后正文直接给
      }
      const deferNarrate = speakEnabled && canUseCustomVoice && !!spokenReply().trim();
      if (data.status === "ok" && responseText.trim() && !deferNarrate) narrate(responseText);
      else if (data.status !== "ok" && !deferNarrate) scheduleHome(2600);
      read(spokenReply());
      // 结果出现后压一条 history 占位：手机返回键先收卡片，而不是直接离开页面。
      if (typeof history !== "undefined" && history.pushState && typeof location !== "undefined"
        && !(history.state && history.state.paResult)) {
        history.pushState({paResult: true}, "", location.href);
      }
    }

    let pendingRetry = null;
    let followupInFlight = false;  // 停止追问仍保留已经确认的落点，首次识别和改名则需要重新确认。
    let busyTimer = 0;      // 「从头像框里长出来再收卡」那 800ms：换落点时要能撤掉
    let revealTimer = 0;    // 兜底展开讲稿那 2600ms：换落点时要能撤掉
    let celebrateTimer = 0; // 猜对后先让 happy 起跳，再叠印章入库庆祝

    // A restored browser page can still show the image after the server
    // released it. Wait for the next tap before resending the selected file.
    async function restorePoint(version, position, name, message, rename) {
      await loadImage(currentFile, true);
      const fresh = clock.snapshot();
      if (!ready || fresh.version !== version + 1 || fresh.selection !== 0) return;
      await explore(position, name, {rename: !!name, mayRestore: false});
      if (message && !rename && !missingName && ready && clock.current({version: fresh.version, selection: 1})) {
        // 只重新识别了落点，不自动重发旧问题。撤下本轮的临时气泡，保留此前相同的问句。
        const last = chatList.lastElementChild;
        if (last?.getAttribute("data-role") === "user" && last.getAttribute("data-round") === String(chatRound)
            && last.getAttribute("data-kind") !== "point") {
          chatList.removeChild(last);
        }
        question.value = message;
        typingOpen = true;
        actions();
        toast(RESTORED_DRAFT_NOTICE, 5000);
      }
    }

    async function explore(position, message = "", {rename = false, retryStamp = null, mayRestore = true, emotion = "", hotspotId = ""} = {}) {
      if (restricted && (!isExample() || message || rename)) return;
      if (!ready || !position) return;
      if (!inspiration && (!message || rename)) ensureMarquee();   // 仅点选照片时加载抠图模型
      stayInPlace = false;   // 每一轮先按「正常流程」走；答案回来时再按结果决定要不要留在原地
      if (!message) correctedName = "";
      const nameToRestore = rename ? message : correctedName;
      if (mayRestore && releasedFrame && currentFile && !inspiration) {
        return restorePoint(clock.snapshot().version, position, nameToRestore, message, rename);
      }
      const stamp = retryStamp && clock.current(retryStamp) ? retryStamp : clock.point();
      const memEpoch = memoryEpoch;   // 这一轮发出去时的记忆代次：回来时若已换代（清空过）就不许再写记忆
      cancelLater(busyTimer); busyTimer = 0;
      cancelLater(revealTimer); revealTimer = 0;
      cancelLater(celebrateTimer); celebrateTimer = 0;
      if (point && (rename || point.x !== position.x || point.y !== position.y)) clearConversation();
      followupInFlight = !!(message && !rename && !missingName && point && point.x === position.x
        && point.y === position.y && (currentLabel || conversation.length));
      // 新指一处时岛先收成进度卡，让画面重新露出来；冻结帧保持不动。
      // 但要是他正窝在头像框里，得先让他从框里「长出来」跑掉，再收卡——不然框先没了就看不到出门动作。
      stopTalking();
      const appearAtPoint = homeClient && twoColumns?.matches && !inspiration &&
        (call.getAttribute("data-explored") === "false" || mascotInFrame);
      const fromFrame = !appearAtPoint && mascotInFrame && !diving && !reduceMotion();
      // 他正窝在头像框里：先让「2D 沉下去 → 3D 顶上来」这一整段演完（约 820ms），再收卡
      if (fromFrame) busyTimer = later(() => {
        busyTimer = 0;
        if (clock.current(stamp) && busy && (islandState === "sheet" || islandState === "intro")) setIslandState("busy");
      }, 800);
      else setIslandState("busy");
      invalidatePoint();
      clearEvidence();
      point = position;
      vfBeginRun(currentFile?.name || (frameFromCamera ? "摄像头 · 当前帧" : "当前图片"), position);
      keyboardPoint = null;
      call.setAttribute("data-explored", "true");
      heroSeen = true;
      syncEmpty();              // 第一次识别开始：待机引导与轮播收起来
      markExplored();            // 新点选重置上一次手动拖放的位置
      mark(point);
      const spot = pointToClient(position);
      if (spot) mascotGoTo(spot.x, spot.y, appearAtPoint);
      layoutChanged();
      setMood("looking");
      setWhisper(message || inspiration ? "让我查查这个问题…" : "让我仔细瞧瞧…", 0);
      question.value = "";
      busy = true;
      pendingRetry = () => explore(position, message, {rename, emotion, hotspotId});
      pointController = typeof AbortController === "function" ? new AbortController() : null;
      const controller = pointController;
      const signal = controller?.signal;
      const body = {...stamp, ...point, interaction: "direct", question: message, request_id: stamp.version + "-" + stamp.selection};
      if (inspiration) body.inspiration = inspiration;
      if (hotspotId && !isExample() && !zoomed) body.hotspot_id = hotspotId;
      if (rename) body.rename = true;
      if (emotion) body.emotion = emotion;
      if (zoomed) body.zoomed = true;
      if (frameFromCamera) body.live_capture = true;
      setHint(inspiration ? "看山正在找答案…" : "看山正在细看这里…");
      bodyWait(true);              // 先把他要讲的那段收起来，等他归位再显形
      if (isExample()) showNote("示例探索", message || "让我看看。", "我来翻翻留存的知乎资料。");
      else if (inspiration) showNote("探索中", message || inspiration, "我去知乎找找答案。");
      else showNote("探索中", "让我看看。", "我先看你指的位置，再找能解释它的知乎内容。");
      actions();
      const slowTimer = later(() => {
        if (!clock.current(stamp) || !busy || signal?.aborted) return;
        el("reply-label").textContent = "还在查，可以点停止";
        setHint("还在查找，可以停止或换一处");
      }, 8000);
      let token;
      let awaitingPoint = true;
      try {
        token = await sessionToken();
        if (!clock.current(stamp)) return;
        // 主页可能已在后台续期。新会话还没有这张照片，要先重新上传再点选。
        if (mayRestore && !inspiration && currentFile && frameToken !== token) {
          return restorePoint(stamp.version, position, nameToRestore, message, rename);
        }
        const data = await withDeadline(requestPoint({body, token, signal}, stamp), 25000, controller);
        awaitingPoint = false;
        if (!clock.current(stamp)) return;
        if (data.version !== stamp.version || data.selection !== stamp.selection) throw new Error("这次没能对上你指的位置，请重试。");
        if (rename) correctedName = data.status === "unclear" ? "" : message;
        if (isExample() && data.example !== "eaves") throw new Error("示例响应不匹配，请重试。");
        if (data.status === "unavailable" || (!isExample() && !data.visual_issue && data.status === "no_match")) {
          retryAction = () => explore(position, message, {rename, emotion});
        }
        const questionText = rename ? "" : message || inspiration;
        present(data, questionText, memEpoch, rename);
      } catch (error) {
        if (!clock.current(stamp)) return;
        cancelLater(slowTimer);
        // If the HTTP response was lost, the server may already have completed it.
        retryAction = () => explore(position, message, {rename, emotion, hotspotId, retryStamp: error instanceof TypeError ? stamp : null});
        if (error.status === 401) {
          invalidateSession(token);
          if (inspiration && mayRestore) {
            await explore(position, message, {emotion, mayRestore: false});
            return;
          }
          if (mayRestore) {
            await restorePoint(stamp.version, position, nameToRestore, message, rename);
            return;
          }
          if (!inspiration) {
            ready = false;
            retryAction = () => loadImage(currentFile, true);
          }
        }
        setMood("error");
        play3d("encourage");
        if (homeClient && ready && !inspiration) setNameInput(false);
        setHint(inspiration ? "可以重试，或换个问题" : idleHint("可以重试，或指一处新细节"));
        const crowded = error.status === 429;
        setWhisper(crowded ? "稍等一下，轮到我们再试。" : error.status === 409 ? "这个位置变了，再指给我看吧～" : "这次没查完，再试一次吧～", 2600);
        showNote("未能完成", crowded ? "有点忙，稍等一下" : "再找一次？", errorText(error));
        renderConversation(true);
        if (awaitingPoint) reportConnectionFailure(error);
        chainReset();              // 这次没走完的链直接撤掉
        vfCancelPlayback();
        bodyWait(false);           // 这次不走「归位再弹卡」：正文直接给出来
        showSheet();
        scheduleHome(2600);
      } finally {
        cancelLater(slowTimer);
        if (clock.current(stamp)) { pendingRetry = null; busy = false; actions(); }
      }
    }

    stop.addEventListener("click", stopCurrentTurn);
    function stopCurrentTurn() {
      if (!busy) {
        // 只停止声音或录音。保留本轮序号，让讲解、问答和出处继续有效。
        cancelPerspectiveAutoplay();
        stopVoiceCapture(true);
        stopTalking();
        silence();
        el("speech-status").textContent = "";
        return;
      }
      const stamp = clock.point();
      invalidatePoint();
      if (marquee && typeof marquee.clear === "function") marquee.clear();
      clearEvidence();
      renderConversation(true);
      missingName = !inspiration && !isExample() && !followupInFlight;
      setNameInput(missingName);
      if (inspiration || isExample()) retryAction = () => explore(point);
      el("name-detail").hidden = !!inspiration || isExample();
      el("zoom-detail").hidden = !missingName || zoomed;
      setMood("stopped");
      setWhisper("好，先歇一小会儿～", 2400);
      showNote("已停止", "我们歇一下。", inspiration || isExample() ? "可以重试，也可以换个问题。"
        : followupInFlight ? "可以接着刚才的细节继续问，也可以换一处。" : "想继续时，再指一处，或填一个想了解的名称。");
      vfCancelPlayback();
      bodyWait(false);
      setHint(inspiration ? "可以换个问题" : idleHint(followupInFlight ? "可以继续问" : "点一下画面里的细节"));
      showSheet();
      mascotHome();
      actions();
      if (tokenPromise && ready) tokenPromise.then(token => post("/stop", {body: stamp, token})).catch(() => {});
    }

    // ── 布局闸门 ────────────────────────────────────────────────
    // 岛一收矮（收起成气泡 / 折叠历史 / 换形态），原来被岛盖住的那一片画面就露出来了。
    // 同一次点按里，浏览器把 click 派发给「抬起时」指针底下的元素——那时露出来的已经是画面，
    // 于是「点收起」这一下会顺带开一轮新探索。
    // 两道闸，判的都是「这一下从哪儿来」，不是「多久以内」：
    //   1) 按下时指针不在画面上（点在岛 / 看山 / 底栏上，抬起时那一块已经让开）→ 这一下不算点画面。
    //      主闸，覆盖收起的全部路径，也顺带挡住「按在看山上松在画面上」这一类；
    //   2) 形态变化前记下岛的矩形：之后一小段时间里，落在那块矩形内、而此刻岛已经不盖着的
    //      画面点击一律不认（兜底，覆盖布局在按下之后才变的情况）。
    // 只按时间忽略下一次点击会误伤：收起后马上点画面是真操作，不该被吞。
    const LAYOUT_GUARD_MS = 600;
    let layoutGuard = {rect: null, until: 0};
    let pressTarget = null;
    function islandRect() {
      if (!island || typeof island.getBoundingClientRect !== "function") return null;
      const box = island.getBoundingClientRect();
      return box && box.height > 0 ? box : null;
    }
    function inRect(box, x, y) {
      return !!box && x >= box.left && x <= box.right && y >= box.top && y <= box.bottom;
    }
    function armLayoutGuard() {
      const box = islandRect();
      if (box) layoutGuard = {rect: box, until: Date.now() + LAYOUT_GUARD_MS};
    }
    window.addEventListener("pointerdown", event => {
      pressTarget = event.target || null;
      // 手一落到画面上就预热抠图模型（约 26 MB）：等他点选、答案回来时多半已经就绪
      if (!marquee && surface && (event.target === surface || surface.contains?.(event.target))) ensureMarquee();
    }, true);

    // 点选：实时画面先冻结当前帧并上传，再按这一帧指位置；冻结帧和静态图直接指。
    async function onSurfaceClick(event) {
      const keyboardClick = event.detail === 0 && !event.clientX && !event.clientY;
      if (capturing) return;
      if (!keyboardClick) {
        const started = pressTarget;
        pressTarget = null;
        if (started && started !== surface) return;
        const guard = layoutGuard;
        if (guard.rect && Date.now() < guard.until
            && inRect(guard.rect, event.clientX, event.clientY)
            && !inRect(islandRect(), event.clientX, event.clientY)) return;
      }
      const area = isLive()
        ? imageArea(cam.getBoundingClientRect(), cam.videoWidth, cam.videoHeight)
        : actualArea();
      const position = keyboardClick ? (keyboardPoint || point || {x: 0.5, y: 0.5}) : imagePoint(area, event.clientX, event.clientY);
      if (!position) return;
      return pointAtPosition(position);
    }

    async function pointAtPosition(position) {
      if (capturing) return;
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
            toast(error, 5000);
            return;
          }
          await loadImage(file, false, true);
          const now = clock.snapshot();
          if (!ready || now.version !== before.version + 1 || now.selection !== 0) return;
        } finally {
          capturing = false;
        }
      }
      chatUserAction("point", "");
      // explore 自己有 try，但 try 之前的同步段（收卡、撤证据、布局）抛错会让状态卡在半路
      Promise.resolve(explore(position)).catch(() => {
        busy = false;
        actions();
        toast("这一下没点成，再点一次试试。");
      });
    }
    surface.addEventListener("click", event => {
      // async 监听器必须自己兜住异常：否则点了没反应，控制台只留一条 unhandled rejection
      onSurfaceClick(event).catch(() => {
        capturing = false;
        toast("这一下没点成，再点一次试试。");
      });
    });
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
      if (vfActive) vfPosition();
      // 画面上移 / 回位时，点击处跟着挪，刘看山才不会站在原地发呆。
      if (mascotAway && !mascotPinned && mascotTarget) {
        const focus = homeClient && !tipAway && point && pointToClient(point);
        if (focus) {
          mascotTarget = focus;
        } else if (panDelta) {
          mascotTarget = {x: mascotTarget.x, y: mascotTarget.y - panDelta};
        }
      }
      relocateMascot();
      publishPhotoRect();   // 画面区挪了位置：主页的寻宝胶囊要跟着贴到画面上方
      publishToolsRect();   // 画面区左下角那两个按钮跟着相框走
      // 站在胶囊旁边提醒的那一趟：布局变了要跟着重新站位，别停在旧位置
      if (tipAway && !isLocked() && !pendingRun && avatar.getAttribute("data-dragging") !== "true") {
        const s = tipSpot();
        if (mascotTarget && (Math.abs(mascotTarget.x - s.x) > 6 || Math.abs(mascotTarget.y - s.y) > 6)) {
          mascotTarget = {x: s.x, y: s.y};
          runTo(s.x, s.y);
        }
      }
      // 家就是那个头像框：卡片出现 / 收起来时，重新对准框心，并把框里的脑袋状态同步回来
      if (mascotInFrame) parkMascot();
      else syncFrameLive();
      clampWhisper();   // 屏幕变宽变窄，气泡能占的宽度也变了：重新把它推回屏幕里
    }
    // 尺寸一变，ResizeObserver 可能一帧里叫好几次（画面、岛同时变），岛做动画时更是每帧都叫。
    // 这里加道闸门：同一帧里合批，只跑一次 layoutChanged。
    let layoutFrameId = 0;
    function layoutChangedSoon() {
      if (layoutFrameId) return;
      layoutFrameId = requestFrame(function () {
        layoutFrameId = 0;
        layoutChanged();
      });
    }
    if (typeof ResizeObserver === "function") {
      const gate = el("media-gate");
      if (gate && call.style?.setProperty) {
        new ResizeObserver(() => {
          call.style.setProperty("--gate-height", gate.offsetHeight + "px");
        }).observe(gate);
      }
      new ResizeObserver(layoutChangedSoon).observe(subject);
      // 岛的宽高变了：画面要不要上移、刘看山的停靠位，都跟着走。
      new ResizeObserver(layoutChangedSoon).observe(island);
      // 刘看山自己放大 / 缩小时（讲述出框、回到岛里），站位也要重新算。
      new ResizeObserver(relocateMascot).observe(avatar);
    }
    function fitExploreViewport() {
      const compact = isMobileViewport();
      if (exampleJournal && !exampleJournal.hidden && isExample()) syncGuideActions();
      chatToggle.hidden = !compact;
      if (!compact) chatUnread(false);
      // 双栏已显示完整对话，仅退出手机全屏状态，不清空照片、选点和消息。
      if (!compact && call.getAttribute("data-chat-full") === "true") {
        call.removeAttribute("data-chat-full");
        chatToggle.setAttribute("aria-expanded", "false");
      }
      layoutChanged();
    }
    window.addEventListener("resize", fitExploreViewport);
    window.addEventListener("orientationchange", fitExploreViewport);
    const viewport = window.visualViewport;
    if (viewport) {
      let keyboardOpen = false;
      function fitQuestionViewport() {
        const typing = document.activeElement === question && viewport.scale === 1;
        const keyboard = typing && window.innerHeight - viewport.height > 80;
        if (!keyboard && !keyboardOpen) return;
        keyboardOpen = keyboard;
        const offset = keyboard ? Math.max(0, window.innerHeight - viewport.height - viewport.offsetTop) : 0;
        island.style.setProperty("--keyboard-height", keyboard ? viewport.height + "px" : "");
        island.style.setProperty("--keyboard-offset", keyboard ? offset + "px" : "");
        island.setAttribute("data-keyboard", String(keyboard));
        layoutChanged();
      }
      viewport.addEventListener("resize", fitQuestionViewport);
      viewport.addEventListener("scroll", fitQuestionViewport);
      question.addEventListener("focus", fitQuestionViewport);
      question.addEventListener("blur", fitQuestionViewport);
    }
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
    stage.addEventListener("dragenter", event => { event.preventDefault(); if (!restricted) el("drag-indicator").hidden = false; });
    stage.addEventListener("dragover", event => { event.preventDefault(); if (!restricted) el("drag-indicator").hidden = false; });
    stage.addEventListener("dragleave", event => {
      if (!stage.contains?.(event.relatedTarget)) el("drag-indicator").hidden = true;
    });
    stage.addEventListener("drop", event => {
      event.preventDefault();
      el("drag-indicator").hidden = true;
      chooseImage(event.dataTransfer.files[0]);
    });
    question.addEventListener("compositionstart", () => {
      questionComposing = true;
      actions();
    });
    question.addEventListener("compositionend", () => {
      questionComposing = false;
      actions();
    });
    question.addEventListener("input", () => {
      cancelPerspectiveAutoplay();
      actions();
    });
    function submitQuestion() {
      if (restricted) return;
      if (questionComposing) return;
      const value = question.value.trim();
      if (value && !question.disabled) {
        const rename = submitsName(value);
        const chatKind = chatVoiceDraft ? "voice" : "type";
        chatVoiceDraft = false;
        chatUserAction(chatKind, value);
        typingOpen = false;
        explore(point, value, {rename});
      }
    }
    el("question-form").addEventListener("submit", event => {
      event.preventDefault();
      if (!event.isComposing) submitQuestion();
    });
    question.addEventListener("keydown", event => {
      if (!homeClient || event.key !== "Enter") return;
      // 中文选词的回车留给输入法。部分浏览器先触发 compositionend，仍报告 229。
      if (questionComposing || event.isComposing) return;
      event.preventDefault();
      if (event.keyCode === 229 || event.repeat) return;
      const form = el("question-form");
      if (typeof form.requestSubmit === "function") form.requestSubmit(el("ask"));
      else submitQuestion();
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
    offlineDiscovery?.addEventListener("click", () => {
      if (offlineDiscovery.hidden || call.getAttribute("data-user-mode") !== "parent") return;
      silence();
      homeClient?.openOffline?.();
    });

    // ── 语音提问（优先 Qwen ASR，降级浏览器 SpeechRecognition） ──
    const mic = micButton;
    mic.hidden = !(canRecordAsr || !!speechApi);
    syncTypingForm();
    let recognition = null;
    function enterTextFromMicTap() {
      if (homeClient) {
        if (!question.disabled) question.focus();
        return;
      }
      if (editingName || missingName) return;
      typingOpen = !typingOpen;
      actions();
      if (typingOpen && !question.disabled) question.focus();
    }
    function startBrowserRecognition(press) {
      if (restricted) return;
      const status = el("speech-status");
      if (!speechApi) {
        status.textContent = "这个浏览器不支持语音识别，请用文字提问。";
        return;
      }
      if (recognition) return;
      try {
        recognition = new speechApi();
      } catch {
        status.textContent = "语音识别初始化失败，请用文字提问。";
        return;
      }
      const activeRecognition = recognition;
      activeRecognition.lang = "zh-CN";
      activeRecognition.interimResults = true;
      activeRecognition.continuous = false;
      activeRecognition.__press = press;
      activeRecognition.__discard = false;
      activeRecognition.onstart = () => {
        if (activeRecognition.__stopOnStart) {
          try { activeRecognition.__discard ? activeRecognition.abort?.() : activeRecognition.stop?.(); } catch {}
          return;
        }
        mic.setAttribute("aria-pressed", "true");
        status.textContent = "正在听…松开即可结束";
      };
      activeRecognition.onresult = event => {
        if (activeRecognition.__discard) return;
        const results = event.results || [];
        let text = "";
        for (let i = 0; i < results.length; i++) text += results[i][0].transcript;
        question.value = text;
        chatVoiceDraft = true;
        actions();
      };
      activeRecognition.onerror = event => {
        if (activeRecognition.__discard) return;
        switch (event.error) {
          case "not-allowed": case "service-not-allowed": case "NotAllowedError":
            status.textContent = "没有麦克风权限，可以在浏览器里允许，或直接打字提问。";
            break;
          case "audio-capture": case "NotFoundError":
            status.textContent = "没找到可用的麦克风，可以直接打字提问。";
            break;
          case "no-speech":
            status.textContent = "没听清，可以再说一次，或直接打字提问。";
            break;
          default:
            status.textContent = "语音识别暂时不可用，请用文字提问。";
        }
      };
      activeRecognition.onend = () => {
        const discarded = activeRecognition.__discard;
        recognition = null;
        mic.setAttribute("aria-pressed", "false");
        if (status.textContent.startsWith("正在听")) status.textContent = "";
        if (!discarded && question.value.trim() && !question.disabled) {
          typingOpen = true;
          actions();
          question.focus();
        }
      };
      try {
        activeRecognition.start();
      } catch {
        recognition = null;
        status.textContent = "语音识别启动失败，请用文字提问。";
      }
    }
    function stopBrowserRecognition(discard = false) {
      if (!recognition) return;
      const activeRecognition = recognition;
      activeRecognition.__discard = !!discard;
      try {
        if (discard && typeof activeRecognition.abort === "function") activeRecognition.abort();
        else activeRecognition.stop();
      } catch {
        activeRecognition.__stopOnStart = true;
      }
    }
    function beginMicPress(event) {
      if (event.button !== undefined && event.button !== 0) return;
      if (micPress) return;
      event.preventDefault?.();
      const press = {
        pointerId: event.pointerId ?? "keyboard",
        held: false,
        released: false,
        cancelled: false,
        recording: false,
        timer: 0
      };
      micPress = press;
      try { mic.setPointerCapture?.(press.pointerId); } catch {}
      press.timer = later(() => {
        press.timer = 0;
        if (micPress !== press || press.cancelled) return;
        press.held = true;
        if (canRecordAsr) startVoiceAsk(press);
        else startBrowserRecognition(press);
      }, HOLD_TO_TALK_MS);
    }
    function endMicPress(event, cancelled = false) {
      const press = micPress;
      if (!press) return;
      if (event?.pointerId !== undefined && press.pointerId !== "keyboard"
          && event.pointerId !== press.pointerId) return;
      lastMicGestureAt = Date.now();
      cancelLater(press.timer);
      press.timer = 0;
      micPress = null;
      try { mic.releasePointerCapture?.(press.pointerId); } catch {}
      if (cancelled) {
        press.cancelled = true;
        if (canRecordAsr) stopVoiceCapture(true);
        else stopBrowserRecognition(true);
        actions();
        return;
      }
      press.released = true;
      if (!press.held) {
        enterTextFromMicTap();
        return;
      }
      if (canRecordAsr) finishVoiceAsk();
      else stopBrowserRecognition(false);
    }
    mic.addEventListener("pointerdown", beginMicPress);
    mic.addEventListener("pointerup", event => endMicPress(event, false));
    mic.addEventListener("pointercancel", event => endMicPress(event, true));
    mic.addEventListener("keydown", event => {
      if ((event.key === " " || event.key === "Enter") && !event.repeat) {
        event.preventDefault();
        beginMicPress({pointerId: "keyboard", button: 0});
      }
    });
    mic.addEventListener("keyup", event => {
      if (event.key === " " || event.key === "Enter") {
        event.preventDefault();
        endMicPress({pointerId: "keyboard"}, false);
      }
    });
    mic.addEventListener("click", event => {
      if (Date.now() - lastMicGestureAt < 400) return;
      // 读屏/辅助技术合成的 click 不经过指针事件，仍允许轻点切到文字输入。
      if (event.detail === 0) enterTextFromMicTap();
    });
    mic.addEventListener("contextmenu", event => event.preventDefault());

    // ── 养成与记忆面板交互（一级只留工具栏的「设置」图标，不再多一个文字按钮） ──
    // 设置卡和主内容框互斥：打开设置时主内容框整张让位（岛上只留设置卡 + 操作栏），收起后原样回来。
    // 设置收起、主内容框回来：按「打开设置那一刻」的状态分类恢复看山——
    //   当时缩在框里（2D）    → 照常蓄力蹦回框里，2D 头亮起；
    //   当时正在圆框里用 3D 讲 → 3D 直接对回圆框心继续讲，不切成 2D；
    //   当时就是 3D 站在外面   → 原地站在岛左上角，不进框、不换 2D。
    function releaseMascotHold() {
      const hold = mascotHold;
      mascotHold = null;
      avatar.setAttribute("data-sitting", "false");
      if (!hold || mascotAway) return;
      leavingUntil = 0;             // 设置期间那次「出门」已经过去，别再拦着他回框
      if (hold.talking && talkingHome) {
        if (!mascot3d) {
          frameHead = true;
          syncFrameLive();
          avatar.setAttribute("data-home", "true");
          return;
        }
        followTalk(true);
        return;
      }
      if (!hold.inFrame) {
        stayOut = true;
        const spot = outSpot();
        placeMascot(spot.x, spot.y);
        return;
      }
      parkMascot();
    }
    // 展开来源、追加回答、旋转屏幕都可能改变讲稿的可滚动范围。
    const sheet = el("sheet");
    if (sheet && typeof ResizeObserver === "function") {
      const syncMore = () => {
        const more = sheet.scrollHeight - sheet.clientHeight - sheet.scrollTop > 2;
        if (sheet.dataset.more !== String(more)) sheet.dataset.more = String(more);
      };
      const observer = new ResizeObserver(syncMore);
      observer.observe(sheet);
      observer.observe(el("guide-text"));
      sheet.addEventListener("scroll", syncMore, {passive: true});
    }

    let memoryHideTimer = 0;
    let memoryOpener = null;
    document.addEventListener?.("keydown", event => {
      if (event.key !== "Tab" || !memoryOpen || linkGateOpen) return;
      const dialog = event.target?.closest?.('[aria-modal="true"]');
      if (dialog && dialog !== memoryPanel) return;
      const items = Array.from(memoryPanel.querySelectorAll(
        "button, input, select, textarea, a[href], [tabindex], summary"
      )).filter(node => node.tabIndex >= 0 && !node.disabled && node.getClientRects().length);
      const index = items.indexOf(document.activeElement);
      if (index < 0 || (event.shiftKey ? index === 0 : index === items.length - 1)) {
        event.preventDefault();
        (event.shiftKey ? items[items.length - 1] : items[0])?.focus();
      }
    });
    function setMemoryOpen(open, trigger) {
      if (open && !memoryOpen) memoryOpener = trigger || document.activeElement;
      memoryOpen = !!open;
      memoryPanel.inert = !memoryOpen;
      cancelLater(memoryHideTimer);
      memoryHideTimer = 0;
      if (memoryOpen) {
        const version = el("build-version");
        if (version?.hidden && typeof fetch === "function") {
          fetch("/api/version", {cache: "no-store"}).then(res => res.ok ? res.json() : null).then(info => {
            if (!info?.build_time) return;
            version.textContent = "首页构建 " + info.commit + (info.dirty ? "（有本地改动）" : "") + " · " + new Date(info.build_time).toLocaleString("zh-CN");
            version.hidden = false;
          }).catch(() => {});
        }
        avatar.setAttribute("data-sitting", "true");
        // 记下打开这一刻看山在干什么（连开连关时保留最早那一份），收起时照着它恢复
        if (!settingsHold) mascotHold = {inFrame: mascotInFrame, talking: talkingHome};
        settingsHold = true;
        memoryPanel.hidden = false;
        island.setAttribute("data-main", "hidden");
        // 先把 grid 行高定在 0fr、强制一次回流，再展开，过渡才会真的跑起来。
        memorySubIsland?.setAttribute("data-open", "false");
        if (memorySubIsland) void memorySubIsland.offsetHeight;
        memorySubIsland?.setAttribute("data-open", "true");
        el("settings-close")?.focus?.({preventScroll: true});
        // 每次打开都从卡顶开始：内容比卡高时（主页限高后卡内自己滚），别停在上次滚到的地方
        // （上次可能停在图鉴区，一打开看不到「设置」标题和声音 / 手记那三颗）。
        const shell = memorySubIsland?.querySelector?.(".sub-island-shell");
        const resetScroll = () => {
          memoryPanel.scrollTop = 0;
          if (shell) shell.scrollTop = 0;
        };
        resetScroll();
        later(resetScroll, 60);
      } else {
        const opener = memoryOpener && memoryOpener !== document.body && memoryOpener.isConnected !== false
          ? memoryOpener : settingsTriggers()[0] || document.querySelector?.(".topbar-settings");
        memoryOpener = null;
        opener?.focus?.({preventScroll: true});
        avatar.setAttribute("data-sitting", "false");
        memorySubIsland?.setAttribute("data-open", "false");
        // 等设置卡收完，主内容框再回来：两张卡不同时占位，岛不会被挤扁（减少动态效果时立刻回来）
        memoryHideTimer = later(() => {
          if (memoryOpen) return;
          memoryPanel.hidden = true;
          island.setAttribute("data-main", "back");
          settingsHold = false;
          releaseMascotHold();
        }, reduceMotion() ? 0 : 320);
      }
      if (memoryToggle) {
        memoryToggle.setAttribute("aria-pressed", String(memoryOpen));
        memoryToggle.setAttribute("aria-expanded", String(memoryOpen));
      }
      for (const trigger of settingsTriggers()) {
        trigger.setAttribute("aria-pressed", String(memoryOpen));
        trigger.setAttribute("aria-expanded", String(memoryOpen));
      }
    }
    if (memoryToggle) memoryToggle.addEventListener("click", () => setMemoryOpen(!memoryOpen, memoryToggle));
    // 不再先 showSheet()：设置打开时主内容框本来就不显示，强行切到讲稿态会让首屏在收起后变成一张空讲稿
    for (const trigger of settingsTriggers()) {
      if (trigger.dataset) trigger.dataset.settingsBound = "1";
      trigger.addEventListener("click", () => setMemoryOpen(!memoryOpen, trigger));
    }
    // 兜底事件委托：若宿主框架（如 Vue 顶栏）销毁并重建了 [data-settings-trigger]，依然能打开设置
    if (document && typeof document.addEventListener === "function") {
      document.addEventListener("click", event => {
        const target = event.target;
        if (!target || typeof target.closest !== "function") return;
        const trigger = target.closest("[data-settings-trigger]");
        if (!trigger || (trigger.dataset && trigger.dataset.settingsBound === "1")) return;
        setMemoryOpen(!memoryOpen, trigger);
      });
    }
    el("settings-close")?.addEventListener("click", () => setMemoryOpen(false));
    // 主页设置弹窗里的「去调整」：广播一声就打开看山自己这张设置卡
    // 打开期间主内容框是隐藏的，多视角自动播放必须先停掉，别对着隐藏 DOM 继续切答主
    window.addEventListener("pointatlas:open-explore-settings", () => {
      cancelPerspectiveAutoplay();
      setMemoryOpen(true);
    });
    // 点设置以外的任何地方（画面、讲稿、操作岛…）就自动收回，面板不一直挂着
    if (document && typeof document.addEventListener === "function") {
      document.addEventListener("pointerdown", event => {
        const target = event.target;
        if (!target || typeof target.closest !== "function") return;
        // 原文小票同理：点别处就把它收回去
        const sourceBox = el("source-box");
        if (sourceBox && sourceBox.open && !target.closest("#source-box") && !target.closest("#source-receipt")) {
          setEvidenceOpen(false);
        }
        if (!memoryOpen) return;
        // 设置现在是全屏模态弹窗：点面板内部或设置入口不算「点外」，
        // 点遮罩空白、画面或其他区域统一关闭。
        if (target.closest("#memory-panel") || target.closest("#memory-toggle")
            || target.closest("#btn-settings") || target.closest("[data-settings-trigger]")) return;
        setMemoryOpen(false);
      }, true);
    }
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
    for (const option of ["environment", "user"]) {
      el("pref-camera-" + option)?.addEventListener("click", () => setCameraFacing(option));
    }
    el("memory-clear").addEventListener("click", async () => {
      memoryEpoch += 1;
      writeStoredMemory(null);
      clearAtlas();
      memoryWelcome = "";
      renderMemory({long_term: [], persona: {}});
      await syncMemoryToServer({reset: true});
      setWhisper("记忆已经清空啦，我们重新开始探险！", 2600);
    });

    // ── 决赛增强：知乎同款问题 + 多视角圆桌 + 整图好奇雷达 + 猜猜看 + 万象图鉴 + 知乎灵感 ──

    function renderZhihuQuestion(q, url) {
      const box = el("zhihu-question");
      if (!box) return;
      const text = String(q || "").trim();
      const href = String(url || "").trim();
      box.hidden = !text;
      box.replaceChildren();
      if (!text) return;
      // 文字包一层：整条在「刘看山」卡片里滚动播放，知字徽标留在原地；
      // 手里有真实问题链接时整条可点，点了跳到那个知乎问题页
      const label = "知乎同款好奇：" + text;
      const node = document.createElement(href ? "a" : "span");
      node.className = "zhihu-q-text";
      node.textContent = label;
      if (href) {
        node.href = href;
        node.target = "_blank";
        node.rel = "noopener noreferrer";
        node.setAttribute("aria-label", label + "（去知乎看这个问题）");
      }
      box.append(node);
    }

    // ── 知乎圆桌头像列：竖排圆形头像 + 自动依次播放每位答主 ──────────────────
    // 契约（DOM/CSS 线同一套）：容器 #perspective-avatars，每枚
    // <button class="perspective-avatar" data-id data-active data-pending data-lens data-kind>，
    // 内含 <span class="perspective-avatar-initial">首字</span>。底色由 CSS 按 lens/kind 区分，JS 不写内联颜色。
    let lastPerspectiveSig = "";
    let perspectiveCancelHooksBound = false;
    const perspectiveAuto = {
      running: false, gen: 0,
      pollId: 0, capId: 0, graceId: 0,
      seq: [], stamp: null, seenSpeech: false
    };
    const PERSPECTIVE_POLL_MS = 220;   // 声音开着时轮询朗读是否结束
    const PERSPECTIVE_LEAD_MS = 350;   // 新答案渲染后等正文/声音起来再计第一段
    const PERSPECTIVE_GRACE_MS = 260;  // 一段读完后稍等一拍再切下一位
    let perspectiveHintTimer = 0;
    let perspectiveSwipe = null;

    function perspectiveInitial(author) {
      const name = String(author || "").trim();
      return name ? Array.from(name)[0] : "知";
    }

    function perspectiveLabel(item) {
      const author = String(item.author || "答主").trim();
      const lens = String(item.lens_label || "行家拆解").trim();
      const title = String(item.title || "").trim();
      // 头像里只有首字：作者名 + 视角名必须保留在 title / aria-label 里
      return "@" + author + " · " + lens + (title ? "：" + title : "");
    }

    function perspectiveSignature(items) {
      // 点选时钟换代（新一轮答案）才重启序列；同一次答案里 switchPerspective 的重渲染签名不变
      const sel = responseSelection ? responseSelection.version + ":" + responseSelection.selection : "none";
      return sel + "|" + (Array.isArray(items) ? items.map(item => item.id).join(",") : "");
    }

    // 没开声音（或定制语音不可用）时按正文长度估阅读时长：与 narrate() 同一把尺子（约 165ms/字，最少 3.6s）
    function perspectiveReadMs(text) {
      const len = String(text || "").replace(/\s+/g, "").length;
      return Math.max(3600, Math.round(len * 165));
    }

    function clearPerspectiveAutoTimers() {
      cancelLater(perspectiveAuto.pollId);
      cancelLater(perspectiveAuto.capId);
      cancelLater(perspectiveAuto.graceId);
      perspectiveAuto.pollId = 0;
      perspectiveAuto.capId = 0;
      perspectiveAuto.graceId = 0;
    }

    // 任何用户主动操作 / 切换失败 / 新一轮答案都走这里：代际 +1，旧定时器回调全部作废
    function cancelPerspectiveAutoplay() {
      if (!perspectiveAuto.running && !perspectiveAuto.pollId && !perspectiveAuto.capId && !perspectiveAuto.graceId) return;
      perspectiveAuto.gen++;
      perspectiveAuto.running = false;
      perspectiveAuto.seq = [];
      perspectiveAuto.stamp = null;
      perspectiveAuto.seenSpeech = false;
      clearPerspectiveAutoTimers();
    }

    function finishPerspectiveAutoplay() {
      // 全部播过一遍后停在最后一位，不循环
      perspectiveAuto.running = false;
      perspectiveAuto.seq = [];
      perspectiveAuto.stamp = null;
      perspectiveAuto.seenSpeech = false;
      clearPerspectiveAutoTimers();
    }

    function perspectiveStampCurrent() {
      return !perspectiveAuto.stamp || clock.current(perspectiveAuto.stamp);
    }

    function startPerspectiveAutoplay(items) {
      const list = Array.isArray(items) ? items : [];
      clearPerspectiveAutoTimers();
      perspectiveAuto.gen++;
      perspectiveAuto.running = true;
      perspectiveAuto.seq = list.map(item => item.id);
      perspectiveAuto.stamp = clock.snapshot();
      perspectiveAuto.seenSpeech = false;
      const gen = perspectiveAuto.gen;
      perspectiveAuto.graceId = later(() => {
        if (gen !== perspectiveAuto.gen || !perspectiveAuto.running) return;
        armPerspectiveSegment(gen);
      }, PERSPECTIVE_LEAD_MS);
    }

    // 切换成功后（switchPerspective 里）重新等当前这一位讲完
    function armPerspectiveAutoplay() {
      if (!perspectiveAuto.running) return;
      if (!perspectiveStampCurrent()) { cancelPerspectiveAutoplay(); return; }
      perspectiveAuto.seenSpeech = false;
      armPerspectiveSegment(perspectiveAuto.gen);
    }

    function armPerspectiveSegment(gen) {
      if (gen !== perspectiveAuto.gen || !perspectiveAuto.running) return;
      if (!perspectiveStampCurrent()) { cancelPerspectiveAutoplay(); return; }
      const soundOn = speakEnabled && canUseCustomVoice;
      if (!soundOn) {
        // 没开声音：按正文长度估时，到点切下一位
        perspectiveAuto.graceId = later(() => advancePerspectiveAutoplay(gen), perspectiveReadMs(spokenReply()));
        return;
      }
      // 开着声音：等这一段朗读结束。remoteSpeech 先出现（语音开始）再消失（读完/失败收尾）；
      // 失败兜底的逐句高亮 narrating 也走完才算完。
      const poll = () => {
        if (gen !== perspectiveAuto.gen || !perspectiveAuto.running) return;
        if (!perspectiveStampCurrent()) { cancelPerspectiveAutoplay(); return; }
        if (remoteSpeech) perspectiveAuto.seenSpeech = true;
        const speechDone = (perspectiveAuto.seenSpeech || narrating) && !remoteSpeech && !narrating;
        if (speechDone) {
          cancelLater(perspectiveAuto.pollId);
          cancelLater(perspectiveAuto.capId);
          perspectiveAuto.pollId = 0;
          perspectiveAuto.capId = 0;
          perspectiveAuto.graceId = later(() => advancePerspectiveAutoplay(gen), PERSPECTIVE_GRACE_MS);
          return;
        }
        perspectiveAuto.pollId = later(poll, PERSPECTIVE_POLL_MS);
      };
      perspectiveAuto.pollId = later(poll, PERSPECTIVE_POLL_MS);
      // 硬上限兜底：onended 丢失 / 语音被拦截时也不能卡住序列
      const hardMs = perspectiveReadMs(spokenReply()) * 2.2 + 6000;
      perspectiveAuto.capId = later(() => {
        if (gen === perspectiveAuto.gen && perspectiveAuto.running) advancePerspectiveAutoplay(gen);
      }, hardMs);
    }

    function advancePerspectiveAutoplay(gen) {
      if (gen !== perspectiveAuto.gen || !perspectiveAuto.running) return;
      clearPerspectiveAutoTimers();
      if (!perspectiveStampCurrent()) { cancelPerspectiveAutoplay(); return; }
      const idx = activePerspectives.findIndex(item => item.active);
      const next = activePerspectives[idx + 1];
      if (!next) { finishPerspectiveAutoplay(); return; }
      // 复用现有切换：成功路径会 arm 下一段；失败 catch 里取消整条序列
      switchPerspective(next.id);
    }

    // 用户主动操作立刻取消：手动点头像在按钮 handler 里直接调；这里补绑其余几类。
    // 发追问 / 换图 / 换落点 / 停止 都会让 clock 换代（explore / chooseImage / stop 里 clock.point|image），
    // 由 perspectiveStampCurrent() 在每个定时器回调里兜底取消，这里再补即时监听。
    function installPerspectiveAutoCancels() {
      if (perspectiveCancelHooksBound) return;
      perspectiveCancelHooksBound = true;
      const on = (node, type, handler) => {
        if (node && typeof node.addEventListener === "function") node.addEventListener(type, handler);
      };
      on(el("question-form"), "submit", () => cancelPerspectiveAutoplay());
      on(el("upload"), "change", () => cancelPerspectiveAutoplay());
      on(el("camera"), "change", () => cancelPerspectiveAutoplay());
      on(el("surface"), "click", () => cancelPerspectiveAutoplay());
      on(el("stage"), "drop", () => cancelPerspectiveAutoplay());
      on(el("try-coffee"), "click", () => cancelPerspectiveAutoplay());
      on(el("try-ticket"), "click", () => cancelPerspectiveAutoplay());
      for (const trigger of settingsTriggers()) on(trigger, "click", () => cancelPerspectiveAutoplay());
      // 声音按钮的既有 handler 在 start() 里先注册，这里后注册：它先把 speakEnabled 翻转，
      // 我们读到翻转后的值——只有「关声音」才取消；「开声音」不打断，等待逻辑会自动改走语音结束检测。
      on(speechButton, "click", () => { if (!speakEnabled) cancelPerspectiveAutoplay(); });
      if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
        document.addEventListener("keydown", event => {
          const tag = String(event.target?.tagName || "").toLowerCase();
          if (tag === "input" || tag === "textarea" || event.target?.isContentEditable) return;
          // 焦点在画面上时方向键已经被 surface 的 handler 用掉了（微调键盘光标），别再顺手切答主
          if (event.defaultPrevented) return;
          if (activePerspectives.length < 2) return;
          const box = el("perspective-avatars");
          if (!box || box.hidden) return;
          if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
            event.preventDefault();
            cyclePerspective(-1);
          } else if (event.key === "ArrowRight" || event.key === "ArrowDown") {
            event.preventDefault();
            cyclePerspective(1);
          }
        });
      }
    }

    // ── 答主头像套图（插画型，默认）────────────────────────────────────────────
    // 顶层 /assets/expert-avatars/manifest.json 用 mode 字段切换：
    //   mode === "illustration" → 读 illustrated/manifest.json，按答主名稳定哈希在 default 套
    //                            的变体里选一张，按钮内放 <img> 铺满圆、隐藏首字 span，不叠字；
    //   顶层 manifest 缺失 / mode 非 illustration / 插画 manifest 缺失或非法 / 单张 img 失败
    //                            → 一律回退现有首字纯色圆（data-lens 底色），不报错、不弄没头像列。
    // 两个 manifest 都异步、各只请求一次；同一轮多次渲染 / 切换重渲染复用同一 promise，不重复请求。
    let expertModeManifest = null;
    let expertModePromise = null;
    let expertIllustratedManifest = null;
    let expertIllustratedPromise = null;

    // 同一答主名在任意轮次 / 重渲染都稳定选到同一变体（FNV-1a 32bit，纯函数、无随机）
    function perspectiveHashIndex(text, mod) {
      const s = String(text || "");
      let h = 2166136261 >>> 0;
      for (let i = 0; i < s.length; i++) {
        h ^= s.charCodeAt(i);
        h = Math.imul(h, 16777619);
      }
      return mod > 0 ? (h >>> 0) % mod : 0;
    }

    function expertAvatarActiveSet(manifest) {
      if (!manifest || !Array.isArray(manifest.sets) || !manifest.sets.length) return null;
      let set = manifest.sets.find(item => item && item.id === manifest.default);
      if (!set) set = manifest.sets[0];
      if (!set || !Array.isArray(set.variants) || !set.variants.length) return null;
      return set;
    }

    // 插画变体 img 是相对 illustrated/ 目录的路径；绝对地址（http/根路径/data:）原样使用
    function expertIllustratedSrc(img) {
      const value = String(img || "").trim();
      if (!value) return "";
      if (/^(https?:)?\/\//i.test(value) || value.charAt(0) === "/" || value.startsWith("data:")) return value;
      return "/assets/expert-avatars/illustrated/" + value.replace(/^\.\//, "");
    }

    // 按 data-id 从当前答主列表反查作者名（不往 DOM 写 data-* 契约外属性）；查不到再退回 id
    function perspectiveAuthorFor(btn) {
      const id = btn && btn.getAttribute ? btn.getAttribute("data-id") : "";
      const item = (Array.isArray(activePerspectives) ? activePerspectives : [])
        .find(row => row && String(row.id) === String(id));
      return String((item && (item.author || item.id)) || id || "");
    }

    function expertAvatarImgs(btn) {
      return typeof btn.querySelectorAll === "function"
        ? Array.from(btn.querySelectorAll("img.perspective-avatar-img"))
        : [];
    }

    // 把某枚按钮恢复成首字纯色圆：移除插画 img、重新显示首字 span
    function resetPerspectiveAvatarToInitial(btn) {
      if (!btn) return;
      for (const img of expertAvatarImgs(btn)) {
        if (img.parentNode) img.parentNode.removeChild(img);
      }
      const initial = btn.querySelector(".perspective-avatar-initial");
      if (initial) {
        initial.hidden = false;
        initial.style.display = "";
      }
    }

    // 给当前头像列应用插画；逐枚处理，单张失败只回退该枚，不影响其它头像
    function applyIllustratedAvatars(box) {
      const set = expertAvatarActiveSet(expertIllustratedManifest);
      if (!set || !box || typeof box.querySelectorAll !== "function") return false;
      const variants = set.variants;
      const buttons = box.querySelectorAll("button.perspective-avatar");
      for (const btn of buttons) {
        const author = perspectiveAuthorFor(btn);
        const variant = variants[perspectiveHashIndex(author, variants.length)];
        const src = variant && variant.img ? expertIllustratedSrc(variant.img) : "";
        if (!src) { resetPerspectiveAvatarToInitial(btn); continue; }
        const existing = expertAvatarImgs(btn)[0];
        if (existing && existing.getAttribute("src") === src) continue;
        if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
        const img = document.createElement("img");
        img.className = "perspective-avatar-img";
        img.alt = "";
        img.draggable = false;
        // 容器/按钮尺寸由 CSS 线固定为 32px；这里内联保证插画 cover 铺满圆，不改 CSS 选择器与尺寸
        img.style.position = "absolute";
        img.style.inset = "0";
        img.style.width = "100%";
        img.style.height = "100%";
        img.style.objectFit = "cover";
        img.style.borderRadius = "50%";
        img.style.display = "block";
        // 图片加载失败：这一枚回退首字圆（onerror 不重试，避免循环）
        img.addEventListener("error", () => resetPerspectiveAvatarToInitial(btn));
        img.src = src;
        const initial = btn.querySelector(".perspective-avatar-initial");
        if (initial) {
          initial.hidden = true;
          initial.style.display = "none";
        }
        btn.append(img);
      }
      return true;
    }

    function loadExpertModeManifest() {
      if (expertModePromise) return expertModePromise;
      if (typeof fetch !== "function") return Promise.resolve(null);
      try {
        expertModePromise = fetch("/assets/expert-avatars/manifest.json", {cache: "no-store"})
          .then(res => {
            if (!res || !res.ok) throw new Error("expert avatar mode manifest unavailable");
            return res.json();
          })
          .then(data => { expertModeManifest = data || null; return expertModeManifest; })
          .catch(() => { expertModeManifest = null; return null; });
      } catch {
        // 某些测试沙箱的 fetch 桩可能同步抛错：按「无 manifest」静默回退，绝不冒泡
        expertModePromise = Promise.resolve(null);
        expertModeManifest = null;
      }
      return expertModePromise;
    }

    function loadExpertIllustratedManifest() {
      if (expertIllustratedPromise) return expertIllustratedPromise;
      if (typeof fetch !== "function") return Promise.resolve(null);
      try {
        expertIllustratedPromise = fetch("/assets/expert-avatars/illustrated/manifest.json", {cache: "no-store"})
          .then(res => {
            if (!res || !res.ok) throw new Error("illustrated avatar manifest unavailable");
            return res.json();
          })
          .then(data => {
            expertIllustratedManifest = expertAvatarActiveSet(data) ? data : null;
            return expertIllustratedManifest;
          })
          .catch(() => { expertIllustratedManifest = null; return null; });
      } catch {
        expertIllustratedPromise = Promise.resolve(null);
        expertIllustratedManifest = null;
      }
      return expertIllustratedPromise;
    }

    // 非阻塞入口：首帧纯色圆已由 renderPerspectives 同步建好；manifest 到了再异步切插画
    function ensureExpertAvatars(box) {
      if (!box) return;
      if (expertModeManifest && expertModeManifest.mode === "illustration" && expertIllustratedManifest) {
        applyIllustratedAvatars(box);
        return;
      }
      loadExpertModeManifest().then(modeManifest => {
        if (!modeManifest || modeManifest.mode !== "illustration") return; // 非插画模式：保持首字纯色圆
        return loadExpertIllustratedManifest().then(() => applyIllustratedAvatars(box));
      }).catch(() => { /* 任何失败都静默回退纯色圆 */ });
    }

    // ── 2026-12-14 标题条第一行：当前答主蓝色名字链接（与头像列 data-active 同源）────────────
    // 当前高亮答主：只认 active=true 的那枚（与头像金环同一来源）；没有高亮就不显示名字。
    function activePerspectiveItem() {
      const list = Array.isArray(activePerspectives) ? activePerspectives : [];
      return list.find(item => item && item.active) || null;
    }

    function perspectiveActiveIndex() {
      return Array.isArray(activePerspectives) ? activePerspectives.findIndex(item => item && item.active) : -1;
    }

    function dismissPerspectiveHint() {
      cancelLater(perspectiveHintTimer);
      perspectiveHintTimer = 0;
      const box = el("perspective-avatars");
      const hint = box?.querySelector?.(".perspective-first-hint");
      if (hint?.remove) hint.remove();
      else if (hint) hint.hidden = true;
    }

    function maybeShowPerspectiveHint(box) {
      if (!box || box.querySelector?.(".perspective-first-hint")) return;
      try {
        if (window.localStorage?.getItem(PERSPECTIVE_HINT_KEY) === "1") return;
        window.localStorage?.setItem(PERSPECTIVE_HINT_KEY, "1");
      } catch {}
      const hint = document.createElement("div");
      hint.className = "perspective-first-hint";
      hint.setAttribute("role", "note");
      hint.textContent = "点头像或左右箭头，换一位答主";
      box.append(hint);
      cancelLater(perspectiveHintTimer);
      perspectiveHintTimer = later(dismissPerspectiveHint, 5200);
    }

    function cyclePerspective(delta) {
      const list = Array.isArray(activePerspectives) ? activePerspectives : [];
      if (list.length < 2 || perspectiveRequest || busy) return;
      const current = perspectiveActiveIndex();
      const index = current < 0 ? 0 : current;
      const next = list[(index + delta + list.length) % list.length];
      cancelPerspectiveAutoplay();
      dismissPerspectiveHint();
      if (next && !next.active) switchPerspective(next.id);
    }

    function bindPerspectiveSwipe() {
      if (typeof document === "undefined" || typeof document.querySelector !== "function") return;
      const card = document.querySelector(".sheet-card");
      if (!card || card.dataset?.perspSwipeBound === "1") return;
      if (card.dataset) card.dataset.perspSwipeBound = "1";
      card.addEventListener("pointerdown", event => {
        if (event.target?.closest?.("button,a,input,textarea,select")) return;
        perspectiveSwipe = {x: event.clientX, y: event.clientY, id: event.pointerId};
      });
      card.addEventListener("pointerup", event => {
        const start = perspectiveSwipe;
        perspectiveSwipe = null;
        if (!start || (start.id !== undefined && event.pointerId !== start.id)) return;
        const dx = event.clientX - start.x;
        const dy = event.clientY - start.y;
        if (Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.25) {
          cyclePerspective(dx < 0 ? 1 : -1);
        }
      });
      card.addEventListener("pointercancel", () => { perspectiveSwipe = null; });
    }

    // 名字链接目标：后端目前只下发 author + 文章 url（无 author_url），用知乎用户搜索兜底；
    // 以后若 perspective 带 author_url（知乎主页），优先用它，仍走 safeSourceUrl 白名单校验。
    function perspectiveAuthorHomeUrl(item) {
      if (!item) return "";
      if (item.author_url) {
        const safe = safeSourceUrl(item.author_url);
        if (safe) return safe;
      }
      const author = String(item.author || "").trim();
      return author ? "https://www.zhihu.com/search?type=people&q=" + encodeURIComponent(author) : "";
    }

    // 名字后的小外链图标（14–16px，currentColor 跟随蓝字）。
    function buildPerspectiveAuthorIcon() {
      const icon = document.createElement("span");
      icon.className = "perspective-author-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>';
      return icon;
    }

    // 同步第一行名字标签：非空 author 才显示（蓝字 + 名字 + 图标 + 新标签主页链接）；
    // 空 author 整枚隐藏、清空、不可点。切答主 / 自动播放的每次 renderPerspectives 都会刷新。
    function syncPerspectiveAuthorLabel() {
      const label = el("perspective-author-label");
      const meta = el("perspective-switch-meta");
      if (meta) {
        const list = Array.isArray(activePerspectives) ? activePerspectives : [];
        const idx = perspectiveActiveIndex();
        if (list.length >= 2 && idx >= 0) {
          meta.hidden = false;
          meta.textContent = `观点 ${idx + 1} / ${list.length}`;
        } else {
          meta.hidden = true;
          meta.textContent = "";
        }
      }
      if (!label || typeof label.setAttribute !== "function") return;
      const item = activePerspectiveItem();
      const author = item && item.author ? String(item.author).trim() : "";
      if (!author) {
        if (typeof label.replaceChildren === "function") label.replaceChildren();
        else label.textContent = "";
        label.removeAttribute("href");
        label.removeAttribute("target");
        label.removeAttribute("rel");
        label.hidden = true;
        return;
      }
      label.hidden = false;
      label.setAttribute("href", perspectiveAuthorHomeUrl(item));
      label.setAttribute("target", "_blank");
      label.setAttribute("rel", "noopener noreferrer");
      if (typeof label.replaceChildren === "function") label.replaceChildren();
      else label.textContent = "";
      const name = document.createElement("span");
      name.className = "perspective-author-name";
      name.textContent = author;
      label.append(name);
      label.append(buildPerspectiveAuthorIcon());
    }

    function buildPerspectiveNav(direction) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "perspective-nav " + (direction < 0 ? "is-prev" : "is-next");
      button.setAttribute("aria-label", direction < 0 ? "上一个观点" : "下一个观点");
      button.title = direction < 0 ? "上一个观点" : "下一个观点";
      button.innerHTML = direction < 0
        ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 6-6 6 6 6"/></svg>'
        : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10 6 6 6-6 6"/></svg>';
      button.addEventListener("click", () => cyclePerspective(direction));
      return button;
    }

    function renderPerspectives(items) {
      activePerspectives = Array.isArray(items) ? items : [];
      // 2026-12-14 第一行答主名标签：放在 <2 位早返回之前，保证任何时序都与 data-active 同步。
      syncPerspectiveAuthorLabel();
      // 底部来源行（已收拢时）跟着当前答主重画：名字与原文链接都要换。
      refreshChainSummaryRow();
      const wrap = el("perspectives-wrap");
      // 契约容器 #perspective-avatars（DOM/CSS 线落地后由 HTML 提供）；
      // 落地前的过渡期：在旧 #perspectives-wrap 里补一个同 id 容器，JS 可独立验证。
      let box = el("perspective-avatars");
      if (!box && wrap) {
        box = document.createElement("div");
        box.id = "perspective-avatars";
        wrap.append(box);
      }
      if (!box) return;
      // 旧标题 / 旧文字卡容器在过渡期一并藏掉（HTML 落地后这些节点本就不存在）
      if (wrap) {
        const head = wrap.querySelector(".perspectives-head");
        if (head) head.hidden = true;
        const oldList = el("perspectives-list");
        if (oldList) oldList.hidden = true;
      }
      box.replaceChildren();
      const sig = perspectiveSignature(activePerspectives);
      // 只有「新一轮答案」（点选时钟换代且不在切换中）才启动自动播放；
      // switchPerspective 自己的 pending / 成功 / 收尾重渲染签名不变，不会重启序列。
      const isNewAnswer = !perspectiveRequest && sig !== lastPerspectiveSig;
      lastPerspectiveSig = sig;
      if (activePerspectives.length < 2) {
        if (wrap) wrap.hidden = true;
        box.hidden = true;
        if (isNewAnswer) cancelPerspectiveAutoplay();
        return;
      }
      if (wrap) wrap.hidden = false;
      box.hidden = false;
      installPerspectiveAutoCancels();
      box.append(buildPerspectiveNav(-1));
      for (const item of activePerspectives) {
        const avatar = document.createElement("button");
        avatar.type = "button";
        avatar.className = "perspective-avatar";
        avatar.setAttribute("data-id", String(item.id || ""));
        avatar.setAttribute("data-lens", item.lens || "principle");
        avatar.setAttribute("data-kind", item.kind || "science");
        avatar.setAttribute("data-active", String(!!item.active));
        avatar.setAttribute("data-pending", String(!!pendingPerspectiveId && item.id === pendingPerspectiveId));
        avatar.disabled = !!perspectiveRequest;
        const initial = document.createElement("span");
        initial.className = "perspective-avatar-initial";
        initial.textContent = perspectiveInitial(item.author);
        avatar.append(initial);
        const label = perspectiveLabel(item);
        avatar.title = label;
        avatar.setAttribute("aria-label", label);
        avatar.addEventListener("click", () => {
          // 手动点头像：立刻取消自动播放，再走原有切换（当前位不重复切）
          cancelPerspectiveAutoplay();
          if (!item.active && !perspectiveRequest) switchPerspective(item.id);
        });
        box.append(avatar);
      }
      box.append(buildPerspectiveNav(1));
      bindPerspectiveSwipe();
      if (isNewAnswer) maybeShowPerspectiveHint(box);
      if (isNewAnswer) startPerspectiveAutoplay(activePerspectives);
      // 套图异步接线：首帧先保持首字纯色圆，manifest 到了再切插画；失败静默回退（不阻塞、不报错）
      ensureExpertAvatars(box);
    }

    async function switchPerspective(perspectiveId) {
      if (!responseSelection || perspectiveRequest || busy) return;
      const stamp = clock.snapshot();
      perspectiveRequest = stamp;
      pendingPerspectiveId = perspectiveId;
      renderPerspectives(activePerspectives);
      setWhisper("换一位知乎答主讲给你听…", 8000);
      silence();
      try {
        const token = await sessionToken();
        if (!clock.current(stamp)) return;
        const data = await post("/perspective", {
          body: {version: responseSelection.version, selection: responseSelection.selection, perspective_id: perspectiveId},
          token
        }, 20000);
        if (!clock.current(stamp)) return;
        const displayBody = cleanDisplayText(data.text || "", data);
        responseText = displayBody;
        responseVisualNote = "";
        const modeLabel = data.mode === "story" ? "知乎 · 亲历故事" : "知乎 · 知识发现";
        showNote(modeLabel, discoveryTitle(data, data.detail || currentLabel || "这个细节"), displayBody);
        const source = showSources(data);
        lastSourceAuthor = source?.author || "";
        lastExploreMode = data.mode || "science";
        showGuide(data.guide);
        const turn = conversation.at(-1);
        if (turn && turn.detail === currentLabel) {
          turn.text = responseText;
          turn.author = lastSourceAuthor;
          turn.speaker = "看山";
          turn.mixed = false;
          renderConversation();
        }
        renderResponseOptions(data, data.detail || currentLabel || "这个细节");
        if (responseText.trim()) buildReply(responseText);
        // 换一位答主：让讲稿重新走一次入场动画，避免整段文字硬切
        const replyEl = el("reply");
        if (replyEl && replyEl.classList) {
          replyEl.classList.remove("is-swap-in");
          void replyEl.offsetWidth;
          replyEl.classList.add("is-swap-in");
        }
        renderPerspectives(Array.isArray(data.perspectives) ? data.perspectives : activePerspectives);
        resetQuiz();
        if (source) addQuizButton();
        rememberNote(data, source);
        recordAtlasEntry(data.detail || currentLabel, source, false);
        setMood(data.mode === "story" ? "story" : "science");
        triggerHop();
        play3d("happy");
        setWhisper(source?.author ? ("现在由 @" + source.author + " 的视角接着讲～") : "换了个新视角！", 2600);
        // 旧代码这里调用了不存在的 speak()：开声音时会抛 ReferenceError 并误弹失败 toast。
        // 与主答案路径（present 末尾）一致，走 read(spokenReply())；随后挂自动播放的「等这一段读完」。
        if (speakEnabled && responseText) read(spokenReply());
        armPerspectiveAutoplay();
      } catch (error) {
        if (clock.current(stamp)) {
          // 切换失败：toast 提示的同时取消自动播放，别在失败后继续自动切下一位
          cancelPerspectiveAutoplay();
          // 把服务端真正的理由说出来（409 这一轮已经更新 / 404 没这个视角 / 422 这位答主没有可读依据），
          // 免得一律弹「再点一次」——点了还是同样的失败
          const reason = error && error.status && typeof error.message === "string" ? error.message.trim() : "";
          toast(reason || "这个视角暂时没能切过去，可以再点一次。");
        }
      } finally {
        if (perspectiveRequest === stamp) {
          perspectiveRequest = null;
          pendingPerspectiveId = "";
          if (clock.current(stamp)) renderPerspectives(activePerspectives);
        }
      }
    }

    function clearHotspots() {
      photoHotspots = [];
      visitedHotspots = new Set();
      hotspotRequest = null;
      showScan(false);
      const box = el("photo-hotspots");
      if (box) { box.replaceChildren(); box.hidden = true; }
      updateRadarLabel();
      if (marquee) marquee.sync();
    }

    function syncRadarQuickBtn() {
      const quick = el("radar-quick-btn");
      if (!quick) return;
      const preTap = islandState === "intro" || islandState === "idle";
      quick.hidden = !!inspiration || !(ready && !isLive() && !zoomed && preTap);
      quick.disabled = !!hotspotRequest || busy;
      quick.setAttribute("data-loading", String(!!hotspotRequest));
      quick.setAttribute("data-active", String(photoHotspots.length > 0));
    }

    function updateRadarLabel() {
      const text = hotspotRequest
        ? "雷达扫描中…"
        : photoHotspots.length
          ? "宝藏图谱 " + visitedHotspots.size + "/" + photoHotspots.length
          : "找宝藏点";
      // 跑马灯里还有一份克隆，这一份的文案要一起跟上；前置快捷浮标同步更新
      for (const label of document.querySelectorAll(".nudge-track .radar-label")) {
        label.textContent = homeClient && !hotspotRequest ? "找宝藏点" : text;
      }
      const quickLabel = el("radar-quick-label");
      if (quickLabel) quickLabel.textContent = text;
    }

    function renderHotspots() {
      const box = el("photo-hotspots");
      if (!box) return;
      box.replaceChildren();
      box.hidden = !photoHotspots.length;
      updateRadarLabel();
      for (const spot of photoHotspots) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "hotspot-pin";
        btn.style.left = (spot.x * 100) + "%";
        btn.style.top = (spot.y * 100) + "%";
        btn.setAttribute("data-visited", String(visitedHotspots.has(spot.id)));
        btn.setAttribute("title", spot.teaser || spot.label);
        const dot = document.createElement("span");
        dot.className = "hotspot-dot";
        dot.append(document.createElement("i"));
        const tag = document.createElement("span");
        tag.className = "hotspot-tag";
        tag.textContent = spot.label;
        btn.append(dot, tag);
        btn.addEventListener("click", event => {
          if (event && typeof event.stopPropagation === "function") event.stopPropagation();
          visitedHotspots.add(spot.id);
          renderHotspots();
          chatUserAction("point", spot.label || spot.teaser || "这里");
          explore({x: spot.x, y: spot.y}, "", {hotspotId: spot.id});
        });
        box.append(btn);
      }
      if (marquee) marquee.sync();      // 宝藏图谱的每个点也套一圈跑马灯（和点选共用同一套效果）
    }

    // 雷达扫描的那道光带：铺在 #photo 上（layoutFrame 已把 #photo 摆成图片实际显示区域），扫完淡出
    let scanHideTimer = 0;
    function showScan(on) {
      const box = el("photo-scan");
      if (!box) return;
      cancelLater(scanHideTimer);
      if (!on) {
        box.setAttribute("data-on", "false");
        scanHideTimer = later(() => { if (!hotspotRequest) box.hidden = true; }, 220);
        return;
      }
      box.hidden = false;
      box.setAttribute("data-on", "true");
    }

    async function scanHotspots() {
      if (restricted && !isExample()) return;
      if (inspiration || !ready || isLive() || hotspotRequest) return;
      if (photoHotspots.length) {
        const box = el("photo-hotspots");
        if (box) box.hidden = !box.hidden;
        return;
      }
      const stamp = clock.snapshot();
      const priorMood = currentMood;
      hotspotRequest = stamp;
      ensureMarquee();   // 雷达扫描要靠它标热点
      updateRadarLabel();
      actions();
      showScan(true);
      setMood("scanning");
      setWhisper("看山帮你扫描整张图的宝藏点～", 2400);
      try {
        const token = await sessionToken();
        if (!clock.current(stamp)) return;
        const data = await post("/hotspots", {body: {version: stamp.version}, token});
        if (!clock.current(stamp)) return;
        photoHotspots = Array.isArray(data.hotspots) ? data.hotspots : [];
        if (photoHotspots.length) {
          renderHotspots();
          triggerHop();
          play3d("happy");
          setWhisper("找到 " + photoHotspots.length + " 处好奇宝藏点，点光点看看！", 3200);
        } else {
          toast("这张图可以直接点你好奇的地方哦。");
        }
      } catch {
        if (clock.current(stamp)) toast("雷达暂时没扫出热点，直接点画面任意位置就行。");
      } finally {
        // A new photo may already have its own scan. Only the owner can stop it.
        if (hotspotRequest === stamp) {
          hotspotRequest = null;
          showScan(false);
          if (currentMood === "scanning") setMood(priorMood === "scanning" ? "ready" : priorMood);
          updateRadarLabel();
          actions();
        }
      }
    }
    el("radar-btn")?.addEventListener("click", scanHotspots);
    el("radar-quick-btn")?.addEventListener("click", scanHotspots);

    const quizPrompt = homeClient ? "考考我" : "考考我 · 猜猜看";
    const quizCollapse = homeClient ? "收起题目" : "收起猜猜看";
    function resetQuiz() {
      const qTrig = el("quiz-trigger");
      if (qTrig) { qTrig.hidden = true; qTrig.disabled = false; qTrig.textContent = quizPrompt; }
      const qCard = el("quiz-card");
      if (qCard) { qCard.replaceChildren(); qCard.hidden = true; }
      activeQuiz = null;
      quizRequest = null;
    }

    function addQuizButton() {
      const qTrig = el("quiz-trigger");
      const askTrig = el("ask-zhihu-trigger");
      if (qTrig) { qTrig.hidden = false; qTrig.disabled = false; qTrig.textContent = quizPrompt; }
      if (askTrig) { askTrig.hidden = isExample(); askTrig.textContent = "去知乎发问"; askTrig.setAttribute("data-highlight", "false"); }
    }
    function showZhihuAskOnly() {
      if (isExample() || call.getAttribute("data-user-mode") !== "parent") return;
      const qTrig = el("quiz-trigger");
      const askTrig = el("ask-zhihu-trigger");
      if (qTrig) qTrig.hidden = true;
      if (askTrig) { askTrig.hidden = false; askTrig.textContent = "带去知乎提问"; askTrig.setAttribute("data-highlight", "true"); }
    }
    el("quiz-trigger")?.addEventListener("click", () => openQuiz(el("quiz-trigger")));
    el("ask-zhihu-trigger")?.addEventListener("click", () => openZhihuAskCard());

    // 保留核心操作，放不下时可横向滚动。
    function pickRestTag() {
      const box = el("options");
      if (!box) return;
      const items = Array.from(box.children || []);
      let plainShown = 0;
      for (const node of items) {
        const isDrill = String(node.className || "").includes("drill");
        if (isDrill) {
          node.hidden = false;
        } else {
          plainShown += 1;
          node.hidden = plainShown > 2;
        }
      }
    }

    // 跑马灯（刘看山卡下面那条选项、发现轨迹那条）：真按钮后面接一组克隆，轨道平移一半宽度正好接回起点；
    // 克隆不带 id、点了转给对应的真按钮，所以滚动中点到的任何一个都照常生效。
    let tickerSyncing = false;
    // 量宽：known=false 表示此刻容器没有布局盒（.dock-above 还 display:none、岛没展开、
    // 主页 .explore-root 作用域样式刚注入尚未布局、或内容还没排出来）。这种时候不能武断按「放不下」
    // 处理——否则放得下的行也会被接一份克隆、data-fit=false 开始滚，偶现同一颗标签（如「找宝藏点」）两份。
    function tickerMeasure(view, set) {
      const width = view.clientWidth || 0;
      const content = set.scrollWidth || 0;
      if (width <= 0 || content <= 0) return {known: false, width, content};
      return {known: true, width, content, fits: content <= width};
    }
    // 量不到时安排「下一帧再量」兜底：主路径是 ResizeObserver（容器从 display:none 恢复时会触发），
    // 这里覆盖 RO 缺失 / 不触发的环境。每个 view 只保留一条待执行重试，最多约 12 帧，避免隐藏时无限空转；
    // 之后的显形 / 增删仍由 ResizeObserver 与 MutationObserver 负责补量。
    function tickerRetry(view, track, set, fit) {
      const token = view.__tickerRetry || (view.__tickerRetry = {timer: 0, tries: 0});
      if (token.timer) return;
      token.tries += 1;
      if (token.tries > 12) return;
      token.timer = requestFrame(() => {
        token.timer = 0;
        if (tickerSyncing) { tickerRetry(view, track, set, fit); return; }
        if (tickerMeasure(view, set).known) {
          token.tries = 0;
          syncTicker(view, track, set, fit);
        } else {
          tickerRetry(view, track, set, fit);
        }
      });
    }
    function syncTicker(view, track, set, fit) {
      if (!view || !track || !set) return;
      tickerSyncing = true;
      try {
        // 每次先清掉旧克隆：同一轨道至多保留一份克隆，杜绝叠加出两份「找宝藏点」
        for (const ghost of track.querySelectorAll('[data-ghost="true"]')) ghost.remove();
        const originals = [...set.querySelectorAll("button")];
        const shown = [...set.children].filter(node => !node.closest("[hidden]") && node.textContent.trim());
        view.classList.toggle("is-empty", !shown.length);
        if (!shown.length) {
          // 没有可见项：撤掉上一轮的 data-fit，别让旧的 true/false 残留到下一次显示
          view.removeAttribute("data-fit");
          return;
        }
        // 铺得下就不滚：这一行放得下全部真按钮时不接克隆、不滚动、左端不淡出；
        // 量不到宽度时不写死 true/false、也不接克隆，等 RO / 下一帧补量（见 tickerRetry）。
        if (fit) {
          const m = tickerMeasure(view, set);
          if (!m.known) {
            view.removeAttribute("data-fit");
            tickerRetry(view, track, set, fit);
            return;
          }
          view.setAttribute("data-fit", m.fits ? "true" : "false");
          if (m.fits) return;
        }
        // 可操作的题目和追问由用户横向滚动，不随轨道移动或生成重复按钮。
        if (view.classList.contains("nudge-side")) return;
        // 单个足迹永远用原按钮，避免短轨道上出现两个相同的地点。
        if (view === el("trail-list") && originals.length === 1) {
          view.setAttribute("data-fit", "true");
          return;
        }
        const ghost = set.cloneNode(true);
        ghost.dataset.ghost = "true";
        ghost.setAttribute("aria-hidden", "true");
        [...ghost.querySelectorAll("button")].forEach((button, i) => {
          button.removeAttribute("id");
          button.tabIndex = -1;
          button.addEventListener("click", () => originals[i]?.click());
        });
        ghost.querySelectorAll("[id]").forEach(node => node.removeAttribute("id"));
        track.append(ghost);
        // 克隆出来的那一份要和真按钮同一拍呼吸：不然跑马灯里两份光环一明一暗
        [...ghost.querySelectorAll("button")].forEach((button, i) => {
          const from = originals[i]?.getAnimations?.().find(anim => anim.animationName === "nudge-spark");
          const to = button.getAnimations?.().find(anim => anim.animationName === "nudge-spark");
          if (from && to && from.currentTime != null) to.currentTime = from.currentTime;
        });
      } finally {
        tickerSyncing = false;
      }
    }
    function watchTicker(view, track, set, fit) {
      if (!view || !track || !set) return;
      syncTicker(view, track, set, fit);
      new MutationObserver(records => {
        if (tickerSyncing) return;
        // 只认真按钮上的变化；克隆和轨道是我们自己增删的，不算
        const live = records.some(record => {
          const node = record.target.nodeType === 1 ? record.target : record.target.parentElement;
          if (!node || node === track) return false;
          return !node.closest('[data-ghost="true"]');
        });
        if (live) syncTicker(view, track, set, fit);
      }).observe(view, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "disabled", "data-active"]});
      // 放得下 / 放不下会随宽度变（岛收起展开、屏幕转方向、右侧轨迹芯片增减）：
      // 同时盯容器 view（可用宽度）和真集合 set（内容宽度），签名变了才重量，免得动画被反复重置。
      if (fit && typeof ResizeObserver === "function") {
        let lastSig = "";
        const remeasure = () => {
          const sig = view.clientWidth + "x" + set.scrollWidth;
          if (sig === lastSig) return;
          lastSig = sig;
          syncTicker(view, track, set, fit);
        };
        const ro = new ResizeObserver(remeasure);
        ro.observe(view);
        ro.observe(set);
      }
    }
    (function watchTickers() {
      const nudge = document.querySelector(".nudge-side");
      // 第三个参数 fit=true：这一行放得下就静态平铺，不接克隆、不滚动。
      // 原来没传，标签一多就克隆一份滚起来——「找宝藏点」因此在同一行里出现两次，最左边那颗还被裁掉半截。
      watchTicker(nudge, nudge?.querySelector(".nudge-track"), nudge?.querySelector(".nudge-set:not([data-ghost='true'])"), true);
      const trail = el("trail-list");
      watchTicker(trail, el("trail-track"), el("trail-set"), true);
      watchTicker(el("source-view"), el("source-track"), el("source-set"), true);
    })();

    async function openQuiz(triggerBtn) {
      if (!responseSelection || quizRequest || perspectiveRequest) return;
      cancelPerspectiveAutoplay();
      const card = el("quiz-card");
      if (!card) return;
      if (activeQuiz) {
        card.hidden = !card.hidden;
        if (triggerBtn) triggerBtn.textContent = card.hidden ? quizPrompt : quizCollapse;
        if (!card.hidden) card.scrollIntoView?.({block: "nearest", behavior: "smooth"});
        return;
      }
      const stamp = clock.snapshot();
      quizRequest = stamp;
      const current = () => quizRequest === stamp && clock.current(stamp);
      if (triggerBtn) { triggerBtn.disabled = true; triggerBtn.textContent = "出题中…"; }
      try {
        const token = await sessionToken();
        if (!current()) return;
        const data = await post("/quiz", {
          body: {version: responseSelection.version, selection: responseSelection.selection},
          token
        }, 20000);
        if (!current()) return;
        if (!data || !data.available) {
          toast("暂时没有合适的题目，换个角度再试试吧。");
          if (triggerBtn) triggerBtn.hidden = true;
          return;
        }
        activeQuiz = data;
        renderQuiz(data);
        if (triggerBtn) { triggerBtn.disabled = false; triggerBtn.textContent = quizCollapse; }
        // 先让下方的按钮完成换行，再按剩余可见高度定位题目。
        card.scrollIntoView?.({block: "nearest", behavior: "smooth"});
      } catch {
        if (current()) {
          toast("小挑战暂时没加载出来，可以再试一次。");
          if (triggerBtn) { triggerBtn.disabled = false; triggerBtn.textContent = quizPrompt; }
        }
      } finally {
        if (quizRequest === stamp) quizRequest = null;
      }
    }

    function renderQuiz(quiz) {
      const card = el("quiz-card");
      if (!card) return;
      card.replaceChildren();
      card.hidden = false;
      const head = document.createElement("div");
      head.className = "quiz-head";
      const badge = document.createElement("span");
      badge.className = "quiz-badge";
      badge.textContent = "知乎冷知识猜猜看";
      head.append(badge);
      const qEl = document.createElement("p");
      qEl.className = "quiz-q";
      qEl.textContent = quiz.question;
      const optsBox = document.createElement("div");
      optsBox.className = "quiz-opts";
      const resultBox = document.createElement("p");
      resultBox.className = "quiz-result";
      resultBox.hidden = true;
      const letters = ["A", "B", "C"];
      const optButtons = [];
      quiz.options.forEach((optText, idx) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "quiz-opt";
        const key = document.createElement("span");
        key.className = "quiz-opt-key";
        key.textContent = letters[idx] || String(idx + 1);
        b.append(key, optText);
        b.addEventListener("click", () => {
          if (activeQuiz !== quiz || perspectiveRequest || b.disabled) return;
          const correct = idx === quiz.answer_index;
          optButtons.forEach((btn, i) => {
            btn.disabled = true;
            if (i === quiz.answer_index) btn.setAttribute("data-state", "correct");
            else if (i === idx && !correct) btn.setAttribute("data-state", "wrong");
          });
          resultBox.replaceChildren();
          const lead = document.createElement("strong");
          lead.textContent = correct ? "答对啦！ " : "差一点点！ ";
          const credit = isExample() ? "（示例留存资料 · " : "（来自知乎答主 @";
          resultBox.append(lead, quiz.explanation + (quiz.source_author ? credit + quiz.source_author + "）" : ""));
          resultBox.hidden = false;
          if (homeClient) resultBox.scrollIntoView?.({block: "nearest", behavior: "smooth"});
          if (correct) {
            triggerHop();
            play3d("happy");
            cancelLater(celebrateTimer);
            celebrateTimer = later(() => {
              celebrateTimer = 0;
              play3d("celebrate");
            }, 700);
            if (isExample() && exampleEntry) exampleEntry.quizPassed = true;
            setWhisper(isExample() ? "答对啦！可以翻开示例手记看看。" : "太厉害了！通关印章已收进万象图鉴～", 3200);
            recordAtlasEntry(currentLabel, {author: quiz.source_author, title: quiz.source_title, url: quiz.source_url}, true);
          } else {
            play3d("encourage");
            setWhisper("记住这个有趣冷知识啦，继续去发现下一处吧～", 2800);
          }
        });
        optButtons.push(b);
        optsBox.append(b);
      });
      card.append(head, qEl, optsBox, resultBox);
    }

    // 图鉴上限：原先读写都截到 24 枚，而主页（/home）的印章库按内容库能铺到 108 枚——
    // 同一把 localStorage 钥匙两处口径不一致，主页标签显示 108、设置里的图鉴只显示 24。
    // 放宽到 200：够放两套内容库（36 + 72），也仍然给 localStorage 留一道闸。
    const ATLAS_MAX = 200;

    function readAtlas() {
      if (!hasLocalStorage()) return [];
      try {
        const raw = window.localStorage.getItem(ATLAS_STORAGE_KEY);
        const parsed = raw ? JSON.parse(raw) : [];
        return Array.isArray(parsed) ? parsed.slice(0, ATLAS_MAX) : [];
      } catch {
        return [];
      }
    }

    function writeAtlas(items) {
      if (!hasLocalStorage()) return;
      try {
        if (!items || !items.length) {
          window.localStorage.removeItem(ATLAS_STORAGE_KEY);
          return;
        }
        window.localStorage.setItem(ATLAS_STORAGE_KEY, JSON.stringify(items.slice(0, ATLAS_MAX)));
      } catch {}
    }

    function capturePointThumb() {
      try {
        if (!hasLocalStorage() || !subject || !subject.naturalWidth || !subject.naturalHeight || !point) return "";
        const c = document.createElement("canvas");
        if (!c || typeof c.getContext !== "function") return "";
        c.width = 120;
        c.height = 120;
        const ctx = c.getContext("2d");
        if (!ctx) return "";
        const sw = subject.naturalWidth;
        const sh = subject.naturalHeight;
        const side = Math.max(80, Math.min(sw, sh) * 0.42);
        const sx = Math.max(0, Math.min(sw - side, point.x * sw - side / 2));
        const sy = Math.max(0, Math.min(sh - side, point.y * sh - side / 2));
        ctx.drawImage(subject, sx, sy, side, side, 0, 0, 120, 120);
        return typeof c.toDataURL === "function" ? c.toDataURL("image/jpeg", 0.68) : "";
      } catch {
        return "";
      }
    }

    function captureJournalPhoto() {
      try {
        if (!subject || !subject.naturalWidth || !subject.naturalHeight) return "";
        const c = document.createElement("canvas");
        if (!c || typeof c.getContext !== "function") return "";
        const sw = subject.naturalWidth;
        const sh = subject.naturalHeight;
        const scale = Math.min(1, 360 / Math.max(sw, sh));
        c.width = Math.max(120, Math.round(sw * scale));
        c.height = Math.max(90, Math.round(sh * scale));
        const ctx = c.getContext("2d");
        if (!ctx) return "";
        ctx.drawImage(subject, 0, 0, sw, sh, 0, 0, c.width, c.height);
        return typeof c.toDataURL === "function" ? c.toDataURL("image/jpeg", 0.72) : "";
      } catch {
        return "";
      }
    }

    function recordAtlasEntry(label, source, quizPassed, newVisit = false) {
      if (isExample()) return;
      const cleanLabel = String(label || "").trim();
      if (!cleanLabel) return;
      const existing = atlasItems.find(item => item.label === cleanLabel);
      // 内置样图来自 fetch 的 Blob。相册里即使有同名 File，仍属于上传。
      const sample = currentFile && !(typeof File === "function" && currentFile instanceof File)
        && ["sample-coffee.png", "sample-ticket.png", "sample-eaves.jpg", "sample-cat.png",
            "sample-astronaut.png"].includes(currentFile.name);
      const captureKind = inspiration ? "inspiration" : frameFromCamera ? "camera"
        : sample ? "sample" : currentFile ? "upload" : "unknown";
      // 同名只继承成长进度。讲述、配图、署名必须来自本轮，答题时沿用当前讲述的原文片段。
      const current = quizPassed ? citeSources[0] : source;
      const cited = lastExploreMode !== "companion" && current && safeSourceUrl(current.url, true) ? current : null;
      const entry = {
        label: cleanLabel,
        captureKind,
        mode: cited ? lastExploreMode : "companion",
        author: String(cited?.author || "").trim(),
        title: String(cited?.title || ""),
        url: String(cited?.url || ""),
        excerpt: String(cited?.excerpt || cited?.evidence || "").trim().slice(0, 180),
        summary: String(journalText() || "").trim().slice(0, 420),
        thumb: inspiration ? "" : capturePointThumb(),
        quizPassed: !!(existing?.quizPassed || quizPassed),
        // ts 是本次探索开始时间。追问、切换观点和答题只更新内容，不能让 syncGrowth 重排回访。
        ts: !newVisit && existing?.ts ? existing.ts : Date.now()
      };
      // 内存数组与写盘上限必须一致：读 200 写 200，这里再切 24 会把主页攒的印章不可逆截断
      atlasItems = [entry, ...atlasItems.filter(item => item.label !== cleanLabel)].slice(0, ATLAS_MAX);
      writeAtlas(atlasItems);
      renderAtlas();
      try {
        if (typeof window.dispatchEvent === "function" && typeof CustomEvent === "function") {
          window.dispatchEvent(new CustomEvent("pointatlas:discovered", {
            detail: {
              ...entry,
              photo: inspiration ? "" : captureJournalPhoto(),
              question: String(lastChildQuestion || "").trim(),
              quizPassed: !!quizPassed,
              needsBounty: !cited
            }
          }));
        }
      } catch {
        // 宿主不支持自定义事件时，印章仍正常保存和展示。
      }
    }

    function clearAtlas() {
      atlasItems = [];
      writeAtlas([]);
      renderAtlas();
    }

    function renderAtlas() {
      const grid = el("atlas-grid");
      const stats = el("atlas-stats");
      const empty = el("atlas-empty");
      if (!grid || !stats || !empty) return;
      grid.replaceChildren();
      const authors = new Set(atlasItems.map(i => i.author).filter(Boolean));
      const quizCount = atlasItems.filter(i => i.quizPassed).length;
      stats.textContent = !atlasItems.length ? "去探索，收集第一枚印章" : atlasItems.length + " 枚印章 · " + authors.size + " 位知乎答主"
        + (quizCount ? (" · " + quizCount + " 次通关") : "");
      empty.hidden = atlasItems.length > 0;
      for (const item of atlasItems) {
        const card = document.createElement("div");
        card.className = "atlas-stamp";
        const thumbBox = document.createElement("div");
        thumbBox.className = "atlas-thumb";
        if (item.thumb) {
          const img = document.createElement("img");
          img.src = item.thumb;
          img.alt = item.label;
          thumbBox.append(img);
        } else {
          const fb = document.createElement("span");
          fb.className = "atlas-thumb-fallback";
          fb.textContent = item.label.slice(0, 2);
          thumbBox.append(fb);
        }
        if (item.quizPassed) {
          const star = document.createElement("span");
          star.className = "atlas-star";
          star.textContent = "★";
          star.setAttribute("title", "猜猜看已通关");
          thumbBox.append(star);
        }
        const lbl = document.createElement("span");
        lbl.className = "atlas-label";
        lbl.textContent = item.label;
        const auth = document.createElement("span");
        auth.className = "atlas-author";
        auth.textContent = item.author ? ("@" + item.author) : "探索发现";
        card.append(thumbBox, lbl, auth);
        grid.append(card);
      }
    }

    function buildZhihuAskDraft() {
      const label = currentLabel || notes[0]?.detail || "这个新奇物品";
      if (lastChildQuestion) {
        return "和孩子一起观察「" + label + "」时，孩子很好奇：" + lastChildQuestion + " 各位知乎答主能用孩子听得懂的方式讲讲吗？ #指间万象";
      }
      if (lastZhihuQuestion) {
        return "和孩子一起了解「" + label + "」时，读到了知乎答主" + (lastSourceAuthor ? (" @" + lastSourceAuthor) : "") + "的分享，关于「" + lastZhihuQuestion + "」大家还有哪些有趣的故事或冷知识？ #指间万象";
      }
      return "和孩子一起发现了「" + label + "」，它背后有什么有趣的故事或设计原理？求知乎上的行家和亲历者讲给孩子听！ #指间万象";
    }

    function openZhihuAskCard(fromSettings = false) {
      const label = currentLabel || notes[0]?.detail || "";
      if (!label) return;
      const card = el("zhihu-ask-card");
      const draft = el("zhihu-ask-draft");
      const copyBtn = el("zhihu-copy-btn");
      if (!card || !draft) return;
      if (fromSettings) {
        setMemoryOpen(false);
        showSheet();
        card.hidden = false;
      } else {
        card.hidden = !card.hidden;
      }
      if (!card.hidden) {
        draft.value = buildZhihuAskDraft();
        if (copyBtn) copyBtn.textContent = "复制文案";
        if (typeof card.scrollIntoView === "function") {
          try { card.scrollIntoView({block: "nearest", behavior: "smooth"}); } catch {}
        }
      }
    }

    function copyZhihuAskDraft() {
      const draft = el("zhihu-ask-draft");
      const copyBtn = el("zhihu-copy-btn");
      const text = (draft?.value || buildZhihuAskDraft()).trim();
      if (!text) return;
      if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(text).catch(() => {});
      }
      if (copyBtn) {
        copyBtn.textContent = "已复制 ✓";
        later(() => { if (copyBtn) copyBtn.textContent = "复制文案"; }, 2200);
      }
      toast("提问文案已复制，点「去知乎提问」即可粘贴发布！");
    }

    function downloadZhihuCuriosityImage() {
      const label = currentLabel || notes[0]?.detail || "";
      if (!label) return;
      const draftText = (el("zhihu-ask-draft")?.value || buildZhihuAskDraft()).trim();
      try {
        const c = document.createElement("canvas");
        if (!c || typeof c.getContext !== "function") throw new Error("no canvas");
        c.width = 900;
        c.height = 1120;
        const ctx = c.getContext("2d");
        ctx.fillStyle = "#fffdf7";
        ctx.fillRect(0, 0, c.width, c.height);
        ctx.strokeStyle = "#1c1b19";
        ctx.lineWidth = 4;
        ctx.strokeRect(24, 24, c.width - 48, c.height - 48);
        ctx.fillStyle = "#dcebff";   // 强调色统一用蓝：标题底块跟着换
        ctx.fillRect(52, 54, 260, 44);
        ctx.strokeStyle = "#1c1b19";
        ctx.lineWidth = 2;
        ctx.strokeRect(52, 54, 260, 44);
        ctx.fillStyle = "#1c1b19";
        ctx.font = "bold 22px sans-serif";
        ctx.fillText("知乎 · 指间万象好奇卡", 68, 84);
        if (subject && subject.naturalWidth && subject.naturalHeight) {
          const scale = Math.min(796 / subject.naturalWidth, 540 / subject.naturalHeight);
          const dw = subject.naturalWidth * scale;
          const dh = subject.naturalHeight * scale;
          const dx = (c.width - dw) / 2;
          const dy = 128 + (540 - dh) / 2;
          ctx.drawImage(subject, dx, dy, dw, dh);
          if (point) {
            ctx.save();
            ctx.setLineDash([10, 8]);
            ctx.strokeStyle = "#1c1b19";
            ctx.lineWidth = 4;
            ctx.beginPath();
            ctx.arc(dx + point.x * dw, dy + point.y * dh, 46, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
          }
        }
        ctx.fillStyle = "#1c1b19";
        ctx.font = "bold 44px sans-serif";
        ctx.fillText("我发现了：" + label, 56, 748);
        ctx.fillStyle = "#3c3a35";
        ctx.font = "26px sans-serif";
        for (let row = 0; row < 3; row += 1) {
          const slice = draftText.slice(row * 27, (row + 1) * 27);
          if (slice) ctx.fillText(slice, 56, 808 + row * 40);
        }
        ctx.fillStyle = "#6f6b62";
        ctx.font = "22px sans-serif";
        ctx.fillText("带着真实世界的好奇心，去知乎听更多人的答案", 56, 956);
        if (lastSourceAuthor) ctx.fillText("已联动知乎答主：@" + lastSourceAuthor, 56, 994);
        const kanshanImg = el("kanshan");
        if (kanshanImg && kanshanImg.naturalWidth) {
          ctx.drawImage(kanshanImg, 700, 910, 140, 170);
        }
        const link = document.createElement("a");
        link.href = c.toDataURL("image/png");
        link.download = "指间万象-知乎好奇卡-" + label + ".png";
        link.click();
        toast("知乎好奇配图已保存，发提问或想法时可直接配图！");
      } catch {
        toast("当前浏览器暂不支持导出配图，可以直接复制文案去知乎发问。");
      }
    }
    el("share-zhihu")?.addEventListener("click", () => openZhihuAskCard(true));
    el("zhihu-ask-close")?.addEventListener("click", () => {
      const card = el("zhihu-ask-card");
      if (card) card.hidden = true;
    });
    el("zhihu-copy-btn")?.addEventListener("click", copyZhihuAskDraft);
    el("zhihu-download-btn")?.addEventListener("click", downloadZhihuCuriosityImage);

    const HOT_INSPIRATION_IMAGES = [
      { file: "dougong.png", keys: ["古建", "故宫", "屋檐", "瓦当", "斗拱", "建筑", "牌楼", "亭"] },
      { file: "bridge.png", keys: ["桥", "河流", "渡"] },
      { file: "printing.png", keys: ["打字机", "键盘", "印刷", "机械", "按钮", "仪表", "故障灯", "汽车"] },
      { file: "compass.png", keys: ["指南针", "导航", "地图", "方向", "旅行"] },
      { file: "hourglass.png", keys: ["计时", "时间", "沙漏"] },
      { file: "thermometer.png", keys: ["温度", "冷热", "天气"] },
      { file: "amber.png", keys: ["琥珀", "化石", "昆虫", "动物", "生物入侵"] },
      { file: "volcano.png", keys: ["火山", "地震", "地质"] },
      { file: "horse-head-wall.png", keys: ["青铜", "编钟", "博物馆", "文物", "乐器", "纹饰"] },
      { file: "milky-way.png", keys: ["宇宙", "星空", "银河", "天文"] },
      { file: "moon-phase.png", keys: ["月亮", "月相", "潮汐"] },
      { file: "ginkgo.png", keys: ["植物", "银杏", "树叶", "花草", "森林"] },
      { file: "whale.png", keys: ["鲸", "鱼", "海洋"] },
      { file: "sample-coffee.png", keys: ["咖啡", "食物", "厨房", "茶", "健康"] },
      { file: "sample-ticket.png", keys: ["车票", "铁路", "列车", "交通"] },
      { file: "sample-astronaut.png", keys: ["航天", "宇航", "空间站", "太空"] }
    ];
    const HOT_INSPIRATION_FALLBACK = [
      "dougong.png", "printing.png", "milky-way.png", "sample-coffee.png", "amber.png", "sample-ticket.png"
    ];

    function inspirationImageFor(item, index = 0) {
      const haystack = [item?.tag, item?.title, item?.hint].filter(Boolean).join(" ");
      const found = HOT_INSPIRATION_IMAGES.find(entry => entry.keys.some(key => haystack.includes(key)));
      const file = found?.file || HOT_INSPIRATION_FALLBACK[index % HOT_INSPIRATION_FALLBACK.length];
      return "/home/assets/inspirations/" + file;
    }

    // 复用原来的轮播。选题后让出讲解区，仍可继续点别的卡片。
    function setInspiration(title) {
      if (!!inspiration !== !!title) (title ? stage : emptyEl).append(el("hot-sparks"));
      inspiration = title;
    }

    function exploreInspiration(title) {
      if (restricted) return;
      if (!title || (busy && inspiration === title)) return;
      endExample();
      clock.image();
      imageController?.abort();
      hideMediaGate();
      stopCamera();
      clearFrozenExploration();
      setInspiration(title);
      currentFile = null;
      frameFromCamera = false;
      correctedName = "";
      pendingVoiceAsk = null;
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = "";
      subject.removeAttribute("src");
      subjectBackdrop?.removeAttribute("src");
      notes = [];
      nextNoteOrder = 1;
      renderTrail();
      el("formats").hidden = true;
      el("meta-line").hidden = true;
      el("file-name").textContent = title;
      el("speech-status").textContent = "";
      setMode("still", false);
      ready = true;
      chatUserAction("type", title);
      // 仅复用探索会话和讲解流程，不上传卡片插图，也不在图上落点。
      return explore({x: 0.5, y: 0.5});
    }

    async function loadHotInspirations() {
      const wrap = el("hot-sparks");
      const list = el("hot-sparks-list");
      if (!wrap || !list || typeof fetch !== "function" || typeof document.querySelector !== "function") return;
      const prev = el("hot-sparks-prev");
      const next = el("hot-sparks-next");
      const dots = el("hot-sparks-dots");
      try {
        const load = async () => readJson(await fetch("/api/explore/inspirations", {cache: "no-store"}));
        const cache = lifecycle && await lifecycle;
        const data = homeClient ? await homeClient.getInspirations()
          : cache ? await cache.publicData("inspirations", load) : await load();
        const items = Array.isArray(data.items) ? data.items : [];
        if (!items.length) return;
        list.replaceChildren();
        if (dots) dots.replaceChildren();
        const cards = [];
        const shown = items.slice(0, 3);
        shown.forEach((item, index) => {
          const card = document.createElement("button");
          card.type = "button";
          card.className = "spark-card";
          card.dataset.active = "false";
          card.setAttribute("aria-label", "探索问题：" + item.title);
          const image = document.createElement("img");
          image.className = "spark-image";
          image.src = inspirationImageFor(item, index);
          image.alt = "";
          image.loading = "lazy";
          image.draggable = false;
          const body = document.createElement("span");
          body.className = "spark-body";
          const tag = document.createElement("span");
          tag.className = "spark-tag";
          tag.textContent = item.tag || "知乎灵感";
          const title = document.createElement("span");
          title.className = "spark-title";
          title.textContent = item.title || "";
          const hint = document.createElement("span");
          hint.className = "spark-hint";
          hint.textContent = item.hint || "";
          body.append(tag, title, hint);
          card.append(image, body);
          card.addEventListener("click", event => {
            setActive(index);
            exploreInspiration(item.title);
            if (event.detail === 0) card.focus({preventScroll: true});
          });
          list.append(card);
          cards.push(card);
        });
        let active = 0;
        function renderDots() {
          if (!dots) return;
          dots.replaceChildren();
          cards.forEach((_, index) => {
            const dot = document.createElement("button");
            dot.type = "button";
            dot.className = "spark-dot";
            dot.setAttribute("aria-label", `查看第 ${index + 1} 个灵感`);
            dot.setAttribute("aria-pressed", String(index === active));
            dot.addEventListener("click", () => setActive(index));
            dots.append(dot);
          });
        }
        function setActive(index, behavior = "smooth") {
          if (!cards.length) return;
          active = (index + cards.length) % cards.length;
          cards.forEach((item, itemIndex) => {
            const isActive = itemIndex === active;
            item.dataset.active = String(isActive);
            if (isActive) item.setAttribute("aria-current", "true");
            else item.removeAttribute("aria-current");
          });
          const card = cards[active];
          const target = card.offsetLeft - (list.clientWidth - card.clientWidth) / 2;
          list.scrollTo({left: Math.max(0, target), behavior});
          renderDots();
        }
        if (prev) {
          prev.disabled = cards.length < 2;
          prev.addEventListener("click", () => setActive(active - 1));
        }
        if (next) {
          next.disabled = cards.length < 2;
          next.addEventListener("click", () => setActive(active + 1));
        }
        let scrollTimer = 0;
        list.addEventListener("scroll", () => {
          if (list.scrollWidth - list.clientWidth < 96) return;
          clearTimeout(scrollTimer);
          scrollTimer = setTimeout(() => {
            const center = list.scrollLeft + list.clientWidth / 2;
            let nearest = 0;
            let distance = Infinity;
            cards.forEach((card, index) => {
              const delta = Math.abs(card.offsetLeft + card.clientWidth / 2 - center);
              if (delta < distance) { distance = delta; nearest = index; }
            });
            active = nearest;
            cards.forEach((item, itemIndex) => {
              const isActive = itemIndex === active;
              item.dataset.active = String(isActive);
              if (isActive) item.setAttribute("aria-current", "true");
              else item.removeAttribute("aria-current");
            });
            renderDots();
          }, 70);
        }, {passive: true});
        renderDots();
        requestFrame(() => setActive(0, "auto"));
        // 这一行的宽度变了（面板变宽 / 待机引导重新显示）就把当前卡片重新居中，
        // 否则 scrollLeft 还停在旧的宽度上，卡片会偏在一边。
        if (typeof ResizeObserver === "function") {
          let lastListWidth = list.clientWidth;
          new ResizeObserver(() => {
            if (list.clientWidth === lastListWidth) return;
            lastListWidth = list.clientWidth;
            setActive(active, "auto");
          }).observe(list);
        }
        wrap.hidden = false;
      } catch (error) {
        if (typeof navigator !== "undefined" && navigator.onLine === false) setNet("offline");
        else if (error instanceof TypeError || Number(error?.status) >= 500) setNet("service");
      }
    }

    // 只收起教程内置示例的失败结果。真实答案、用户换图或新点选都保留。
    let tutorialPoint = null;
    window.addEventListener("pointatlas:tutorial-finish", () => {
      const stamp = tutorialPoint;
      tutorialPoint = null;
      if (!stamp || !clock.current(stamp) || !ready || busy || !(missingName || retryAction)) return;
      clearFrozenExploration();
      mark(null);
      mascotHome();
      setMood("ready");
      setHint("点一下画面里好奇的东西");
      setIslandState("intro");
      actions();
      toast("刚才没查到答案。再点点杯把或勺子吧！");
    });

    // 无摄像头空状态下的快捷示范图体验（仅用户主动点击时加载）
    async function tryBuiltInSample(filename, exploreSample = false) {
      const before = clock.snapshot();
      const attempt = cameraAttempt;
      try {
        const res = await fetch("/assets/" + filename);
        if (!res.ok) throw new Error("示范图暂时无法打开");
        const blob = await res.blob();
        if (!clock.current(before) || attempt !== cameraAttempt) return;
        blob.name = filename;
        if (!exploreSample || imageError(blob)) return chooseImage(blob);
        // 教程中主动点击咖啡杯时，只对这一张内置示例图点选一次。
        await loadImage(blob);
        if (!ready || isLive() || currentFile !== blob
          || !clock.current({version: before.version + 1, selection: 0})) return;
        chatUserAction("point", "");
        tutorialPoint = {version: before.version + 1, selection: 1};
        await explore({x: 0.5, y: 0.5});
      } catch {
        toast("示范图加载失败，可以点相册选一张图。");
      }
    }
    el("try-coffee").addEventListener("click", event => tryBuiltInSample("sample-coffee.png", event.pointatlasExploreSample === true));
    el("try-ticket").addEventListener("click", () => tryBuiltInSample("sample-ticket.png"));

    // The home photo is a real sample. Only a deliberate tap uploads it, at the
    // position the child picked. A newer image or camera action wins the race.
    if (homeClient?.controls) {
      homeClient.controls.greet = play3d;
      homeClient.controls.setRestricted = setExploreRestricted;
      homeClient.controls.hasPhoto = () => !!(ready && currentFile && !isLive() && !isExample() && !inspiration);
      homeClient.controls.choose = chooseImage;
      // 与独立探索页共用一个相机流。首页只能请求视频，按下画面才抓取单帧。
      homeClient.controls.pauseCamera = () => {
        if (isLive()) return homeClient.controls.useSamples();
        if (!stream && !openingCamera) return;
        // 冻结帧仍可点选和追问。只停流及尚未完成的设备请求，不清空图片和探索记录。
        stopCamera();
        showMedia();
      };
      homeClient.controls.useSamples = () => {
        endExample();
        stopCamera();
        hideMediaGate();
        if (currentFile || inspiration || ready || busy) {
          clock.image();
          imageController?.abort();
          clearFrozenExploration();
          setInspiration("");
          currentFile = null;
          ready = frameFromCamera = false;
          if (previewUrl) URL.revokeObjectURL(previewUrl);
          previewUrl = "";
          subject.removeAttribute("src");
          subjectBackdrop?.removeAttribute("src");
          notes = [];
          nextNoteOrder = 1;
          renderTrail();
          collapseIsland();
          mascotHome();
          setIslandState("intro");
        }
        setMode("still", false);
        actions();
      };
      homeClient.controls.openCamera = async (flip = false) => {
        if (restricted) return false;
        if (!cameraApi) {
          homeClient.cameraUnavailable?.("NotSupportedError");
          return false;
        }
        if (openingCamera) return false;
        if (flip && stream) facing = facing === "environment" ? "user" : "environment";
        const error = await startCamera(flip, true);
        if (error) homeClient.cameraUnavailable?.(error.name);
        if (error || !stream || !isLive()) return false;
        const active = stream;
        for (const track of active.getVideoTracks?.() || []) {
          track.addEventListener?.("ended", () => {
            if (active !== stream || !isLive()) return;
            homeClient.cameraUnavailable?.("NotReadableError");
            homeClient.controls.useSamples();
          }, {once: true});
        }
        return true;
      };
      homeClient.controls.pointCamera = position => {
        if (isLive() && stream) return pointAtPosition(position);
      };
      homeClient.controls.startExample = startExample;
      homeClient.controls.pointSample = async (filename, position) => {
        if (restricted) return;
        const before = clock.snapshot();
        const attempt = cameraAttempt;
        const res = await fetch("/assets/" + filename);
        if (!res.ok) throw new Error("sample unavailable");
        const blob = await res.blob();
        if (!clock.current(before) || cameraAttempt !== attempt) return;
        if (imageError(blob)) throw new Error("invalid sample");
        blob.name = filename;
        await loadImage(blob);
        if (!ready || currentFile !== blob || isLive()
          || !clock.current({version: before.version + 1, selection: 0})) return;
        chatUserAction("point", "");
        await explore(position);
      };
    }

    // ── 知乎黑客松可选 OAuth 登录（Token 仅留服务端 HttpOnly Cookie） ────
    let zhihuUser = null;
    function renderZhihuOAuth(data) {
      const configured = !!(data && data.configured);
      const loggedIn = !!(configured && data.logged_in && data.user);
      zhihuUser = loggedIn ? data.user : null;
      const pill = el("zhihu-login-pill");
      const pillAvatar = el("zhihu-pill-avatar");
      const pillBadge = el("zhihu-pill-badge");
      const pillLabel = el("zhihu-pill-label");
      const card = el("zhihu-oauth-card");
      const avatarImg = el("zhihu-oauth-avatar");
      const badge = el("zhihu-oauth-badge");
      const nameEl = el("zhihu-oauth-name");
      const subEl = el("zhihu-oauth-sub");
      const loginBtn = el("zhihu-login-btn");
      const logoutBtn = el("zhihu-logout-btn");
      const favsBox = el("zhihu-oauth-favs");
      if (!configured) {
        if (pill) pill.hidden = true;
        if (card) card.hidden = true;
        return;
      }
      if (pill) {
        pill.hidden = false;
        pill.setAttribute("data-logged-in", String(loggedIn));
      }
      if (card) card.hidden = false;
      if (loggedIn) {
        const displayName = zhihuUser.fullname || "知乎用户";
        const hasAvatar = !!(zhihuUser.avatar_path && zhihuUser.avatar_path.startsWith("http"));
        if (pillAvatar) { pillAvatar.hidden = !hasAvatar; if (hasAvatar) pillAvatar.src = zhihuUser.avatar_path; }
        if (pillBadge) pillBadge.hidden = hasAvatar;
        if (pillLabel) pillLabel.textContent = displayName;
        if (avatarImg) { avatarImg.hidden = !hasAvatar; if (hasAvatar) avatarImg.src = zhihuUser.avatar_path; }
        if (badge) badge.hidden = hasAvatar;
        if (nameEl) nameEl.textContent = displayName + " · 已连接知乎";
        if (subEl) subEl.textContent = zhihuUser.headline || "知乎黑客松互动已连接，不自动公开发帖";
        if (loginBtn) loginBtn.hidden = true;
        if (logoutBtn) logoutBtn.hidden = false;
        if (favsBox) {
          favsBox.replaceChildren();
          const favs = Array.isArray(data.favorites) ? data.favorites : [];
          for (const item of favs) {
            if (!item || !item.title || !safeSourceUrl(item.url)) continue;
            const a = document.createElement("a");
            a.href = item.url;
            a.target = "_blank";
            a.rel = "noopener noreferrer";
            a.textContent = "收藏 · " + item.title;
            favsBox.append(a);
          }
          favsBox.hidden = !favsBox.children.length;
        }
      } else {
        if (pillAvatar) { pillAvatar.hidden = true; pillAvatar.removeAttribute("src"); }
        if (pillBadge) pillBadge.hidden = false;
        if (pillLabel) pillLabel.textContent = "知乎登录";
        if (avatarImg) { avatarImg.hidden = true; avatarImg.removeAttribute("src"); }
        if (badge) badge.hidden = false;
        if (nameEl) nameEl.textContent = "连接知乎账号";
        if (subEl) subEl.textContent = "可选登录 · 记录知乎社区互动，不自动发帖";
        if (loginBtn) loginBtn.hidden = false;
        if (logoutBtn) logoutBtn.hidden = true;
        if (favsBox) { favsBox.replaceChildren(); favsBox.hidden = true; }
      }
    }

    async function loadZhihuOAuthStatus() {
      if (typeof fetch !== "function" || typeof document.querySelector !== "function") return;
      try {
        const q = String(location.search || "");
        const errMatch = /[?&]oauth_error=([^&]+)/.exec(q);
        if (errMatch) {
          const code = decodeURIComponent(errMatch[1]);
          toast(code === "invalid_state" ? "知乎登录状态已过期，请重新点击登录。" : "知乎授权未完成，仍可继续免登录探索。");
          if (typeof history !== "undefined" && typeof history.replaceState === "function") {
            const clean = location.pathname + q.replace(/([?&])oauth_error=[^&]*&?/g, "$1").replace(/[?&]$/, "");
            history.replaceState(null, "", clean || "/");
          }
        }
        const res = await fetch("/api/oauth/zhihu/me", {cache: "no-store", credentials: "same-origin"});
        if (!res.ok) return;
        renderZhihuOAuth(await res.json());
      } catch {
        /* 离线或未启用 OAuth：保持隐藏 */
      }
    }

    el("zhihu-login-pill")?.addEventListener("click", () => {
      if (zhihuUser) {
        setMemoryOpen(true);
      } else if (typeof location !== "undefined") {
        location.href = "/api/oauth/zhihu/login";
      }
    });
    el("zhihu-logout-btn")?.addEventListener("click", async () => {
      try {
        await fetch("/api/oauth/zhihu/logout", {method: "POST", credentials: "same-origin"});
      } catch {}
      renderZhihuOAuth({configured: true, logged_in: false, user: null, favorites: []});
      toast("已退出知乎账号，可继续免登录探索。");
    });

    // ── 通话计时已撤掉（底部只留一排图标，不占一行） ────────────

    window.addEventListener("pagehide", () => {
      releaseSession();
      stopVoiceCapture(true);
      discardRemoteSpeech();
      stopCamera();
      dropMicStream();
      cancelLater(wakeGreetTimer); wakeGreetTimer = 0;
      cancelLater(celebrateTimer); celebrateTimer = 0;
      stopMascotLoop?.();
      stopMascotLoop = null;
      if (mascot3d) {
        mascot3d.dispose();
        mascot3d = null;
      }
      avatar.removeAttribute("data-mascot");
    });
    window.addEventListener("pageshow", event => {
      pageGone = false;
      if (event?.persisted) startMascot3d();
    });
    const initialMemory = readStoredMemory();
    if (initialMemory) renderMemory(initialMemory);
    if (typeof window.addEventListener === "function") {
      window.addEventListener("pointatlas:memory-updated", ev => {
        const detail = ev?.detail || {};
        if (detail.reset) {
          memoryEpoch += 1;
          memoryWelcome = "";
          renderMemory({ long_term: [], persona: {}, treasure_history: [], active_quest: null });
          if (!homeClient) syncMemoryToServer({ reset: true });
          return;
        }
        const latest = detail.memory || readStoredMemory();
        if (latest) {
          renderMemory(latest);
          // 共享会话下由主页提交增量。丢弃此前的读取，防止旧快照覆盖刚点亮的足迹。
          if (homeClient) {
            memoryEpoch += 1;
            return;
          }
          const payload = buildMemorySyncPayload(latest);
          if (payload) {
            sessionToken().then(token => post("/memory", { body: payload, token })).then(res => {
              if (typeof res?.welcome === "string") memoryWelcome = res.welcome;
            }).catch(() => {});
          }
        }
      });
      window.addEventListener("pointatlas:quest-changed", ev => {
        const quest = ev?.detail?.quest || null;
        if (homeClient) {
          memoryEpoch += 1;
          renderMemory({ ...memoryState, active_quest: quest });
          return;
        }
        const body = quest ? { active_quest: quest } : { clear_active_quest: true };
        sessionToken().then(token => post("/memory", { body, token })).then(res => {
          if (res?.memory) {
            renderMemory(res.memory);
            writeStoredMemory(res.memory, { silent: true });
          }
          if (typeof res?.welcome === "string") memoryWelcome = res.welcome;
        }).catch(() => {});
      });
    }
    // ── 家长 / 儿童模式 ──────────────────────────────────────
    // 只读主页那份偏好（同一个 localStorage 键）并听切换事件；探索流程本身不动。
    const USER_MODE_PREFS_KEY = "pointatlas.home.prefs.v1";
    // 独立探索页顶栏模式钮 / 家长门禁 / 过滤机制动画的节点与时序常量。
    // 主页 /home/ 只注入 #call、不注入 .solo-topbar，这些节点在主页上下文里全部安全跳过。
    const SOLO_MODE_BTN_ID = "solo-mode";
    const SOLO_GATE_ID = "solo-gate";
    const SAFETY_ANIM_ID = "safety-anim";
    const SAFETY_RULES_URL = "/api/safety/rules";
    const SAFETY_ANIM_MS = 2300;          // 1.5–2.5s 区间内取 2.3s，到点必切换
    const SAFETY_FETCH_MS = 600;          // 接口不可达时快速回退示意数据，不拖长动画
    let soloModeSwitching = false;
    function readUserMode() {
      try {
        const raw = JSON.parse(localStorage.getItem(USER_MODE_PREFS_KEY) || "{}");
        return raw && raw.mode === "parent" ? "parent" : "child";
      } catch {
        return "child";
      }
    }
    // 空状态灵感区标题随模式即时切换：儿童态「看山的奇妙问题」，家长态「今日知乎奇妙灵感」。
    // 只改文案与 aria-label，不新增任何入口；#hot-sparks 列表仍由 loadHotInspirations 渲染。
    function syncHotSparksModeText(mode) {
      const child = mode !== "parent";
      const label = child ? "看山的奇妙问题" : "今日知乎奇妙灵感";
      const wrap = el("hot-sparks");
      const text = el("hot-sparks-head-text");
      if (wrap) wrap.setAttribute("aria-label", label);
      if (text) text.textContent = label;
    }
    // 顶栏模式钮文案 / 状态同步（主页没有这颗钮时直接返回）。
    function syncSoloModeButton(mode) {
      const btn = el(SOLO_MODE_BTN_ID);
      if (!btn) return;
      const parent = mode === "parent";
      const label = parent ? "家长" : "儿童";
      const title = parent ? "家长模式：点一下切回儿童模式" : "儿童模式：点这里由家长解锁";
      btn.setAttribute("data-mode", parent ? "parent" : "child");
      btn.setAttribute("aria-label", title);
      btn.setAttribute("title", title);
      const labelEl = btn.querySelector(".solo-mode-label");
      if (labelEl) labelEl.textContent = label;
    }
    let previousUserMode = "";
    function applyUserMode(mode) {
      const call = el("call");
      const next = mode === "parent" ? "parent" : "child";
      // 与主页 store/home.js 的 applyUserMode 对齐：<html> 与 #call 都写模式属性。
      if (document.documentElement) document.documentElement.setAttribute("data-user-mode", next);
      if (call) call.setAttribute("data-user-mode", next);
      syncHotSparksModeText(next);
      syncSoloModeButton(next);
      if (netIssue) setNet(netIssue);
      if (next !== "parent" && vfActive) vfCancelPlayback();
      if (previousUserMode && previousUserMode !== next) {
        syncSearchAccessNote();
        actions();
        play3d("salute");
        setWhisper(next === "parent" ? "切换到家长模式～" : "切换到儿童模式～", 2400);
      }
      previousUserMode = next;
    }
    applyUserMode(readUserMode());
    window.addEventListener("pointatlas:mode-changed", ev => applyUserMode(ev?.detail?.mode));

    // ── 独立探索页的外链提醒 / 家长确认 ─────────────────────────
    // 儿童模式先提醒切换家长模式，不跳转、不直接弹家长门禁；
    // 家长模式仍先弹确认，点「继续打开」后才在新标签打开。
    // 主页 /home/ 由 App.vue 统一接管（Vue 弹层在页面叠层之上），此处只服务独立探索页。
    const CHILD_LINK_REMINDER = "当前处于儿童模式，请点击右上角模式按钮，切换到家长模式后再打开链接。";
    let linkGateOpen = false;
    let linkGateKind = "";
    let pendingExternalUrl = "";

    function embeddedInHomeExplore() {
      return typeof document !== "undefined"
        && typeof document.querySelector === "function"
        && !!document.querySelector(".home .explore-root");
    }

    function currentPageHref() {
      if (typeof location !== "undefined" && location.href) return location.href;
      return EXTERNAL_LINK_BASE;
    }

    function showLinkGate(kind, url) {
      const gate = el("link-gate");
      if (!gate) return;
      linkGateKind = kind === "confirm" ? "confirm" : "reminder";
      pendingExternalUrl = linkGateKind === "confirm" ? String(url || "") : "";
      linkGateOpen = true;
      gate.setAttribute("data-kind", linkGateKind);
      gate.setAttribute("role", linkGateKind === "reminder" ? "alertdialog" : "dialog");

      const title = el("link-gate-title");
      const note = el("link-gate-note");
      const urlEl = el("link-gate-url");
      const cancel = el("link-gate-cancel");
      const ok = el("link-gate-ok");
      if (linkGateKind === "reminder") {
        if (title) title.textContent = "儿童模式提醒";
        if (note) note.textContent = CHILD_LINK_REMINDER;
        // 儿童态仍不跳转，但把将前往的域名露出来（不含路径与查询串）。
        let host = "";
        try { if (url) host = new URL(url, currentPageHref()).hostname.replace(/^www\./, ""); } catch {}
        if (urlEl) { urlEl.textContent = host ? "将前往：" + host : ""; urlEl.hidden = !host; }
        if (cancel) cancel.hidden = true;
        if (ok) ok.textContent = "知道了";
      } else {
        if (title) title.textContent = "要打开这个外部链接吗？";
        if (note) note.textContent = "这会在新标签页打开外部网站，内容由对方发布，指间万象无法替它把关。";
        if (urlEl) { urlEl.textContent = pendingExternalUrl; urlEl.hidden = !pendingExternalUrl; }
        if (cancel) cancel.hidden = false;
        if (ok) ok.textContent = "继续打开";
      }
      gate.hidden = false;
      if (ok && typeof ok.focus === "function") {
        try { ok.focus({preventScroll: true}); } catch { ok.focus(); }
      }
    }

    function dismissLinkGate() {
      const gate = el("link-gate");
      if (gate) gate.hidden = true;
      linkGateOpen = false;
      linkGateKind = "";
      pendingExternalUrl = "";
    }

    function confirmLinkGate() {
      if (!linkGateOpen || linkGateKind !== "confirm" || !pendingExternalUrl) return;
      const url = pendingExternalUrl;
      dismissLinkGate();
      try {
        if (typeof window !== "undefined" && typeof window.open === "function") {
          window.open(url, "_blank", "noopener,noreferrer");
        }
      } catch {}
    }

    const linkGateCancel = el("link-gate-cancel");
    if (linkGateCancel && typeof linkGateCancel.addEventListener === "function") {
      linkGateCancel.addEventListener("click", dismissLinkGate);
    }
    const linkGateOk = el("link-gate-ok");
    if (linkGateOk && typeof linkGateOk.addEventListener === "function") {
      linkGateOk.addEventListener("click", () => {
        if (linkGateKind === "confirm") confirmLinkGate();
        else dismissLinkGate();
      });
    }
    const linkGateEl = el("link-gate");
    if (linkGateEl && typeof linkGateEl.addEventListener === "function") {
      linkGateEl.addEventListener("click", event => {
        if (event && event.target === linkGateEl) dismissLinkGate();
      });
    }

    // 任何离开本站的 HTTP(S) 链接都由脚本统一兜底：
    // 动态生成的答主/出处/灵感链接即使没有 data-parent-only，也不会在儿童态直接打开。
    if (typeof document.addEventListener === "function") {
      const onExternalLink = event => {
        if (embeddedInHomeExplore()) return;
        if (event.type === "auxclick" && event.button !== 1) return;
        const link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
        if (!link) return;
        const href = link.getAttribute("href") || "";
        if (!isExternalLinkHref(href, currentPageHref())) return;
        let targetUrl = href;
        try { targetUrl = new URL(href, currentPageHref()).href; } catch {}
        event.preventDefault();
        event.stopPropagation();
        if (typeof event.stopImmediatePropagation === "function") event.stopImmediatePropagation();
        const child = (el("call")?.getAttribute("data-user-mode") || "child") !== "parent";
        showLinkGate(child ? "reminder" : "confirm", targetUrl);
      };
      document.addEventListener("click", onExternalLink, true);
      document.addEventListener("auxclick", onExternalLink, true);
    }

    // 返回键兜底：先关外链提醒 / 设置 / 全屏对话，再收讲稿，而不是直接离开页面。
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", () => {
        const repush = () => {
          if (typeof history !== "undefined" && typeof history.pushState === "function" && typeof location !== "undefined") {
            history.pushState({paResult: true}, "", location.href);
          }
        };
        if (linkGateOpen) { dismissLinkGate(); repush(); return; }
        if (memoryOpen) { setMemoryOpen(false); repush(); return; }
        if (call?.getAttribute("data-chat-full") === "true") { chatClose?.click?.(); repush(); return; }
        if (islandState === "sheet" || islandState === "bubble") collapseIsland();
      });
    }

    // 独立探索页同 ParentGate.vue，连续按住 3 秒后解一道方程。
    // 「先不用，返回儿童模式」/ × / Esc 均可取消；门禁未通过时模式绝不改变。
    const SOLO_GATE_HOLD_MS = 3000;
    const SOLO_GATE_RADIUS = 26;
    const SOLO_GATE_CIRC = 2 * Math.PI * SOLO_GATE_RADIUS;
    let soloGate = null;
    let soloGateState = null;

    function makeSoloQuiz(previous) {
      const pick = limit => Math.floor(Math.random() * limit);
      const pool = Array.from({ length: 12 }, (_, i) => i + 3);
      const options = Array.from({ length: 4 }, () => pool.splice(pick(pool.length), 1)[0]).sort((a, b) => a - b);
      const c = 2 + pick(3);
      const a = c + 2 + pick(4);
      let b = 3 + pick(10);
      if (b === previous?.b) b = b === 12 ? 3 : b + 1;
      // a > c 保证唯一解。题面仅保留系数和候选项，提交时直接代入验证。
      const d = (a - c) * options[pick(options.length)] + b;
      return { a, b, c, d, options };
    }

    function ensureSoloGate() {
      if (soloGate) return soloGate;
      const gate = document.createElement("div");
      gate.className = "solo-gate";
      gate.id = SOLO_GATE_ID;
      gate.setAttribute("role", "dialog");
      gate.setAttribute("aria-modal", "true");
      gate.setAttribute("aria-label", "家长确认");
      gate.hidden = true;
      gate.innerHTML =
        '<div class="solo-gate-card">' +
          '<button type="button" class="solo-gate-x" data-gate="cancel" aria-label="取消">×</button>' +
          '<div class="solo-gate-step" data-step="hold">' +
            '<strong class="solo-gate-title">家长确认</strong>' +
            '<p class="solo-gate-note">请家长按住圆圈 3 秒，再解一道方程。</p>' +
            '<button type="button" class="solo-gate-hold" data-gate="hold" aria-label="按住三秒">' +
              '<svg class="solo-gate-ring" viewBox="0 0 64 64" aria-hidden="true">' +
                '<circle class="solo-gate-ring-track" cx="32" cy="32" r="' + SOLO_GATE_RADIUS + '"></circle>' +
                '<circle class="solo-gate-ring-fill" cx="32" cy="32" r="' + SOLO_GATE_RADIUS + '" ' +
                  'stroke-dasharray="' + SOLO_GATE_CIRC.toFixed(2) + '" stroke-dashoffset="' + SOLO_GATE_CIRC.toFixed(2) + '"></circle>' +
              '</svg>' +
              '<span class="solo-gate-hold-label">按住</span>' +
            '</button>' +
          '</div>' +
          '<div class="solo-gate-step" data-step="quiz" hidden>' +
            '<strong class="solo-gate-title">请选择 x 的值</strong>' +
            '<p class="solo-gate-quiz" data-gate="quiz-text" aria-live="polite"></p>' +
            '<div class="solo-gate-options" data-gate="options"></div>' +
          '</div>' +
          '<p class="solo-gate-hint" data-gate="hint" role="status" hidden></p>' +
          '<button type="button" class="solo-gate-cancel" data-gate="cancel">先不用，返回儿童模式</button>' +
        '</div>';
      document.body.appendChild(gate);

      const state = {
        step: "hold", quiz: makeSoloQuiz(),
        raf: 0, holdTimer: 0, holdStart: 0, holding: false,
        holdBtn: gate.querySelector('[data-gate="hold"]'),
        ringFill: gate.querySelector(".solo-gate-ring-fill"),
        holdStep: gate.querySelector('[data-step="hold"]'),
        quizStep: gate.querySelector('[data-step="quiz"]'),
        quizText: gate.querySelector('[data-gate="quiz-text"]'),
        options: gate.querySelector('[data-gate="options"]'),
        hintEl: gate.querySelector('[data-gate="hint"]')
      };
      soloGate = gate;
      soloGateState = state;

      function setHint(text) {
        if (!state.hintEl) return;
        state.hintEl.textContent = text || "";
        state.hintEl.hidden = !text;
      }
      function renderQuiz() {
        if (!state.quizText || !state.options) return;
        const { a, b, c, d } = state.quiz;
        state.quizText.textContent = a + "x + " + b + " = " + c + "x + " + d;
        state.options.replaceChildren();
        state.quiz.options.forEach(value => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "solo-gate-option";
          b.textContent = "x = " + value;
          b.addEventListener("click", () => chooseAnswer(value));
          state.options.appendChild(b);
        });
      }
      function setProgress(p) {
        const progress = Math.max(0, Math.min(1, p));
        if (state.ringFill) {
          state.ringFill.setAttribute("stroke-dashoffset", (SOLO_GATE_CIRC * (1 - progress)).toFixed(2));
        }
      }
      // 长按完成：rAF 只负责进度环的视觉推进；真正的 3 秒到点由 wall-clock 定时器兜底，
      // 即使后台标签 / 无头浏览器冻结 rAF，也一定进入解题步骤，不会卡在按住态。
      function completeHold() {
        if (!state.holding) return;
        state.holding = false;
        if (state.raf) cancelAnimationFrame(state.raf);
        state.raf = 0;
        if (state.holdTimer) clearTimeout(state.holdTimer);
        state.holdTimer = 0;
        setProgress(1);
        state.step = "quiz";
        setHint("");
        if (state.holdStep) state.holdStep.hidden = true;
        if (state.quizStep) state.quizStep.hidden = false;
        renderQuiz();
      }
      function tick(now) {
        if (!state.holding) return;
        setProgress((now - state.holdStart) / SOLO_GATE_HOLD_MS);
        if ((now - state.holdStart) >= SOLO_GATE_HOLD_MS) { completeHold(); return; }
        state.raf = requestAnimationFrame(tick);
      }
      function startHold() {
        if (state.step !== "hold" || state.holding) return;
        state.holding = true;
        state.holdStart = performance.now();
        setHint("");
        state.raf = requestAnimationFrame(tick);
        state.holdTimer = setTimeout(completeHold, SOLO_GATE_HOLD_MS);
      }
      function stopHold() {
        if (!state.holding) return;
        state.holding = false;
        if (state.raf) cancelAnimationFrame(state.raf);
        state.raf = 0;
        if (state.holdTimer) clearTimeout(state.holdTimer);
        state.holdTimer = 0;
        setProgress(0);
        setHint("请连续按住 3 秒。");
      }
      function chooseAnswer(value) {
        if (state.step !== "quiz") return;
        const { a, b, c, d } = state.quiz;
        if (a * value + b === c * value + d) {
          closeSoloGate(true);
          onSoloGateUnlocked();
          return;
        }
        setHint("答案不对，已换一道新题。");
        state.quiz = makeSoloQuiz(state.quiz);
        renderQuiz();
      }
      function resetGate() {
        state.holding = false;
        if (state.raf) cancelAnimationFrame(state.raf);
        state.raf = 0;
        if (state.holdTimer) clearTimeout(state.holdTimer);
        state.holdTimer = 0;
        state.step = "hold";
        state.quiz = makeSoloQuiz();
        setProgress(0);
        setHint("");
        if (state.holdStep) state.holdStep.hidden = false;
        if (state.quizStep) state.quizStep.hidden = true;
      }

      state.reset = resetGate;
      state.startHold = startHold;
      state.stopHold = stopHold;

      state.holdBtn.addEventListener("pointerdown", event => {
        event.preventDefault();
        if (!event.button) startHold();
      });
      state.holdBtn.addEventListener("keydown", event => {
        if (event.key !== " " && event.key !== "Enter") return;
        event.preventDefault();
        if (!event.repeat) startHold();
      });
      state.holdBtn.addEventListener("keyup", event => {
        if (event.key === " " || event.key === "Enter") stopHold();
      });
      state.holdBtn.addEventListener("blur", stopHold);
      state.holdBtn.addEventListener("pointerleave", stopHold);
      state.holdBtn.addEventListener("contextmenu", event => event.preventDefault());
      // 松手 / 指针取消都视为提前松手：进度清零并提示（与 ParentGate.vue 一致）。
      window.addEventListener("pointerup", stopHold);
      window.addEventListener("pointercancel", stopHold);
      window.addEventListener("blur", stopHold);
      gate.addEventListener("click", event => {
        const cancelBtn = event.target && event.target.closest ? event.target.closest('[data-gate="cancel"]') : null;
        if (cancelBtn) closeSoloGate();
      });
      document.addEventListener("keydown", event => {
        if (event.key === "Escape" && !gate.hidden) closeSoloGate();
      });
      return gate;
    }

    function openSoloGate() {
      const gate = ensureSoloGate();
      soloReview?.suspend();
      if (soloGateState && soloGateState.reset) soloGateState.reset();
      gate.hidden = false;
      const holdBtn = gate.querySelector('[data-gate="hold"]');
      if (holdBtn && typeof holdBtn.focus === "function") {
        try { holdBtn.focus({ preventScroll: true }); } catch { holdBtn.focus(); }
      }
    }

    function closeSoloGate(confirmed = false) {
      if (soloGate) soloGate.hidden = true;
      if (soloGateState && soloGateState.reset) soloGateState.reset();
      if (!confirmed) soloReview?.resume();
    }

    // 独立探索页用非模态卡片说明相同的四步，保留原有定时切换和规则查询。
    let safetyAnim = null;

    function ensureSafetyAnim() {
      if (safetyAnim) return safetyAnim;
      const overlay = document.createElement("div");
      overlay.className = "safety-anim";
      overlay.id = SAFETY_ANIM_ID;
      overlay.setAttribute("role", "status");
      overlay.hidden = true;
      overlay.innerHTML =
        '<div class="safety-anim-card">' +
          '<div class="safety-anim-head"><strong>内容过滤机制</strong><span data-sa="target"></span></div>' +
          '<ol class="safety-anim-layers">' +
            '<li class="sa-layer" style="--li:0"><span class="sa-layer-no">1</span><div><b>规则检查</b><small data-sa="rules"></small></div></li>' +
            '<li class="sa-layer" style="--li:1"><span class="sa-layer-no">2</span><div><b>年龄适配</b><small data-sa="ages"></small></div></li>' +
            '<li class="sa-layer" style="--li:2"><span class="sa-layer-no">3</span><div><b>语境复核</b><small>结合前后文判断</small></div></li>' +
            '<li class="sa-layer" style="--li:3"><span class="sa-layer-no">4</span><div><b>结果处理</b><small>必要时换个说法</small></div></li>' +
          '</ol>' +
        '</div>';
      document.body.appendChild(overlay);
      safetyAnim = overlay;
      return overlay;
    }

    async function playSafetyFilterAnimation(targetMode) {
      const overlay = ensureSafetyAnim();
      const rules = overlay.querySelector('[data-sa="rules"]');
      const ages = overlay.querySelector('[data-sa="ages"]');
      overlay.querySelector('[data-sa="target"]').textContent =
        targetMode === "parent" ? "正在切换到家长模式" : "正在切回儿童模式";
      rules.textContent = "检查个人隐私等内容";
      ages.textContent = "按孩子年龄给出提示";
      overlay.hidden = false;
      overlay.classList.add("is-playing");
      const controller = typeof AbortController === "function" ? new AbortController() : null;
      const timeout = setTimeout(() => controller?.abort(), SAFETY_FETCH_MS);
      Promise.resolve().then(() => fetch(SAFETY_RULES_URL, { cache: "no-store", signal: controller?.signal }))
        .then(res => res.ok ? res.json() : null)
        .then(data => {
          if (!data || controller?.signal.aborted || overlay.hidden) return;
          if (Array.isArray(data.categories) && data.categories.length) {
            rules.textContent = "检查隐私等 " + data.categories.length + " 类内容";
          }
          if (Array.isArray(data.age_range) && data.age_range.length === 2 && data.age_range.every(Number.isInteger)) {
            ages.textContent = "面向 " + data.age_range.join("–") + " 岁孩子";
          }
        }).catch(() => {}).finally(() => clearTimeout(timeout));
      await new Promise(resolve => setTimeout(resolve, SAFETY_ANIM_MS));
      controller?.abort();
      overlay.hidden = true;
      overlay.classList.remove("is-playing");
    }

    // 真正提交模式：写同一份 localStorage 偏好（保留其它字段）、写 <html> 与 #call 属性、
    // 派发 pointatlas:mode-changed；现有监听会调 applyUserMode（看山敬礼 + 提示 + 标题/按钮同步）。
    function commitSoloMode(next) {
      const mode = next === "parent" ? "parent" : "child";
      try {
        const raw = JSON.parse(localStorage.getItem(USER_MODE_PREFS_KEY) || "{}");
        const prefs = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
        prefs.mode = mode;
        localStorage.setItem(USER_MODE_PREFS_KEY, JSON.stringify(prefs));
      } catch {}
      if (document.documentElement) document.documentElement.setAttribute("data-user-mode", mode);
      window.dispatchEvent(new CustomEvent("pointatlas:mode-changed", { detail: { mode } }));
    }

    function onSoloGateUnlocked() {
      if (soloModeSwitching) return;
      soloModeSwitching = true;
      playSafetyFilterAnimation("parent").then(() => {
        commitSoloMode("parent");
        soloModeSwitching = false;
      });
    }

    let soloReview = null;
    function initSoloModeEntry() {
      const btn = el(SOLO_MODE_BTN_ID);
      if (!btn) return;   // 主页只注入 #call，顶栏模式钮不存在，不绑任何事件
      btn.addEventListener("click", () => {
        if (soloModeSwitching) return;
        const callEl = el("call");
        const current = (callEl && callEl.getAttribute("data-user-mode")) || readUserMode();
        if (current === "parent") {
          // 家长态点一下直接切回儿童，不需要门禁
          soloModeSwitching = true;
          soloReview?.suspend();
          playSafetyFilterAnimation("child").then(() => {
            commitSoloMode("child");
            soloModeSwitching = false;
          });
        } else {
          openSoloGate();
        }
      });
    }
    initSoloModeEntry();
    function initSoloHealth() {
      if (homeClient || !call.hasAttribute?.("data-solo-check") || !el("solo-surface")?.contains?.(call)) return;
      const surface = el("solo-surface");
      const nav = surface.querySelector(".solo-topbar");
      const dialog = el("solo-moderation");
      const pending = el("solo-checking");
      call.inert = nav.inert = true;
      surface.inert = false;
      pending.hidden = false;
      setExploreRestricted(true);
      import("/assets/solo-gate.mjs").then(({ mountSoloGate }) => {
        soloReview = mountSoloGate({ call, nav, dialog, pending, openSoloGate, setExploreRestricted });
      }).catch(() => {
        // 旧静态部署缺少门禁模块时保持锁定，提供同样受保护的主页入口。
        pending.hidden = true;
        dialog.addEventListener("cancel", event => event.preventDefault());
        el("solo-review-parent").addEventListener("click", () => location.assign("/home/"));
        if (!dialog.open) dialog.showModal();
      });
    }

    atlasItems = readAtlas();
    renderAtlas();
    if (typeof navigator !== "undefined" && navigator.onLine === false) setNet("offline");
    loadHotInspirations();
    loadZhihuOAuthStatus();
    renderSpeechToggle();
    renderFloatToggle();
    initFloating();
    // The Vue home shows the model on entry. The standalone page can defer it.
    if (homeClient?.controls && !window.navigator?.connection?.saveData) {
      startMascot3d();
    } else if (typeof window.requestIdleCallback === "function") {
      const connection = window.navigator?.connection;
      if (connection?.saveData || /^(slow-2g|2g|3g)$/.test(connection?.effectiveType || "")) {
        window.addEventListener("pointerdown", startMascot3d, {once: true});
      } else {
        const schedule = () => window.requestIdleCallback(startMascot3d, {timeout: 3000});
        if (document.readyState === "complete") schedule();
        else window.addEventListener("load", schedule, {once: true});
      }
    } else {
      startMascot3d();
    }
    pollQuestTip();
    avatar.setAttribute("data-away", "false");
    avatar.setAttribute("data-moving", "false");
    avatar.setAttribute("data-facing", "right");
    setIslandState("intro");
    parkMascot();
    renderTrail();
    actions();
    showMedia();
    hideMediaGate();
    el("media-gate-agree")?.addEventListener("click", () => {
      if (pendingCameraGate) { pendingCameraGate.allow(); return; }
      requestMedia("both", false, true);
    });
    el("media-gate-mic")?.addEventListener("click", () => {
      if (pendingCameraGate) { pendingCameraGate.allow(); return; }
      requestMedia("mic", false, true);
    });
    el("media-gate-cam")?.addEventListener("click", () => {
      if (pendingCameraGate) { pendingCameraGate.allow(); return; }
      requestMedia("cam", false, true);
    });
    el("media-gate-close")?.addEventListener("click", () => {
      if (pendingCameraGate) { pendingCameraGate.deny(); return; }
      mediaDeferred = true;
      try { document.cookie = "pa_media_deferred=1; path=/; max-age=86400; SameSite=Lax"; } catch {}
      if (!isLive()) stopCamera();
      hideMediaGate();
    });
    el("frame-select")?.addEventListener("click", () => el("upload").click());

    // ── Apple 风格物体选中浮起动效（暖金流光，非彩虹色）────────────
    // 浏览器默认启用（可用 ?marquee=0 关闭；带 ?marquee=1 时额外展示调试耗时 HUD）。
    // 若本机已部署 u2netp.onnx 则实时整图抠出精确主体轮廓；未部署或超时自动退回后端 region 区域聚焦。
    //
    // 模型 + ORT WASM 合计约 26 MB，只有真的指了一处才用得上：改成「首次指画面时才加载」，
    // 首屏不再为它拉 26 MB（原来启动即加载，把首屏拖成 400ms+ 的长任务）。
    // ?marquee=now 可恢复启动即加载（调试 / 对比首屏用）。
    const marqueeQuery = String((typeof location !== "undefined" && location.search) || "");
    const marqueeDisabled = /[?&]marquee=0(&|$)/.test(marqueeQuery);
    const marqueeEager = /[?&]marquee=now(&|$)/.test(marqueeQuery);
    // 此刻脚本还在同步执行，currentScript 有效；延后到点击时再取就取不到了
    const marqueeBase = ((document.currentScript && document.currentScript.src) || "").replace(/[^/]*$/, "") || "/assets/";
    let marqueeLoading = false;
    function ensureMarquee() {
      if (marqueeDisabled || marquee || marqueeLoading) return;
      if (typeof document.createElementNS !== "function") return;   // 浏览器不支持动态模块：保持原有圈选
      marqueeLoading = true;
      const found = /[?&]budget=(\d+)/.exec(marqueeQuery);
      const budgetMs = found ? Math.max(200, Number(found[1]) || 2500) : 2500;
      const devMatch = /[?&]device=(wasm|webgpu)(&|$)/i.exec(marqueeQuery);
      const forcedDevice = devMatch ? devMatch[1].toLowerCase() : "";
      const sizeMatch = /[?&]size=(\d+)/.exec(marqueeQuery);
      const targetSize = sizeMatch ? Number(sizeMatch[1]) : 320;
      const showHud = /[?&]marquee(=1)?(&|$)/.test(marqueeQuery);
      import(marqueeBase + "marquee.js").then(mod => {
        marquee = mod.createMarquee({
          photo, img: subject, stage,
          getPoint: () => keyboardPoint || point,
          getHotspots: () => photoHotspots,
          segmentation: call.getAttribute("data-segmentation") !== "off",
          budgetMs, forcedDevice, targetSize, showHud,
        });
        window.__marquee = marquee;
        marquee.sync();
      }).catch(() => { marqueeLoading = false; });   // 加载失败就当没这层效果，不影响探索
    }
    if (marqueeEager) ensureMarquee();
    initSoloHealth();
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      imageArea,
      imagePoint,
      safeSourceUrl,
      isExternalLinkHref,
      imageError,
      uploadCopy,
      makeClock,
      parseSseEvents,
      encodeWav16k
    };
  }
  if (typeof document !== "undefined") start();
})();
