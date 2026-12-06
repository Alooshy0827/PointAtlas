"""生成后质量门禁：判断这条视频到底能不能给孩子看。

为什么不用事前预测
------------------
先试过让本地 Qwen2.5-VL 在生成前判断"这页能不能动"（看角色个数、主体大小、
是否多格）。四页实测直接判错一半：把实际成功的 p011 判成"主体 small"拦掉，
又把实际一页三格的 p010 判成"single + medium"放行。3B 模型看不出画幅占比，
也不会识别多格版式——用它一票否决等于随机拦截。

改用**可测量的结果指标**。实测五段 81 帧视频（640×768）：

| 页面 | motion_mean_diff | drift_first_last | 实际 |
|---|---|---|---|
| p011 小和尚+乌龟 | 1.32 | **5.37** | ✅ 合格 |
| p010 一页三格 | 2.01 | **20.04** | ❌ 版式被推平 |
| p008 小主体 | 3.84 | **35.65** | ❌ 角色重绘 |
| p007 小主体（首版） | 6.36 | **38.90** | ❌ 角色重绘 |
| p007 小主体（去文字） | 6.81 | **39.03** | ❌ 角色重绘 |

`drift` 把合格与不合格干净分开（5.37 vs 20.04 起，无重叠），`motion` 则区分不开
（1.32 vs 2.01 太近）。所以用 drift 作硬判据，阈值 12——离两侧都有 2 倍以上余量。

drift 的含义：首帧与末帧的灰度平均绝对差。AI 生成的失败模式几乎都是"主体被
放大重绘"，这会同时抬高 motion 和 drift；而正常动画里角色姿势变了但构图不变，
drift 只有个位数。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

# 阈值：合格样本 5.4，最轻的不合格样本 20.0，取中间偏安全处
DRIFT_REJECT = float(os.getenv("VIDEO_QA_DRIFT", "12.0"))
# 只有"逐帧一直在变"的高 motion 才叫重绘。单看 drift 会误杀"角色做了个动作
# 后停在新位置"的正常动画（实测有一段合格片子 drift 14.3 但 motion 仅 1.22，
# 小和尚只是抬手后手没放下）。崩坏的片子一定是每一帧都在改，motion 必然高。
MOTION_REJECT = float(os.getenv("VIDEO_QA_MOTION", "1.6"))
# 极端情况：drift 大到这个程度，不管 motion 都判死（防止缓慢但持续的重绘漏网）
DRIFT_HARD = float(os.getenv("VIDEO_QA_DRIFT_HARD", "28.0"))
# motion 仅用于提示复看，不单独作判据
MOTION_WARN = 3.0


def enabled() -> bool:
    return os.getenv("VIDEO_QA", "1").strip().lower() not in (
        "0", "false", "off", "no")


def measure(video_path: str | Path) -> dict:
    """量一条视频的帧数 / 运动量 / 首尾漂移（流式，不保留全部帧）。

    C12/O05：只保留首帧、上一帧和当前帧灰度，按需累积相邻差分均值；
    长片峰值内存随分辨率而不是帧数增长。达到帧上限时明确标记
    `truncated=True`，由 check() 判为“检查未完成”，不默认通过。
    """
    import cv2

    max_frames = int(os.getenv("VIDEO_QA_MAX_FRAMES", "2000"))
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return {"ok": False, "reason": "无法打开视频", "frames": 0}
    fps = cap.get(cv2.CAP_PROP_FPS) or 24
    first = prev = None
    frames = 0
    diff_sum = 0.0
    diff_n = 0
    truncated = False
    try:
        while frames < max_frames:
            ok, f = cap.read()
            if not ok:
                break
            gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32)
            if first is None:
                first = gray
            if prev is not None:
                diff_sum += float(np.abs(gray - prev).mean())
                diff_n += 1
            prev = gray
            frames += 1
        # 到达上限后还有帧：说明这不是完整影片，检查未完成。
        if frames >= max_frames:
            ok, _ = cap.read()
            truncated = bool(ok)
    finally:
        cap.release()
    if first is None:
        return {"ok": False, "reason": "无可解码帧", "frames": 0}
    motion = round(diff_sum / diff_n, 2) if diff_n else 0.0
    drift = round(float(np.abs(prev - first).mean()), 2)
    return {"frames": frames, "motion": motion, "drift": drift,
            "fps": fps, "truncated": truncated}


def check(video_path: str | Path) -> dict:
    """合格返回 ok=True；不合格附带针对孩子的可读原因。

    视频不可读时**放行**（ok=True + skipped）：这是"生成器出了岔子"而不是
    "这条片子质量差"，该由 `_video_playable` 与路由层重试去处理。若这里判死，
    任何写盘延迟/编码器抖动都会被当成质量问题，把能用的视频丢掉。
    """
    m = measure(video_path)
    if "motion" not in m:
        # 注意展开顺序：m 自带 "ok": False，必须放在前面，否则会把这里的 True 覆盖掉
        return {**m, "ok": True, "skipped": True,
                "reason": m.get("reason", "视频不可读，跳过质量判定")}
    if m.get("truncated"):
        # 达到帧上限：只检查了前半段，不能当完整影片判通过。
        return {**m, "ok": False, "skipped": True,
                "reason": f"视频超过质检帧上限（{m.get('frames')} 帧），"
                          "检查未完成"}

    bad = m["drift"] > DRIFT_REJECT and m["motion"] > MOTION_REJECT
    hard = m["drift"] > DRIFT_HARD
    if hard and not bad:
        bad = True
    res = {
        "ok": not bad,
        "drift": m["drift"],
        "motion": m["motion"],
        "frames": m["frames"],
        "threshold": DRIFT_REJECT,
        "motion_threshold": MOTION_REJECT,
    }
    if bad:
        res["reason"] = (
            f"画面与原页差异过大且逐帧持续变化（首尾差 {m['drift']:.1f}"
            f"，逐帧 {m['motion']:.2f}），角色可能被重画，已改用轻动效")
    elif m["motion"] > MOTION_WARN:
        res["note"] = f"运动量偏高（{m['motion']:.1f}），建议抽看"
    return res


# --- 每页的判定结果落盘：第二次请求不必再烧 400 s ---
def _qa_path(output_dir: Path, page_id: str) -> Path:
    return output_dir / f"{page_id}_motion_qa.json"


def load_verdict(output_dir: Path, page_id: str) -> dict | None:
    p = _qa_path(output_dir, page_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_verdict(output_dir: Path, page_id: str, verdict: dict,
                 extra: dict | None = None) -> None:
    payload = {"page_id": page_id, **verdict}
    if extra:
        payload.update(extra)
    try:
        _qa_path(output_dir, page_id).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        print(f"[qa] 判定结果写入失败：{exc}")
