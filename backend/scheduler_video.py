"""页面视频流水线（2026-11-14 自 backend/scheduler.py 拆出，逻辑逐字迁移）。

包含：视频缓存查找/可播校验/降级包装、源图护栏、两段试镜筛选、
page_video 全链路（含质量门禁、种子库、补混音、索引）。

⚠️ 延迟绑定约定：本模块经 `_sch`（backend.scheduler）在**调用时**访问共享
状态（OUTPUT_DIR / cache / _VIDEO_* 常量 / AI_NOTICE / _screening_on），
而不是 import 时绑定——这样 tests 对 `scheduler.OUTPUT_DIR`、
`scheduler._VIDEO_MAX_ATTEMPTS` 等名字的 patch 对本模块继续生效。
这是 patch 兼容性契约：改动前先查 tests/ 里的 patch.object(sch, ...)。
循环 import 安全：scheduler.py 先定义共享名字，再在类定义前 import 本模块；
本模块只在函数体内读 _sch 的属性。
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from pathlib import Path

from backend import scheduler as _sch
from backend.commit import commit_lock, page_key
from backend.config import CHILD_AGE, VIDEO_ONLY_MODE
from backend.agents import (content_safety, page_motion, page_panels,
                            page_text_clean, video_index, video_qa, vlm_story)


_PAGE_VIDEO_INFLIGHT: set[str] = set()

# I2V 出片竖版 512×640（330k 总像素），源图短边低于 512 就不要再放大生成
# （放大只会放大噪点）。实测有页面 _corrected.jpg 只有 268×331，烧 7 分钟
# 得到一个必然模糊的视频。
_I2V_MIN_SHORT_SIDE = 512

# 构图锁：补在所有动作提示词后面，按住的不是"动作内容"而是模型的漂移倾向。
# 幂等追加（已含就不重复），出片专用模式预生成提示词时同样走这里。
# "不出现手/彩铅/新物体"针对实测失败：白底小插画的格子会被模型当成"一幅
# 正在被画的画"，凭空加入真人手握彩铅（p2 第 3、4 格中帧复现）。
_COMPOSITION_LOCK = ("全程保持原图角色的姿态基准、大小和画面构图，"
                     "不站起、不走动、不放大，只做小幅动作。保持角色的物种、发型、"
                     "服装与配色不变，不要出现画面里没有的角色、动物、手、画笔"
                     "或任何新物体，镜头保持固定，不推近、不拉远。")


def finalize_prompt(prompt: str, retry_n: int = 0) -> str:
    """补构图锁与重试提醒；重复调用不会重复追加。

    从第一次出现锁的位置截断再补一遍：VLM 会把锁的措辞复述在动作句尾巴上，
    旧实现只查"整段是否包含"，复述版本标点略有出入就判不出来，实测出现过
    同一段构图锁连着出现两次（p2）。截断式重写既幂等，也能清掉复述残句。
    """
    text = (prompt or "").rstrip("。 ")
    idx = text.find(_COMPOSITION_LOCK)
    if idx >= 0:
        text = text[:idx].rstrip("。 ")
    text = f"{text}。{_COMPOSITION_LOCK}" if text else _COMPOSITION_LOCK
    if retry_n and "务必保持角色在画面中的位置和大小与首帧一致" not in text:
        text += "务必保持角色在画面中的位置和大小与首帧一致。"
    return text

def _image_short_long(path: Path) -> tuple[int, int]:
    """读图片宽高，失败返回 (0, 0)（不因读不出尺寸而阻断生成链路）。"""
    try:
        import cv2
        img = cv2.imread(str(path))
        if img is None:
            return 0, 0
        h, w = img.shape[:2]
        return (w, h) if w <= h else (h, w)
    except Exception:
        return 0, 0


def content_revision(content) -> str:
    """页面内容版本（F03）：异步视频任务的所有权凭证。

    优先用 process_page 写入的不可复用标记（regen 会换新值）；旧缓存没有该
    字段时回落到图像/正文/故事指纹，保证旧数据也能做一致性比较。
    """
    rev = str(getattr(content, "content_revision", "") or "")
    if rev:
        return rev
    import hashlib
    raw = "|".join([
        str(getattr(content, "page_id", "") or ""),
        str(getattr(content, "image_path", "") or ""),
        str(getattr(content, "book_id", "") or ""),
        str(getattr(content, "text", "") or ""),
        str(getattr(content, "story", "") or ""),
        str(getattr(content, "scene", "") or ""),
    ])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _current_revision(page_id: str) -> str | None:
    cur = _sch.cache.get(page_id)
    return None if cur is None else content_revision(cur)


def _discard_staged(path) -> None:
    """旧内容版本的样片/成品：移到私有拒绝区留证，不留在公开路径。"""
    try:
        p = Path(path)
        if p.exists():
            from backend import media_state
            p.replace(media_state.rejected_dir() / p.name)
    except Exception as exc:                         # noqa: BLE001
        print(f"[video] 旧版本产物清理失败：{exc}")
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def _find_video(page_id: str) -> Path | None:
    """兼容历史命名，找到哪一种就用哪一种。"""
    for suffix in ("_video.mp4", "_minimax.mp4",
                   "_wan.mp4", "_cloud.mp4"):
        p = _sch.OUTPUT_DIR / f"{page_id}{suffix}"
        if p.exists():
            return p
    return None


def _video_playable(path: Path) -> bool:
    """缓存 mp4 是否真的能播：只读首帧，便宜，且任何失败都不抛异常。

    `Path.exists()` 只看文件在不在，0 字节/半截 mp4 也会被当成已生成，前端拿到
    一个无法播放的 url 且永远不会重跑。这里做最小可播校验：>= 1KB、能打开、
    有帧、能读出首帧。校验只用于「是否复用缓存」，失败一律当未生成，由调用方
    走正常生成路径；日志只记文件名与技术原因，不记任何内容。
    """
    try:
        if not path.is_file() or path.stat().st_size < 1024:
            print(f"[video] 缓存 {path.name} 不存在或小于 1KB，视为不可播")
            return False
        import cv2
        cap = cv2.VideoCapture(str(path))
        try:
            if not cap.isOpened():
                print(f"[video] 缓存 {path.name} 无法解码打开，视为不可播")
                return False
            if int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) <= 0:
                print(f"[video] 缓存 {path.name} 帧数为 0，视为不可播")
                return False
            ok, frame = cap.read()
            if not (ok and frame is not None):
                print(f"[video] 缓存 {path.name} 读不出首帧，视为不可播")
                return False
            return True
        finally:
            cap.release()
    except Exception as exc:
        print(f"[video] 缓存 {path.name} 可播校验异常"
              f"（{type(exc).__name__}），视为未生成")
        return False


def _video_degraded(page_id: str, reason: str, *,
                    reason_code: str = "", retryable: bool = False) -> dict:
    """视频不生成时的设计内降级：保留配音，前端据此停止轮询 video_ready。

    reason_code/retryable 供队列区分「暂时失败」与「稳定终态」（R06）：
    只有安全拦截、源图过小、预算耗尽等不可恢复原因才算 unsupported。

    注意：必须在模块顶层定义，page_video 以裸名 _video_degraded(...) 调用；
    曾因缩进错误被嵌套进 _video_playable，导致调用时 NameError（被路由的
    except 吞掉、只显示为 reason）。已修正为模块级函数。
    """
    audio = _sch.OUTPUT_DIR / f"{page_id}.wav"
    has_audio = audio.exists()
    return {
        "page_id": page_id, "degraded": True, "video_path": None,
        "video_index": [], "prompt": "",
        "audio_path": str(audio) if has_audio else None,
        "url": f"/outputs/{page_id}.wav" if has_audio else None,
        "reason": reason, "reason_code": reason_code,
        "retryable": bool(retryable), "cached": False,
        "ai_notice": _sch.AI_NOTICE,
        "timing": {"video": 0.0, "index": 0.0},
    }


def _static_page_skip_enabled() -> bool:
    """PAGE_SKIP_STATIC（默认 1）：环境页分流开关，置 0 可回退旧行为。"""
    return os.getenv("PAGE_SKIP_STATIC", "1").strip().lower() not in (
        "0", "false", "off", "no")


class SchedulerVideoMixin:
    async def _screen_pick_seed(self, page_id: str, image: Path,
                                prompt: str) -> int | None:
        """两段试镜筛选：17 帧硬拒灾难性 seed，33 帧确认合格后才全量出片。

        证据（tools/screening_validation，2026-11-14，5 段真实 Wan 出片）：
        17 帧直接套全量门禁与全量判定只有 4/5 一致，分歧是"前段正常、后段
        角色重画"的假合格；但 17 帧 drift 已超硬线（>28）的样本全量必拒，
        且 33 帧判定与全量 5/5 一致（Spearman 秩相关 0.9）。所以：
          - 段 A（_sch._VIDEO_SCREEN_FRAMES=17）：只做硬拒，drift 超 DRIFT_HARD
            的 seed 花 1/4 成本就淘汰，不再烧确认段；
          - 段 B（_sch._VIDEO_SCREEN_CONFIRM_FRAMES=33）：套完整门禁做合格判定。
        全部不合格时取确认段 drift 最低者。试镜是启发式筛选，**不做硬否决**，
        最终把关仍是全量 QA。任何异常返回 None，主流程按无筛选继续
        （与 VIDEO_SCREENING=0 等价）。
        """
        from backend.agents import seed_bank, video_comfy, video_router

        if not video_comfy.wan14_available():
            return None
        lora = video_comfy.wan14_lora_ready()
        size = video_comfy.video_size_for(image)
        frames_full = (video_comfy.WAN14_FRAMES_FAST if lora
                       else video_comfy.WAN14_FRAMES)
        sig = seed_bank.config_sig(frames_full, size, lora)
        cands = seed_bank.pick_candidates(image, prompt, sig,
                                          _sch._VIDEO_SCREEN_ATTEMPTS)
        # 试镜样片属于内部产物：放私有 staging，不能由 /outputs 直链取到。
        from backend import media_state
        screen_path = media_state.staging_dir() / f"{page_id}_screen.mp4"
        best: tuple[float, int] | None = None

        async def shoot(seed: int, frames: int) -> dict | None:
            try:
                await asyncio.to_thread(
                    lambda: video_router.generate_page_video(
                        image, prompt, None, screen_path, "local",
                        seed=seed, frames=frames, mux=False))
            except Exception as exc:                     # noqa: BLE001
                print(f"[video] 试镜生成失败（seed={seed}, {frames}f）：{exc}")
                return None
            return await asyncio.to_thread(video_qa.check, screen_path)

        for cand in cands:
            # 段 A：17 帧只硬拒（drift 超硬线的全量必拒，省掉确认段的 1/2 成本）
            qa_a = await shoot(cand, _sch._VIDEO_SCREEN_FRAMES)
            if qa_a is None:
                continue
            drift_a = qa_a.get("drift")
            hard_a = isinstance(drift_a, (int, float)) \
                and drift_a > video_qa.DRIFT_HARD
            seed_bank.record(cand, page_id, not hard_a, sig,
                             drift=drift_a, motion=qa_a.get("motion"),
                             stage="screen17")
            print(f"[video] 试镜A seed={cand} drift={drift_a} "
                  f"motion={qa_a.get('motion')} hard={hard_a}")
            if hard_a:
                if best is None or drift_a < best[0]:
                    best = (float(drift_a), cand)
                continue
            # 段 B：33 帧确认，套完整门禁
            qa_b = await shoot(cand, _sch._VIDEO_SCREEN_CONFIRM_FRAMES)
            if qa_b is None:
                continue
            seed_bank.record(cand, page_id, bool(qa_b.get("ok", True)), sig,
                             drift=qa_b.get("drift"), motion=qa_b.get("motion"),
                             stage="screen33")
            print(f"[video] 试镜B seed={cand} drift={qa_b.get('drift')} "
                  f"motion={qa_b.get('motion')} ok={qa_b.get('ok')}")
            if qa_b.get("ok") and not qa_b.get("skipped"):
                return cand
            d = qa_b.get("drift")
            if isinstance(d, (int, float)) and (best is None or d < best[0]):
                best = (float(d), cand)
        if best:
            print(f"[video] 试镜无合格候选，取 drift 最低 seed={best[1]} 全量出片")
            return best[1]
        return None

    async def _verify_existing_video(self, page_id: str, content) -> dict:
        """旧缓存/补检：只对现有文件跑一次 QA，不重新渲染（R07/F04）。"""
        from backend import media_state
        from backend.agents import video_router

        rev = content_revision(content)
        cur_rev = _current_revision(page_id)
        if cur_rev is not None and cur_rev != rev:
            # 旧内容版本的任务：只清理自己的产物，不改当前页状态（F03）。
            return _video_degraded(page_id, "页面内容已更新，旧视频作废",
                                   reason_code="stale_content", retryable=True)
        p = media_state.candidate(page_id)
        if p is None:
            return _video_degraded(page_id, "视频文件缺失，需重新生成",
                                   reason_code="missing_video",
                                   retryable=True)
        # B01：质量检查不能证明内容归属。先看候选产物的来源版本；旧片不能
        # 贴新标签，未知来源必须重新生成（不做任何“补检后变成当前版本”）。
        prev = media_state.qa_record(page_id) or {}
        pub = media_state.published_record(p) or {}
        known = [str(x.get("revision") or "")
                 for x in (prev, pub) if x.get("revision")]
        if any(r != rev for r in known):
            return _video_degraded(page_id, "候选视频属于旧内容版本，需重新生成",
                                   reason_code="stale_content", retryable=True)
        if not known:
            return _video_degraded(
                page_id, "候选视频来源未知，不能贴当前版本标签，需重新生成",
                reason_code="provenance_unknown", retryable=True)
        render_id = (str(pub.get("render_id") or "")
                     or str(prev.get("render_id") or "") or "legacy")
        # 旧缓存同样要满足音轨规则（R14）：有 TTS 就替换成指定旁白，
        # 没有 TTS 且检测到音轨就移除模型原声；本来无声的文件不必重写。
        audio = _sch.OUTPUT_DIR / f"{page_id}.wav"
        has_tts = audio.exists() and audio.stat().st_size > 1024
        has_audio = video_router.has_audio_track(p)
        if has_audio is None and not has_tts:
            # 无法确认音轨就不能当“本来无声”发布（F13）。
            return _video_degraded(
                page_id, "无法确认旧视频音轨，暂不发布",
                reason_code="audio_probe_failed", retryable=True)
        audio_source = "none"
        if has_tts or has_audio:
            try:
                if has_tts:
                    p = Path(await asyncio.to_thread(
                        video_router.mux_audio_into, p, audio, p))
                    audio_source = "tts"
                else:
                    p = Path(await asyncio.to_thread(
                        video_router._strip_audio, p, p))
            except Exception as exc:                 # noqa: BLE001
                return _video_degraded(
                    page_id, f"旧视频无法满足音轨规则：{exc}",
                    reason_code="audio_mux_failed", retryable=True)
        attempts = int(prev.get("attempts") or 1)
        if video_qa.enabled():
            qa = await asyncio.to_thread(video_qa.check, p)
        else:
            qa = {"ok": True, "qa_status": "disabled"}
        qa["attempts"] = attempts
        qa["revision"] = rev
        qa["render_id"] = render_id
        sig = media_state.file_sig(p)
        qa["file_sig"] = sig
        if not qa.get("ok", False) or qa.get("skipped"):
            with commit_lock(page_key(page_id)):
                if _current_revision(page_id) != rev:
                    return _video_degraded(
                        page_id, "页面内容已更新，旧视频作废",
                        reason_code="stale_content", retryable=True)
                video_qa.save_verdict(_sch.OUTPUT_DIR, page_id, qa,
                                      {"file_sig": sig, "revision": rev,
                                       "render_id": render_id})
            _discard_staged(p)
            retryable = attempts < _sch._VIDEO_MAX_ATTEMPTS
            return _video_degraded(
                page_id, qa.get("reason") or "补检未通过",
                reason_code="qa_failed" if retryable else "budget_exhausted",
                retryable=retryable)
        index = list(getattr(content, "video_index", []) or [])
        t_index = 0.0
        if not index:
            t0 = time.time()
            try:
                index = await video_index.build(p, page_id,
                                                render_id=render_id)
            except Exception as exc:
                print(f"[VideoIndex] 建索引失败：{exc}")
            t_index = time.time() - t0
        with commit_lock(page_key(page_id)):
            if _current_revision(page_id) != rev:
                return _video_degraded(page_id, "页面内容已更新，旧视频作废",
                                       reason_code="stale_content",
                                       retryable=True)
            video_qa.save_verdict(_sch.OUTPUT_DIR, page_id, qa,
                                  {"file_sig": sig, "revision": rev,
                                   "render_id": render_id})
            media_state.mark_published(
                p, page_id, qa_sig=sig, audio_source=audio_source,
                revision=rev, render_id=render_id)
            cur = _sch.cache.get(page_id)
            if cur is not None:
                cur.video_index = index
                cur.video_render_id = render_id
                cur.video_asset_sha256 = sig
                cur.video_index_version = "v1"
                _sch.cache.put(cur)
        return {"page_id": page_id,
                "prompt": getattr(content, "video_prompt", ""),
                "video_path": str(p), "url": f"/outputs/{p.name}",
                "video_index": index, "cached": True,
                "render_id": render_id, "asset_sha256": sig,
                "qa_status": "passed" if video_qa.enabled() else "disabled",
                "ai_notice": _sch.AI_NOTICE,
                "timing": {"video": 0.0, "index": t_index}}

    async def rerender_page_video(self, page_id: str, *,
                                  idempotency_key: str = "") -> dict:
        """B06：显式“重新生成动画”。

        与 /api/regen（重跑故事）分离：保留同一故事 revision，只作废旧媒体的
        QA/发布凭证与预算终态，产生新的 render_id。旧成品在新片发布前仍是
        可播放文件，但不再被视为“当前已质检版本”。
        """
        from backend import media_state
        from backend.agents import video_prefetch

        content = _sch.cache.get(page_id)
        if content is None:
            raise FileNotFoundError(f"没有 {page_id} 的页面档案，先识别这一页")
        with commit_lock(page_key(page_id)):
            (_sch.OUTPUT_DIR / f"{page_id}_motion_qa.json").unlink(
                missing_ok=True)
            for side in _sch.OUTPUT_DIR.glob(f"{page_id}*.published.json"):
                side.unlink(missing_ok=True)
            media_state.reset_video_attempts(page_id)
            video_prefetch.forget(page_id)
        state = video_prefetch.submit(
            page_id, video_prefetch.PRIORITY_FOREGROUND, allow_retry=True)
        return {"page_id": page_id, "state": state,
                "pending": state in ("queued", "running", "verifying"),
                "idempotency_key": idempotency_key,
                "message": "已开始重新生成动画（同故事，新 render_id）"}

    async def page_video(self, page_id: str) -> dict:
        """按需为某一页生成“角色动作”视频（/api/page/{id}/video）。

        同页并发互斥：已在生成就直接返回“生成中”，不让两个请求各跑一遍
        互相覆盖同一个 {page_id}_video.mp4。
        """
        if page_id in _PAGE_VIDEO_INFLIGHT:
            return {"page_id": page_id, "degraded": True, "in_progress": True,
                    "retryable": True, "reason_code": "in_progress",
                    "video_path": None, "video_index": [],
                    "reason": "同页视频正在生成中，请稍后重试", "cached": False,
                    "ai_notice": _sch.AI_NOTICE}
        _PAGE_VIDEO_INFLIGHT.add(page_id)
        try:
            return await self._page_video_run(page_id)
        finally:
            _PAGE_VIDEO_INFLIGHT.discard(page_id)

    async def _page_video_run(self, page_id: str) -> dict:
        """实际生成逻辑（已被 page_video 做了同页互斥保护）。"""
        from backend.agents import video_router

        content = _sch.cache.get(page_id)
        if content is None:
            raise FileNotFoundError(f"没有 {page_id} 的页面档案，先识别这一页")
        # 本任务的页面内容版本：之后每次发布/回写缓存都要证明自己仍是当前版本（F03）。
        rev = content_revision(content)
        # 一次生成产物的独立身份：同故事换 seed/模型重渲染也不复用（B01/C05）。
        render_id = uuid.uuid4().hex[:12]
        # 被安全拦截的页不生成视频：原文与页图本身就不安全，不能送进视频
        # 提示词与生成器（与 /api/scene 的 prompt 审查同口径）。safety.book
        # 缺失时按未拦截处理，兼容旧缓存。
        if not content.safety.get("book", {}).get("safe", True):
            return _video_degraded(page_id, "书页内容未通过儿童安全审查，不生成视频",
                                   reason_code="unsafe")
        final = _sch.OUTPUT_DIR / f"{page_id}_video.mp4"
        from backend import media_state
        snap = media_state.video_state(page_id)
        force_regen = os.getenv("VIDEO_FORCE_REGEN", "").strip().lower() in (
            "1", "true", "yes", "on")
        if force_regen and snap["state"] in (
                "failed", "unsupported", "verification_required"):
            # 显式重生成是唯一允许重置预算的操作（R06）；普通 GET/重启不重置。
            media_state.reset_video_attempts(page_id)
            (_sch.OUTPUT_DIR / f"{page_id}_motion_qa.json").unlink(missing_ok=True)
            snap = {"state": "idle", "reason": "", "attempts": 0,
                    "retryable": False, "qa": None, "path": None,
                    "qa_status": None, "reason_code": ""}

        # 已发布且质检通过：不重复烧显卡，只补建缺失的视频索引。
        if snap["state"] == "ready":
            out = Path(snap["path"])
            cur = _sch.cache.get(page_id)
            index = list(getattr(cur, "video_index", None) or [])
            t_index = 0.0
            if not index:
                t0 = time.time()
                try:
                    index = await video_index.build(
                        out, page_id, render_id=snap.get("render_id") or "")
                except Exception as exc:
                    print(f"[VideoIndex] 建索引失败：{exc}")
                t_index = time.time() - t0
                with commit_lock(page_key(page_id)):
                    latest = _sch.cache.get(page_id)
                    if latest is not None and content_revision(latest) == rev:
                        latest.video_index = index
                        latest.video_render_id = snap.get("render_id") or ""
                        latest.video_asset_sha256 = snap.get("qa", {}).get(
                            "file_sig") or ""
                        latest.video_index_version = "v1"
                        _sch.cache.put(latest)
            return {
                "page_id": page_id,
                "prompt": getattr(cur, "video_prompt", "") or "",
                "video_path": str(out),
                "url": f"/outputs/{out.name}",
                "video_index": index,
                "render_id": snap.get("render_id") or "",
                "cached": True,
                "qa_status": snap.get("qa_status"),
                "ai_notice": _sch.AI_NOTICE,
                "timing": {"video": 0.0, "index": t_index},
            }

        # 旧缓存/补检：只有来源已确认属于当前 revision、只缺凭证时才补检；
        # 来源未知/旧版本必须重新生成，不能给旧片贴新标签（B01）。
        if snap["state"] == "verification_required":
            if snap.get("reason_code") == "verification_required":
                return await self._verify_existing_video(page_id, content)
            print(f"[video] {page_id} 来源不确定"
                  f"（{snap.get('reason_code') or snap.get('reason')}），重新生成")

        if snap["state"] == "unsupported":
            return _video_degraded(
                page_id, snap["reason"] or "本页动效质量不达标",
                reason_code=snap.get("reason_code") or "budget_exhausted")

        # 环境页分流：海报/画作/照片等"画中画"页与无角色静物页只朗读正文，
        # 不生成动画——否则会把画里的形象当活角色来动（实测把 Cars 海报写
        # 成"闪电麦昆双手放在驾驶座两侧"）。PAGE_SKIP_STATIC=0 可回退。
        # 放在 ready/unsupported 之后：已发布的旧片继续可播，不回退既有产物。
        if _static_page_skip_enabled():
            from backend.agents import vlm_story
            static, why = vlm_story.is_static_page({
                "scene_type": getattr(content, "scene_type", "") or "",
                "characters": list(content.characters or []),
                "objects": list(content.objects or []),
            })
            if static:
                print(f"[video] {why}（page={page_id}）")
                return _video_degraded(page_id, why,
                                       reason_code="static_page")

        corrected = _sch.OUTPUT_DIR / f"{page_id}_corrected.jpg"
        # image_path 为空时不能退化成 Path("")（= 当前目录 "."，exists() 为真，
        # 会把 "." 送进 I2V 直到 Permission denied）；直接按缺页图报错。
        raw_image = str(content.image_path or "").strip()
        image = (corrected if corrected.exists()
                 else (Path(raw_image) if raw_image else None))
        if image is None or not image.exists():
            raise FileNotFoundError(f"没有 {page_id} 的页图，无法生成视频")

        # 源图分辨率护栏：低于下限不烧 GPU。
        # 出片是 640×768，源图若只有缩略图大小（实测有页面 _corrected.jpg 仅
        # 268×331），等于放大 2.4 倍再交给 I2V——模型会把噪点和压缩痕迹一起
        # 放大成"糊成一团"的画面，白烧 7 分钟。这类页面按降级处理，前端仍能
        # 拿到轻动效兜底，不会卡一个必然失败的生成。
        short_side, long_side = _image_short_long(image)
        if short_side and short_side < _I2V_MIN_SHORT_SIDE:
            print(f"[video] 源图太小 {image.name} {short_side}×{long_side} "
                  f"< 短边下限 {_I2V_MIN_SHORT_SIDE}，不生成 I2V")
            return _video_degraded(
                page_id,
                f"页图分辨率不足（{short_side}×{long_side}），"
                f"放大生成会模糊，已跳过 AI 动效",
                reason_code="image_too_small")

        # 预算在真正开始生成前落盘预留（R06）：生成途中退出/服务重启也算一次，
        # 避免"失败但没计数 → 无限重试"；API 与预取共用同一份预算。
        # 预算绑定内容版本（F03）；写盘失败直接停下，不能假装预留成功（F09）。
        try:
            attempt_no = media_state.reserve_video_attempt(
                page_id, _sch._VIDEO_MAX_ATTEMPTS, revision=rev)
        except OSError as exc:
            return _video_degraded(
                page_id, f"生成预算记录失败：{exc}",
                reason_code="storage_error", retryable=True)
        if attempt_no is None:
            return _video_degraded(
                page_id, "本页动画尝试次数已用完，保留配音与静态页",
                reason_code="budget_exhausted")
        retry_n = attempt_no - 1
        if retry_n:
            print(f"[video] 该页上次不合格（第 {retry_n} 次），换 seed 重试")

        # 页型判断（默认关闭，见 page_motion 模块说明）：实测 3B VLM 判四页错两页，
        # 会把合格的 p011 判成"主体过小"拦掉、把一页三格的 p010 放行，因此不作为
        # 门禁。真正的把关放在生成之后，用可测的 drift 判定（video_qa）。
        if page_motion.enabled():
            verdict = await page_motion.assess_cached(image)
            print(f"[video] 页型参考（不阻断）：{verdict.get('source')} "
                  f"ok={verdict.get('ok')} {verdict.get('reason')}")

        # 送生成前抹掉页面文字：文字是画面崩坏的最大来源（实测被重绘成乱码块，
        # 末段干脆糊成马赛克）。用户已确认可以去掉文字保画面效果。
        # 分镜检测必须用抹字之前的原页：抹字（LaMa 补洞）会把格间白底缝隙
        # 撑开，同一格裂成两个连通域。实测 p2 原图 3 格 → 抹字后 4 格，
        # p3 原图 3 格 → 抹字后 4 格；裂开的每半格都是被硬切断的半幅插画，
        # 14B 只能凭空补全（实测 drift 53~67，硬拒）。
        detect_image = image
        if page_text_clean.enabled():
            cleaned, n_box = await asyncio.to_thread(
                page_text_clean.strip_text, image,
                _sch.OUTPUT_DIR / f"{page_id}_notext.jpg")
            if n_box:
                image = Path(cleaned)

        page_info = {
            "text": content.text,
            "scene": content.scene,
            "characters": content.characters,
            "objects": content.objects,
            "action": content.action,
            "emotion": content.emotion,
        }
        # 页间连贯：带上上一页故事，动作/情绪自然承接（拼接长视频同样受益）
        prev_story = ""
        prev_id = getattr(content, "prev_page_id", "") or ""
        if prev_id:
            prev = _sch.cache.get(prev_id)
            if prev is not None:
                prev_story = getattr(prev, "story", "") or ""
        # 出片专用模式：准备阶段已把动作提示词写进页面档案，这里直接复用，
        # 不再唤醒 Ollama（一次 LLM 调用就要装卸 7B，和 14B 抢内存/显存）。
        preset = str(getattr(content, "video_prompt", "") or "").strip()
        if VIDEO_ONLY_MODE and preset:
            print("[video] 出片专用模式：复用预生成提示词，跳过 LLM")
            prompt = preset
        else:
            prompt = await vlm_story.generate_motion_prompt(page_info, prev_story=prev_story)
        # 构图锁：实测最常见的崩坏不是"动作不对"，而是角色**站起来/放大/走出原位**，
        # 首尾差从 5 飙到 24~102。提示词本身是克制的（"皱眉转头、手指点地"），
        # 是模型自己的漂移倾向，得显式按住。重试时说得更重一点。
        prompt = finalize_prompt(prompt, retry_n)
        # 提示词送进视频生成器前再过一道儿童安全审查：LLM 改写可能引入
        # 原文没有的不安全表述，与 /api/scene 的 stage="prompt" 保持一致。
        prompt_check = content_safety.check_text(prompt, stage="prompt", age=CHILD_AGE)
        if not prompt_check.safe:
            return _video_degraded(
                page_id, f"视频提示词未通过儿童安全审查：{prompt_check.reason}",
                reason_code="unsafe_prompt")
        audio = _sch.OUTPUT_DIR / f"{page_id}.wav"
        # 生成时就把有效 TTS 交给路由；没有就在路由里强制无声（R14）。
        audio_for_gen = (audio if audio.exists()
                         and audio.stat().st_size > 1024 else None)
        # 多分镜页：整页拼图送 I2V 会被整体重绘（p3 实测 drift 13.8/16.7 判死）；
        # 拆成格逐格生成再拼回整页，首尾差接近 0，动作还能按每格内容定制。
        # 检测放在选种之前：拼贴页整页试镜的样片必然漂移，白烧 3×100 s。
        panels: list[tuple] = []
        if page_panels.enabled():
            try:
                panels = await asyncio.to_thread(page_panels.detect, detect_image)
            except Exception as exc:                     # noqa: BLE001
                print(f"[panels] 分镜检测失败，按整页生成：{exc}")
        t0 = time.time()
        # 重试时换种子：stable_seed 对同一页是固定的，必须显式偏移，
        # 否则"重试"只会复现同一张坏图。首次生成走试镜筛选选种子（种子库优先）。
        seed = None
        if retry_n:
            from backend.agents.video_comfy import stable_seed
            seed = (stable_seed(image, prompt) + retry_n * 7919) % (2 ** 32)
            print(f"[video] 重试 seed={seed}")
        elif _sch._screening_on() and video_qa.enabled() and len(panels) < 2:
            try:
                seed = await self._screen_pick_seed(page_id, image, prompt)
            except Exception as exc:                     # noqa: BLE001
                print(f"[video] 试镜筛选异常（按无筛选继续）：{exc}")
                seed = None
        staged = media_state.staging_dir() / (
            f"{page_id}_{render_id}_{int(time.time()*1000)}_video.mp4")

        panel_gated = len(panels) >= 2
        if panel_gated:
            print(f"[panels] 检测到 {len(panels)} 个分镜，逐格生成后合成")
            # 不逐格调 VLM：单格理解+提示词在 14B 生成前串行做，实测每格
            # 多花数分钟（模型反复装卸），而整页理解已经拿到了角色与情绪，
            # 同一页的几格用同一句动作完全够用；凭空主体的风险由
            # generate_motion_prompt 的证据校验兜住。
            try:
                path = await page_panels.render_page(
                    image, panels, prompt, seed, staged)
            except page_panels.PanelsRejected as exc:
                # 逐格全灭属于“本页动效不可用”，按设计降级为 TTS + 静态页。
                # 之前直接抛 RuntimeError 到路由层，实测 p2/p3/p4/p6 各烧
                # 12~25 分钟却整页记 error，连配音和静态页都一起丢了。
                print(f"[panels] {exc}，降级为配音 + 静态页")
                return _video_degraded(
                    page_id, f"{exc}，已保留配音与静态页",
                    reason_code="qa_failed",
                    retryable=attempt_no < _sch._VIDEO_MAX_ATTEMPTS)
            # 合成片无音轨：交给下面的补混音分支统一混 TTS，避免误标成已带旁白
            audio_for_gen = None
        else:
            path = await asyncio.to_thread(
                lambda: video_router.generate_page_video(
                    image, prompt, audio_for_gen, staged, None,
                    seed=seed))
        t_video = time.time() - t0

        # 补混音：TTS 是 process_page 时异步起的，请求视频时可能还没落盘，
        # 上面那次就没把音频传进去（生成要 200 s，等回来音频早好了）。
        # TTS 晚到必须替换，不能因为“视频已有音轨”就跳过——那是模型原声（R14）。
        audio_source = "tts" if audio_for_gen is not None else "none"
        if not audio.exists():
            audio = _sch.OUTPUT_DIR / f"{page_id}.wav"
        if audio.exists() and audio_for_gen is None:
            try:
                path = await asyncio.to_thread(
                    video_router.mux_audio_into, path, audio, path)
                audio_source = "tts"
                print(f"[video] 补混音完成：{Path(path).name}")
            except Exception as exc:                     # noqa: BLE001
                print(f"[video] 补混音失败，不发布带模型原声的视频：{exc}")
                rej = media_state.rejected_dir()
                try:
                    Path(path).replace(rej / Path(path).name)
                except Exception as move_exc:            # noqa: BLE001
                    print(f"[video] 失败片留证失败：{move_exc}")
                    Path(path).unlink(missing_ok=True)
                return _video_degraded(
                    page_id, "旁白混流失败，已放弃带模型原声的视频",
                    reason_code="audio_mux_failed", retryable=True)

        # 生成后质量门禁：AI 动效最刺眼的失败不是"动得少"，而是角色被整块重画
        # （主体太小的页面，模型会把它放大成另一只动物）。这类视频与其给孩子看，
        # 不如退回轻动效。判据用可测的首尾灰度差 drift（合格 5.4 / 不合格 20 起），
        # 不用 VLM 事前猜——实测 VLM 判四页错两页，会把合格的页拦掉。
        if video_qa.enabled():
            qa = await asyncio.to_thread(video_qa.check, path)
            print(f"[video] 质量门禁：drift={qa.get('drift')} "
                  f"motion={qa.get('motion')} ok={qa.get('ok')}")
            # 逐格片已按单格标准逐格质检，整页 drift 只会把"多格同时动"误判成
            # 重绘（p2 实测 4 格全部采用后整页 drift 15.6）。整页这一关只拦
            # 视频不可读/超帧上限，不再否决逐格结论。
            if (panel_gated and not qa.get("ok")
                    and not qa.get("skipped") and not qa.get("truncated")):
                qa["note"] = (f"逐格质检已通过，整页 drift "
                              f"{qa.get('drift')} 仅作记录")
                qa["ok"] = True
                qa["panel_gated"] = True
                qa.pop("reason", None)
                print("[video] 逐格已质检，整页漂移只记录不否决")
        else:
            # 显式关闭 QA：记录 disabled，不能伪称“已质检通过”。
            qa = {"ok": True, "qa_status": "disabled"}
        # 合格也要落盘，并把判定绑定到**本次产物内容**；同名旧文件的
        # ok:true 不能给新文件背书。
        qa["attempts"] = retry_n + 1
        qa["revision"] = rev
        qa["render_id"] = render_id
        qa_sig = media_state.file_sig(path)
        qa["file_sig"] = qa_sig
        video_qa.save_verdict(_sch.OUTPUT_DIR, page_id, qa,
                              {"file_sig": qa_sig, "prompt": prompt,
                               "image": str(image), "seed": seed,
                               "revision": rev, "render_id": render_id})
        # 种子库：无论成败都记录（含试镜阶段），历史合格 seed 会被优先复用
        try:
            from backend.agents import seed_bank, video_comfy, style_bible
            used = seed if seed is not None else video_comfy.stable_seed(
                image, style_bible.apply(prompt))
            sig = seed_bank.config_sig(
                video_comfy.WAN14_FRAMES_FAST if video_comfy.wan14_lora_ready()
                else video_comfy.WAN14_FRAMES,
                video_comfy.video_size_for(image),
                video_comfy.wan14_lora_ready())
            seed_bank.record(used, page_id, bool(qa.get("ok", True)), sig,
                             drift=qa.get("drift"), motion=qa.get("motion"),
                             stage="full")
        except Exception as exc:                     # noqa: BLE001
            print(f"[seedbank] 记录失败（不影响生成）：{exc}")
        if not qa.get("ok", False) or qa.get("skipped"):
            # 留证但不留在取用路径上：staging 移入私有 _rejected，绝不发布。
            rej = media_state.rejected_dir()
            try:
                Path(path).replace(rej / Path(path).name)
            except Exception as exc:
                print(f"[video] 不合格视频留证失败：{exc}")
                Path(path).unlink(missing_ok=True)
            retryable = attempt_no < _sch._VIDEO_MAX_ATTEMPTS
            return _video_degraded(
                page_id, qa.get("reason") or "视频不可读，未能完成质检",
                reason_code="qa_failed" if retryable else "budget_exhausted",
                retryable=retryable)

        # 索引先在 staging 上建好（绑定本次成片字节），再进提交锁；锁只包
        # 同步的“复核版本 → 发布 → 合并当前对象 → 写缓存”，不跨模型/IO 等待。
        t0 = time.time()
        try:
            index = await video_index.build(path, page_id,
                                            render_id=render_id)
        except Exception as exc:
            print(f"[VideoIndex] 建索引失败：{exc}")
            index = []
        t_index = time.time() - t0

        # B01：唯一提交入口。锁内重新读取当前内容版本；检查后写入前换版本
        # 必须拒绝，且只合并视频字段，不能把任务开始时的整份旧对象写回。
        with commit_lock(page_key(page_id)):
            cur = _sch.cache.get(page_id)
            if cur is None or content_revision(cur) != rev:
                _discard_staged(path)
                return _video_degraded(
                    page_id, "页面内容已更新，旧视频任务作废",
                    reason_code="stale_content", retryable=True)
            path = media_state.publish(
                path, final, page_id, qa_sig=qa_sig,
                audio_source=audio_source, revision=rev,
                render_id=render_id)
            cur.video_prompt = prompt
            cur.video_index = index
            cur.video_render_id = render_id
            cur.video_asset_sha256 = qa_sig or ""
            cur.video_index_version = "v1"
            _sch.cache.put(cur)
        print(f"[video] 页面动作视频完成 {t_video:.1f}s，索引 {len(index)} 帧"
              f"（{t_index:.1f}s）：{path}")
        return {
            "page_id": page_id,
            "prompt": prompt,
            "video_path": path,
            "url": f"/outputs/{Path(path).name}",
            "video_index": index,
            "render_id": render_id,
            "asset_sha256": qa_sig or "",
            "cached": False,
            "ai_notice": _sch.AI_NOTICE,
            "timing": {"video": t_video, "index": t_index},
        }
