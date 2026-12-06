"""角色活化的"编排层"：把角色状态 + 时间翻译成一组光效指令。

设计边界（为什么是这个形状）：
  - **不是新绘制引擎**。项目已有 glow（halo/ring/dot/spark）与 particles
    （burst/sparkle），这里只输出"画哪种原语、画在哪、多大、多亮"，由
    renderer 分发。这样本模块零 pygame 依赖，可在无显示器/无相机的机器上
    离线单测——这是"活过来"能被回归测试覆盖的前提。
  - **纯函数**。同输入同输出，不读时钟、不存状态；所有时间都由调用方
    传入（`t` 秒），测试可以任意快进。
  - **只加光**。投影物理上只能加光，指令里没有"变暗/遮挡"语义；渲染端
    统一走 BLEND_RGB_ADD。
  - **半径用页宽归一化**。投影幅面随标定缩放，归一化半径乘页宽像素才是
    真实大小；直接给像素会让不同分辨率下大小漂移。

节奏参数是儿童绘本伴读场景实测口径（呼吸慢、口型快、眨眼偶发）：
    BREATH_PERIOD_S  3.2 s  呼吸起伏一个来回——比成人静息略慢，显安静
    MOUTH_PERIOD_S   0.22 s 口型开合一个来回≈4.5 Hz，接近中文音节率
    BLINK_PERIOD_S   4.3 s  眨眼间隔；单次 0.12 s
    ENTRY_WINDOW_S   0.9 s  登场光效窗口（环扩散 + 一次性粒子）
"""

from __future__ import annotations

import math
from dataclasses import dataclass

BREATH_PERIOD_S = 3.2
MOUTH_PERIOD_S = 0.22
BLINK_PERIOD_S = 4.3
BLINK_DURATION_S = 0.12
ENTRY_WINDOW_S = 0.9

# 光效半径的安全上限（页宽归一化）：再大就会盖到相邻角色/正文上，
# 违反"投影只加光不遮挡内容"——加色过强同样会洗白印刷内容。
MAX_RADIUS = 0.34
MIN_RADIUS = 0.02


@dataclass(frozen=True)
class CharState:
    """一个角色的活化状态。bbox 是页归一化 (x, y, w, h)，与 objects 同口径。"""

    name: str = ""
    bbox: tuple[float, float, float, float] | None = None
    entered_at: float = 0.0
    speaking: bool = False
    speak_started_at: float = 0.0
    level: str = "L2"

    def visible(self) -> bool:
        return bool(self.name) and self.bbox is not None


@dataclass(frozen=True)
class DrawCmd:
    """一条光效指令。r 是页宽归一化半径；alpha 只用于粒子亮度（0~1，0.1 档）。"""

    kind: str                       # halo | ring | dot | spark
    uv: tuple[float, float]
    r: float
    level: str = "L2"
    alpha: float = 1.0


def _q(value: float, step: float = 0.002) -> float:
    """量化：glow 的贴图缓存以半径/亮度为键，浮点抖动会让缓存无限膨胀。"""
    return round(float(value) / step) * step


def _center(bbox) -> tuple[float, float]:
    x, y, w, h = bbox
    # 保留 6 位：浮点尾差会让"同输入同输出"的断言与贴图缓存键抖动
    return (round(x + w / 2.0, 6), round(y + h / 2.0, 6))


def _base_radius(bbox) -> float:
    """角色半径 = 半短边，短边不到页宽 4% 时给一个最小可见尺寸。"""
    _x, _y, w, h = bbox
    r = max(min(float(w), float(h)) * 0.55, MIN_RADIUS)
    return min(r, MAX_RADIUS)


