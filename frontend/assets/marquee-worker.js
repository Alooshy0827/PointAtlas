// 抠图描边跑马灯 · 后台线程
// 使用轻量通用前景分割模型 U²-Net-P（u2netp.onnx，4.4 MB，320×320，Apache-2.0）+ ONNX Runtime Web
// 在浏览器本地把主体抠出来，描出闭合轮廓环交给主线程画暖黄跑马灯。
// 慢不慢由主线程判断：这里只负责如实报告耗时。
import { InferenceSession, Tensor, env } from "./vendor/marquee/ort.bundle.min.mjs";

const here = new URL(".", import.meta.url);
env.wasm.wasmPaths = new URL("./vendor/marquee/ort/", here).href;
env.wasm.numThreads = 1; // 页面没开跨源隔离，SharedArrayBuffer 不可用：单线程 SIMD 稳定执行

const MODEL_URL = new URL("./models/u2netp/u2netp.onnx", here).href;
const MODEL_SIZE = 320;
const MEAN = [0.485, 0.456, 0.406];
const STD = [0.229, 0.224, 0.225];

let session = null;
let loading = null;
let device = "wasm";
let inputSize = MODEL_SIZE;
let forcedDevice = "";
let cachedMask = null; // {key, mask, mw, mh}：同一张整图只跑一次模型，后续换点或宝藏图谱 <5ms 出轮廓

async function loadModelBytes(progress) {
  const response = await fetch(MODEL_URL, {cache: "force-cache"});
  if (!response.ok) throw new Error("模型文件缺失（HTTP " + response.status + "）");
  const total = Number(response.headers.get("content-length") || 0);
  if (!response.body || !total) {
    const buf = await response.arrayBuffer();
    if (progress) progress({progress: 100});
    return new Uint8Array(buf);
  }
  const reader = response.body.getReader();
  const chunks = [];
  let loaded = 0;
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    chunks.push(value);
    loaded += value.byteLength;
    if (progress) progress({progress: Math.min(99, (loaded / total) * 100)});
  }
  const merged = new Uint8Array(loaded);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }
  if (progress) progress({progress: 100});
  return merged;
}

async function ensureModel(progress) {
  if (session) return session;
  if (loading) return loading;
  loading = (async () => {
    const bytes = await loadModelBytes(progress);
    // U²-Net-P 的 MaxPool 使用 ceil_mode=True，ONNX Runtime WebGPU EP 尚未支持；
    // 直接走 SIMD WASM（4.4MB 320×320，单次仅需几百毫秒），仅在显式 &device=webgpu 时尝试 WebGPU。
    let gpu = false;
    if (forcedDevice === "webgpu") {
      try {
        gpu = !!(self.navigator && self.navigator.gpu && await self.navigator.gpu.requestAdapter());
      } catch {
        gpu = false;
      }
    }
    device = gpu ? "webgpu" : "wasm";
    const make = ep => InferenceSession.create(bytes, {
      executionProviders: [ep],
      graphOptimizationLevel: "all",
    });
    try {
      session = await make(device);
    } catch (error) {
      if (device !== "webgpu") throw error;
      device = "wasm";
      session = await make("wasm");
    }
    inputSize = MODEL_SIZE;
    return session;
  })();
  return loading;
}

