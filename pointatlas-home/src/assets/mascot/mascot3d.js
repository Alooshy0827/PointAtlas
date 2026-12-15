// 刘看山 3D 低模 · 简易骨骼 · 程序化动作
// 依赖：同目录下的 three.module.min.js（r160 单文件，MIT，许可证见 three-LICENSE.txt）
// 用法：const mascot = createMascot(canvas, {size: 124}); mascot.setState({...}); mascot.step(dt); mascot.render();
import * as THREE from "./three.module.min.js";

const INK = 0x1c1b19;
const TAU = Math.PI * 2;
const DOWN = new THREE.Vector3(0, -1, 0);
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const smooth = t => t * t * (3 - 2 * t);

// ── 几何体 ────────────────────────────────────────────────
function ellipsoid(rx, ry, rz, w = 24, h = 16) {
  const g = new THREE.SphereGeometry(1, w, h);
  g.applyMatrix4(new THREE.Matrix4().makeScale(rx, ry, rz));
  return g;
}

// 吻部：把脸的前半边沿前后方向推出一块平滑的鼓包，和头连成一体（没有接缝，也没有单独的零件）
const MUZZLE = {y: 0.775, rx: 0.135, ry: 0.115, depth: 0.15};
function muzzlePush(x, y, z) {
  if (z <= 0) return 0;
  const d = Math.hypot(x / MUZZLE.rx, (y - MUZZLE.y) / MUZZLE.ry);
  return MUZZLE.depth * Math.exp(-d * d * d);
}

// 头和身子是一整个白色形体：头窄、肚子圆、底和头顶都收成方一点的圆角，尾巴在背后下方。
// 比例按官方三视图量得（总高 = 1）：头宽 0.41、腹宽 0.53、底 0.20、头顶 0.91。
function bodyProfile() {
  const pts = [];
  for (let i = 0; i <= 14; i++) {            // 底部：方一点的圆角（超椭圆）
    const a = (i / 14) * Math.PI / 2;
    pts.push(new THREE.Vector2(0.265 * Math.pow(Math.sin(a), 0.5), 0.385 - 0.185 * Math.pow(Math.cos(a), 0.5)));
  }
  const mid = [[0.46, 0.263], [0.55, 0.247], [0.64, 0.23], [0.72, 0.217], [0.80, 0.208], [0.855, 0.198]];
  const curve = new THREE.SplineCurve(mid.map(([y, r]) => new THREE.Vector2(r, y)));
  for (const p of curve.getPoints(40).slice(1)) pts.push(p);
  for (let i = 1; i <= 14; i++) {            // 头顶：同样收成方一点的圆角，耳朵正好接在两个角上
    const a = (i / 14) * Math.PI / 2;
    pts.push(new THREE.Vector2(0.198 * Math.pow(Math.cos(a), 0.5), 0.855 + 0.053 * Math.pow(Math.sin(a), 0.5)));
  }
  pts[0].x = 0;
  pts[pts.length - 1].x = 0;
  return pts;
}
// 身体表面：给一个高度和左右位置，算出前后位置与表面朝向（眼睛这类贴脸零件靠它定位）
function bodySurface(pts, x, y) {
  let r = 0;
  for (let i = 1; i < pts.length; i++) {
    if (y <= pts[i].y) {
      const a = pts[i - 1], b = pts[i];
      r = a.x + (b.x - a.x) * clamp((y - a.y) / Math.max(b.y - a.y, 1e-6), 0, 1);
      break;
    }
  }
  const zs = 0.9 + 0.12 * smooth(clamp((y - 0.55) / 0.25, 0, 1));   // 肚子前后略扁，头是圆的
  const back = 0.05 * smooth(clamp((0.75 - y) / 0.35, 0, 1));        // 下半身略向后收
  const z = Math.sqrt(Math.max(r * r - x * x, 0)) * zs;
  const yaw = Math.atan2(x / (r * r), z / (r * zs * r * zs));
  return {z: z - back + muzzlePush(x, y, z), yaw};
}

function bodyGeometry(pts) {
  const segments = 56;
  const g = new THREE.LatheGeometry(pts, segments);
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const y = pos.getY(i);
    const zs = 0.9 + 0.12 * smooth(clamp((y - 0.55) / 0.25, 0, 1));
    const back = 0.05 * smooth(clamp((0.75 - y) / 0.35, 0, 1));
    const z = pos.getZ(i) * zs - back;
    pos.setZ(i, z + muzzlePush(pos.getX(i), y, z));
  }
  g.computeVertexNormals();
  // 车削体首尾两列顶点重合，法线取平均，避免出现一条竖缝；两极直接给上下方向。
  const nor = g.attributes.normal;
  const n = pts.length;
  for (let j = 0; j < n; j++) {
    const a = j, b = segments * n + j;
    const x = nor.getX(a) + nor.getX(b), y = nor.getY(a) + nor.getY(b), z = nor.getZ(a) + nor.getZ(b);
    const l = Math.hypot(x, y, z) || 1;
    nor.setXYZ(a, x / l, y / l, z / l);
    nor.setXYZ(b, x / l, y / l, z / l);
  }
  for (let i = 0; i <= segments; i++) {
    nor.setXYZ(i * n, 0, -1, 0);
    nor.setXYZ(i * n + n - 1, 0, 1, 0);
  }
  // 蒙皮权重：0.60 以下全归身体骨，0.76 以上全归头骨，中间平滑过渡（脖子能弯）。
  const skinIndex = [], skinWeight = [];
  for (let i = 0; i < pos.count; i++) {
    const w = smooth(clamp((pos.getY(i) - 0.60) / 0.16, 0, 1));
    skinIndex.push(0, 1, 0, 0);
    skinWeight.push(1 - w, w, 0, 0);
  }
  g.setAttribute("skinIndex", new THREE.Uint16BufferAttribute(skinIndex, 4));
  g.setAttribute("skinWeight", new THREE.Float32BufferAttribute(skinWeight, 4));
  return g;
}

