"use strict";

(() => {
  const SAMPLES = {
    ticket: {filename: "sample-ticket.png", name: "旧车票", alt: "探索示例：一张带有检票孔的车票",
      hint: "试试点车票上的「北京站」", prompt: "站名、圆孔、车票上的字，你对哪一处好奇？也可以换成自己的照片。"},
    cat: {filename: "sample-cat.png", name: "小猫", alt: "探索示例：一只小猫的脸部特写",
      hint: "试试点小猫脸上的一处细节", prompt: "看看小猫的脸，你想指给看山看哪一处？"},
    coffee: {filename: "sample-coffee.png", name: "咖啡杯", alt: "探索示例：桌上的咖啡杯和杯碟",
      hint: "试试点杯子或杯碟", prompt: "从杯沿到杯碟，你对哪里好奇？"},
    astronaut: {filename: "sample-astronaut.png", name: "宇航员", alt: "探索示例：身穿航天服的宇航员",
      hint: "试试点航天服上的细节", prompt: "仔细看看宇航员的装备，你想了解哪一处？"}
  };
  const IMAGE_MIMES = ["image/jpeg", "image/png", "image/webp"];
  const MOOD_META = {
    ready:   {pose: "/assets/kanshan-front.png",   status: "北极狐探索伙伴 · 等你指一指"},
    loading: {pose: "/assets/kanshan-side.png",    status: "正在摆好图片…"},
    looking: {pose: "/assets/kanshan-profile.png", status: "凑近细看中 · 正在查知乎"},
    story:   {pose: "/assets/kanshan-front.png",   status: "找到一段知乎亲历故事"},
    science: {pose: "/assets/kanshan-front.png",   status: "找到一条知乎科普发现"},
    curious: {pose: "/assets/kanshan-side.png",    status: "歪头想一想 · 可以换个点或改名称"},
    stopped: {pose: "/assets/kanshan-front.png",   status: "歇一下 · 随时可以再指"},
    error:   {pose: "/assets/kanshan-side.png",    status: "暂时没连上，再试一次吧"}
  };
  const GREETINGS = [
    "点一下图片，我立刻飞过去看！",
    "按住我可以带我到处飞哦～",
    "换一张你拍的照片也行！",
    "好奇的话，点好还能继续追问我～"
  ];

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
        note.mode === "story" ? "#a63b17" : "#173c7a");
      addLines(note.text, "19px sans-serif", 28, "#332f29", 3);
      const credit = [note.author, note.title && "《" + note.title + "》"].filter(Boolean).join(" · ");
      if (credit) addLines("知乎 · " + credit, "16px sans-serif", 24, "#1456b8");
      y += 22;
    }
    const totalHeight = Math.ceil(y + padding + 20);
    canvas.setAttribute("width", String(width));
    canvas.setAttribute("height", String(totalHeight));
    // Warm archival paper base & inner field-journal sheet
    ctx.fillStyle = "#f7f3ea";
    ctx.fillRect(0, 0, width, totalHeight);
    ctx.fillStyle = "#e2d9c6";
    ctx.fillRect(18, 18, width - 36, totalHeight - 36);
    ctx.fillStyle = "#fffdf8";
    ctx.fillRect(20, 20, width - 40, totalHeight - 40);
    // Top journal ribbon: Zhihu blue + story terracotta accent
    ctx.fillStyle = "#0066ff";
    ctx.fillRect(20, 20, Math.round((width - 40) * 0.72), 6);
    ctx.fillStyle = "#d85a2b";
    ctx.fillRect(20 + Math.round((width - 40) * 0.72), 20, width - 40 - Math.round((width - 40) * 0.72), 6);
    // Masthead title & Liu Kanshan seal
    ctx.fillStyle = "#221f1a";
    ctx.font = "bold 30px sans-serif";
    ctx.fillText("指间万象 · 我的发现手记", padding, 66);
    ctx.fillStyle = "#7a7265";
    ctx.font = "15px sans-serif";
    ctx.fillText("刘看山的自然发现手记 · 每一条发现都有知乎真实出处", padding, 92);
    if (seal.complete !== false && seal.naturalWidth > 0 && seal.naturalHeight > 0) {
      const stamp = imageArea({left: width - padding - 68, top: 30, width: 68, height: 70},
        seal.naturalWidth, seal.naturalHeight);
      ctx.drawImage(seal, stamp.left, stamp.top, stamp.width, stamp.height);
    }
    // Warm linen mat behind real photo (clean framing for portrait, square & landscape)
    ctx.fillStyle = "#efe9dc";
    ctx.fillRect(padding, 112, contentWidth, photoHeight);
    ctx.fillStyle = "#fffdf8";
    ctx.fillRect(photo.left - 4, photo.top - 4, photo.width + 8, photo.height + 8);
    ctx.drawImage(subject, photo.left, photo.top, photo.width, photo.height);
    // Colored enamel discovery pins matching story/science modes
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = "bold 16px sans-serif";
    for (const [index, note] of notes.entries()) {
      const x = photo.left + note.x * photo.width;
      const py = photo.top + note.y * photo.height;
      ctx.fillStyle = note.mode === "story" ? "#d85a2b" : "#0066ff";
      ctx.beginPath();
      ctx.arc(x, py, 14, 0, Math.PI * 2);
      ctx.fill();
      if (typeof ctx.stroke === "function") {
        ctx.strokeStyle = "#fffdf8";
        ctx.lineWidth = 2.5;
        ctx.stroke();
      }
      ctx.fillStyle = "#ffffff";
      ctx.fillText(String(index + 1), x, py);
    }
    // Subtle hairline dividers & field-journal notes
    ctx.fillStyle = "#ece4d4";
    for (const dy of dividers) ctx.fillRect(padding, dy, contentWidth, 1);
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    for (const row of rows) {
      ctx.fillStyle = row.color;
      ctx.font = row.font;
      ctx.fillText(row.line, padding, row.y);
    }
    ctx.fillStyle = "#ece4d4";
    ctx.fillRect(padding, totalHeight - 52, contentWidth, 1);
    ctx.fillStyle = "#8a8173";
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
    const sample = el("sample");
    const subject = el("subject");
    const surface = el("surface");
    const marker = el("marker");
    const regionBox = el("region-box");
    const regionTag = el("region-tag");
    const pins = el("photo-pins");
    const saveNote = el("save-note");
    const qaThread = el("qa-thread");
    const stage = el("stage");
    const guide = el("guide");
    const avatar = el("avatar");
    const kanshanStage = el("kanshan-stage");
    const kanshanBody = el("kanshan-body");
    const whisperEl = el("kanshan-whisper");
    const floatToggle = el("float-toggle");
    const retry = el("retry");
    const stop = el("stop");
    const question = el("question");
    const speechButton = el("read-aloud");
    const synth = window.speechSynthesis;
    const canSpeak = !!synth && typeof window.SpeechSynthesisUtterance === "function";
    const canUseCustomVoice = speechButton.getAttribute("data-remote-tts") === "true"
      && typeof window.Audio === "function" && typeof AbortController === "function";
    const hasMotion = typeof window.requestAnimationFrame === "function" && typeof window.innerWidth === "number";

    let tokenPromise;
    let imageController;
    let pointController;
    let currentFile = null;
    let previewUrl = "";
    let ready = false;
    let point = null;
    let keyboardPoint = null;
    let currentRegion = null;
    let currentLabel = "";
    let selectedSample = "ticket";
    let notes = [];
    let nextNoteOrder = 1;
    let noteButtons = [];
    let conversation = [];
    let busy = false;
    let speakEnabled = false;
    let speech = null;
    let remoteSpeech = null;
    let responseText = "";
    let responseSelection = null;
    let zoomed = false;
    let retryAction = null;
    let editingName = false;
    let missingName = false;
    let correctedName = "";
    let currentMood = "ready";
    let whisperTimer = null;
    let hopTimer = null;
    let greetIndex = 0;

    // ── Floating Liu Kanshan Companion Engine ────────────────────────
    let followEnabled = true;
    let pinnedByDrag = false;
    let dragging = false;
    let dragMoved = false;
    let dragStart = null;
    let dragBase = {x: 0, y: 0};
    let hoverBoard = false;
    let pointerPos = null;
    let curX = 0;
    let curY = 0;
    let targetX = 0;
    let targetY = 0;
    let floatReady = false;
    let floatFramePending = false;
    let floatTargetDirty = false;
    let lastTick = 0;
    let reducedMotion = false;

    function stageCenter() {
      const rect = kanshanStage.getBoundingClientRect();
      return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2};
    }

    function clampDelta(dx, dy, center = stageCenter()) {
      const padX = window.innerWidth <= 760 ? 52 : 76;
      const padTop = 92;
      const padBottom = 86;
      const absX = Math.max(padX, Math.min(window.innerWidth - padX, center.x + dx));
      const absY = Math.max(padTop, Math.min(window.innerHeight - padBottom, center.y + dy));
      return {x: absX - center.x, y: absY - center.y};
    }

    function pointClientCoords(position) {
      const area = actualArea();
      if (!position || !area) return null;
      return {x: area.left + position.x * area.width, y: area.top + position.y * area.height};
    }

    function syncFloatTarget() {
      if (!hasMotion || dragging || pinnedByDrag) return;
      const compact = window.innerWidth <= 900;
      const center = stageCenter();
      const peeking = !compact && followEnabled && hoverBoard && ready && !busy;
      avatar.setAttribute("data-peeking", String(peeking));

      if (followEnabled && !compact && point && currentMood === "looking") {
        const pt = pointClientCoords(point);
        if (pt) {
          const onLeftHalf = pt.x < window.innerWidth * 0.50;
          const desiredX = pt.x + (onLeftHalf ? 110 : -110);
          const desiredY = pt.y - 12;
          const next = clampDelta(desiredX - center.x, desiredY - center.y, center);
          targetX = next.x;
          targetY = next.y;
          avatar.setAttribute("data-face", center.x + next.x >= pt.x ? "left" : "right");
          return;
        }
      }
      if (peeking && pointerPos) {
        // Lean eagerly across toward the photo while tracking pointer Y height
        const dy = Math.max(-44, Math.min(110, (pointerPos.y - center.y) * 0.45));
        const next = clampDelta(-68, dy, center);
        targetX = next.x;
        targetY = next.y;
        avatar.setAttribute("data-face", "left");
        return;
      }
      if (followEnabled && !compact && pointerPos && !busy) {
        // Gentle weightless parallax drift in Kanshan's open right-half sky
        const dx = ((pointerPos.x / window.innerWidth) - 0.65) * 34;
        const dy = ((pointerPos.y / window.innerHeight) - 0.38) * 26;
        const next = clampDelta(dx, dy, center);
        targetX = next.x;
        targetY = next.y;
      } else {
        targetX = 0;
        targetY = 0;
      }
      avatar.setAttribute("data-face", "left");
    }

    function scheduleFloat(updateTarget = true) {
      if (!floatReady) return;
      if (updateTarget) floatTargetDirty = true;
      if (floatFramePending) return;
      floatFramePending = true;
      window.requestAnimationFrame(stepFloat);
    }

    function stepFloat(now) {
      floatFramePending = false;
      if (floatTargetDirty && !dragging) syncFloatTarget();
      floatTargetDirty = false;
      const dt = lastTick ? Math.min(0.05, (now - lastTick) / 1000) : 0.016;
      const ease = dragging || reducedMotion ? 1 : (1 - Math.exp(-dt * 6.8));
      const prevX = curX;
      curX += (targetX - curX) * ease;
      curY += (targetY - curY) * ease;
      // CSS offsets render at one decimal place. Finish exactly at the target
      // and level the bank before releasing the animation frame.
      const settled = Math.abs(targetX - curX) < 0.05 && Math.abs(targetY - curY) < 0.05;
      if (settled) { curX = targetX; curY = targetY; }
      const vx = (curX - prevX) / Math.max(dt, 0.008);
      const bank = reducedMotion ? 0 : Math.max(-13, Math.min(13, vx * 0.017));
      avatar.style.setProperty("--dx", curX.toFixed(1) + "px");
      avatar.style.setProperty("--dy", curY.toFixed(1) + "px");
      avatar.style.setProperty("--bank", bank.toFixed(2) + "deg");
      if (!settled || Math.abs(bank) >= 0.005) {
        lastTick = now;
        scheduleFloat(false);
      } else {
        lastTick = 0;
      }
    }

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
      if (typeof setTimeout === "function") {
        hopTimer = setTimeout(() => avatar.setAttribute("data-hop", "false"), 420);
      }
    }

    function renderFloatToggle() {
      floatToggle.setAttribute("aria-pressed", String(followEnabled));
      floatToggle.textContent = followEnabled ? "飘动" : "安静";
      floatToggle.title = followEnabled ? "刘看山正在随你飘动，点击可改为安静停靠" : "点击让刘看山恢复飘动跟随";
    }

    floatToggle.addEventListener("click", () => {
      followEnabled = !followEnabled;
      pinnedByDrag = false;
      renderFloatToggle();
      scheduleFloat();
      triggerHop();
      setWhisper(followEnabled ? "我又可以到处飘啦！" : "好，我安安静静陪着你～", 2400);
    });

    function initFloating() {
      if (!hasMotion) return;
      if (typeof window.matchMedia === "function") {
        reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      }
      avatar.style.setProperty("--dx", "0px");
      avatar.style.setProperty("--dy", "0px");
      avatar.style.setProperty("--bank", "0deg");
      floatReady = true;

      scheduleFloat();

      window.addEventListener("pointermove", event => {
        if (event.pointerType === "touch" && !dragging) return;
        pointerPos = {x: event.clientX, y: event.clientY};
        if (dragging && dragStart) {
          const dx = event.clientX - dragStart.x;
          const dy = event.clientY - dragStart.y;
          if (!dragMoved && Math.hypot(dx, dy) > 6) {
            dragMoved = true;
            pinnedByDrag = true;
            avatar.setAttribute("data-dragging", "true");
            setWhisper("起飞啦～", 0);
          }
          if (dragMoved) {
            const next = clampDelta(dragBase.x + dx, dragBase.y + dy);
            targetX = next.x;
            targetY = next.y;
          }
        }
        scheduleFloat();
      });

      const finishDrag = () => {
        if (!dragging) return;
        const wasDragged = dragMoved;
        dragging = false;
        dragStart = null;
        avatar.setAttribute("data-dragging", "false");
        if (wasDragged) {
          setWhisper("我就飘在这儿陪你～", 2200);
        }
        scheduleFloat();
      };
      window.addEventListener("pointerup", finishDrag);
      window.addEventListener("pointercancel", finishDrag);
      window.addEventListener("resize", () => {
        if (pinnedByDrag) {
          const clamped = clampDelta(targetX, targetY);
          targetX = clamped.x;
          targetY = clamped.y;
        }
        scheduleFloat();
      });
      window.addEventListener("scroll", scheduleFloat, {capture: true, passive: true});

      surface.addEventListener("pointerenter", event => {
        if (event.pointerType === "touch") return;
        hoverBoard = true;
        pointerPos = {x: event.clientX, y: event.clientY};
        scheduleFloat();
        if (followEnabled && !pinnedByDrag && ready && !busy && window.innerWidth > 900) {
          setWhisper("想看这里吗？", 1800);
        }
      });
      surface.addEventListener("pointermove", event => {
        if (event.pointerType === "touch" || hoverBoard || busy || !ready) return;
        const pt = pointClientCoords(point);
        if (!pt || Math.hypot(event.clientX - pt.x, event.clientY - pt.y) > 22) {
          hoverBoard = true;
          pointerPos = {x: event.clientX, y: event.clientY};
        }
      });
      surface.addEventListener("pointerleave", () => {
        hoverBoard = false;
        scheduleFloat();
      });

      kanshanBody.addEventListener("pointerdown", event => {
        if (event.button && event.button !== 0) return;
        dragging = true;
        dragMoved = false;
        dragStart = {x: event.clientX, y: event.clientY};
        dragBase = {x: curX, y: curY};
      });

      kanshanBody.addEventListener("click", () => {
        if (dragMoved) {
          dragMoved = false;
          return;
        }
        triggerHop();
        if (pinnedByDrag) {
          pinnedByDrag = false;
          scheduleFloat();
          setWhisper("飘回原位啦！", 2200);
          return;
        }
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

    function showNote(label, heading, body) {
      el("reply-label").textContent = label;
      el("reply-heading").textContent = heading;
      el("reply").textContent = body;
    }

    function setMood(mood, position = null) {
      currentMood = mood;
      const info = MOOD_META[mood] || MOOD_META.ready;
      guide.setAttribute("data-mood", mood);
      stage.setAttribute("data-mood", mood);
      avatar.setAttribute("data-mood", mood);
      el("guide-status").textContent = info.status;
      avatar.setAttribute("data-pose", info.pose);
      const lean = position
        ? ((position.y - 0.5) * 9 - 2)
        : mood === "curious" ? -5 : 0;
      avatar.style.setProperty("--lean", lean.toFixed(2) + "deg");
      scheduleFloat();
    }

    function renderTrail() {
      const bar = el("trail-bar");
      const list = el("trail-list");
      const caption = el("trail-caption");
      list.replaceChildren();
      pins.replaceChildren();
      noteButtons = [];
      saveNote.hidden = !notes.length;
      if (!notes.length) {
        if (!currentFile) {
          bar.hidden = false;
          bar.setAttribute("data-empty", "sample");
          caption.textContent = SAMPLES[selectedSample].hint;
        } else {
          bar.hidden = true;
          bar.setAttribute("data-empty", "none");
        }
        return;
      }
      bar.hidden = false;
      bar.setAttribute("data-empty", "false");
      caption.textContent = "我在这张图上发现了";
      for (const note of notes) {
        const chip = document.createElement("button");
        const pin = document.createElement("button");
        chip.textContent = note.detail;
        const revisit = () => explore({x: note.x, y: note.y}, note.correctedName, {rename: !!note.correctedName});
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
          prompt.textContent = "我问 · " + item.message;
          row.append(prompt);
        }
        const answer = document.createElement("p");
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
        el("upload-error").textContent = downloadNotes(subject, el("kanshan"), noteButtons.map(item => item.note));
      } catch {
        el("upload-error").textContent = "暂时无法导出手记，可以截屏留念。";
      }
    });

    function actions() {
      stop.hidden = !(busy || speech || remoteSpeech);
      retry.hidden = !retryAction;
      surface.disabled = !ready;
      question.disabled = !(ready && point) || busy;
      el("ask").disabled = question.disabled || !question.value.trim();
      guide.setAttribute("data-busy", String(busy));
      guide.setAttribute("data-speaking", String(!!speech));
      avatar.setAttribute("data-busy", String(busy));
      avatar.setAttribute("data-speaking", String(!!speech));
      stage.setAttribute("data-busy", String(busy));
      marker.setAttribute("data-busy", String(busy));
    }

    function setNameInput(active) {
      editingName = active;
      el("question-form").setAttribute("data-editing-name", String(active));
      question.placeholder = active ? "输入你指的物品或部位名称" : "指好后，还可以在这里问…";
      el("question-label").textContent = active ? question.placeholder : "关于这个细节，你还想问什么？";
      el("ask").setAttribute("aria-label", active ? "按这个名称探索" : "发送问题");
      el("name-detail").textContent = missingName ? "填写名称" : active ? "取消改名" : "改名称";
    }

    function clearEvidence() {
      el("options").replaceChildren();
      el("sources").replaceChildren();
      el("source-box").hidden = true;
      el("source-box").open = false;
      responseText = "";
      responseSelection = null;
      currentRegion = null;
      currentLabel = "";
      regionBox.hidden = true;
      el("zoom-detail").hidden = true;
      el("name-detail").hidden = true;
      missingName = false;
      setNameInput(false);
    }

    function discardRemoteSpeech() {
      const active = remoteSpeech;
      if (!active) return;
      remoteSpeech = null;
      active.controller.abort();
      if (active.audio) {
        active.audio.onended = active.audio.onerror = null;
        active.audio.pause();
        URL.revokeObjectURL(active.url);
      }
    }

    function silence() {
      discardRemoteSpeech();
      if (speech) {
        speech.onend = speech.onerror = null;
        speech = null;
      }
      if (canSpeak) synth.cancel();
      actions();
    }

    function readInBrowser(text) {
      if (!canSpeak) {
        el("speech-status").textContent = "定制语音暂时不可用，可以先读文字。";
        return;
      }
      const utterance = new window.SpeechSynthesisUtterance(text);
      el("speech-status").textContent = "";
      utterance.lang = "zh-CN";
      utterance.rate = 0.95;
      const voice = synth.getVoices().find(item => /^zh(?:[-_]CN|[-_]Hans|$)/i.test(item.lang));
      if (voice) utterance.voice = voice;
      utterance.onend = () => {
        if (speech !== utterance) return;
        speech = null;
        actions();
      };
      utterance.onerror = event => {
        if (speech !== utterance) return;
        utterance.onend();
        if (event.error === "interrupted" || event.error === "canceled") return;
        speakEnabled = false;
        el("speech-status").textContent = "这次没能朗读。可以再点一次开声音，或直接读文字。";
        renderSpeechToggle();
      };
      speech = utterance;
      synth.speak(utterance);
      actions();
    }

    async function readWithCustomVoice(text, stamp) {
      const active = {controller: new AbortController(), audio: null, url: ""};
      remoteSpeech = active;
      actions();
      el("speech-status").textContent = "正在生成语音…";
      const current = () => remoteSpeech === active && clock.current(stamp);
      const finish = () => {
        if (!current()) return;
        discardRemoteSpeech();
        actions();
      };
      const fallback = () => {
        if (!current()) return;
        finish();
        readInBrowser(text);
      };
      try {
        const token = await sessionToken();
        if (!current()) return;
        const response = await request("/speech", {body: stamp, token, signal: active.controller.signal});
        if (!response.ok) throw new Error("custom voice unavailable");
        const wav = await response.blob();
        if (!current()) return;
        active.url = URL.createObjectURL(wav);
        active.audio = new window.Audio(active.url);
        active.audio.onended = finish;
        active.audio.onerror = fallback;
        await active.audio.play();
        if (current()) el("speech-status").textContent = "";
      } catch (error) {
        fallback();
      }
    }

    function read(text) {
      if (!speakEnabled || !text.trim()) return;
      silence();
      if (canUseCustomVoice && responseSelection && text === responseText && clock.current(responseSelection)) {
        readWithCustomVoice(text, responseSelection);
      } else {
        readInBrowser(text);
      }
    }

    function renderSpeechToggle() {
      const anyVoice = canSpeak || canUseCustomVoice;
      speechButton.disabled = !anyVoice;
      speechButton.setAttribute("aria-pressed", String(speakEnabled));
      speechButton.textContent = !anyVoice ? "仅文字" : speakEnabled ? "关声音" : "开声音";
      speechButton.title = !anyVoice ? "当前浏览器未提供语音朗读" : speakEnabled ? "关闭自动朗读" : "听刘看山朗读";
    }

    speechButton.addEventListener("click", () => {
      speakEnabled = !speakEnabled;
      renderSpeechToggle();
      if (speakEnabled) read(responseText || (busy ? "我在找线索。" : el("reply").textContent));
      else silence();
    });

    function actualArea() {
      return imageArea(subject.getBoundingClientRect(), subject.naturalWidth, subject.naturalHeight);
    }

    function mark(position) {
      const area = actualArea();
      const parent = el("photo").getBoundingClientRect();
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
      el("photo").style.overflow = zoomed ? "hidden" : "";
      el("full-view").hidden = !zoomed;
      mark(keyboardPoint || point);
    }

    el("zoom-detail").addEventListener("click", () => {
      if (!ready || !point) return;
      setZoom(point);
      el("zoom-detail").hidden = true;
      el("stage-hint").textContent = "图放大了，再点一次你想看的地方";
      surface.focus();
    });
    el("full-view").addEventListener("click", () => {
      setZoom(null);
      el("zoom-detail").hidden = !missingName;
      el("stage-hint").textContent = "点一下图上的细节";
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

    function sessionToken() {
      if (!tokenPromise) {
        tokenPromise = post("/session", {}).then(data => {
          if (!data.token) throw new Error("未能开启探索，请再试一次。");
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
        el("stage-hint").textContent = "等看山看图";
        setWhisper("你的图片排好队了。", 0);
      } else if (event === "stage" && data.stage === "vision") {
        showNote("正在识图", "正在辨认你指的这一处细节…", "");
        el("stage-hint").textContent = "正在辨认你指的这一处细节…";
        setWhisper("让我凑近看看这里…", 0);
      } else if (event === "recognized") {
        setDetail(data.detail || "");
        currentRegion = validRegion(data.region);
        mark(point);
        showNote("已认出细节", currentLabel, "正在去知乎翻找写过它的作者和原文…");
        el("stage-hint").textContent = "已认出细节 · " + currentLabel;
        setWhisper("认出来啦，是「" + currentLabel + "」！我去知乎翻翻…", 0);
      } else if (event === "searching") {
        showNote("正在查知乎", currentLabel, "检索词 · " + data.query);
        el("stage-hint").textContent = "正在查知乎";
        setWhisper("我在知乎找「" + data.query + "」…", 0);
      } else if (event === "matched") {
        showNote("已找到出处", data.title, data.author ? "正在读知乎作者「" + data.author + "」的原文。" : "正在读这篇知乎原文。");
        el("stage-hint").textContent = "已找到出处";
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
      silence();
    }

    function loadSample(id) {
      selectedSample = id;
      el("upload-error").textContent = "";
      return loadImage(null);
    }

    async function loadImage(file, restoring = false) {
      const stamp = clock.image();
      if (imageController) imageController.abort();
      imageController = typeof AbortController === "function" ? new AbortController() : null;
      const signal = imageController?.signal;
      const example = SAMPLES[selectedSample];
      const sampleUrl = "/assets/" + example.filename;
      ready = false;
      currentFile = file;
      correctedName = "";
      if (!restoring) {
        notes = [];
        nextNoteOrder = 1;
        clearConversation();
      }
      el("speech-status").textContent = "";
      invalidatePoint();
      clearEvidence();
      keyboardPoint = point = null;
      renderTrail();
      setZoom(null);
      question.value = "";
      marker.hidden = true;
      setMood("loading");
      setWhisper("");
      sample.hidden = !file;
      el("formats").hidden = !!file;
      for (const id of Object.keys(SAMPLES)) {
        const button = el("sample-" + id);
        const active = String(!file && id === selectedSample);
        button.setAttribute("aria-pressed", active);
        button.setAttribute("data-active", active);
      }
      subject.setAttribute("alt", file ? "你选来探索的图片" : example.alt);
      el("file-name").textContent = file ? file.name : "示例 · " + example.name;
      el("stage-hint").textContent = "正在准备图片…";
      showNote("准备中", "一起看看这张图。", "等图片准备好，就可以指给我看。");
      actions();
      try {
        if (previewUrl && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(previewUrl);
        previewUrl = "";
        if (file) {
          if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
            throw new Error("这个浏览器无法预览上传的图片，可以先选择示范图片。");
          }
          previewUrl = URL.createObjectURL(file);
        }
        subject.setAttribute("src", previewUrl || sampleUrl);
        const token = await sessionToken();
        if (!clock.current(stamp)) return;
        let blob = file;
        if (!blob) {
          const res = await fetch(sampleUrl, {signal});
          if (!res.ok) throw new Error("示例图片暂时无法打开，可以换一张自己的图。");
          blob = await res.blob();
        }
        if (!clock.current(stamp)) return;
        if (typeof FormData !== "function") throw new Error("这个浏览器无法上传探索图片。");
        const form = new FormData();
        form.append("version", String(stamp.version));
        form.append("file", blob, file ? file.name : example.filename);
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
        ready = true;
        setMood("ready");
        if (file) setWhisper("换好新图啦，指给我看！", 2600);
        el("stage-hint").textContent = "点一下图上的细节";
        showNote("准备好了", "你发现了什么？", file ? "点一下图片里让你好奇的地方。" : example.prompt);
      } catch (error) {
        if (!clock.current(stamp)) return;
        if (error.status === 401) tokenPromise = null;
        retryAction = () => loadImage(currentFile, restoring);
        setMood("error");
        setWhisper("哎呀，没加载成功…", 2600);
        el("stage-hint").textContent = "可以重试，或换一张图";
        showNote("图片未就绪", "再试着打开这张图。", errorText(error));
      } finally {
        if (clock.current(stamp)) actions();
      }
    }

    function chooseImage(file) {
      const error = imageError(file);
      if (error) {
        el("upload-error").textContent = error;
        return;
      }
      el("upload-error").textContent = "";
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
      } else if (validSources.length && data.narration === "excerpt") {
        addText("本次讲述采用原文摘述。");
      }
      const first = validSources[0];
      el("source-credit").textContent = first ? ["知乎原文", first.author].filter(Boolean).join(" · ") : "";
      el("source-heading").textContent = first ? first.title : "查看本次检索词";
      el("source-box").hidden = false;
      return first;
    }

    function present(data, questionText) {
      const detail = data.detail || "这个细节";
      const labels = {
        ok: [data.mode === "story" ? "知乎 · 亲历故事" : "知乎 · 知识发现", detail],
        unclear: ["还没看清", "可以再指近一点"],
        no_match: ["暂无合适出处", detail],
        unavailable: ["检索暂时不可用", detail]
      };
      if (!labels[data.status]) throw new Error("这次探索未能完成，可以再试一次。");
      showNote(...labels[data.status], data.text || "");
      responseText = data.text || "";
      responseSelection = data.status === "ok" ? {version: data.version, selection: data.selection} : null;
      currentRegion = data.status === "unclear" ? null : validRegion(data.region);
      setDetail(data.status === "ok" ? detail : data.detail || "");
      mark(point);
      const source = showSources(data);
      if (currentLabel && (data.status === "ok" || data.status === "no_match")) {
        recordTurn(questionText, source?.author);
      }
      function addOption(label, questionText) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.addEventListener("click", () => explore(point, questionText));
        el("options").append(button);
      }
      missingName = data.status === "unclear";
      setNameInput(missingName);
      el("name-detail").hidden = false;
      el("zoom-detail").hidden = !missingName || zoomed;
      if (data.status === "ok") {
        setMood(data.mode === "story" ? "story" : "science");
        triggerHop();
        setWhisper(data.mode === "story" ? "找到一段知乎故事！" : "发现一条有趣知识！", 2800);
        rememberNote(data, source);
        if (data.mode === "story") addOption("它有什么用？", "它有什么用？");
        else addOption("有人讲过它的故事吗？", "有人讲过它的故事吗？");
      } else if (data.status === "unavailable") {
        setMood("error");
        setWhisper("知乎暂时连不上啦…", 2600);
      } else {
        setMood("curious");
        setWhisper(missingName ? "放大或告诉我名称吧～" : "换一处或改个名称试试？", 2800);
      }
      el("stage-hint").textContent = "也可以指指别的细节";
      read(responseText);
    }

    async function explore(position, message = "", {rename = false, retryStamp = null, mayRestore = true} = {}) {
      if (!ready || !position) return;
      if (!message) correctedName = "";
      const nameToRestore = rename ? message : correctedName;
      const stamp = retryStamp && clock.current(retryStamp) ? retryStamp : clock.point();
      if (point && (rename || point.x !== position.x || point.y !== position.y)) clearConversation();
      invalidatePoint();
      clearEvidence();
      point = position;
      hoverBoard = false;
      keyboardPoint = null;
      mark(point);
      setMood("looking", point);
      setWhisper(message ? "让我查查这个问题…" : "我飞过来仔细瞧瞧…", 0);
      question.value = "";
      busy = true;
      pointController = typeof AbortController === "function" ? new AbortController() : null;
      const signal = pointController?.signal;
      const body = {...stamp, ...point, interaction: "direct", question: message, request_id: stamp.version + "-" + stamp.selection};
      if (rename) body.rename = true;
      el("stage-hint").textContent = "看山正在细看这里…";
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
        el("stage-hint").textContent = "可以重试，或指一处新细节";
        setWhisper(error.status === 409 ? "这个位置变了，再指给我看吧～" : "这次没查完，再试一次吧～", 2600);
        showNote("未能完成", "再找一次？", errorText(error));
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
        el("stage-hint").textContent = "点一下图上的细节";
      }
      actions();
      if (tokenPromise && ready) tokenPromise.then(token => post("/stop", {body: stamp, token})).catch(() => {});
    });

    surface.addEventListener("click", event => {
      const keyboardClick = event.detail === 0 && !event.clientX && !event.clientY;
      const position = keyboardClick ? (keyboardPoint || point || {x: 0.5, y: 0.5}) : imagePoint(actualArea(), event.clientX, event.clientY);
      if (position) explore(position);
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
      el("stage-hint").textContent = "按回车探索选中位置";
    });
    const layoutChanged = () => {
      mark(keyboardPoint || point);
      scheduleFloat();
    };
    if (typeof ResizeObserver === "function") new ResizeObserver(layoutChanged).observe(subject);
    else window.addEventListener("resize", layoutChanged);
    subject.addEventListener("load", () => mark(keyboardPoint || point));
    subject.addEventListener("transitionend", layoutChanged);

    function useChosenFile(event) {
      const file = event.target.files[0];
      if (file) chooseImage(file);
      event.target.value = "";
    }
    el("upload").addEventListener("change", useChosenFile);
    el("camera").addEventListener("change", useChosenFile);
    sample.addEventListener("click", () => loadSample(selectedSample));
    for (const id of Object.keys(SAMPLES)) el("sample-" + id).addEventListener("click", () => loadSample(id));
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
      if (value && !question.disabled) explore(point, value, {rename: editingName});
    });
    retry.addEventListener("click", () => { if (retryAction) retryAction(); });
    window.addEventListener("pagehide", () => { if (canSpeak) synth.cancel(); });
    renderSpeechToggle();
    renderFloatToggle();
    initFloating();
    loadSample("ticket");
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {imageArea, imagePoint, safeSourceUrl, imageError, makeClock, parseSseEvents};
  }
  if (typeof document !== "undefined") start();
})();
