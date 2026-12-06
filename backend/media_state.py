"""媒体状态单一事实来源（R04 / R06 / R07）。

一条视频只有同时满足以下条件才是 `ready`：
  1. 文件在 `OUTPUT_DIR` 根目录（已发布，不在 `_staging` / `_rejected`）；
  2. 可解码、有帧；
  3. 存在与**当前文件内容**绑定的质检记录，且不是 `skipped`；
  4. 需要质检时 `ok=True`；`VIDEO_QA=0` 时明确标记 `qa_status=disabled`。

生成中的文件放 `_staging/`，拒绝片放 `_rejected/`；两者都不由 `/outputs` 公开。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

VIDEO_SUFFIXES = ("_video.mp4", "_minimax.mp4", "_wan.mp4", "_cloud.mp4")
STAGING = "_staging"
REJECTED = "_rejected"


def _out() -> Path:
    # 经 scheduler 延迟读取：tests 对 scheduler.OUTPUT_DIR 的 patch 继续生效
    # （patch 兼容性契约）。
    from backend import scheduler as _sch
    return _sch.OUTPUT_DIR


def staging_dir() -> Path:
    p = _out() / STAGING
    p.mkdir(parents=True, exist_ok=True)
    return p


def rejected_dir() -> Path:
    p = _out() / REJECTED
    p.mkdir(parents=True, exist_ok=True)
    return p


def _stat_key(p: Path):
    st = p.stat()
    # 仅 mtime/size 在“同一时间片内快速重写同长度文件”时可能不变（测试已复现），
    # 因此加一个 64 KB 首尾指纹；仍远小于全文件 SHA。
    h = hashlib.sha1()
    with open(p, "rb") as f:
        head = f.read(32768)
        h.update(head)
        if st.st_size > 65536:
            f.seek(-32768, os.SEEK_END)
            h.update(f.read(32768))
    return (str(p.resolve()), int(st.st_size), int(st.st_mtime_ns),
            h.hexdigest())


# C12/O04：发布后资产不可变；状态查询/Range 门禁复用“路径+大小+mtime”元数据，
# 只有文件真正替换/删除才重新算全量 SHA 与解码校验。
_SIG_CACHE: dict[str, tuple[tuple, str]] = {}
_PLAY_CACHE: dict[str, tuple[tuple, bool]] = {}
_ASSET_LOCK = threading.Lock()


def file_sig(path: str | Path) -> str | None:
    """内容摘要：质检记录必须绑定它，不能沿用同名旧文件的结论。"""
    try:
        p = Path(path)
        if not p.is_file():
            return None
        key = str(p.resolve())
        sk = _stat_key(p)
        with _ASSET_LOCK:
            hit = _SIG_CACHE.get(key)
            if hit and hit[0] == sk:
                return hit[1]
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        sig = h.hexdigest()
        with _ASSET_LOCK:
            _SIG_CACHE[key] = (sk, sig)
        return sig
    except Exception:
        return None


def playable(path: str | Path) -> bool:
    from backend.scheduler_video import _video_playable
    try:
        p = Path(path)
        if not p.is_file():
            return False
        key = str(p.resolve())
        sk = _stat_key(p)
        with _ASSET_LOCK:
            hit = _PLAY_CACHE.get(key)
            if hit and hit[0] == sk:
                return hit[1]
        ok = _video_playable(Path(path))
        with _ASSET_LOCK:
            _PLAY_CACHE[key] = (sk, ok)
        return ok
    except Exception:
        return _video_playable(Path(path))


def candidate(page_id: str) -> Path | None:
    """优先新命名 `_video.mp4`，兼容历史后缀；只认 OUTPUT_DIR 根目录。"""
    out = _out()
    for suffix in VIDEO_SUFFIXES:
        p = out / f"{page_id}{suffix}"
        if p.is_file():
            return p
    return None


def qa_record(page_id: str) -> dict | None:
    from backend.agents import video_qa
    return video_qa.load_verdict(_out(), page_id)


# --- 生成预算（R06）：attempts 必须在真正开始生成前持久化预留 ---
_attempt_lock = threading.Lock()


def _max_attempts() -> int:
    from backend import scheduler as _sch
    return int(getattr(_sch, "_VIDEO_MAX_ATTEMPTS", 3))


def _attempts_path(page_id: str) -> Path:
    return _out() / f"{page_id}_video_attempts.json"


def load_video_attempts(page_id: str) -> int:
    try:
        rec = json.loads(_attempts_path(page_id).read_text(encoding="utf-8"))
        return max(0, int(rec.get("attempts") or 0))
    except (OSError, ValueError, TypeError):
        return 0


def _attempt_record(page_id: str) -> dict:
    try:
        rec = json.loads(_attempts_path(page_id).read_text(encoding="utf-8"))
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def reserve_video_attempt(page_id: str, max_attempts: int,
                          revision: str = "") -> int | None:
    """生成前原子预留一次尝试；返回本次序号，预算用尽返回 None。

    与 QA 记录里的 attempts 取较大值：旧数据只有 QA 记录时预算仍然有效；
    预留落盘后中途退出/重启也不会少算一次（R06）。预算绑定内容版本（F03）：
    regen 后 content_revision 变化，旧故事消耗的次数不再限制新内容。

    写盘失败必须让本次生成停下（F09）：过去只打印错误仍返回成功，
    预算实际没有落盘，页面可被无限重试。
    """
    with _attempt_lock:
        qa = qa_record(page_id) or {}
        try:
            qa_attempts = int(qa.get("attempts") or 0)
        except (TypeError, ValueError):
            qa_attempts = 0
        qa_rev = str(qa.get("revision") or "")
        if revision and qa_rev and qa_rev != revision:
            qa_attempts = 0
        rec = _attempt_record(page_id)
        stored = max(0, int(rec.get("attempts") or 0))
        stored_rev = str(rec.get("revision") or "")
        if revision and stored_rev and stored_rev != revision:
            stored = 0
        base = max(stored, qa_attempts)
        if base >= int(max_attempts):
            return None
        n = base + 1
        p = _attempts_path(page_id)
        tmp = p.with_name(f".{p.name}.tmp")
        try:
            tmp.write_text(json.dumps(
                {"page_id": page_id, "attempts": n,
                 "revision": revision or "",
                 "reserved": time.time()}, ensure_ascii=False),
                encoding="utf-8")
            os.replace(tmp, p)
        except OSError as exc:
            print(f"[video] 尝试次数记录失败，停止本次生成：{exc}")
            raise
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return n


def reset_video_attempts(page_id: str):
    """显式重生成（VIDEO_FORCE_REGEN）专用：清空预算，普通 GET/重启不清。"""
    with _attempt_lock:
        try:
            _attempts_path(page_id).unlink(missing_ok=True)
        except OSError:
            pass


def _activity(page_id: str) -> str | None:
    from backend.agents import video_prefetch
    return video_prefetch.activity(page_id)


def _done_state(page_id: str) -> str | None:
    from backend.agents import video_prefetch
    return video_prefetch.done_state(page_id)


def video_state(page_id: str) -> dict:
    """返回 {state, reason, reason_code, path, qa_status, qa,
    retryable, attempts, max_attempts}。

    state: idle / queued / running / verifying / ready /
           failed(retryable) / verification_required / unsupported
    """
    from backend.agents import video_prefetch, video_qa

    persisted = load_video_attempts(page_id)
    limit = _max_attempts()

    act = _activity(page_id)
    if act in ("queued", "running", "verifying"):
        return {"state": act, "reason": "", "reason_code": "", "path": None,
                "qa_status": None, "qa": None, "retryable": False,
                "attempts": persisted, "max_attempts": limit}

    qa = qa_record(page_id)
    p = candidate(page_id)
    # 当前内容版本：媒体凭证必须与它一致；读取在提交锁外只用于状态展示，
    # 真正写入由 scheduler_video 在 commit_lock 内复核（B01）。
    try:
        from backend import scheduler as _sch
        from backend.scheduler_video import content_revision
        cur = _sch.cache.get(page_id)
        cur_rev = content_revision(cur) if cur is not None else ""
    except Exception:
        cur_rev = ""
    if p is not None and playable(p):
        sig = file_sig(p)
        attempts = max(persisted, int((qa or {}).get("attempts") or 0))
        if qa is None:
            # 有文件但没有任何 QA：来源未知。不能直接补检贴当前版本（B01）。
            return {"state": "verification_required",
                    "reason": "缺少质量检查记录，来源未知",
                    "reason_code": "provenance_unknown", "path": p,
                    "qa_status": "missing", "qa": None,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit, "render_id": ""}
        qa_sig = str(qa.get("file_sig") or "")
        qa_rev = str(qa.get("revision") or "")
        if cur_rev and qa_rev and qa_rev != cur_rev:
            return {"state": "verification_required",
                    "reason": "质检记录属于旧内容版本",
                    "reason_code": "provenance_mismatch", "path": p,
                    "qa_status": "stale", "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit,
                    "render_id": str(qa.get("render_id") or "")}
        qa_sig = str(qa.get("file_sig") or "")
        # 明确不合格的判定先于摘要比较：拒绝片残留时必须是 failed/unsupported，
        # 不能反过来触发一次没有意义的补检（F05）。
        if qa.get("skipped"):
            return {"state": "verification_required",
                    "reason": "上次质检未完成（视频不可读）",
                    "reason_code": "verification_required", "path": p,
                    "qa_status": "skipped", "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit}
        if qa.get("ok") is False:
            retryable = attempts < limit
            return {"state": "failed" if retryable else "unsupported",
                    "reason": qa.get("reason") or "本页动效质量不达标",
                    "reason_code": "qa_failed" if retryable
                    else "budget_exhausted",
                    "path": None, "qa_status": "failed", "qa": qa,
                    "retryable": retryable, "attempts": attempts,
                    "max_attempts": limit,
                    "render_id": str(qa.get("render_id") or "")}
        if not qa_rev:
            # 旧记录没有 revision：质量检查不能证明内容归属，必须重新生成。
            return {"state": "verification_required",
                    "reason": "质检记录缺少内容版本，来源未知",
                    "reason_code": "provenance_unknown", "path": p,
                    "qa_status": "stale", "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit,
                    "render_id": str(qa.get("render_id") or "")}
        # F05：没有内容摘要的旧记录不能给当前文件背书（旧数据必须补检）。
        if not qa_sig or not sig or qa_sig != sig:
            return {"state": "verification_required",
                    "reason": "质量检查记录与当前文件不匹配",
                    "reason_code": "verification_required", "path": p,
                    "qa_status": "stale", "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit}
        # qa_status 是**记录事实**，不能按当前环境开关重写（F05）。
        qa_status = str(qa.get("qa_status")
                        or ("passed" if qa.get("ok") else "failed"))
        if qa_status == "disabled" and video_qa.enabled():
            # 关闭 QA 时生成的片，重新开启后必须补检，不能直接当 passed。
            return {"state": "verification_required",
                    "reason": "质量检查已重新开启，需补检",
                    "reason_code": "verification_required", "path": p,
                    "qa_status": "disabled", "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit}
        if not qa.get("ok", False):
            retryable = attempts < limit
            return {"state": "failed" if retryable else "unsupported",
                    "reason": qa.get("reason") or "本页动效质量不达标",
                    "reason_code": "qa_failed" if retryable
                    else "budget_exhausted",
                    "path": None, "qa_status": "failed", "qa": qa,
                    "retryable": retryable, "attempts": attempts,
                    "max_attempts": limit}
        # F05：ready 必须同时有绑定当前文件的发布记录；否则 /outputs 会 404。
        pub = published_record(p, sig=sig)
        if pub is None:
            return {"state": "verification_required",
                    "reason": "缺少发布记录",
                    "reason_code": "verification_required", "path": p,
                    "qa_status": qa_status, "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit}
        pub_qa = str(pub.get("qa_sig") or "")
        if pub_qa and pub_qa != qa_sig:
            return {"state": "verification_required",
                    "reason": "发布记录与当前质检不匹配",
                    "reason_code": "verification_required", "path": p,
                    "qa_status": qa_status, "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit}
        # F03/B01：regen 后旧视频即使有完整凭证也不再属于当前内容版本。
        pub_rev = str(pub.get("revision") or "")
        if not pub_rev:
            return {"state": "verification_required",
                    "reason": "发布记录缺少内容版本，来源未知",
                    "reason_code": "provenance_unknown", "path": p,
                    "qa_status": qa_status, "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit,
                    "render_id": str(pub.get("render_id") or "")}
        if cur_rev and pub_rev != cur_rev:
            return {"state": "idle",
                    "reason": "旧内容版本的视频已失效，需重新生成",
                    "reason_code": "stale_content", "path": None,
                    "qa_status": qa_status, "qa": qa,
                    "retryable": True, "attempts": attempts,
                    "max_attempts": limit,
                    "render_id": str(pub.get("render_id") or "")}
        return {"state": "ready", "reason": "", "reason_code": "", "path": p,
                "qa_status": qa_status,
                "qa": qa, "retryable": False, "attempts": attempts,
                "max_attempts": limit,
                "render_id": str(pub.get("render_id") or "")}

    done = _done_state(page_id)
    done_reason = video_prefetch.done_reason(page_id)
    if done == "ready":
        # 队列说 ready 但文件不在了/不可播：不能继续报 ready
        return {"state": "verification_required",
                "reason": "视频文件缺失或不可播",
                "reason_code": "verification_required", "path": None,
                "qa_status": "missing", "qa": qa,
                "retryable": True, "attempts": persisted,
                "max_attempts": limit}
    if done in ("failed", "unsupported"):
        # F09：终态由**持久化预算**决定，不能被内存里的旧 failed 覆盖。
        if persisted >= limit:
            return {"state": "unsupported",
                    "reason": "本页动画已达到尝试上限",
                    "reason_code": "budget_exhausted",
                    "path": None, "qa_status": None, "qa": qa,
                    "retryable": False, "attempts": persisted,
                    "max_attempts": limit}
        if done == "unsupported" and done_reason in (
                "unsafe", "unsafe_prompt", "image_too_small", "static_page"):
            return {"state": "unsupported",
                    "reason": "本页动画暂不可用",
                    "reason_code": done_reason,
                    "path": None, "qa_status": None, "qa": qa,
                    "retryable": False, "attempts": persisted,
                    "max_attempts": limit}
        return {"state": "failed",
                "reason": "本页动画暂时失败，可重试",
                "reason_code": done_reason or "generation_failed",
                "path": None, "qa_status": None, "qa": qa,
                "retryable": True, "attempts": persisted,
                "max_attempts": limit}
    # 没有文件、没有队列状态：预算已耗尽就是明确终态（重启后也一致）。
    if persisted >= limit:
        return {"state": "unsupported",
                "reason": "本页动画已达到尝试上限",
                "reason_code": "budget_exhausted",
                "path": None, "qa_status": None, "qa": qa,
                "retryable": False, "attempts": persisted,
                "max_attempts": limit}
    return {"state": "idle", "reason": "", "reason_code": "", "path": None,
            "qa_status": None, "qa": qa, "retryable": False,
            "attempts": persisted, "max_attempts": limit}


def audio_path(page_id: str) -> Path | None:
    p = _out() / f"{page_id}.wav"
    return p if p.is_file() and p.stat().st_size > 1024 else None


def published_record(path: str | Path, sig: str | None = None) -> dict | None:
    p = Path(path)
    side = p.with_suffix(p.suffix + ".published.json")
    if not side.is_file():
        return None
    try:
        rec = json.loads(side.read_text(encoding="utf-8"))
        # 调用方已算过摘要时直接复用，避免每次状态查询重复全文件 SHA（O04）。
        if rec.get("file_sig") != (sig if sig is not None else file_sig(p)):
            return None
        return rec
    except Exception:
        return None


def mark_published(path: str | Path, page_id: str, *,
                   qa_sig: str | None, audio_source: str = "tts",
                   revision: str = "", render_id: str = "") -> Path:
    """给已在根目录的成品补发布记录（补检/旧缓存迁移用，不移动文件）。"""
    final = Path(path)
    sig = file_sig(final)
    rec = {"page_id": page_id, "file": final.name, "file_sig": sig,
           "qa_sig": qa_sig or "", "published": time.time(),
           "audio_source": audio_source, "revision": revision or "",
           "render_id": render_id or ""}
    tmp = final.with_suffix(final.suffix + ".pub.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, final.with_suffix(final.suffix + ".published.json"))
    return final


def publish(staged: str | Path, final: str | Path, page_id: str,
            *, qa_sig: str | None, audio_source: str = "tts",
            revision: str = "", render_id: str = "") -> Path:
    """原子替换成品，再写发布记录；记录绑定文件内容摘要。"""
    final = Path(final)
    os.replace(Path(staged), final)
    return mark_published(final, page_id, qa_sig=qa_sig,
                          audio_source=audio_source, revision=revision,
                          render_id=render_id)


def is_published_video(path: str | Path) -> bool:
    """`/outputs` 直链校验：未发布/拒绝片即使猜中路径也不能返回。"""
    p = Path(path)
    if not p.is_file():
        return False
    return published_record(p) is not None


def media_snapshot(page_id: str) -> dict:
    """HTTP/direct/缓存共用的媒体快照。"""
    v = video_state(page_id)
    a = audio_path(page_id)
    ready = v["state"] == "ready"
    return {
        "page_id": page_id,
        "state": v["state"],
        # verification_required 没有活动任务：不能谎称后台正在工作（R07）。
        "pending": v["state"] in ("queued", "running", "verifying"),
        "video_ready": ready,
        "video_path": str(v["path"]) if ready else None,
        "video_url": f"/outputs/{Path(v['path']).name}" if ready else None,
        "video_index": [],
        "qa_status": v["qa_status"],
        "retryable": v["retryable"],
        "attempts": v["attempts"],
        "max_attempts": v["max_attempts"],
        "render_id": v.get("render_id", ""),
        "reason": v["reason"],
        "reason_code": v["reason_code"],
        "audio_ready": a is not None,
        "audio_path": str(a) if a else None,
        "audio_url": f"/outputs/{a.name}" if a else None,
    }
