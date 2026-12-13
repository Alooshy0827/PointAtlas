// 抠图描边跑马灯（demo）
// 浏览器里跑 RMBG-1.4 抠出主体 → 描出轮廓 → 一段暖黄光沿着轮廓跑（跑马灯）+ 背景压暗，强调主体。
// 「宝藏图谱」的每个宝藏点共用同一套效果。预算不够（模型慢 / 加载失败 / 不支持）立刻退回现有的虚线圈选。
// 只有带 ?marquee=1 才加载（见 explore.js 末尾），默认行为完全不变。
const SVG_NS = "http://www.w3.org/2000/svg";
const CROP = 0.5;             // 裁切边长 = 图片短边的一半：点哪儿就抠哪一块
const HARD_TIMEOUT = 9000;    // 模型就绪后，单次抠图的硬超时
const LOAD_TIMEOUT = 40000;   // 第一次还要等模型加载，给宽一点

function el(name, attrs) {
  const node = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  return node;
}

function ringToPath(ring) {
  const pts = ring.pts;
  let d = "";
  for (let i = 0; i < pts.length; i += 2) {
    d += (i ? "L" : "M") + Math.round(pts[i] * 1000) + " " + Math.round(pts[i + 1] * 1000);
  }
  return d + "Z";
}

export function createMarquee({photo, img, stage, getPoint, getHotspots, budgetMs = 2500, forcedDevice = "", targetSize = 320}) {
  const state = {ready: false, device: "", inputSize: 0, slow: false, dead: false, reason: "", loadMs: 0, lastMs: 0, runs: 0, events: []};
  const note = event => {
    state.events.push(event);
    if (state.events.length > 14) state.events.shift();
    if (typeof hudBox !== "undefined" && hudBox) hudBox.setAttribute("data-events", JSON.stringify(state.events));
  };
  const pending = new Map();
  let seq = 0;
  let selKey = "";
  let hotKey = "";
  let hotQueue = [];
  let hotBusy = false;

  // ── 画面上的三层：压暗、底线、跑马灯 ───────────────────────────
  const svg = el("svg", {class: "photo-marquee", id: "photo-marquee", viewBox: "0 0 1000 1000", preserveAspectRatio: "none", "aria-hidden": "true"});
  const groups = {selection: el("g", {"data-kind": "selection"}), hotspots: el("g", {"data-kind": "hotspots"})};
  svg.append(groups.selection, groups.hotspots);
  photo.append(svg);
  photo.setAttribute("data-marquee", "off");

  const hudBox = document.createElement("div");
  hudBox.className = "marquee-hud";
  hudBox.id = "marquee-hud";
  hudBox.hidden = true;
  stage.append(hudBox);
  function hud(text, tone) {
    hudBox.hidden = false;
    hudBox.textContent = text;
    hudBox.setAttribute("data-tone", tone || "info");
  }

  function clearGroup(kind) {
    groups[kind].replaceChildren();
  }

  function draw(kind, rings, id) {
    const group = groups[kind];
    const d = rings.map(ringToPath).join("");
    const holder = id ? el("g", {"data-id": String(id)}) : group;
    holder.append(el("path", {class: "mq-line", d}), el("path", {class: "mq-run", d, pathLength: "1"}));
    if (id) group.append(holder);
    // 压暗只给选中主体用：整张图 + 最外圈，奇偶填充后圈外变暗、圈内（包括洞）保持原样
    if (kind === "selection") group.prepend(el("path", {class: "mq-dim", "fill-rule": "evenodd", d: "M0 0H1000V1000H0Z" + ringToPath(rings[0])}));
  }

  // ── 抠图请求 ─────────────────────────────────────────────────
  let worker = null;
  try {
    worker = new Worker(new URL("./marquee-worker.js", import.meta.url), {type: "module"});
  } catch (error) {
    state.dead = true;
    state.reason = "浏览器不支持模块 Worker";
  }

  function die(reason) {
    state.dead = true;
    state.reason = reason;
    photo.setAttribute("data-marquee", "off");
    clearGroup("selection");
    clearGroup("hotspots");
    hud("已降级为圈选 · " + reason, "warn");
  }

  function post(kind, id, crop, onRings, onFallback) {
    const jobId = ++seq;
    const job = {kind, id, onRings, onFallback, timer: 0};
    pending.set(jobId, job);
    job.timer = setTimeout(() => {
      if (!pending.delete(jobId)) return;
      state.slow = true;                       // 超时也算性能不够：之后不再尝试
      state.reason = "抠图超时";
      onFallback(state.reason);
      hud("已降级为圈选 · " + state.reason, "warn");
    }, state.ready ? HARD_TIMEOUT : LOAD_TIMEOUT);
    note({type: "post", kind, id, size: [crop.width, crop.height], ready: state.ready});
    worker.postMessage({type: "matte", id: jobId, buffer: crop.buffer, width: crop.width, height: crop.height, u: crop.u, v: crop.v, crop: crop.crop}, [crop.buffer]);
  }

  if (worker) {
    worker.onerror = event => die("抠图线程出错" + (event && event.message ? "：" + event.message : ""));
    worker.onmessage = event => {
      const msg = event.data || {};
      if (msg.type === "progress") {
        hud("抠图跑马灯 · 模型加载 " + Math.round(msg.progress || 0) + "%");
        return;
      }
      if (msg.type === "ready") {
        state.ready = true;
        state.device = msg.device;
        state.inputSize = msg.inputSize;
        state.loadMs = msg.ms;
        hud("抠图跑马灯 · " + (msg.device === "webgpu" ? "WebGPU" : "WASM") + " · " + msg.inputSize + "px · 模型就绪 " + (msg.ms / 1000).toFixed(1) + "s");
        return;
      }
      if (msg.type === "error") {
        die("模型加载失败：" + msg.message);
        return;
      }
      const job = pending.get(msg.id);
      if (!job) return;
      pending.delete(msg.id);
      clearTimeout(job.timer);
      if (msg.type !== "rings") {
        note({type: "fail", kind: job.kind, message: msg.message});
        job.onFallback(msg.message || "抠图失败");
        return;
      }
      state.lastMs = msg.ms;
      state.device = msg.device || state.device;
      state.runs += 1;
      note({type: "rings", kind: job.kind, ms: msg.ms, waitMs: msg.waitMs, n: msg.rings.length, device: msg.device, inputSize: msg.inputSize, mask: msg.maskSize});
      if (msg.ms > budgetMs) {
        // 性能不够：这一次和以后都立刻用回原来的圈选，不再等模型
        state.slow = true;
        state.reason = (msg.device === "webgpu" ? "WebGPU" : "WASM") + " " + msg.ms + "ms 超过预算 " + budgetMs + "ms";
        job.onFallback(state.reason);
        hud("已降级为圈选 · " + state.reason, "warn");
        return;
      }
      if (!msg.rings || !msg.rings.length) {
        note({type: "empty", kind: job.kind});
        job.onFallback("没抠出主体");
        return;
      }
      job.onRings(msg.rings);
      hud("抠图跑马灯 · " + (msg.device === "webgpu" ? "WebGPU" : "WASM") + " · " + msg.ms + "ms（预算 " + budgetMs + "ms）");
    };
    worker.postMessage({type: "warm", device: forcedDevice, size: targetSize});
    hud("抠图跑马灯 · 模型加载中…");
  } else {
    hud("已降级为圈选 · " + state.reason, "warn");
  }

  function cropAt(point) {
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    if (!nw || !nh || !img.complete) return null;
    const side = Math.max(32, Math.min(nw, nh, Math.round(Math.min(nw, nh) * CROP)));
    const cx = point.x * nw;
    const cy = point.y * nh;
    const x0 = Math.round(Math.max(0, Math.min(nw - side, cx - side / 2)));
    const y0 = Math.round(Math.max(0, Math.min(nh - side, cy - side / 2)));
    const canvas = document.createElement("canvas");
    canvas.width = side;
    canvas.height = side;
    const ctx = canvas.getContext("2d", {willReadFrequently: true});
    ctx.drawImage(img, x0, y0, side, side, 0, 0, side, side);
    const data = ctx.getImageData(0, 0, side, side);
    return {
      buffer: data.data.buffer,
      width: side,
      height: side,
      u: (cx - x0) / side,
      v: (cy - y0) / side,
      crop: {x: x0 / nw, y: y0 / nh, w: side / nw, h: side / nh},
    };
  }

  function requestSelection(point, key) {
    clearGroup("selection");
    photo.setAttribute("data-marquee", "off");   // 结果出来之前先按原来的虚线圈显示
    if (!point || state.dead || state.slow) return;
    const crop = cropAt(point);
    if (!crop) return;
    post("selection", "selection", crop, rings => {
      if (selKey !== key) return;                // 算的时候用户又点了别处：这次作废
      clearGroup("selection");
      draw("selection", rings);
      photo.setAttribute("data-marquee", "on");  // 圈选让位给跑马灯
    }, () => photo.setAttribute("data-marquee", "off"));
  }

  function pumpHotspots() {
    if (hotBusy || !hotQueue.length || state.dead || state.slow) return;
    const spot = hotQueue.shift();
    const crop = cropAt(spot);
    if (!crop) return pumpHotspots();
    hotBusy = true;
    post("hotspots", spot.id, crop, rings => {
      hotBusy = false;
      draw("hotspots", rings, spot.id);
      pumpHotspots();
    }, () => {
      hotBusy = false;
      pumpHotspots();
    });
  }

  function requestHotspots(spots) {
    clearGroup("hotspots");
    hotQueue = spots.map(spot => ({id: spot.id, x: spot.x, y: spot.y}));
    pumpHotspots();
  }

  // 换图：旧轮廓作废
  const watch = new MutationObserver(() => {
    selKey = "";
    hotKey = "";
    clearGroup("selection");
    clearGroup("hotspots");
    photo.setAttribute("data-marquee", "off");
  });
  watch.observe(img, {attributes: true, attributeFilter: ["src"]});

  // explore.js 在每次 mark()（点选变化、布局变化）和扫描出宝藏点之后调一次；没变化就什么都不做
  function sync() {
    // 放大看细节时，轮廓跟着图片一起放大
    svg.style.transform = img.style.transform || "";
    svg.style.transformOrigin = img.style.transformOrigin || "";
    if (state.dead) return;
    const point = getPoint();
    const key = point ? point.x.toFixed(4) + "," + point.y.toFixed(4) : "";
    if (key !== selKey) {
      selKey = key;
      requestSelection(point, key);
    }
    const spots = getHotspots() || [];
    const hk = spots.map(spot => spot.id + ":" + spot.x.toFixed(3) + "," + spot.y.toFixed(3)).join("|");
    if (hk !== hotKey) {
      hotKey = hk;
      requestHotspots(spots);
    }
  }

  return {sync, state, note};
}
