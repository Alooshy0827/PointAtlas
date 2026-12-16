// Apple Intelligence 风格物体点选动效控制器（指间万象定制蓝色流光色板，非彩虹色）
// 点击即显蓝色局部呼吸扫描；识别/整图 U²-Net-P 抠图完成后，背景渐暗、主体原色放大浮起、蓝色流光沿真实轮廓持续流动并伴随短暂扫光。
// 若无本地分割模型或超时，则诚实退回后端 region 区域聚焦（或清空），不阻塞原有探索流程。
import { ObjectHighlight, POINTATLAS_WARM_PALETTE, selectionPath } from "./object-highlight.mjs";

const SVG_NS = "http://www.w3.org/2000/svg";
const WHOLE_MAX = 320;
const HOTSPOT_CROP = 0.5;
const HARD_TIMEOUT = 9000;
const LOAD_TIMEOUT = 40000;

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

function normalizeBbox(raw) {
  if (!raw || typeof raw !== "object") return null;
  if (Array.isArray(raw) && raw.length === 4) {
    const [x1, y1, x2, y2] = raw.map(Number);
    if (![x1, y1, x2, y2].every(Number.isFinite)) return null;
    const x = Math.max(0, Math.min(1, x1));
    const y = Math.max(0, Math.min(1, y1));
    const width = Math.max(0, Math.min(1 - x, x2 - x));
    const height = Math.max(0, Math.min(1 - y, y2 - y));
    return width > 0.02 && height > 0.02 ? {x, y, width, height} : null;
  }
  const x = Number(raw.x);
  const y = Number(raw.y);
  const width = Number(raw.width ?? (raw.x2 - raw.x));
  const height = Number(raw.height ?? (raw.y2 - raw.y));
  if (![x, y, width, height].every(Number.isFinite)) return null;
  return width > 0.02 && height > 0.02 ? {x, y, width, height} : null;
}