// 耳朵：底宽约 0.16、露出头顶约 0.10 的圆角三角形；根部往下再直着伸一小段，藏进头里
function earGeometry() {
  const pts = [new THREE.Vector2(0.078, -0.03)];
  for (let i = 0; i <= 14; i++) {
    const t = i / 14;
    pts.push(new THREE.Vector2(0.078 * Math.pow(1 - t, 0.68), t * 0.135));
  }
  pts[pts.length - 1].x = 0;
  const g = new THREE.LatheGeometry(pts, 24);
  g.applyMatrix4(new THREE.Matrix4().makeScale(1, 1, 0.8));
  return g;
}

// 鼻子：不是正椭圆，是上宽下窄、顶略平、像捏出来的一团
function noseGeometry() {
  const g = new THREE.SphereGeometry(1, 32, 22);
  const pos = g.attributes.position, nor = g.attributes.normal;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
    const sx = (1 + 0.2 * y) * 0.113, sy = (0.97 - 0.07 * y) * 0.097, sz = (1 + 0.12 * y) * 0.085;
    pos.setXYZ(i, x * sx, y * sy, z * sz);
    const nx = nor.getX(i) / sx, ny = nor.getY(i) / sy, nz = nor.getZ(i) / sz;
    const l = Math.hypot(nx, ny, nz) || 1;
    nor.setXYZ(i, nx / l, ny / l, nz / l);
  }
  return g;
}