// RGBA (width × height) → 双线性缩放 + ImageNet 标准化 → NCHW Float32Array [1, 3, 320, 320]
function preprocessRgba(rgba, srcW, srcH) {
  const S = MODEL_SIZE;
  const plane = S * S;
  const out = new Float32Array(3 * plane);
  const scaleX = srcW / S;
  const scaleY = srcH / S;
  for (let y = 0; y < S; y++) {
    const sy = Math.min(srcH - 1, Math.max(0, (y + 0.5) * scaleY - 0.5));
    const y0 = Math.floor(sy);
    const y1 = Math.min(srcH - 1, y0 + 1);
    const fy = sy - y0;
    const row0 = y0 * srcW;
    const row1 = y1 * srcW;
    const dstRow = y * S;
    for (let x = 0; x < S; x++) {
      const sx = Math.min(srcW - 1, Math.max(0, (x + 0.5) * scaleX - 0.5));
      const x0 = Math.floor(sx);
      const x1 = Math.min(srcW - 1, x0 + 1);
      const fx = sx - x0;
      const i00 = (row0 + x0) * 4;
      const i10 = (row0 + x1) * 4;
      const i01 = (row1 + x0) * 4;
      const i11 = (row1 + x1) * 4;
      const w00 = (1 - fx) * (1 - fy);
      const w10 = fx * (1 - fy);
      const w01 = (1 - fx) * fy;
      const w11 = fx * fy;
      const dst = dstRow + x;
      for (let c = 0; c < 3; c++) {
        const v = (rgba[i00 + c] * w00 + rgba[i10 + c] * w10 + rgba[i01 + c] * w01 + rgba[i11 + c] * w11) / 255;
        out[c * plane + dst] = (v - MEAN[c]) / STD[c];
      }
    }
  }
  return out;
}

// ── 掩膜 → 轮廓环 ───────────────────────────────────────────────
// 1) 把掩膜缩到 ≤ 200 的网格（面积平均），2) 按点击位置挑出那一块连通区域，
// 3) marching squares 描边，4) 抽稀 + 圆角，5) 换算回整张图的归一化坐标。
const GRID_MAX = 200;
const THRESH = 128;

function downsample(mask, w, h, channels) {
  const step = Math.max(1, Math.ceil(Math.max(w, h) / GRID_MAX));
  const W = Math.max(2, Math.round(w / step));
  const H = Math.max(2, Math.round(h / step));
  const field = new Float32Array(W * H);
  const chOffset = channels >= 4 ? 3 : 0;
  for (let gy = 0; gy < H; gy++) {
    for (let gx = 0; gx < W; gx++) {
      let sum = 0;
      let n = 0;
      const x0 = Math.floor(gx * w / W);
      const x1 = Math.max(x0 + 1, Math.floor((gx + 1) * w / W));
      const y0 = Math.floor(gy * h / H);
      const y1 = Math.max(y0 + 1, Math.floor((gy + 1) * h / H));
      for (let y = y0; y < y1 && y < h; y++) {
        for (let x = x0; x < x1 && x < w; x++) {
          sum += mask[(y * w + x) * channels + chOffset];
          n++;
        }
      }
      field[gy * W + gx] = n ? sum / n : 0;
    }
  }
  return {field, W, H};
}

// 连通区域（4 邻域）：返回每个像素所属的编号，0 表示背景
function label(field, W, H) {
  const labels = new Int32Array(W * H);
  const sizes = [0];
  const queue = new Int32Array(W * H);
  let next = 0;
  for (let i = 0; i < W * H; i++) {
    if (field[i] < THRESH || labels[i]) continue;
    next++;
    let head = 0;
    let tail = 0;
    queue[tail++] = i;
    labels[i] = next;
    let size = 0;
    while (head < tail) {
      const p = queue[head++];
      size++;
      const x = p % W;
      const y = (p - x) / W;
      if (x > 0 && field[p - 1] >= THRESH && !labels[p - 1]) { labels[p - 1] = next; queue[tail++] = p - 1; }
      if (x < W - 1 && field[p + 1] >= THRESH && !labels[p + 1]) { labels[p + 1] = next; queue[tail++] = p + 1; }
      if (y > 0 && field[p - W] >= THRESH && !labels[p - W]) { labels[p - W] = next; queue[tail++] = p - W; }
      if (y < H - 1 && field[p + W] >= THRESH && !labels[p + W]) { labels[p + W] = next; queue[tail++] = p + W; }
    }
    sizes.push(size);
  }
  return {labels, sizes, count: next};
}