export function createMarquee({
  photo,
  img,
  stage,
  getPoint,
  getHotspots,
  budgetMs = 2500,
  forcedDevice = "",
  targetSize = 320,
  showHud = false,
  segmentation = true,
  palette = POINTATLAS_WARM_PALETTE,
}) {
  const state = {
    ready: false,
    device: "",
    inputSize: targetSize,
    slow: false,
    dead: false,
    reason: "",
    loadMs: 0,
    lastMs: 0,
    runs: 0,
    events: [],
  };

  const hudBox = document.createElement("div");
  hudBox.className = "marquee-hud";
  hudBox.id = "marquee-hud";
  hudBox.hidden = true;
  if (showHud) stage.append(hudBox);

  const note = event => {
    state.events.push(event);
    if (state.events.length > 14) state.events.shift();
    if (showHud) hudBox.setAttribute("data-events", JSON.stringify(state.events));
  };

  function hud(text, tone) {
    if (!showHud) return;
    hudBox.hidden = false;
    hudBox.textContent = text;
    hudBox.setAttribute("data-tone", tone || "info");
  }

  // 宝藏图谱轮廓层（仅描边 + 蓝色跑马灯，不压暗背景）
  const svg = el("svg", {class: "photo-marquee", id: "photo-marquee", viewBox: "0 0 1000 1000", preserveAspectRatio: "none", "aria-hidden": "true"});
  const hotspotGroup = el("g", {"data-kind": "hotspots"});
  svg.append(hotspotGroup);
  photo.append(svg);
  photo.setAttribute("data-marquee", "off");

  const pending = new Map();
  let seq = 0;
  let imageVersion = 0;
  let selectionToken = 0;
  let selKey = "";
  let hotKey = "";
  let hotQueue = [];
  let hotBusy = false;

  // 当前活动的主体浮起高亮实例
  let effect = null;
  let activePoint = null;
  let activeContour = null;
  let activeOutcome = null;   // {status: "identified"|"unknown", name, bbox}
  let contourDone = false;

  function clearHotspotGroup() {
    hotspotGroup.replaceChildren();
  }

  function clearSelection() {
    selectionToken += 1;
    selKey = "";
    activePoint = null;
    activeContour = null;
    activeOutcome = null;
    contourDone = false;
    if (effect) {
      effect.clear();
      effect = null;
    }
    photo.setAttribute("data-marquee", "off");
  }

  function drawHotspot(rings, id) {
    const d = rings.map(ringToPath).join("");
    const holder = el("g", {"data-id": String(id)});
    holder.append(el("path", {class: "mq-line", d}), el("path", {class: "mq-run", d, pathLength: "1"}));
    hotspotGroup.append(holder);
  }

  function applyHighlightState() {
    if (!effect || effect.closed || !activePoint) return;
    // 只有识别成功且拿到可靠轮廓（优先 U²-Net-P 整图轮廓，其次后端 bbox）才压暗并浮起主体
    if (activeOutcome && activeOutcome.status === "unknown") {
      if (activeContour && selectionPath(activeContour, activePoint)) {
        // 识别没认出名字但有可靠物体轮廓时，不强行压暗误导，温和消失
        effect.complete({status: "unknown"});
      } else {
        effect.complete({status: "unknown"});
      }
      photo.setAttribute("data-marquee", "off");
      return;
    }
    const validContour = activeContour && selectionPath(activeContour, activePoint) ? activeContour : null;
    if (validContour) {
      const name = activeOutcome?.name || "";
      effect.complete({status: "identified", name, region: validContour});
      photo.setAttribute("data-marquee", "on");
      return;
    }
    // 尚未拿到整图抠图结果：若抠图已结束（或模型不可用）且后端识别给出了合法 region，退回区域聚焦
    if ((contourDone || state.dead || state.slow) && activeOutcome && activeOutcome.status === "identified") {
      const validBbox = activeOutcome.bbox && selectionPath(activeOutcome.bbox, activePoint) ? activeOutcome.bbox : null;
      if (validBbox) {
        effect.complete({status: "identified", name: activeOutcome.name, region: validBbox});
        photo.setAttribute("data-marquee", "on");
      } else {
        effect.clear();
        effect = null;
        photo.setAttribute("data-marquee", "off");
      }
    }
  }

  // ── 后台 U²-Net-P 分割 Worker ─────────────────────────────────
  let worker = null;
  if (!segmentation) {
    state.dead = true;
    state.reason = "未安装可选抠图模型";
  } else {
    try {
      worker = new Worker(new URL("./marquee-worker.js", import.meta.url), {type: "module"});
    } catch {
      state.dead = true;
      state.reason = "浏览器不支持模块 Worker";
    }
  }

  function die(reason) {
    state.dead = true;
    state.reason = reason;
    clearHotspotGroup();
    hud("抠图不可用，已切换区域聚焦 · " + reason, "warn");
    applyHighlightState();
  }

  function post(kind, id, payload, onDone, onFallback) {
    if (!worker || state.dead) {
      onFallback("worker unavailable");
      return;
    }
    const jobId = ++seq;
    const job = {kind, id, onDone, onFallback, timer: 0};
    pending.set(jobId, job);
    job.timer = setTimeout(() => {
      if (!pending.delete(jobId)) return;
      state.slow = true;
      state.reason = "抠图超时";
      onFallback(state.reason);
      hud("已切换区域聚焦 · " + state.reason, "warn");
    }, state.ready ? HARD_TIMEOUT : LOAD_TIMEOUT);
    note({type: "post", kind, id, size: [payload.width, payload.height], ready: state.ready});
    const transfer = payload.buffer ? [payload.buffer] : [];
    worker.postMessage({
      type: "matte",
      id: jobId,
      buffer: payload.buffer,
      width: payload.width,
      height: payload.height,
      u: payload.u,
      v: payload.v,
      crop: payload.crop,
      imageKey: payload.imageKey || "",
    }, transfer);
  }

  if (worker) {
    worker.onerror = event => die("抠图线程出错" + (event && event.message ? "：" + event.message : ""));
    worker.onmessage = event => {
      const msg = event.data || {};
      if (msg.type === "progress") {
        hud("蓝色流光抠图 · 模型加载 " + Math.round(msg.progress || 0) + "%");
        return;
      }
      if (msg.type === "ready") {
        state.ready = true;
        state.device = msg.device;
        state.inputSize = msg.inputSize;
        state.loadMs = msg.ms;
        hud("蓝色流光抠图 · " + (msg.device === "webgpu" ? "WebGPU" : "WASM") + " · " + msg.inputSize + "px · 就绪 " + (msg.ms / 1000).toFixed(1) + "s");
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
      note({type: "rings", kind: job.kind, ms: msg.ms, waitMs: msg.waitMs, n: msg.rings.length, contour: !!msg.contour, device: msg.device, inputSize: msg.inputSize, mask: msg.maskSize});
      if (msg.ms > budgetMs) {
        state.slow = true;
        state.reason = (msg.device === "webgpu" ? "WebGPU" : "WASM") + " " + msg.ms + "ms 超过预算 " + budgetMs + "ms";
        job.onFallback(state.reason);
        hud("已切换区域聚焦 · " + state.reason, "warn");
        return;
      }
      if ((!msg.rings || !msg.rings.length) && !msg.contour) {
        note({type: "empty", kind: job.kind});
        job.onFallback("没抠出主体");
        return;
      }
      job.onDone(msg);
      hud("蓝色流光抠图 · " + (msg.device === "webgpu" ? "WebGPU" : "WASM") + " · " + msg.ms + "ms（预算 " + budgetMs + "ms）");
    };
    worker.postMessage({type: "warm", device: forcedDevice, size: targetSize});
    hud("蓝色流光抠图 · 模型加载中…");
  }

  function wholeImagePayload(point) {
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    if (!nw || !nh || !img.complete) return null;
    const scale = Math.min(1, WHOLE_MAX / Math.max(nw, nh));
    const w = Math.max(32, Math.round(nw * scale));
    const h = Math.max(32, Math.round(nh * scale));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d", {willReadFrequently: true});
    ctx.drawImage(img, 0, 0, nw, nh, 0, 0, w, h);
    const data = ctx.getImageData(0, 0, w, h);
    return {
      buffer: data.data.buffer,
      width: w,
      height: h,
      u: point.x,
      v: point.y,
      crop: {x: 0, y: 0, w: 1, h: 1},
      imageKey: String(imageVersion) + ":" + nw + "x" + nh,
    };
  }

  function cropHotspot(point) {
    const nw = img.naturalWidth;
    const nh = img.naturalHeight;
    if (!nw || !nh || !img.complete) return null;
    const side = Math.max(32, Math.min(nw, nh, Math.round(Math.min(nw, nh) * HOTSPOT_CROP)));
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

  function startSelection(point, key) {
    clearSelection();
    if (!point || !img || !img.naturalWidth || !img.complete) return;
    selKey = key;
    activePoint = {x: point.x, y: point.y};
    const token = selectionToken;
    const ver = imageVersion;
    effect = new ObjectHighlight({
      image: img,
      container: photo,
      point: activePoint,
      palette,
      showLabel: false,
    });
    if (img.style.transform) {
      effect.root.style.transform = img.style.transform;
      effect.root.style.transformOrigin = img.style.transformOrigin || "";
    }
    if (state.dead || state.slow) {
      contourDone = true;
      return;
    }
    const payload = wholeImagePayload(activePoint);
    if (!payload) {
      contourDone = true;
      return;
    }
    post("selection", "selection", payload, msg => {
      if (token !== selectionToken || ver !== imageVersion) return;
      contourDone = true;
      activeContour = msg.contour || null;
      applyHighlightState();
    }, () => {
      if (token !== selectionToken || ver !== imageVersion) return;
      contourDone = true;
      activeContour = null;
      applyHighlightState();
    });
  }

  function pumpHotspots() {
    if (hotBusy || !hotQueue.length || state.dead || state.slow) return;
    const spot = hotQueue.shift();
    const ver = imageVersion;
    const payload = wholeImagePayload(spot) || cropHotspot(spot);
    if (!payload) return pumpHotspots();
    hotBusy = true;
    post("hotspots", spot.id, payload, msg => {
      hotBusy = false;
      if (ver === imageVersion && msg.rings && msg.rings.length) drawHotspot(msg.rings, spot.id);
      pumpHotspots();
    }, () => {
      hotBusy = false;
      pumpHotspots();
    });
  }

  function requestHotspots(spots) {
    clearHotspotGroup();
    hotQueue = spots.map(spot => ({id: spot.id, x: spot.x, y: spot.y}));
    pumpHotspots();
  }

  // 换图：旧效果与旧缓存立即失效
  const watch = new MutationObserver(() => {
    imageVersion += 1;
    hotKey = "";
    clearSelection();
    clearHotspotGroup();
  });
  watch.observe(img, {attributes: true, attributeFilter: ["src"]});

  // Escape 键支持清除高亮效果
  window.addEventListener("keydown", event => {
    if (event.key === "Escape" && effect) clearSelection();
  });

  // explore.js 在识别结果返回时回调，驱动聚焦或温和退场
  function setOutcome(data) {
    if (!activePoint) return;
    if (!data || data.status === "unclear") {
      activeOutcome = {status: "unknown", name: "", bbox: null};
    } else if (data.status === "ok" || data.status === "no_match") {
      activeOutcome = {
        status: "identified",
        name: data.detail || "",
        bbox: normalizeBbox(data.region),
      };
    } else {
      activeOutcome = {status: "unknown", name: "", bbox: null};
    }
    applyHighlightState();
  }

  function sync() {
    svg.style.transform = img.style.transform || "";
    svg.style.transformOrigin = img.style.transformOrigin || "";
    if (effect && effect.root) {
      effect.root.style.transform = img.style.transform || "";
      effect.root.style.transformOrigin = img.style.transformOrigin || "";
      effect.layout();
    }
    const point = getPoint();
    const key = point ? point.x.toFixed(4) + "," + point.y.toFixed(4) : "";
    if (key !== selKey) {
      if (!point) clearSelection();
      else startSelection(point, key);
    }
    const spots = getHotspots() || [];
    const hk = spots.map(spot => spot.id + ":" + spot.x.toFixed(3) + "," + spot.y.toFixed(3)).join("|");
    if (hk !== hotKey) {
      hotKey = hk;
      requestHotspots(spots);
    }
  }

  return {sync, setOutcome, clear: clearSelection, state, note};
}