def character_pose(st: CharState, t: float) -> dict:
    """角色的连续量：呼吸/口型/眨眼/登场进度。纯函数，便于逐项断言。"""
    if not st.visible():
        return {"visible": False, "age": 0.0, "breath": 0.0,
                "mouth": 0.0, "blink": 0.0, "entry": 0.0}
    age = max(0.0, float(t) - float(st.entered_at))
    breath = 0.5 + 0.5 * math.sin(2.0 * math.pi * float(t) / BREATH_PERIOD_S)
    mouth = 0.0
    if st.speaking:
        mouth = 0.5 + 0.5 * math.sin(
            2.0 * math.pi * float(t) / MOUTH_PERIOD_S)
    phase = (float(t) % BLINK_PERIOD_S) / BLINK_PERIOD_S
    blink = 1.0 if phase * BLINK_PERIOD_S <= BLINK_DURATION_S else 0.0
    entry = min(1.0, age / ENTRY_WINDOW_S)
    return {"visible": True, "age": age, "breath": breath,
            "mouth": mouth, "blink": blink, "entry": entry}


def build_char_commands(st: CharState, t: float) -> list[DrawCmd]:
    """稳态光效指令（不含一次性登场粒子，见 entry_burst）。

    bbox 缺失 / 无名字 → 空列表：宁可不画，也不能把光打到页外。
    登场窗口内额外给一圈向外扩散的环，让"活过来"有明确的起点。
    """
    if not st.visible():
        return []
    pose = character_pose(st, t)
    cx, cy = _center(st.bbox)
    base = _base_radius(st.bbox)
    level = st.level or "L2"

    # 呼吸：半径 ±6%，用 halo（柔和外扩）而不是 ring（硬边），避免像 UI 框
    halo_r = _q(base * (1.0 + 0.06 * (pose["breath"] - 0.5) * 2.0))
    cmds = [DrawCmd("halo", (cx, cy), halo_r, "L1")]

    # 登场环：0→1 扩散并同时衰减（alpha 量化到 0.1 档，护住贴图缓存）
    if pose["age"] <= ENTRY_WINDOW_S:
        grow = 0.55 + 0.85 * pose["entry"]
        alpha = _q(max(0.0, 1.0 - pose["entry"]), 0.1)
        if alpha > 0:
            cmds.append(DrawCmd("ring", (cx, cy), _q(base * grow),
                                level, alpha))

    # 口型：只有说话时才有，位置在角色中心偏下（嘴的位置）。
    # 半径随 mouth 开合，最小 0.02 页宽保证可见。
    if st.speaking and pose["mouth"] > 0.0:
        mouth_r = _q(0.018 + 0.028 * pose["mouth"])
        cmds.append(DrawCmd("dot", (cx, cy + base * 0.45), mouth_r, "L2",
                            _q(0.5 + 0.4 * pose["mouth"], 0.1)))

    # 眨眼：闭眼瞬间给两个小光点，代替画眼睛（加色不能画黑眼珠）
    if pose["blink"] > 0.0:
        eye_dy = base * 0.28
        eye_dx = base * 0.26
        cmds.append(DrawCmd("spark", (cx - eye_dx, cy - eye_dy),
                            _q(0.012), "L3", 0.4))
        cmds.append(DrawCmd("spark", (cx + eye_dx, cy - eye_dy),
                            _q(0.012), "L3", 0.4))
    return cmds


def entry_burst(st: CharState, t: float) -> tuple[int, float] | None:
    """登场粒子的一次性触发规格；不在窗口内返回 None。

    返回 (数量, 速度)。renderer 用 (name, entered_at) 去重，保证一次登场
    只放一簇，而不是逐帧喷射（那会把整块书页打白）。
    """
    if not st.visible():
        return None
    age = float(t) - float(st.entered_at)
    if age < 0.0 or age > ENTRY_WINDOW_S:
        return None
    return (12, 60.0)


def center_uv(st: CharState) -> tuple[float, float]:
    """角色中心（页归一化），无 bbox 时给页心，供渲染端一次换算。"""
    if st.bbox is None:
        return (0.5, 0.5)
    return _center(st.bbox)


def barkey(st: CharState) -> tuple[str, float]:
    """登场去重键：换角色或同一角色重新登场都要能再放一次粒子。"""
    return (st.name, round(float(st.entered_at), 3))