// 把几份带蒙皮权重的几何体拼成一份（耳朵并进身体，描边才会是一条连贯的外轮廓）
function mergeGeometries(list) {
  let count = 0, indexCount = 0;
  for (const g of list) { count += g.attributes.position.count; indexCount += g.index.count; }
  const position = new Float32Array(count * 3), normal = new Float32Array(count * 3);
  const skinIndex = new Uint16Array(count * 4), skinWeight = new Float32Array(count * 4);
  const index = new Uint16Array(indexCount);
  let vOffset = 0, iOffset = 0;
  for (const g of list) {
    position.set(g.attributes.position.array, vOffset * 3);
    normal.set(g.attributes.normal.array, vOffset * 3);
    skinIndex.set(g.attributes.skinIndex.array, vOffset * 4);
    skinWeight.set(g.attributes.skinWeight.array, vOffset * 4);
    for (let i = 0; i < g.index.count; i++) index[iOffset + i] = g.index.getX(i) + vOffset;
    vOffset += g.attributes.position.count;
    iOffset += g.index.count;
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute("position", new THREE.BufferAttribute(position, 3));
  out.setAttribute("normal", new THREE.BufferAttribute(normal, 3));
  out.setAttribute("skinIndex", new THREE.BufferAttribute(skinIndex, 4));
  out.setAttribute("skinWeight", new THREE.BufferAttribute(skinWeight, 4));
  out.setIndex(new THREE.BufferAttribute(index, 1));
  return out;
}

// ── 姿态通道：每个通道是一根弹簧，动作只负责写目标值 ──────────
const CHANNELS = [
  "x", "y", "z", "yaw", "pitch", "roll", "squash", "bodyPitch", "bodyYaw", "bodyRoll",
  "headPitch", "headYaw", "headRoll", "earL", "earR",
  "handLX", "handLY", "handLZ", "handRX", "handRY", "handRZ",
  "legL0", "legL1", "legR0", "legR1", "tail", "eye", "mouth", "nose"
];
const STIFFNESS = {
  x: 120, y: 160, z: 120, yaw: 90, pitch: 90, roll: 90, squash: 140,
  bodyPitch: 90, bodyYaw: 90, bodyRoll: 90, headPitch: 110, headYaw: 110, headRoll: 110,
  earL: 170, earR: 170, handLX: 120, handLY: 120, handLZ: 120, handRX: 120, handRY: 120, handRZ: 120,
  legL0: 160, legL1: 160, legR0: 160, legR1: 160, tail: 130, eye: 900, mouth: 700, nose: 320
};
const DAMPING = 0.9;    // 阻尼比：贴近 iOS 的收尾手感，落定干净、几乎不回弹

// 手的位置（相对肩膀，x 向外、y 向上、z 向前），手肘用两段骨骼的解析 IK 解出来。
const HAND = {
  hang: [0.035, -0.285, 0.01],
  chin: [-0.128, 0.09, 0.235],
  point: [0.07, 0.13, 0.24],
  wave: [0.10, 0.25, 0.03],
  scratch: [-0.012, 0.24, 0.04],
  up: [0.05, 0.28, -0.02],
  knee: [0.02, -0.21, 0.11]
};
const hand = (T, side, p, w = 1) => {
  const [x, y, z] = p;
  if (side < 0) { T.handLX += (x - T.handLX) * w; T.handLY += (y - T.handLY) * w; T.handLZ += (z - T.handLZ) * w; }
  else { T.handRX += (x - T.handRX) * w; T.handRY += (y - T.handRY) * w; T.handRZ += (z - T.handRZ) * w; }
};
const blink = (t, period = 3.6) => (t % period) < 0.16 ? 0.08 : 1;

// ── 动作片段：只写目标值 ──────────────────────────────────
const CLIPS = {
  idle(T, t) {
    T.squash = Math.sin(t * 2.1) * 0.012;
    T.headRoll = Math.sin(t * 0.63) * 0.035;
    T.headPitch = Math.sin(t * 0.9 + 1) * 0.02;
    T.earL = Math.max(0, Math.sin(t * 1.7)) * 0.07;
    T.earR = Math.max(0, Math.sin(t * 1.7 + 2)) * 0.07;
    T.tail = Math.sin(t * 2.4) * 0.18;
    hand(T, -1, HAND.hang); hand(T, 1, HAND.hang);
    T.eye = blink(t);
  },
  loading(T, t) {
    CLIPS.idle(T, t);
    T.y = Math.abs(Math.sin(t * 5.5)) * 0.03;
    T.headYaw = Math.sin(t * 2.2) * 0.2;
  },
  run(T, t) {
    const ph = t * 13;
    T.y = Math.abs(Math.sin(ph)) * 0.055;
    T.pitch = 0.2;
    T.squash = Math.sin(ph * 2) * 0.035;
    T.headPitch = -0.12;
    T.legL0 = Math.sin(ph) * 0.85; T.legR0 = -Math.sin(ph) * 0.85;
    T.legL1 = Math.max(0, Math.cos(ph)) * 0.03; T.legR1 = Math.max(0, -Math.cos(ph)) * 0.03;
    hand(T, -1, [0.04, -0.22, -Math.sin(ph) * 0.11]); hand(T, 1, [0.04, -0.22, Math.sin(ph) * 0.11]);
    T.tail = Math.sin(ph * 1.5) * 0.4;
    T.earL = -0.25; T.earR = -0.25;
    for (const k of ["legL0", "legL1", "legR0", "legR1", "handLX", "handLY", "handLZ", "handRX", "handRY", "handRZ", "y", "squash"]) STIFFNESS[k] = 420;
  },
  look(T, t) {      // 凑近细看：一手托腮，头左右扫
    T.pitch = 0.2; T.z = 0.07; T.headPitch = 0.1;
    T.headYaw = Math.sin(t * 1.15) * 0.32;
    T.bodyPitch = 0.06;
    hand(T, 1, HAND.chin); hand(T, -1, HAND.hang);
    T.tail = Math.sin(t * 3) * 0.25;
    T.eye = blink(t * 0.7, 2.6);
  },
  think(T, t) {     // 歪头想一想
    T.headRoll = 0.3 + Math.sin(t * 1.3) * 0.04;
    T.headPitch = -0.08;
    hand(T, 1, HAND.chin); hand(T, -1, HAND.hang);
    T.tail = Math.sin(t * 4) * 0.3;
    T.earL = Math.max(0, Math.sin(t * 3)) * 0.2;
    T.eye = blink(t, 2.2);
  },
  talk(T, t) {      // 开口讲述：嘴开合 + 手势比划 + 点头
    const syl = Math.abs(Math.sin(t * 9.5)) * (0.55 + 0.45 * Math.sin(t * 2.3 + 0.6));
    T.mouth = 0.2 + 0.8 * syl;
    T.nose = Math.sin(t * 9.5) * 0.004;
    T.squash = Math.sin(t * 5) * 0.01;
    T.headPitch = Math.sin(t * 4.2) * 0.05;
    T.headRoll = Math.sin(t * 1.9) * 0.05;
    hand(T, -1, [0.09 + Math.sin(t * 3.1) * 0.03, -0.12 + Math.sin(t * 2.6) * 0.06, 0.12 + Math.sin(t * 3.1) * 0.05]);
    hand(T, 1, [0.09 + Math.sin(t * 2.3 + 1) * 0.03, -0.14 + Math.sin(t * 2.9 + 1) * 0.06, 0.12 + Math.sin(t * 2.3 + 1) * 0.05]);
    T.tail = Math.sin(t * 5) * 0.3;
    T.eye = blink(t, 2.8);
  },
  sad(T, t) {       // 耷拉
    T.headPitch = 0.34 + Math.sin(t * 0.8) * 0.03;
    T.pitch = 0.08;
    T.earL = -0.5; T.earR = -0.5;
    T.tail = -0.5;
    T.eye = 0.55;
    T.squash = Math.sin(t * 1.4) * 0.01;
    hand(T, -1, [0.02, -0.26, 0.0]); hand(T, 1, [0.02, -0.26, 0.0]);
  },
  sit(T, t) {       // 坐下歇着
    T.y = -0.1;
    T.legL0 = 1.25; T.legR0 = 1.25;
    T.headPitch = 0.08 + Math.sin(t * 1.1) * 0.03;
    T.squash = Math.sin(t * 1.6) * 0.014;
    T.tail = Math.sin(t * 1.8) * 0.3;
    hand(T, -1, HAND.knee); hand(T, 1, HAND.knee);
    T.eye = 0.8 * blink(t, 4.2);
  },
  sleep(T, t) {     // 打瞌睡：头一点一点
    const nod = Math.max(0, Math.sin(t * 0.9));
    T.headPitch = 0.1 + 0.3 * nod * nod;
    T.bodyPitch = 0.05 + 0.05 * nod;
    T.earL = -0.3; T.earR = -0.3;
    T.eye = 0.08;
    T.squash = Math.sin(t * 1.2) * 0.02;
    T.tail = -0.4;
    hand(T, -1, [0.02, -0.26, 0.0]); hand(T, 1, [0.02, -0.26, 0.0]);
  },
  dangle(T, t) {    // 被拎起来
    T.y = 0.07;
    T.roll = Math.sin(t * 3.5) * 0.12;
    T.pitch = Math.sin(t * 2.7) * 0.06;
    hand(T, -1, [0.05 + Math.sin(t * 5) * 0.02, -0.25, Math.sin(t * 4.2) * 0.04]);
    hand(T, 1, [0.05 - Math.sin(t * 5) * 0.02, -0.25, Math.sin(t * 4.2 + 1) * 0.04]);
    T.legL0 = Math.sin(t * 4.4) * 0.3; T.legR0 = Math.sin(t * 4.4 + 1.4) * 0.3;
    T.eye = 1.2;
    T.earL = 0.2; T.earR = 0.2;
    T.tail = Math.sin(t * 6) * 0.4;
  },
  waiting(T, t) {   // 等待授权 / 门禁：双手交叠，期待地左右张望
    T.headYaw = Math.sin(t * 0.8) * 0.18;
    T.headPitch = -0.06 + Math.sin(t * 1.1) * 0.015;
    T.squash = Math.sin(t * 1.8) * 0.012;
    T.earL = Math.max(0, Math.sin(t * 2.2)) * 0.12;
    T.earR = Math.max(0, Math.sin(t * 2.2 + 1.7)) * 0.12;
    T.tail = Math.sin(t * 3) * 0.25;
    hand(T, -1, [0.02, -0.15, 0.11]);
    hand(T, 1, [0.02, -0.15, 0.11]);
    T.eye = blink(t, 2.4);
  },
  scan(T, t) {      // 雷达扫描：原地小步、脑袋大幅巡视，不抢真正跑动的刚度
    const ph = t * 9;
    T.y = 0.02 + Math.abs(Math.sin(ph)) * 0.015;
    T.pitch = 0.05;
    T.headYaw = Math.sin(t * 2.6) * 0.45;
    T.headRoll = Math.sin(t * 1.3) * 0.06;
    T.legL0 = Math.sin(ph) * 0.34; T.legR0 = -Math.sin(ph) * 0.34;
    T.legL1 = Math.max(0, Math.cos(ph)) * 0.012; T.legR1 = Math.max(0, -Math.cos(ph)) * 0.012;
    T.tail = Math.sin(t * 6) * 0.35;
    T.eye = 1.15;
    hand(T, -1, [0.06, -0.1, 0.1]); hand(T, 1, [0.06, -0.1, 0.1]);
  }
};

// 一次性动作：w 是 0→1→0 的包络，叠在基础动作之上
const SHOTS = {
  hop: {dur: 0.45, apply(T, u, w) { T.y += Math.sin(u * Math.PI) * 0.1 * w; T.squash += Math.sin(u * TAU) * 0.04 * w; }},
  happy: {dur: 1.1, apply(T, u, w, t) {
    const jump = u < 0.72 ? Math.abs(Math.sin(u / 0.72 * Math.PI * 2)) * 0.12 : 0;
    T.y += jump * w;
    T.squash += (u < 0.72 ? Math.sin(u / 0.72 * TAU * 2) * 0.04 : 0) * w;
    hand(T, 1, HAND.up, w * (u < 0.8 ? 1 : 0)); hand(T, -1, HAND.up, w * (u < 0.8 ? 1 : 0));
    if (u >= 0.72) { T.yaw += Math.sin((u - 0.72) / 0.28 * TAU * 3) * 0.28 * w; T.tail += Math.sin(t * 30) * 0.5 * w; }   // 抖毛
    T.earL += 0.3 * w; T.earR += 0.3 * w;
  }},
  wave: {dur: 1.3, apply(T, u, w, t) {
    hand(T, 1, [0.10 + Math.sin(t * 11) * 0.05, 0.235, 0.03], w);
    T.headRoll += 0.12 * w; T.earR += 0.2 * w;
  }},
  point: {dur: 1.6, apply(T, u, w, t) {
    hand(T, 1, [0.08 + Math.sin(t * 6) * 0.01, 0.12, 0.225], w);
    T.headYaw += 0.22 * w; T.headPitch -= 0.06 * w;
  }},
  // 圈选处在左边时换一只手
  pointLeft: {dur: 1.6, apply(T, u, w, t) {
    hand(T, -1, [0.08 + Math.sin(t * 6) * 0.01, 0.12, 0.225], w);
    T.headYaw -= 0.22 * w; T.headPitch -= 0.06 * w;
  }},
  scratch: {dur: 1.4, apply(T, u, w, t) {
    hand(T, 1, [-0.012 + Math.sin(t * 16) * 0.015, 0.24 + Math.sin(t * 16 + 1) * 0.02, 0.04], w);
    T.headPitch += 0.1 * w; T.headRoll -= 0.14 * w; T.eye *= 1 - 0.45 * w;
  }},
  stretch: {dur: 1.5, apply(T, u, w) {
    hand(T, 1, [0.05, 0.255, -0.04], w); hand(T, -1, [0.05, 0.255, -0.04], w);
    T.squash += 0.07 * w; T.headPitch -= 0.24 * w; T.eye *= 1 - 0.9 * w; T.earL += 0.25 * w; T.earR += 0.25 * w;
  }},
  spin: {dur: 0.9, apply(T, u, w) {
    T.yaw += smooth(u) * TAU * w;
    hand(T, 1, [0.2, 0.03, 0.0], w); hand(T, -1, [0.2, 0.03, 0.0], w);
  }},
  tilt: {dur: 1.4, apply(T, u, w) { T.headRoll += 0.3 * w; T.earL += 0.25 * w; T.earR -= 0.1 * w; }},
  shake: {dur: 0.5, apply(T, u, w, t) { T.yaw += Math.sin(t * 34) * 0.22 * w; T.tail += Math.sin(t * 30) * 0.5 * w; }},
  pet: {dur: 1.5, apply(T, u, w, t) {   // 被摸头：往手心蹭、眯眼、抖耳
    T.headRoll += Math.sin(t * 5) * 0.16 * w;
    T.headPitch += 0.08 * w;
    T.y -= 0.03 * w;
    T.eye *= 1 - 0.75 * w;
    T.earL += Math.max(0, Math.sin(t * 7)) * 0.25 * w;
    T.earR += Math.max(0, Math.sin(t * 7 + 2)) * 0.25 * w;
    T.tail += Math.sin(t * 12) * 0.4 * w;
    hand(T, 1, HAND.chin, w); hand(T, -1, HAND.hang, w);
  }},
  encourage: {dur: 1.4, apply(T, u, w, t) {   // 先轻轻摇头，再举手打气
    T.headYaw += Math.sin(u * Math.PI * 4) * 0.14 * w;
    T.headRoll += 0.1 * w;
    T.tail += Math.sin(t * 9) * 0.3 * w;
    if (u > 0.5) hand(T, 1, [0.06, 0.2, 0.1], w);
  }},
  celebrate: {dur: 1.5, apply(T, u, w, t) {   // 三连跳 + 双手高举 + 半圈庆祝
    const jump = Math.abs(Math.sin(u * Math.PI * 3)) * 0.16;
    T.y += jump * w;
    T.squash += Math.sin(u * Math.PI * 6) * 0.04 * w;
    hand(T, 1, HAND.up, w); hand(T, -1, HAND.up, w);
    T.tail += Math.sin(t * 34) * 0.55 * w;
    T.earL += 0.35 * w; T.earR += 0.35 * w;
    T.yaw += smooth(clamp((u - 0.55) / 0.45, 0, 1)) * Math.PI * w;
  }},
  write: {dur: 1.6, apply(T, u, w, t) {   // 低头在身前记录
    T.headPitch += 0.16 * w;
    T.headYaw += 0.12 * w;
    hand(T, 1, [0.03 + Math.sin(t * 14) * 0.03, -0.1 + Math.cos(t * 14) * 0.02, 0.2], w);
    hand(T, -1, HAND.knee, w);
    T.tail += Math.sin(t * 4) * 0.2 * w;
    T.eye *= 1 - 0.2 * w;
  }},
  wakeGreet: {dur: 1.7, apply(T, u, w, t) {   // 揉眼后挥手打招呼
    T.headRoll += 0.1 * w;
    T.earL += 0.2 * w;
    if (u < 0.4) {
      hand(T, 1, HAND.scratch, w);
      T.eye *= 1 - 0.6 * w;
    } else {
      hand(T, 1, [0.10 + Math.sin(t * 11) * 0.05, 0.25, 0.03], w);
    }
  }},
  salute: {dur: 1.2, apply(T, u, w, t) {   // 立正致意
    T.squash += 0.03 * w;
    hand(T, 1, [0.02, 0.26, 0.14], w);
    T.headPitch -= 0.06 * w;
    T.earL += 0.15 * w; T.earR += 0.15 * w;
    T.tail += Math.sin(u * Math.PI) * 0.3 * w;
  }}
};

export function createRenderer(canvas) {
  const renderer = new THREE.WebGLRenderer({canvas, alpha: true, antialias: true});
  renderer.setClearColor(0x000000, 0);
  return renderer;
}

export function createMascot(canvas, options = {}) {
  // 预览页会同时开很多格，共用一个渲染器（浏览器对 WebGL 上下文数量有上限），再把结果贴到各自的 2D 画布上。
  const shared = options.renderer || null;
  let renderer;
  try {
    renderer = shared || createRenderer(canvas);
  } catch (error) {
    return null;
  }
  const blit = shared ? canvas.getContext("2d") : null;
  const scene = new THREE.Scene();
  const FOV = 20, DIST = 3.6;
  const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 20);
  camera.position.set(0, 0.62, DIST);
  camera.lookAt(0, 0.5, 0);
  scene.add(new THREE.HemisphereLight(0xffffff, 0xf1efe9, 3.0));
  const key = new THREE.DirectionalLight(0xffffff, 1.3);
  key.position.set(-1.4, 2.4, 2.6);
  scene.add(key);

  const white = new THREE.MeshStandardMaterial({color: 0xffffff, roughness: 0.92, metalness: 0});
  const black = new THREE.MeshStandardMaterial({color: INK, roughness: 0.42, metalness: 0});
  // 手绘描边：把同一份几何体沿法线外推一圈、只画背面，颜色用墨线色；粗细带一点抖动，每 1/8 秒换一次。
  const outlineUniforms = {uThickness: {value: 0.012}, uTime: {value: 0}};
  const outline = new THREE.MeshBasicMaterial({color: INK, side: THREE.BackSide});
  outline.onBeforeCompile = shader => {
    shader.uniforms.uThickness = outlineUniforms.uThickness;
    shader.uniforms.uTime = outlineUniforms.uTime;
    shader.vertexShader = "uniform float uThickness;\nuniform float uTime;\n" + shader.vertexShader.replace(
      "#include <begin_vertex>",
      `#include <begin_vertex>
       float wob = sin(position.x * 23.0 + position.y * 17.0 + uTime) * 0.5 + sin(position.y * 31.0 - position.z * 19.0 + uTime * 1.7) * 0.5;
       transformed += normalize(normal) * uThickness * (1.0 + 0.32 * wob);`
    );
  };

  // ── 骨骼 ────────────────────────────────────────────────
  const root = new THREE.Group();          // 位置 / 朝向 / 整体倾斜
  const pelvis = new THREE.Group();        // 身体前倾、侧倾、挤压
  pelvis.position.set(0, 0.30, -0.03);
  const bodyBone = new THREE.Bone();
  const headBone = new THREE.Bone();
  headBone.position.set(0, 0.38, 0);       // 脖子枢轴（根空间 y≈0.68）
  bodyBone.add(headBone);
  pelvis.add(bodyBone);
  root.add(pelvis);

  const profile = bodyProfile();
  // 耳朵并进身体网格，各挂一根耳骨（索引 2、3），这样描边是一条连贯的外轮廓，不会出现耳朵根部的横线
  const EAR = {x: 0.116, y: 0.875, z: -0.03, tilt: 0.03};
  const parts = [bodyGeometry(profile)];
  const earBones = [-1, 1].map((side, i) => {
    const bone = new THREE.Bone();
    bone.position.set(side * EAR.x, EAR.y - 0.68, EAR.z + 0.03);
    bone.rotation.z = -side * EAR.tilt;
    headBone.add(bone);
    const g = earGeometry();
    g.applyMatrix4(new THREE.Matrix4().makeRotationZ(-side * EAR.tilt).setPosition(side * EAR.x, EAR.y, EAR.z));
    const n = g.attributes.position.count;
    const idx = new Uint16Array(n * 4), w = new Float32Array(n * 4);
    for (let k = 0; k < n; k++) { idx[k * 4] = 2 + i; w[k * 4] = 1; }
    g.setAttribute("skinIndex", new THREE.Uint16BufferAttribute(idx, 4));
    g.setAttribute("skinWeight", new THREE.Float32BufferAttribute(w, 4));
    parts.push(g);
    return bone;
  });
  const bodyMesh = new THREE.SkinnedMesh(mergeGeometries(parts), white);
  bodyMesh.position.copy(pelvis.position).negate();
  bodyMesh.frustumCulled = false;
  pelvis.add(bodyMesh);
  root.updateMatrixWorld(true);
  const skeleton = new THREE.Skeleton([bodyBone, headBone, ...earBones]);
  bodyMesh.bind(skeleton);
  const bodyOutline = new THREE.SkinnedMesh(bodyMesh.geometry, outline);
  bodyOutline.position.copy(bodyMesh.position);
  bodyOutline.frustumCulled = false;
  pelvis.add(bodyOutline);
  bodyOutline.bind(skeleton, bodyMesh.bindMatrix);

  const outlineOf = mesh => {
    const o = new THREE.Mesh(mesh.geometry, outline);
    o.position.copy(mesh.position); o.rotation.copy(mesh.rotation); o.scale.copy(mesh.scale);
    mesh.parent.add(o);
    return o;
  };
  // 根空间坐标 → 挂到某根骨头上（骨骼在静止姿态下的世界位置已知）
  const attach = (bone, mesh, x, y, z) => {
    const w = new THREE.Vector3();
    bone.getWorldPosition(w);
    mesh.position.set(x - w.x, y - w.y, z - w.z);
    bone.add(mesh);
    return mesh;
  };

  // 脸：吻部已经并进身体网格；鼻尖一颗大黑鼻，眼睛在头两侧靠前，离得很开
  const nose = attach(headBone, new THREE.Mesh(noseGeometry(), black), 0, 0.78, 0.335);
  const noseY = nose.position.y;
  const eyes = [-1, 1].map(side => {
    const s = bodySurface(profile, side * 0.165, 0.778);
    const eye = attach(headBone, new THREE.Mesh(ellipsoid(0.026, 0.031, 0.016, 16, 12), black), side * 0.165, 0.778, s.z - 0.004);
    eye.rotation.y = s.yaw;
    return eye;
  });
  // 嘴：官方形象平时看不到嘴，开口讲述时才在鼻子下方张开一条
  const mouth = attach(headBone, new THREE.Mesh(ellipsoid(0.045, 0.026, 0.012, 16, 10), black), 0, 0.675, 0.288);
  mouth.rotation.x = 0.99;
  mouth.visible = false;
  const tailPivot = attach(bodyBone, new THREE.Group(), 0, 0.37, -0.29);
  const tail = new THREE.Mesh(ellipsoid(0.083, 0.083, 0.083), white);
  tail.position.z = -0.035;
  tailPivot.add(tail);
  outlineOf(tail);

  // 手臂：一根连续弯曲的管子（肩 → 手），手肘位置用两段骨骼的解析 IK 解出来，弯的时候没有折角
  const L1 = 0.155, L2 = 0.145, RINGS = 14, RADIAL = 12;
  const arms = [-1, 1].map(side => {
    const shoulder = attach(bodyBone, new THREE.Group(), side * 0.243, 0.56, -0.02);
    const count = (RINGS + 1) * RADIAL;
    const positions = new Float32Array(count * 3), normals = new Float32Array(count * 3);
    const index = [];
    for (let i = 0; i < RINGS; i++) {
      for (let j = 0; j < RADIAL; j++) {
        const a = i * RADIAL + j, b = i * RADIAL + (j + 1) % RADIAL;
        index.push(a, b, a + RADIAL, b, b + RADIAL, a + RADIAL);
      }
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute("normal", new THREE.BufferAttribute(normals, 3));
    geometry.setIndex(index);
    const tube = new THREE.Mesh(geometry, black);
    tube.frustumCulled = false;
    const cap = new THREE.Mesh(ellipsoid(0.036, 0.036, 0.036, 14, 10), black);   // 肩头：把管子的开口盖成圆的
    const hand = new THREE.Group();
    hand.add(new THREE.Mesh(ellipsoid(0.04, 0.036, 0.032, 16, 12), black));
    for (let i = -1; i <= 1; i++) {
      const finger = new THREE.Mesh(new THREE.CapsuleGeometry(0.015, 0.014, 4, 10), black);
      finger.position.set(i * 0.024, -0.03, 0.004);
      finger.rotation.z = i * 0.3;
      hand.add(finger);
    }
    shoulder.add(tube, cap, hand);
    return {side, shoulder, hand, positions, normals, geometry};
  });
  // 腿：髋 → 脚踝
  const legs = [-1, 1].map(side => {
    const hip = new THREE.Group();
    hip.position.set(side * 0.111, 0.225, -0.04);
    const leg = new THREE.Mesh(new THREE.CylinderGeometry(0.046, 0.044, 0.16, 18), black);
    leg.position.y = -0.08;
    const ankle = new THREE.Group();
    ankle.position.y = -0.16;
    const foot = new THREE.Mesh(ellipsoid(0.055, 0.037, 0.097), black);
    foot.position.set(0, -0.028, 0.03);
    ankle.add(foot);
    hip.add(leg, ankle);
    root.add(hip);
    return {side, hip, ankle};
  });
  scene.add(root);

  // ── 状态与弹簧 ──────────────────────────────────────────
  const state = {mood: "ready", speaking: false, busy: false, moving: false, away: false, dragging: false, facing: "right", asleep: false, sitting: false, view: null};
  const cur = {}, target = {};
  for (const k of CHANNELS) { cur[k] = {value: 0, vel: 0}; target[k] = 0; }
  cur.eye.value = 1;
  const baseStiff = {...STIFFNESS};
  const shots = [];
  let time = 0, idleFor = 0, nextIdle = 6, wakeStretch = false;

  function pickBase() {
    if (state.dragging) return CLIPS.dangle;
    if (state.moving) return CLIPS.run;
    if (state.sitting) return CLIPS.sit;      // 坐下歇着：设置面板打开时用
    if (state.speaking) return CLIPS.talk;
    if (state.mood === "scanning") return CLIPS.scan;
    if (state.mood === "waiting") return CLIPS.waiting;
    if (state.mood === "looking" || state.busy) return CLIPS.look;
    if (state.mood === "curious") return CLIPS.think;
    if (state.mood === "error") return CLIPS.sad;
    if (state.mood === "stopped") return CLIPS.sit;
    if (state.mood === "loading") return CLIPS.loading;
    return state.asleep ? CLIPS.sleep : CLIPS.idle;
  }

  const vH = new THREE.Vector3(), vE = new THREE.Vector3(), vC = new THREE.Vector3();
  const vM = new THREE.Vector3(), vT = new THREE.Vector3(), vN = new THREE.Vector3(), vP = new THREE.Vector3(), vQ = new THREE.Vector3();
  function solveArm(arm, hx, hy, hz) {
    vH.set(hx * arm.side, hy, hz);
    const reach = clamp(vH.length(), 0.05, L1 + L2 - 0.004);
    if (vH.lengthSq() < 1e-8) vH.set(0, -1, 0); else vH.normalize();
    const a = (L1 * L1 - L2 * L2 + reach * reach) / (2 * reach);
    const h = Math.sqrt(Math.max(L1 * L1 - a * a, 0));
    vQ.set(arm.side * 0.6, -0.7, -0.4);                 // 手肘朝外、朝后
    vQ.addScaledVector(vH, -vQ.dot(vH)).normalize();
    vE.copy(vH).multiplyScalar(a).addScaledVector(vQ, h);          // 手肘
    vH.multiplyScalar(reach);                                     // 手的实际位置
    vC.copy(vE).multiplyScalar(2).addScaledVector(vH, -0.5);       // 二次贝塞尔的控制点：曲线在中点正好经过手肘
    vM.crossVectors(vE, vH);                                      // 弯曲平面的法线，整根管子共用，不会扭
    if (vM.lengthSq() < 1e-6) vM.set(0, 0, 1);
    vM.normalize();
    const pos = arm.positions, nor = arm.normals;
    for (let i = 0; i <= RINGS; i++) {
      const t = i / RINGS, u = 1 - t;
      vP.copy(vC).multiplyScalar(2 * u * t).addScaledVector(vH, t * t);
      vT.copy(vC).multiplyScalar(2 * u).addScaledVector(vQ.copy(vH).sub(vC), 2 * t).normalize();
      vN.crossVectors(vM, vT).normalize();
      const r = 0.036 - 0.006 * t;                               // 肩粗腕细
      for (let j = 0; j < RADIAL; j++) {
        const th = (j / RADIAL) * TAU, c = Math.cos(th), s = Math.sin(th);
        const nx = c * vN.x + s * vM.x, ny = c * vN.y + s * vM.y, nz = c * vN.z + s * vM.z;
        const k = (i * RADIAL + j) * 3;
        pos[k] = vP.x + r * nx; pos[k + 1] = vP.y + r * ny; pos[k + 2] = vP.z + r * nz;
        nor[k] = nx; nor[k + 1] = ny; nor[k + 2] = nz;
      }
      if (i === RINGS) { arm.hand.position.copy(vP); arm.hand.quaternion.setFromUnitVectors(DOWN, vT); }
    }
    arm.geometry.attributes.position.needsUpdate = true;
    arm.geometry.attributes.normal.needsUpdate = true;
  }

  function apply() {
    const p = {};
    for (const k of CHANNELS) p[k] = cur[k].value;
    root.position.set(p.x, p.y, p.z);
    root.rotation.order = "YXZ";
    root.rotation.set(p.pitch, p.yaw, p.roll);
    const sy = 1 + p.squash, sxz = 1 - p.squash * 0.5;
    pelvis.scale.set(sxz, sy, sxz);
    pelvis.rotation.set(p.bodyPitch, p.bodyYaw, p.bodyRoll);
    headBone.rotation.set(p.headPitch, p.headYaw, p.headRoll);
    earBones[0].rotation.z = EAR.tilt + p.earL;
    earBones[1].rotation.z = -EAR.tilt - p.earR;
    solveArm(arms[0], p.handLX, p.handLY, p.handLZ);
    solveArm(arms[1], p.handRX, p.handRY, p.handRZ);
    legs[0].hip.rotation.x = -p.legL0; legs[1].hip.rotation.x = -p.legR0;
    legs[0].hip.position.y = 0.225 + p.legL1; legs[1].hip.position.y = 0.225 + p.legR1;
    tailPivot.rotation.y = p.tail;
    for (const eye of eyes) eye.scale.y = clamp(p.eye, 0.06, 1.3);
    mouth.visible = p.mouth > 0.05;
    mouth.scale.set(1, 0.3 + p.mouth, 1);
    nose.position.y = noseY + p.nose;
  }

  function step(dt) {
    dt = clamp(dt, 0, 1 / 20);
    time += dt;
    idleFor += dt;
    for (const k of CHANNELS) target[k] = 0;
    Object.assign(STIFFNESS, baseStiff);
    const T = target;
    pickBase()(T, time);
    const dir = state.facing === "left" ? -1 : 1;
    T.yaw += state.view !== null ? state.view : state.moving ? dir * 1.15 : (state.away ? dir * 0.5 : 0);
    // 待命时偶尔自己动一下
    if (!state.asleep && !state.speaking && !state.moving && !state.dragging && state.mood === "ready" && idleFor > nextIdle) {
      idleFor = 0;
      nextIdle = 6 + ((time * 7.3) % 5);
      shots.push({name: time % 3 < 1 ? "tilt" : time % 3 < 2 ? "shake" : "spin", t: 0});
    }
    for (let i = shots.length - 1; i >= 0; i--) {
      const s = shots[i];
      s.t += dt;
      const def = SHOTS[s.name];
      if (!def || s.t >= def.dur) { shots.splice(i, 1); continue; }
      const u = s.t / def.dur;
      def.apply(T, u, Math.sin(u * Math.PI) ** 0.5, time);
    }
    for (const k of CHANNELS) {
      const c = cur[k];
      if (k === "eye") { c.value = T.eye; c.vel = 0; continue; }
      const stiff = STIFFNESS[k];
      c.vel += ((T[k] - c.value) * stiff - c.vel * 2 * DAMPING * Math.sqrt(stiff)) * dt;
      c.value += c.vel * dt;
    }
    outlineUniforms.uTime.value = Math.floor(time * 8) / 8 * 6.0;
    apply();
  }

  let px = 0;
  function setSize(next) {
    px = next;
    const ratio = options.pixelRatio || Math.min(globalThis.devicePixelRatio || 1, 3);
    renderer.setPixelRatio(ratio);
    renderer.setSize(px, px, false);
    renderer.__px = px;
    // 描边粗细按屏幕像素算：约 1.9px，窗口再小线条也不会糊成一团
    outlineUniforms.uThickness.value = 1.9 * (2 * Math.tan(FOV * Math.PI / 360) * DIST) / px;
    if (blit) { canvas.width = canvas.height = Math.round(px * ratio); }
  }
  setSize(options.size || 124);

  return {
    setState(next) {
      const before = {...state};
      Object.assign(state, next);
      const changed = ["mood", "speaking", "busy", "moving", "away", "dragging", "sitting"].some(k => before[k] !== state[k]);
      if (changed) {
        if (before.asleep && !state.asleep) wakeStretch = true;
        idleFor = 0;
      }
      if (wakeStretch) { wakeStretch = false; shots.push({name: "stretch", t: 0}); }
    },
    play(name) { if (SHOTS[name]) shots.push({name, t: 0}); },
    setSize,
    step,
    render() {
      if (shared && renderer.__px !== px) setSize(px);
      renderer.render(scene, camera);
      if (blit) {
        blit.clearRect(0, 0, canvas.width, canvas.height);
        blit.drawImage(renderer.domElement, 0, 0, canvas.width, canvas.height);
      }
    },
    dispose() {
      const geometries = new Set();
      const materials = new Set();
      scene.traverse(object => {
        if (object.geometry) geometries.add(object.geometry);
        const group = Array.isArray(object.material) ? object.material : [object.material];
        for (const material of group) if (material) materials.add(material);
      });
      for (const geometry of geometries) geometry.dispose?.();
      for (const material of materials) material.dispose?.();
      skeleton.dispose?.();
      if (!shared) {
        renderer.dispose();
        renderer.forceContextLoss?.();
      }
    },
    state
  };
}
