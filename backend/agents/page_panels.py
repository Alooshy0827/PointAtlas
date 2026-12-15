"""多分镜页：按格裁切分别生成 I2V，再按原版式拼回整页。

为什么需要
----------
像《一起搭积木吧》p3 这种一页五个小场景的白底跨页，整页送 14B I2V 会让模型
重绘整张拼贴：三次尝试 drift 13.8 / 16.7，全部被质量门禁判死（阈值 12）。
拆成格后每格只动很小一块，合回整页后首尾差接近 0，动作还能逐格按内容定制。

用法
----
`detect()` 找格（白底连通域）→ 逐格裁切生成 → `composite()` 用原页做画布，
把每格视频按羽化边缘贴回原位，用 ffmpeg 直出 h264。

环境变量：PAGE_PANEL_VIDEO=0 关闭；PAGE_PANEL_MAX 单页最多生成几格；
PAGE_PANEL_MIN_AREA 最小面积占比（小于它的插画不单独生成，保持静态）；
PAGE_PANEL_TRIES 单格最多生成几次；PAGE_PANEL_DRIFT 单格可接受的宽松首尾差。

逐格质检：每个格生成后先过 video_qa（首尾灰度差），不合格就换 seed 重试，
仍不合格直接弃用该格、保持静态——四格全对才合成，整体成功率会跌到 6%，
所以必须允许"有几格动、其余静止"，整页仍然可爱且不会出现被重画的脸。

注意首尾差阈值在单格上要放宽：整页阈值 12 是按"页面大部分区域不动"定的，
裁出来的格子几乎全是角色，正常的小幅动作首尾差就有 20~30。真正的红线是
"首帧与原图差过大"（角色被重画），所以宽松接受的条件是 src_diff 合格且
drift 不超过 PAGE_PANEL_DRIFT（默认 70）。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from backend.config import VIDEO_PLAY_FPS

# 页面四周留一点上下文，避免把插画的柔和边缘切掉
_PAD_RATIO = 0.015


class PanelsRejected(RuntimeError):
    """所有分镜格都被质量门禁拒掉。

    这不是“生成器出错”，而是“本页动效不可用”：调用方应降级为 TTS + 静态页
    （与整页路径的 `_video_degraded` 一致），不要把整页标成 error。实测单页
    已烧掉 12~25 分钟，再让页面整体失败，连配音和静态页都拿不到。
    """


def _tries() -> int:
    try:
        return max(1, int(os.getenv("PAGE_PANEL_TRIES", "2")))
    except ValueError:
        return 2


def enabled() -> bool:
    return os.getenv("PAGE_PANEL_VIDEO", "1").strip().lower() not in (
        "0", "false", "off", "no")


def _relax_drift() -> float:
    """单格可接受的宽松首尾差上限。

    默认 70：整页阈值是按"页面大部分区域不动"定的，单格几乎全是角色，
    实测正常小幅动作就有 15~60（p2 四格 12.7/29.9/30.1/58.8 肉眼都可用）。
    真正兜底的是 src_diff 与相机对齐判别，不是这条线。
    """
    try:
        return max(12.0, float(os.getenv("PAGE_PANEL_DRIFT", "70")))
    except ValueError:
        return 70.0


_SRC_DIFF_MAX = 15.0      # 首帧 vs 原裁切图的灰度差：超过即视为角色被重画
_CAMERA_MAX = 8.0         # 末帧对齐首帧后的残差上限：个位数是插值噪声


def _review_root() -> Path | None:
    """被弃用的单格样片留档目录；PAGE_PANEL_REVIEW=0 关闭。

    判定标准不动，只是不再把不合格样片删掉：drift 40~70 这类"宽松线外"
    到底是重绘还是大幅动作，得让人眼自己看，不能只信数字。
    """
    if os.getenv("PAGE_PANEL_REVIEW", "1").strip().lower() in (
            "0", "false", "off", "no"):
        return None
    raw = os.getenv("PAGE_PANEL_REVIEW_DIR")
    if raw:
        return Path(raw)
    from backend.config import OUTPUT_DIR
    return Path(OUTPUT_DIR).parent / "panel_review"


def _keep_rejected(video: Path, out_path: str | Path, idx: int,
                   attempt: int, qa: dict) -> None:
    """把不合格样片按页/格/指标命名留档，跑完可直接挑着看。"""
    root = _review_root()
    if root is None:
        return
    try:
        page_id = Path(out_path).stem.replace("_video", "")
        dest = root / page_id
        dest.mkdir(parents=True, exist_ok=True)
        name = (f"panel{idx + 1}_try{attempt + 1}"
                f"_d{qa.get('drift')}_m{qa.get('motion')}"
                f"_s{qa.get('src_diff')}_c{qa.get('camera_diff')}.mp4")
        if not (dest / name).exists():
            shutil.copyfile(video, dest / name)
    except Exception as exc:                             # noqa: BLE001
        print(f"[panels] 弃用样片留档失败：{exc}")


def _max_panels() -> int:
    try:
        return max(1, int(os.getenv("PAGE_PANEL_MAX", "4")))
    except ValueError:
        return 4


def _min_area() -> float:
    try:
        return max(0.005, float(os.getenv("PAGE_PANEL_MIN_AREA", "0.03")))
    except ValueError:
        return 0.03


def _overlap_ratio(a, b) -> float:
    """较小框被较大框覆盖的比例。"""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    small = min(aw * ah, bw * bh)
    return inter / float(small) if small else 0.0


def detect(image_path: str | Path, max_panels: int | None = None,
           min_area: float | None = None) -> list[tuple[int, int, int, int]]:
    """找页面里的分镜框，返回原图像素坐标 [(x, y, w, h)]（已含外扩边距）。

    白底连通域 + 闭运算：插画内部的彩色块会被连成一整块，白底缝隙被填上；
    面积过小、细长贴边的装饰（页码、条码）直接丢掉。
    """
    img = cv2.imread(str(image_path))
    if img is None:
        return []
    h, w = img.shape[:2]
    if not w or not h:
        return []
    max_panels = max_panels or _max_panels()
    min_area = min_area if min_area is not None else _min_area()

    scale = 720.0 / max(h, w) if max(h, w) > 720 else 1.0
    small = cv2.resize(img, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_AREA) if scale < 1.0 else img
    sh, sw = small.shape[:2]

    # 近白背景：三通道都很亮才算背景，避免浅色插画被吃掉
    fg = (small.min(axis=2) < 235).astype(np.uint8) * 255
    k_long = max(3, int(min(sw, sh) * 0.03) | 1)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE,
                          np.ones((k_long, k_long), np.uint8))
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN,
                          np.ones((7, 7), np.uint8))

    n, _labels, stats, _ = cv2.connectedComponentsWithStats(fg, 8)
    page_area = float(sw * sh)
    boxes: list[list[int]] = []
    for i in range(1, n):
        x, y, bw, bh, area = (int(stats[i][j]) for j in range(5))
        if area / page_area < min_area:
            continue
        if bw < sw * 0.08 or bh < sh * 0.08:
            continue          # 细长条：页码、页眉装饰
        boxes.append([x, y, bw, bh])

    boxes.sort(key=lambda b: b[2] * b[3], reverse=True)
    kept: list[list[int]] = []
    for b in boxes:
        if any(_overlap_ratio(b, k) > 0.7 for k in kept):
            continue
        kept.append(b)
        if len(kept) >= max_panels:
            break

    pad_x = max(4, int(w * _PAD_RATIO))
    pad_y = max(4, int(h * _PAD_RATIO))
    out: list[tuple[int, int, int, int]] = []
    for x, y, bw, bh in kept:
        x0 = max(0, int(x / scale) - pad_x)
        y0 = max(0, int(y / scale) - pad_y)
        x1 = min(w, int((x + bw) / scale) + pad_x)
        y1 = min(h, int((y + bh) / scale) + pad_y)
        if x1 - x0 >= 32 and y1 - y0 >= 32:
            out.append((x0, y0, x1 - x0, y1 - y0))
    return out


def _write_crop(image_path: str | Path, box, dest: Path) -> Path:
    img = cv2.imread(str(image_path))
    if img is None:
        raise FileNotFoundError(f"读不到页图：{image_path}")
    x, y, w, h = box
    crop = img[y:y + h, x:x + w]
    dest.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(dest), crop, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    return dest


def _paste(canvas: np.ndarray, frame: np.ndarray, box,
           feather: int = 8) -> np.ndarray:
    """把一格视频帧羽化贴回页面对应位置。"""
    x, y, w, h = box
    fr = cv2.resize(frame, (w, h), interpolation=cv2.INTER_LINEAR)
    f = max(1, min(feather, min(w, h) // 4))
    mask = np.ones((h, w), np.float32)
    ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)
    mask[:f, :] *= ramp[:, None]
    mask[h - f:, :] *= ramp[::-1][:, None]
    mask[:, :f] *= ramp[None, :]
    mask[:, w - f:] *= ramp[::-1][None, :]
    roi = canvas[y:y + h, x:x + w].astype(np.float32)
    blended = roi * (1.0 - mask[..., None]) + fr.astype(np.float32) * mask[..., None]
    canvas[y:y + h, x:x + w] = np.clip(blended, 0, 255).astype(np.uint8)
    return canvas


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _camera_diff(path: Path) -> float | None:
    """末帧经相似变换对齐首帧后的灰度残差。

    推镜/摇镜会让整格每个像素都移位，首尾差能到 60，但它不是重绘：
    用 ORB 找特征 + 相似变换把末帧拉回首帧位置，残差只剩插值噪声（个位数）。
    真重绘（换脸、改画风、整块糊掉）对不齐，残差仍然很大。
    """
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return None
    ok, first = cap.read()
    last = first
    n = 1
    while True:
        ok, f = cap.read()
        if not ok:
            break
        last = f
        n += 1
    cap.release()
    if first is None or last is None or n < 2:
        return None
    g1 = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    g2 = cv2.cvtColor(last, cv2.COLOR_BGR2GRAY)
    orb = cv2.ORB_create(1500)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    if d1 is None or d2 is None or len(k1) < 12 or len(k2) < 12:
        return None
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(d1, d2)
    if len(matches) < 12:
        return None
    matches = sorted(matches, key=lambda m: m.distance)[:200]
    src = np.float32([k2[m.trainIdx].pt for m in matches])
    dst = np.float32([k1[m.queryIdx].pt for m in matches])
    M, _ = cv2.estimateAffinePartial2D(src, dst)
    if M is None:
        return None
    warped = cv2.warpAffine(g2, M, (g1.shape[1], g1.shape[0]),
                            flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
    # 只比中央区域：放大后四周是 replicate 填充，那圈灰差跟"有没有重绘"无关。
    h, w = g1.shape[:2]
    y0, y1 = int(h * 0.15), int(h * 0.85)
    x0, x1 = int(w * 0.15), int(w * 0.85)
    if y1 - y0 < 16 or x1 - x0 < 16:
        return None
    return float(np.abs(warped[y0:y1, x0:x1].astype(np.float32)
                        - g1[y0:y1, x0:x1].astype(np.float32)).mean())


def _panel_qa(path: Path, src_path: Path | None = None) -> dict:
    """单格质量门禁：首尾帧灰度差 + 与原图的相似度。

    只看首尾差不够：模型可能从第一帧起就把角色画成另一个人（首尾一致，
    但整格已被重画）。所以再加一道"首帧 vs 原裁切图"的灰度差。
    """
    from backend.agents import video_qa
    if not video_qa.enabled():
        return {"ok": True, "qa_status": "disabled"}
    try:
        qa = dict(video_qa.check(path))
    except Exception as exc:                             # noqa: BLE001
        print(f"[panels] 单格质检失败，按合格处理：{exc}")
        return {"ok": True, "qa_status": "error"}
    if src_path is not None and Path(src_path).exists():
        src = cv2.imread(str(src_path))
        cap = cv2.VideoCapture(str(path))
        ok, frame = cap.read()
        cap.release()
        if src is not None and ok and frame is not None:
            h, w = frame.shape[:2]
            base = cv2.resize(src, (w, h), interpolation=cv2.INTER_AREA)
            diff = float(np.abs(
                cv2.cvtColor(base, cv2.COLOR_BGR2GRAY).astype(np.float32)
                - cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
            ).mean())
            qa["src_diff"] = round(diff, 2)
            if diff > _SRC_DIFF_MAX:
                qa["ok"] = False
                qa["reason"] = f"首帧与原图差异过大（{diff:.1f}），角色被重画"
    # 首尾差大但整幅只是被平移/缩放：推镜、摇镜是正常动效，不算重绘。
    # 前提仍是首帧像原图（src_diff 合格），否则可能整格换了张画再推。
    # 不设 drift 下限：实测大量格子卡在 12~20 这个"严格线刚过"的区间，
    # 那正是小幅度推镜，必须一并验。
    if not qa.get("ok") and qa.get("src_diff") is not None:
        if qa["src_diff"] <= _SRC_DIFF_MAX:
            cam = _camera_diff(path)
            if cam is not None:
                qa["camera_diff"] = round(cam, 2)
                if cam <= _CAMERA_MAX:
                    qa["ok"] = True
                    qa["reason"] = (f"整幅推/摇镜（对齐后残差 {cam:.1f}），"
                                    "按正常动效采用")
                    qa["camera"] = True
    return qa


def _seq_cap() -> int:
    """逐格轮播时每格播放的帧数上限。默认 33 帧（16fps 下约 2.1 秒）：
    4 格页总长约 8.2 秒，与旁白时长同量级；整书才压得住 180s 规格。"""
    try:
        return max(8, int(os.getenv("PAGE_PANEL_SEQ_CAP", "33")))
    except ValueError:
        return 33


def composite(page_path: str | Path, videos: list[tuple[tuple, Path]],
              out_path: str | Path, fps: int = VIDEO_PLAY_FPS) -> Path:
    """按原页尺寸合成，ffmpeg 直出 h264。

    轮播模式（PAGE_PANEL_SEQ=1，默认开）：任一时刻只有一格在动，其余格定格
    首帧，按从左到右、从上到下依次播放。多格同时动孩子一个时间看不完；
    轮播不移动版式，交互框坐标保持准确。关闭后退回所有格同时动。
    """
    sequential = os.getenv("PAGE_PANEL_SEQ", "1").strip().lower() not in (
        "0", "false", "off", "no")
    page = cv2.imread(str(page_path))
    if page is None:
        raise FileNotFoundError(f"读不到页图：{page_path}")
    h, w = page.shape[:2]
    # libx264 要求偶数宽高（h264 4:2:0 色度下采样）；绘本跨页常见 2717 奇数宽，
    # 不裁掉这一列会让 ffmpeg 直接退出，写管道时报 OSError 22。
    h -= h % 2
    w -= w % 2
    page = page[:h, :w]
    caps = [(box, cv2.VideoCapture(str(p))) for box, p in videos]
    caps = [(box, cap) for box, cap in caps if cap.isOpened()]
    if not caps:
        raise RuntimeError("没有可用的分镜视频")
    # 裁到偶数尺寸后，贴边分镜可能溢出 1~2 px，先夹回画布内
    clipped = []
    for box, cap in caps:
        bx, by, bw, bh = box
        bw, bh = min(bw, w - bx), min(bh, h - by)
        if bw >= 8 and bh >= 8:
            clipped.append(((bx, by, bw, bh), cap))
        else:
            cap.release()
    caps = clipped
    if not caps:
        raise RuntimeError("分镜框都超出画布范围")
    if sequential:
        # 绘本阅读顺序：从左到右、从上到下，不按检测时的大小排序
        caps.sort(key=lambda x: (x[0][1] // 200, x[0][0]))
    frames = [int(c.get(cv2.CAP_PROP_FRAME_COUNT)) for _, c in caps]
    n = min([x for x in frames if x > 0] or [0])
    if n <= 0:
        raise RuntimeError("分镜视频帧数无效")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [_ffmpeg(), "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-an",
           "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-pix_fmt", "yuv420p", str(out_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE)
    firsts: list[np.ndarray] = []
    if sequential:
        for box, cap in caps:
            ok, f0 = cap.read()
            firsts.append(f0 if ok and f0 is not None else
                          page[box[1]:box[1] + box[3], box[0]:box[0] + box[2]])
    try:
        if sequential:
            cap_n = _seq_cap()
            for k, (box, cap) in enumerate(caps):
                for _ in range(cap_n):
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break
                    canvas = page.copy()
                    for i2, (box2, _) in enumerate(caps):
                        canvas = _paste(canvas,
                                        frame if i2 == k else firsts[i2],
                                        box2)
                    if proc.stdin is None:
                        break
                    try:
                        proc.stdin.write(canvas.tobytes())
                    except (BrokenPipeError, OSError):
                        print("[panels] ffmpeg 提前退出，停止写帧")
                        break
        else:
            for _ in range(n):
                canvas = page.copy()
                for box, cap in caps:
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        canvas = _paste(canvas, frame, box)
                if proc.stdin is None:
                    break
                try:
                    proc.stdin.write(canvas.tobytes())
                except (BrokenPipeError, OSError):
                    print("[panels] ffmpeg 提前退出，停止写帧")
                    break
    finally:
        if proc.stdin is not None:
            proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "ignore") if proc.stderr else ""
        code = proc.wait()
        for _, cap in caps:
            cap.release()
    if code != 0 or not out_path.exists():
        raise RuntimeError(f"分镜合成失败（{code}）：{err[-400:]}")
    return out_path


async def render_page(image_path: str | Path, panels: list[tuple], prompt: str,
                      seed, out_path: str | Path,
                      prompt_for_panel=None, fps: int = VIDEO_PLAY_FPS) -> Path:
    """逐格生成再合成整页视频；单格失败只跳过该格，不影响其余格。"""
    import asyncio

    from backend.agents import video_router
    from backend.agents.video_comfy import stable_seed

    tmpdir = Path(tempfile.mkdtemp(prefix="pointatlas_panel_"))
    videos: list[tuple[tuple, Path]] = []
    try:
        # 先取完所有格的提示词再开生成：VLM 调用会让视频模型让出显存，
        # 边生成边问 VLM 会把 14B 反复装卸，单页多烧好几分钟。
        jobs: list[tuple[tuple, Path, str]] = []
        for idx, box in enumerate(panels):
            crop = tmpdir / f"panel{idx}.jpg"
            await asyncio.to_thread(_write_crop, image_path, box, crop)
            use_prompt = prompt
            if prompt_for_panel is not None:
                try:
                    use_prompt = (await prompt_for_panel(crop, idx)) or prompt
                except Exception as exc:                 # noqa: BLE001
                    print(f"[panels] 第 {idx + 1} 格提示词失败，用整页提示词：{exc}")
            jobs.append((box, crop, use_prompt))

        relax = _relax_drift()
        for idx, (box, crop, use_prompt) in enumerate(jobs):
            out = tmpdir / f"panel{idx}.mp4"
            kept = None
            best: tuple[float, Path] | None = None
            # seed 为 None 时两次尝试会拿到完全相同的样片（p7 实测 drift 一致），
            # 重试等于白烧 200 s。这里按裁切图派生一个稳定基准种子再按次偏移。
            base_seed = int(seed) if seed is not None else stable_seed(crop, use_prompt)
            for attempt in range(_tries()):
                use_seed = (base_seed + attempt * 7919) % (2 ** 32)
                try:
                    await asyncio.to_thread(
                        video_router.generate_page_video,
                        crop, use_prompt, None, out, None, use_seed)
                except Exception as exc:                 # noqa: BLE001
                    print(f"[panels] 第 {idx + 1} 格生成失败（第 {attempt + 1} 次）：{exc}")
                    continue
                if not Path(out).exists():
                    continue
                qa = await asyncio.to_thread(_panel_qa, out, crop)
                print(f"[panels] 第 {idx + 1} 格第 {attempt + 1} 次质检 "
                      f"drift={qa.get('drift')} motion={qa.get('motion')} "
                      f"src_diff={qa.get('src_diff')} "
                      f"cam={qa.get('camera_diff')} ok={qa.get('ok')}")
                if qa.get("ok"):
                    kept = Path(out)
                    break
                _keep_rejected(Path(out), out_path, idx, attempt, qa)
                # 整页阈值在单格上过严：格子几乎全是角色，小幅动作首尾差就有
                # 20~30。src_diff 合格（首帧仍是原画）且 drift 在放宽线内，
                # 第一次就采用——重试只在放宽线外才有意义，否则等于白烧一轮。
                drift = qa.get("drift")
                src_diff = qa.get("src_diff")
                if (isinstance(drift, (int, float))
                        and isinstance(src_diff, (int, float))
                        and src_diff <= _SRC_DIFF_MAX):
                    if drift <= relax:
                        kept = Path(out)
                        print(f"[panels] 第 {idx + 1} 格放宽线内采用 drift={drift}")
                        break
                    if best is None or drift < best[0]:
                        keep = tmpdir / f"panel{idx}_best.mp4"
                        shutil.copyfile(out, keep)
                        best = (float(drift), keep)
            if kept is None:
                print(f"[panels] 第 {idx + 1} 格多次不合格，保持静态")
                for f in (tmpdir / f"panel{idx}.mp4",
                          tmpdir / f"panel{idx}_best.mp4"):
                    f.unlink(missing_ok=True)
                continue
            videos.append((box, kept))
            print(f"[panels] 第 {idx + 1}/{len(jobs)} 格采用 {box}")
        if not videos:
            raise PanelsRejected("所有分镜格都没通过质检")
        return await asyncio.to_thread(composite, image_path, videos, out_path, fps)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