// 挑出「点击处那一块」：点在里面就选它，否则选离点最近的一块；太小（噪点）的不算
function pickComponent(field, W, H, u, v) {
  const {labels, sizes, count} = label(field, W, H);
  if (!count) return 0;
  const px = Math.max(0, Math.min(W - 1, Math.round(u * (W - 1))));
  const py = Math.max(0, Math.min(H - 1, Math.round(v * (H - 1))));
  const minSize = Math.max(6, Math.round(W * H * 0.004));
  let best = 0;
  let bestDist = Infinity;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const id = labels[y * W + x];
      if (!id || sizes[id] < minSize) continue;
      const d = (x - px) * (x - px) + (y - py) * (y - py);
      if (d < bestDist) { bestDist = d; best = id; }
    }
  }
  return best;
}

// marching squares：把「值 = 阈值」的等值线描成闭合折线。
// 四周补一圈 0，主体贴着裁切边时轮廓也能闭合。
function trace(field, W, H) {
  const PW = W + 2;
  const PH = H + 2;
  const f = new Float32Array(PW * PH);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) f[(y + 1) * PW + x + 1] = field[y * W + x];
  }
  const val = (x, y) => f[y * PW + x];
  const segs = [];                 // {a: 边键, b: 边键, pa: [x,y], pb: [x,y], used}
  const byEdge = new Map();        // 边键 → 经过它的线段下标
  const link = (key, index) => {
    const list = byEdge.get(key);
    if (list) list.push(index); else byEdge.set(key, [index]);
  };
  const TABLE = {
    1: [["left", "bottom"]],
    2: [["bottom", "right"]],
    3: [["left", "right"]],
    4: [["top", "right"]],
    5: [["top", "left"], ["bottom", "right"]],
    6: [["top", "bottom"]],
    7: [["top", "left"]],
    8: [["top", "left"]],
    9: [["top", "bottom"]],
    10: [["top", "right"], ["left", "bottom"]],
    11: [["top", "right"]],
    12: [["left", "right"]],
    13: [["bottom", "right"]],
    14: [["left", "bottom"]],
  };
  for (let y = 0; y < PH - 1; y++) {
    for (let x = 0; x < PW - 1; x++) {
      const fa = val(x, y);
      const fb = val(x + 1, y);
      const fc = val(x + 1, y + 1);
      const fd = val(x, y + 1);
      const code = (fa >= THRESH ? 8 : 0) | (fb >= THRESH ? 4 : 0) | (fc >= THRESH ? 2 : 0) | (fd >= THRESH ? 1 : 0);
      const rows = TABLE[code];
      if (!rows) continue;
      const mix = (p, q) => {
        const d = q - p;
        return Math.abs(d) < 1e-6 ? 0.5 : Math.max(0, Math.min(1, (THRESH - p) / d));
      };
      const keys = {
        top: "h" + x + "," + y,
        right: "v" + (x + 1) + "," + y,
        bottom: "h" + x + "," + (y + 1),
        left: "v" + x + "," + y,
      };
      const pts = {
        top: [x + mix(fa, fb), y],
        right: [x + 1, y + mix(fb, fc)],
        bottom: [x + mix(fd, fc), y + 1],
        left: [x, y + mix(fa, fd)],
      };
      for (const [p, q] of rows) {
        const index = segs.length;
        segs.push({a: keys[p], b: keys[q], pa: pts[p], pb: pts[q], used: false});
        link(keys[p], index);
        link(keys[q], index);
      }
    }
  }
  const loops = [];
  for (let i = 0; i < segs.length; i++) {
    if (segs[i].used) continue;
    const loop = [];
    let current = i;
    let enterKey = segs[i].a;
    let guard = 0;
    while (current >= 0 && !segs[current].used && guard++ < segs.length + 2) {
      const seg = segs[current];
      seg.used = true;
      // TABLE 里的线段是无向的：按实际进入端决定出口端，避免半路折返断环
      const fromA = seg.a === enterKey;
      loop.push(fromA ? seg.pa : seg.pb);
      const exitKey = fromA ? seg.b : seg.a;
      const candidates = byEdge.get(exitKey) || [];
      let next = -1;
      for (const index of candidates) {
        if (!segs[index].used) { next = index; break; }
      }
      current = next;
      enterKey = exitKey;
    }
    if (loop.length >= 6) loops.push(loop);
  }
  return loops.map(loop => loop.map(p => [p[0] - 1, p[1] - 1]));
}

