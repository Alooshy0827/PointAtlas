"""试镜筛选预测有效性离线验证（2026-11-14 夜间任务）。

问题：scheduler._screen_pick_seed 用 17 帧短样的 QA（drift/motion）预测 65 帧
全量结果。17 帧的 drift 与全量的 drift 是否同向、能否用同一套阈值？

方法（纯离线，不碰 GPU/相机）：
  1. 取 data/output 下真实的 Wan I2V 出片（排除拼接/对比视频）；
  2. 直接解码帧到内存（不重编码，避免压缩噪声污染指标），按
     [17, 25, 33, 49, 65, 全量] 各截断长度计算 video_qa 同款
     motion（逐帧灰度平均差）与 drift（首尾帧灰度差）；
  3. 对每组截断长度套用现行门禁（drift>12 且 motion>1.6，或 drift>28），
     与全量判定对比；并给出 drift_17 与 drift_full 的秩相关（Spearman）。

判读口径：
  - 若 17 帧判定与全量判定一致、且秩相关显著为正 → 试镜有预测力，保持默认开；
  - 若 17 帧系统性低估 drift（大概率，drift 是累计量）→ 需要独立试镜阈值，
    工具会按样本给出建议值（screen 阈值 = 能复现全量判定的最大分离点）。

用法：
    python -m tools.screening_validation            # 控制台报告
    python -m tools.screening_validation --json x   # 同时落盘 JSON 报告
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.agents import video_qa  # noqa: E402

# 单条 I2V 出片（拼接/三路对比不算一次生成，不纳入）
CANDIDATES = (
    "nihaochi_p007_i2v.mp4",      # 81f 640×768，文档记载全量 drift≈39（拒）
    "nihaochi_p008_i2v.mp4",      # 81f 640×768，文档记载全量 drift≈35.7（拒）
    "0804644a4e43034f_video.mp4",  # 49f 640×368，演示缓存（留用=合格）
    "三个和尚_wan_action.mp4",     # 49f 640×368
    "三个和尚_wan_demo.mp4",       # 49f 640×368
)

TRUNCATIONS = (17, 25, 33, 49, 65)


def _decode_gray(video_path: Path) -> list[np.ndarray]:
    import cv2
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32))
    cap.release()
    return frames


def _metrics(gray: list[np.ndarray]) -> dict:
    """与 video_qa.measure 同公式，但直接吃内存帧（不重编码）。"""
    diffs = [float(np.abs(gray[i] - gray[i - 1]).mean())
             for i in range(1, len(gray))]
    return {
        "frames": len(gray),
        "motion": round(float(np.mean(diffs)), 2) if diffs else 0.0,
        "drift": round(float(np.abs(gray[-1] - gray[0]).mean()), 2),
    }


def _verdict(m: dict) -> bool:
    """与 video_qa.check 同门槛：True=合格。"""
    bad = m["drift"] > video_qa.DRIFT_REJECT and m["motion"] > video_qa.MOTION_REJECT
    if m["drift"] > video_qa.DRIFT_HARD:
        bad = True
    return not bad


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    rx = np.argsort(np.argsort(xs)).astype(float)
    ry = np.argsort(np.argsort(ys)).astype(float)
    rx -= rx.mean()
    ry -= ry.mean()
    denom = float(np.sqrt((rx ** 2).sum() * (ry ** 2).sum()))
    return round(float((rx * ry).sum() / denom), 3) if denom else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=None, help="JSON 报告落盘路径")
    ap.add_argument("--screen-frames", type=int, default=17,
                    help="试镜帧数（默认 17，与 VIDEO_SCREEN_FRAMES 一致）")
    args = ap.parse_args()

    rows = []
    for name in CANDIDATES:
        p = ROOT / "data" / "output" / name
        if not p.exists():
            print(f"[skip] {name} 不存在")
            continue
        gray = _decode_gray(p)
        if len(gray) < 20:
            print(f"[skip] {name} 仅 {len(gray)} 帧")
            continue
        full = _metrics(gray)
        entry = {"video": name, "full": full, "full_ok": _verdict(full),
                 "trunc": {}}
        for n in TRUNCATIONS + (len(gray),):
            if n >= len(gray):
                continue
            m = _metrics(gray[:n])
            entry["trunc"][str(n)] = {**m, "ok": _verdict(m)}
        rows.append(entry)

    if not rows:
        print("没有可用样本")
        return 1

    sf = args.screen_frames
    print(f"\n=== 试镜（{sf} 帧） vs 全量 判定对比 ===")
    print(f"{'video':<34} {'full帧':>5} {'全量drift':>9} {'全量motion':>10} "
          f"{'全量判':>5} | {sf}帧drift {sf}帧motion {sf}帧判 一致?")
    agree = 0
    d17, dfull, ratio = [], [], []
    for r in rows:
        t = r["trunc"].get(str(sf))
        if t is None:
            continue
        same = (t["ok"] == r["full_ok"])
        agree += int(same)
        d17.append(t["drift"])
        dfull.append(r["full"]["drift"])
        if t["drift"] > 0.5:
            ratio.append(r["full"]["drift"] / t["drift"])
        print(f"{r['video']:<34} {r['full']['frames']:>5} "
              f"{r['full']['drift']:>9} {r['full']['motion']:>10} "
              f"{'✅' if r['full_ok'] else '❌':>5} | "
              f"{t['drift']:>8} {t['motion']:>8} "
              f"{'✅' if t['ok'] else '❌':>4} {'✔' if same else '✘'}")

    print(f"\n判定一致率：{agree}/{len(d17)}")
    sp = _spearman(d17, dfull)
    if sp is not None:
        print(f"drift 秩相关（Spearman，{sf} 帧 vs 全量）：{sp}")
    if ratio:
        print(f"drift 放大比 全量/{sf}帧：中位 {sorted(ratio)[len(ratio)//2]:.2f}"
              f"（范围 {min(ratio):.2f}~{max(ratio):.2f}）——drift 随帧数累计，"
              f"试镜阈值不能直接沿用全量的 12")

    # 逐截断长度的判定一致性（看多少帧开始稳定）
    print("\n=== 各截断长度的判定与全量一致数 ===")
    for n in TRUNCATIONS:
        ok_n = sum(1 for r in rows
                   if str(n) in r["trunc"] and r["trunc"][str(n)]["ok"] == r["full_ok"])
        total = sum(1 for r in rows if str(n) in r["trunc"])
        if total:
            print(f"  {n:>3} 帧：{ok_n}/{total} 一致")

    # 建议试镜阈值：在 17 帧上能分开 合格/不合格 的最大间隔中点
    pass17 = sorted(t for t, r in zip(d17, rows) if r["full_ok"])
    fail17 = sorted(t for t, r in zip(d17, rows) if not r["full_ok"])
    suggest = None
    if pass17 and fail17 and max(pass17) < min(fail17):
        suggest = round((max(pass17) + min(fail17)) / 2, 1)
        print(f"\n样本内 {sf} 帧 drift 可分：合格≤{max(pass17)} < 不合格≥{min(fail17)}"
              f"，建议试镜专用阈值 ≈ {suggest}（全量阈值仍为 12）")
    elif pass17 and fail17:
        print(f"\n⚠️ 样本内 {sf} 帧 drift 不可分（合格到 {max(pass17)}，"
              f"不合格从 {min(fail17)} 起有重叠）——试镜单独用 drift 判不够，"
              f"需要叠加 motion 或放弃硬筛")

    report = {
        "screen_frames": sf,
        "thresholds": {"drift_reject": video_qa.DRIFT_REJECT,
                       "motion_reject": video_qa.MOTION_REJECT,
                       "drift_hard": video_qa.DRIFT_HARD},
        "agree": agree, "total": len(d17), "spearman": sp,
        "suggest_screen_drift": suggest,
        "rows": rows,
    }
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n报告已落盘：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