// 抽稀（Ramer–Douglas–Peucker）
function simplify(points, epsilon) {
  if (points.length < 8) return points;
  const keep = new Uint8Array(points.length);
  const stack = [[0, points.length - 1]];
  keep[0] = 1;
  keep[points.length - 1] = 1;
  while (stack.length) {
    const [first, last] = stack.pop();
    let worst = 0;
    let index = -1;
    const ax = points[first][0];
    const ay = points[first][1];
    const bx = points[last][0];
    const by = points[last][1];
    const dx = bx - ax;
    const dy = by - ay;
    const len = Math.hypot(dx, dy) || 1e-6;
    for (let i = first + 1; i < last; i++) {
      const d = Math.abs((points[i][0] - ax) * dy - (points[i][1] - ay) * dx) / len;
      if (d > worst) { worst = d; index = i; }
    }
    if (index > 0 && worst > epsilon) {
      keep[index] = 1;
      stack.push([first, index], [index, last]);
    }
  }
  return points.filter((_, i) => keep[i]);
}

// 圆角（Chaikin 切角，闭合）
function smooth(points, rounds) {
  let pts = points;
  for (let r = 0; r < rounds; r++) {
    const out = [];
    const n = pts.length;
    for (let i = 0; i < n; i++) {
      const p = pts[i];
      const q = pts[(i + 1) % n];
      out.push([p[0] * 0.75 + q[0] * 0.25, p[1] * 0.75 + q[1] * 0.25]);
      out.push([p[0] * 0.25 + q[0] * 0.75, p[1] * 0.25 + q[1] * 0.75]);
    }
    pts = out;
  }
  return pts;
}

function ringsFromMask(mask, w, h, channels, u, v, crop) {
  const {field, W, H} = downsample(mask, w, h, channels);
  const id = pickComponent(field, W, H, u, v);
  if (!id) return {rings: [], contour: null};
  const {labels} = label(field, W, H);
  const picked = new Float32Array(W * H);
  for (let i = 0; i < W * H; i++) picked[i] = labels[i] === id ? field[i] : 0;
  const loops = trace(picked, W, H);
  const rings = [];
  let primaryOutline = null;
  let primaryLength = 0;
  for (const loop of loops) {
    let eps = 0.7;
    let pts = simplify(loop, eps);
    if (pts.length < 4) continue;
    // ObjectHighlight 轮廓上限 128 个顶点：自适应抽稀 + 1 轮 Chaikin 圆角，保证丝滑且 ≤ 120 点
    while (pts.length > 56 && eps < 6) {
      eps *= 1.35;
      pts = simplify(loop, eps);
    }
    pts = smooth(pts, pts.length <= 28 ? 2 : 1);
    while (pts.length > 120) {
      pts = pts.filter((_, idx) => idx % 2 === 0);
    }
    if (pts.length < 3) continue;
    const flat = [];
    const outline = [];
    let length = 0;
    for (let i = 0; i < pts.length; i++) {
      const x = Math.max(0, Math.min(1, crop.x + (pts[i][0] / (W - 1)) * crop.w));
      const y = Math.max(0, Math.min(1, crop.y + (pts[i][1] / (H - 1)) * crop.h));
      const rx = Math.round(x * 10000) / 10000;
      const ry = Math.round(y * 10000) / 10000;
      flat.push(rx, ry);
      outline.push([rx, ry]);
      const q = pts[(i + 1) % pts.length];
      length += Math.hypot(q[0] - pts[i][0], q[1] - pts[i][1]);
    }
    if (length > (W + H) * 0.28) {
      rings.push({pts: flat, length: Math.round(length)});
      if (length > primaryLength) {
        primaryLength = length;
        primaryOutline = outline;
      }
    }
  }
  rings.sort((a, b) => b.length - a.length);
  let contour = null;
  if (primaryOutline && primaryOutline.length >= 3) {
    let minX = 1, minY = 1, maxX = 0, maxY = 0;
    for (const [ox, oy] of primaryOutline) {
      if (ox < minX) minX = ox;
      if (oy < minY) minY = oy;
      if (ox > maxX) maxX = ox;
      if (oy > maxY) maxY = oy;
    }
    const bw = maxX - minX;
    const bh = maxY - minY;
    if (bw > 0.02 && bh > 0.02) {
      contour = {
        x: Math.round(minX * 10000) / 10000,
        y: Math.round(minY * 10000) / 10000,
        width: Math.round(bw * 10000) / 10000,
        height: Math.round(bh * 10000) / 10000,
        outline: primaryOutline,
      };
    }
  }
  return {rings: rings.slice(0, 3), contour};
}

self.onmessage = async event => {
  const msg = event.data || {};
  if (msg.type === "warm") {
    if (msg.device === "wasm" || msg.device === "webgpu") forcedDevice = msg.device;
    const began = performance.now();
    try {
      await ensureModel(info => {
        if (info && typeof info.progress === "number") self.postMessage({type: "progress", progress: info.progress});
      });
      self.postMessage({type: "ready", device, inputSize, ms: Math.round(performance.now() - began)});
    } catch (error) {
      self.postMessage({type: "error", message: String(error && error.message || error)});
    }
    return;
  }
  if (msg.type === "matte") {
    const waitBegan = performance.now();
    try {
      const sess = await ensureModel();
      const began = performance.now();
      const {buffer, width, height, u, v, crop, imageKey} = msg;
      let mask, mw, mh;
      const isWhole = imageKey && crop && crop.x === 0 && crop.y === 0 && crop.w === 1 && crop.h === 1;
      if (isWhole && cachedMask && cachedMask.key === imageKey) {
        ({mask, mw, mh} = cachedMask);
      } else {
        const rgba = new Uint8ClampedArray(buffer);
        const inputData = preprocessRgba(rgba, width, height);
        const inputTensor = new Tensor("float32", inputData, [1, 3, MODEL_SIZE, MODEL_SIZE]);
        const outputs = await sess.run({[sess.inputNames[0]]: inputTensor});
        const pred = outputs[sess.outputNames[0]];
        const raw = typeof pred.getData === "function" ? await pred.getData() : pred.data;
        const dims = pred.dims || [1, 1, MODEL_SIZE, MODEL_SIZE];
        mh = dims[dims.length - 2] || MODEL_SIZE;
        mw = dims[dims.length - 1] || MODEL_SIZE;
        let lo = Infinity;
        let hi = -Infinity;
        for (let i = 0; i < raw.length; i++) {
          const val = raw[i];
          if (val < lo) lo = val;
          if (val > hi) hi = val;
        }
        const span = hi - lo;
        mask = new Uint8ClampedArray(mw * mh);
        if (span >= 0.08) {
          const inv = 255 / span;
          for (let i = 0; i < mask.length; i++) mask[i] = Math.round((raw[i] - lo) * inv);
        }
        if (typeof inputTensor.dispose === "function") inputTensor.dispose();
        for (const t of Object.values(outputs)) {
          if (t && typeof t.dispose === "function") t.dispose();
        }
        if (isWhole) cachedMask = {key: imageKey, mask, mw, mh};
      }
      const {rings, contour} = ringsFromMask(mask, mw, mh, 1, u, v, crop);
      self.postMessage({
        type: "rings",
        id: msg.id,
        rings,
        contour,
        ms: Math.round(performance.now() - began),
        waitMs: Math.round(began - waitBegan),
        device,
        inputSize,
        maskSize: [mw, mh],
      });
    } catch (error) {
      self.postMessage({type: "fail", id: msg.id, message: String(error && error.message || error), ms: Math.round(performance.now() - waitBegan)});
    }
  }
};
