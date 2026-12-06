"""C02–C04：整书自动流水线——PDF 清单 → 分镜 → 旁白 → 镜头 → 成片 → 索引。

一个 job 的固定阶段（可持久化、可恢复）：
  analyzing → storyboard → narrating → rendering → assembling → indexing →
  validating → ready / incomplete / failed

约束：
- 页面理解并行完成顺序不决定页序：manifest 已固定 pdf_page_number；
- 失败页/镜头不会被静默删除后报“完整”；覆盖检查不通过即 incomplete；
- 成片、时轴、索引绑定同一 render_id + asset_sha256；
- 只有三者都通过机器检查才写 current 指针；索引失败可保留可看视频，
  但 interaction_ready=false，不冒充全链路完成。
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
import re
import time
import uuid
from pathlib import Path

from backend import book_store
from backend.agents import (book_storyboard, book_video, frame_targets,
                            video_targets)
from backend.agents.retrieval import PageContent
from backend.config import (BOOK_AI_VIDEO, BOOK_FRAME_DETECT,
                            BOOK_FRAME_SAMPLES, BOOK_PAGE_FAST, BOOK_PAGE_VLM,
                            BOOK_PAGE_VLM_EN, BOOK_PAGE_VLM_TIMEOUT_S,
                            BOOK_PAGE_VIDEO_TIMEOUT_S, BOOK_VIDEO_DIR,
                            BOOK_VIDEO_MODE, OUTPUT_DIR)

_RUNNING: set[asyncio.Task] = set()


def revision_of(manifest: dict) -> str:
    raw = "|".join([
        str(manifest.get("input_sha256") or ""),
        str(manifest.get("schema_version") or ""),
        "storyboard-v1", "video-v1", "index-v2",
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


async def _maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


def _file_sig(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class BookPipeline:
    def __init__(self, *, page_runner=None, video_runner=None,
                 tts_runner=None, index_builder=None):
        self.page_runner = page_runner or self._default_page
        self.video_runner = video_runner or self._default_video
        self.tts_runner = tts_runner or self._default_tts
        self.index_builder = index_builder or self._default_index

    # ---------- 默认实现（真实模型/服务） ----------
    async def _default_page(self, image_path: str, page_id: str,
                            book_id: str):
        """默认快速页理解：导入清单 + OCR 文字锚点 + 可选 VLM。

        官方现场冷启动 ≤8 分钟；旧实现逐页走完整 Vision→Story→Safety→
        Continuity，28 页英文书会远超预算。快速路径保证“每页有正文、可点、
        可索引”，VLM 只作为可选增强（BOOK_PAGE_VLM=1）。
        """
        manifest = book_store.load_manifest(book_id) or {}
        page = next((p for p in (manifest.get("pages") or [])
                     if p.get("page_id") == page_id), None)
        if page is None or not BOOK_PAGE_FAST:
            from backend.scheduler import Scheduler
            res = await Scheduler().process_page(
                image_path, page_id=page_id, book_id=book_id)
            return res.get("content")
        return await self._fast_page(page, manifest, image_path)

    async def _fast_page(self, page: dict, manifest: dict,
                         image_path: str):
        from backend.agents import content_safety, watermark
        from backend.config import CHILD_AGE

        text = watermark.clean_text(str(
            page.get("story_text") or page.get("narration_text")
            or page.get("source_text_full") or "").strip())
        spans = [s for s in (page.get("text_spans") or [])
                 if str(s.get("text") or "").strip()
                 and not watermark.is_watermark(str(s.get("text") or ""))]
        objects: list[dict] = []
        seen = set()

        bad_name = ("学生”", "第品", "创新大赛", "人工智能", "仅供", "外传",
                    "纸书", "智伴", "赛题")

        def add_obj(name, desc, bbox, kind):
            name = str(name or "").strip()
            if not name or not bbox or len(bbox) < 4:
                return
            if any(b in name for b in bad_name):
                return
            key = (name.lower(), tuple(round(float(v), 4) for v in bbox[:4]))
            if key in seen or len(objects) >= 80:
                return
            seen.add(key)
            objects.append({"name": name, "desc": str(desc or name),
                            "bbox": list(bbox[:4]), "kind": kind})

        # PDF 自带标注优先（官方说明 PDF 含可点击元素标注）。
        for t in page.get("click_targets") or []:
            add_obj(t.get("label"), t.get("label"), t.get("bbox"),
                    t.get("kind") or "annotation")
        # 其次用 OCR/文字层行框：点字也能命中，且不依赖 VLM。
        for s in spans:
            if s.get("aux"):
                continue
            txt = str(s.get("text") or "").strip()
            # 单字（“积/木/五”）是 OCR/词框切片，不是可独立语义对象；
            # 放进索引会让“积木城堡”错误命中“积”。至少 2 字，且排除纯数字。
            if (2 <= len(txt) <= 24
                    and not txt.isdigit()
                    and any(ch.isalnum() for ch in txt)):
                add_obj(txt, txt, s.get("bbox"),
                        "text" if s.get("source") in ("ocr", "pdf_word")
                        else "text_line")
        scene = ""
        scene_type = ""
        characters: list[dict] = []
        action = ""
        emotion = ""
        use_vlm = (BOOK_PAGE_VLM
                   or (str(manifest.get("source_language") or "") == "en"
                       and BOOK_PAGE_VLM_EN))
        if use_vlm:
            try:
                from backend.agents import ocr_enhance, ocr_text, vlm_story
                rows = []
                if ocr_text.available():
                    rows = await asyncio.to_thread(
                        ocr_enhance.lines, image_path)
                    rows = watermark.filter_rows(rows)
                vlm = await asyncio.wait_for(
                    vlm_story.vlm_understand_page(image_path, ocr_rows=rows),
                    timeout=BOOK_PAGE_VLM_TIMEOUT_S)
                scene = watermark.clean_text(
                    str(vlm.get("scene") or "").strip())
                # 画面类型（story/poster/empty）：决定是否值得生成 AI 动画。
                # 只认 VLM 明确给出的值，空串交给下游规则兜底。
                scene_type = str(vlm.get("scene_type") or "").strip().lower()
                # 角色/动作/情绪必须带下去：动效提示词靠它们定主体。
                # 只给页面文字时，LLM 会把正文开头的短语（如"七块积木"）当成角色，
                # 生成与画面主体不一致的动作，drift 门禁必然不过。
                characters = [
                    {"name": str(c.get("name") or "").strip(),
                     "desc": str(c.get("desc") or "").strip()}
                    for c in (vlm.get("characters") or [])
                    if str(c.get("name") or "").strip()]
                action = str(vlm.get("action") or "").strip()
                emotion = str(vlm.get("emotion") or "").strip()
                for o in (vlm.get("objects") or []):
                    add_obj(o.get("name"), o.get("desc"), o.get("bbox"),
                            "object")
                if not characters:
                    # 7B 常把角色写进 objects（带 bbox）而漏掉 characters 字段；
                    # 动效提示词必须有主体，用 objects 里的名字兜底。
                    seen_names: set[str] = set()
                    for o in (vlm.get("objects") or []):
                        name = str(o.get("name") or "").strip()
                        if (not name or len(name) > 12 or name in seen_names
                                or any(b in name for b in bad_name)):
                            continue
                        seen_names.add(name)
                        characters.append({
                            "name": name,
                            "desc": str(o.get("desc") or "").strip()})
                        if len(characters) >= 4:
                            break
            except Exception as exc:                 # noqa: BLE001
                from backend.config import DEEPSEEK_API_KEY as _dsk
                hint = ("" if _dsk else
                        "；云端备用也未配置（DEEPSEEK_API_KEY 为空），"
                        "本页将无角色信息、动效提示词走兜底模板")
                print(f"[Book] ⚠ 页 {page.get('pdf_page_number')} "
                      f"VLM 本地+云端均不可用：{exc}{hint}")
        # 给文字目标补短别名：“城堡”可被“积木城堡”命中，点击后也显示
        # 更完整的称呼；只取 2–8 字、无标点的正文行，避免把整句当别名。
        for obj in objects:
            name = str(obj.get("name") or "")
            aliases = [name]
            for s in spans:
                if s.get("aux") or s.get("source") in ("pdf_word", "ocr"):
                    continue
                t = str(s.get("text") or "").strip()
                if (name and name in t and name != t and 2 <= len(t) <= 8
                        and not re.search(r"[，。！？、,.!?]", t)):
                    aliases.append(t)
            obj["aliases"] = list(dict.fromkeys(aliases))[:6]
        if not scene:
            first = next((ln.strip() for ln in text.splitlines()
                          if ln.strip()), "")
            scene = first[:60] or f"第 {page.get('pdf_page_number')} 页"
        check = content_safety.check_text(f"{text}\n{scene}", stage="book",
                                          age=CHILD_AGE)
        safe_text = text if check.safe else content_safety.safe_fallback("story")
        rev = hashlib.sha256(
            f"{manifest.get('book_id')}|{page.get('page_id')}|"
            f"{page.get('image_sha256')}|fast-v1".encode()).hexdigest()[:16]
        return PageContent(
            page_id=page.get("page_id", ""),
            text=safe_text[:160],
            scene=scene,
            characters=characters,
            action=action,
            emotion=emotion,
            objects=objects,
            story=safe_text,
            story_text=safe_text,
            source_text_full=safe_text,
            text_spans=spans,
            pdf_page_number=int(page.get("pdf_page_number") or 0),
            printed_page_label=str(page.get("printed_page_label") or ""),
            page_kind=str(page.get("page_kind") or "body"),
            image_sha256=str(page.get("image_sha256") or ""),
            language=str(manifest.get("source_language") or "zh"),
            image_path=str(image_path),
            scene_type=scene_type,
            content_revision=rev,
            safety={"book": check.to_dict()},
        )

    async def _default_video(self, page_id: str):
        if not BOOK_AI_VIDEO and BOOK_VIDEO_MODE != "quality":
            return None
        from backend.scheduler import Scheduler
        try:
            res = await asyncio.wait_for(
                Scheduler().page_video(page_id),
                timeout=BOOK_PAGE_VIDEO_TIMEOUT_S)
        except Exception as exc:                     # noqa: BLE001
            print(f"[Book] 页视频失败 {page_id}：{exc}")
            return None
        return res.get("video_path") if isinstance(res, dict) else None

    def _default_tts(self, text: str, path: Path):
        from backend.agents import speech
        speech.speak_to_file(text, path)
        return str(path)

    async def _default_index(self, **kwargs):
        return video_targets.build(**kwargs)

    # ---------- job ----------
    def start(self, book_id: str, manifest: dict, *,
              idempotency_key: str = "", force: bool = False) -> dict:
        revision = revision_of(manifest)
        existing = book_store.find_job_by_idempotency(idempotency_key)
        if existing and not force:
            return existing
        job = book_store.create_job(
            book_id, revision=revision, idempotency_key=idempotency_key,
            revision_key=revision)
        task = asyncio.create_task(self.run(job["job_id"], manifest))
        _RUNNING.add(task)
        task.add_done_callback(_RUNNING.discard)
        return job

    async def run(self, job_id: str, manifest: dict) -> dict:
        job = book_store.load_job(job_id)
        if job is None:
            raise KeyError(f"没有 job {job_id}")
        book_store.update_job(job_id, state="running", stage="analyzing",
                              progress=0.05, started=time.time())
        try:
            return await self._run_inner(job_id, manifest)
        except Exception as exc:                     # noqa: BLE001
            job = book_store.load_job(job_id) or {}
            book_store.append_error(job, f"{type(exc).__name__}: {exc}")
            book_store.update_job(job_id, state="failed", stage="failed",
                                  progress=1.0, errors=job.get("errors", []),
                                  finished=time.time())
            print(f"[Book] job {job_id} 失败：{exc}")
            return book_store.load_job(job_id) or {}

    async def _run_inner(self, job_id: str, manifest: dict) -> dict:
        book_id = manifest["book_id"]
        revision = revision_of(manifest)
        pages = list(manifest.get("pages") or [])
        contents: dict[str, object] = {}
        per_page: dict[str, dict] = {}
        errors: list[dict] = []
        timings: dict[str, float] = {}
        t_all = time.time()

        # 1) 页面理解（并行完成，但结果按 manifest 页序归档）
        sem = asyncio.Semaphore(int(os.getenv("BOOK_PAGE_CONCURRENCY", "2")))

        async def analyze(page):
            pid = page["page_id"]
            async with sem:
                try:
                    content = await _maybe_await(
                        self.page_runner(page["image_path"], pid, book_id))
                    return pid, content, None
                except Exception as exc:             # noqa: BLE001
                    return pid, None, exc

        results = await asyncio.gather(*(analyze(p) for p in pages))
        for pid, content, exc in results:
            if exc is not None or content is None:
                per_page[pid] = {"status": "failed",
                                 "error": str(exc or "无内容")[:200]}
                book_store.append_error(
                    {"errors": errors}, f"页 {pid} 理解失败：{exc}")
            else:
                # 把 manifest 的固定页序/全文/语言写回内容对象，保证后续按原序汇总。
                page = next(p for p in pages if p["page_id"] == pid)
                for field, value in (
                        ("source_text_full", page.get("source_text_full", "")),
                        ("story_text", page.get("story_text", "")
                         or getattr(content, "story_text", "")),
                        ("text_spans", page.get("text_spans", [])),
                        ("pdf_page_number", page.get("pdf_page_number", 0)),
                        # 页序由 PDF 输入固定，不按异步完成顺序分配（C01/C02）。
                        ("page_index", page.get("pdf_page_number", 0)),
                        ("page_kind", page.get("page_kind", "body")),
                        ("image_sha256", page.get("image_sha256", "")),
                        ("language", manifest.get("source_language", "zh"))):
                    try:
                        setattr(content, field, value)
                    except Exception:
                        pass
                contents[pid] = content
                per_page[pid] = {"status": "ok"}
        timings["analyzing"] = round(time.time() - t_all, 2)
        job = book_store.load_job(job_id)
        book_store.update_job(job_id, stage="storyboard", progress=0.2,
                              per_page_status=per_page, errors=errors)

        # 2) 全书分镜
        t_stage = time.time()
        plan = book_storyboard.build_plan(manifest, contents, revision=revision)
        timings["storyboard"] = round(time.time() - t_stage, 2)
        book_store.write_json(
            book_store.job_path(job_id).with_name(f"{job_id}.plan.json"), plan)

        # 3) 旁白（先有可测音频，再定镜头长度）
        t_stage = time.time()
        work = BOOK_VIDEO_DIR / book_id / revision / "work"
        work.mkdir(parents=True, exist_ok=True)
        narration_paths: dict[str, str] = {}
        per_shot: dict[str, dict] = {}
        for shot in plan["shots"]:
            sid = shot["shot_id"]
            wav = work / f"{sid}.wav"
            try:
                if shot.get("narration"):
                    await _maybe_await(self.tts_runner(shot["narration"], wav))
                has_audio = bool(wav.is_file()
                                 and wav.stat().st_size > 1024)
                if has_audio:
                    narration_paths[sid] = str(wav)
                    info = book_video.probe(wav)
                    # 旁白实际时长 + 呼吸 0.5s，至少 3.2s
                    shot["duration_s"] = round(max(
                        3.2, float(info.get("duration_s") or 0) + 0.5), 2)
                per_shot[sid] = {"status": "ok", "audio": has_audio,
                                 "duration_s": shot["duration_s"]}
            except Exception as exc:                 # noqa: BLE001
                per_shot[sid] = {"status": "failed_tts",
                                 "error": str(exc)[:200]}
                book_store.append_error(
                    {"errors": errors}, f"旁白失败 {sid}：{exc}")
        # 旁白实测可能比估算短（尤其英文/快语速）；把差额补成镜头留白，
        # 保证成片落在官方 100–200 秒内，而不是“估算够、实际 91 秒”。
        total = sum(float(s.get("duration_s") or 0) for s in plan["shots"])
        min_s = float(getattr(book_video, "BOOK_VIDEO_MIN_S", 100))
        if plan["shots"] and total < min_s:
            need = min_s - total
            per = min(6.0, need / len(plan["shots"]))
            for s in plan["shots"]:
                s["duration_s"] = round(float(s["duration_s"]) + per, 2)
                sid = s["shot_id"]
                if sid in per_shot:
                    per_shot[sid]["duration_s"] = s["duration_s"]
            total = sum(float(s.get("duration_s") or 0) for s in plan["shots"])
            if total < min_s:
                plan["shots"][-1]["duration_s"] = round(
                    float(plan["shots"][-1]["duration_s"]) + (min_s - total), 2)
        # 旁白偏长（尤其中文 11 页正文）时按比例压回官方上限；只裁每镜尾部
        # 呼吸留白，不重新合成，避免冷启动多等一轮 TTS。
        max_s = float(getattr(book_video, "BOOK_VIDEO_MAX_S", 200))
        total = sum(float(s.get("duration_s") or 0) for s in plan["shots"])
        # 留 1 秒余量：ffmpeg 每镜时长会向上取整，贴着 200.0 会变成 200.1。
        target_s = max(3.2, max_s - 1.0)
        if plan["shots"] and total > target_s:
            before = total
            scale = target_s / total
            for s in plan["shots"]:
                s["duration_s"] = round(max(
                    3.2, float(s["duration_s"]) * scale), 2)
                sid = s["shot_id"]
                if sid in per_shot:
                    per_shot[sid]["duration_s"] = s["duration_s"]
            total = sum(float(s.get("duration_s") or 0) for s in plan["shots"])
            if total > target_s:
                plan["shots"][-1]["duration_s"] = round(max(
                    3.2, float(plan["shots"][-1]["duration_s"])
                    - (total - target_s)), 2)
            timings["duration_trimmed_s"] = round(before - total, 2)
        timings["narrating"] = round(time.time() - t_stage, 2)
        book_store.update_job(job_id, stage="rendering", progress=0.35,
                              per_shot_status=per_shot, errors=errors,
                              timings=timings)

        # 4) 页视频（可降级为静态镜头，但逐镜记录）
        t_stage = time.time()
        page_videos: dict[str, str] = {}
        for page in pages:
            pid = page["page_id"]
            try:
                video = await _maybe_await(self.video_runner(pid))
                if video and Path(video).is_file():
                    page_videos[pid] = str(video)
                    per_page.setdefault(pid, {})["video"] = "ok"
                else:
                    per_page.setdefault(pid, {})["video"] = "static_fallback"
            except Exception as exc:                 # noqa: BLE001
                per_page.setdefault(pid, {})["video"] = "static_fallback"
                book_store.append_error(
                    {"errors": errors}, f"页视频失败 {pid}：{exc}")
        timings["rendering"] = round(time.time() - t_stage, 2)
        book_store.update_job(job_id, stage="assembling", progress=0.55,
                              per_page_status=per_page, errors=errors,
                              timings=timings)

        # 5) 合成 + 时轴
        t_stage = time.time()
        final = BOOK_VIDEO_DIR / book_id / revision / "book.mp4"
        images = {p["page_id"]: p["image_path"] for p in pages}
        assembled = await asyncio.to_thread(
            book_video.assemble, plan, images, page_videos,
            narration_paths, final, work)
        timeline_path = book_video.write_timeline(
            BOOK_VIDEO_DIR / book_id / revision / "timeline.json",
            {"revision": revision, "timeline": assembled["timeline"]})
        timings["assembling"] = round(time.time() - t_stage, 2)

        # 6) 动态索引
        t_stage = time.time()
        render_id = uuid.uuid4().hex[:12]
        asset = _file_sig(final)
        index = None
        index_error = ""
        try:
            index = await _maybe_await(self.index_builder(
                book_id=book_id, plan=plan, contents=contents,
                timeline=assembled["timeline"], render_id=render_id,
                asset_sha256=asset))
            # AI 页视频/移动目标：对最终帧抽检，修正框漂移。静态快速成片
            # 默认不跑，页坐标经 content_rect 已经准确。
            if BOOK_FRAME_DETECT or (page_videos and BOOK_AI_VIDEO):
                hits = await frame_targets.detect(
                    final, assembled["timeline"],
                    samples=BOOK_FRAME_SAMPLES)
                index = frame_targets.apply(index, hits)
            index_path = video_targets.save(
                index, BOOK_VIDEO_DIR / book_id / revision / "index.json")
        except Exception as exc:                     # noqa: BLE001
            index_error = str(exc)
            index_path = None
            book_store.append_error(
                {"errors": errors}, f"索引失败：{exc}")
        timings["indexing"] = round(time.time() - t_stage, 2)

        # 7) 机器检查 + 发布记录
        info = book_video.probe(final)
        check = book_video.validate_artifact(info, plan, per_shot=per_shot)
        coverage = plan.get("coverage") or {}
        interaction_ready = bool(index and index_path)
        ready = bool(check["ok"] and interaction_ready
                     and not coverage.get("missing"))
        video_id = f"vid_{book_id}_{revision}_{render_id}"
        record = {
            "video_id": video_id,
            "book_id": book_id,
            "revision": revision,
            "render_id": render_id,
            "language": manifest.get("source_language", "zh"),
            "asset_sha256": asset,
            "index_version": video_targets.INDEX_VERSION if index else "",
            "index_id": (index or {}).get("index_id", ""),
            "frame_detect": bool(index and index.get("frame_detect_version")),
            "index_path": str(index_path) if index_path else "",
            "timeline_path": str(timeline_path),
            "video_path": str(final),
            "video_url": f"/outputs/books/{book_id}/{revision}/book.mp4",
            "width": info.get("width"), "height": info.get("height"),
            "fps": info.get("fps"), "duration_s": info.get("duration_s"),
            "audio_streams": 1 if info.get("has_audio") else 0,
            "coverage": coverage,
            "per_shot": per_shot,
            "qa": check,
            "media_ready": bool(check["ok"]),
            "interaction_ready": interaction_ready,
            "mode": "quality" if (BOOK_AI_VIDEO or BOOK_VIDEO_MODE == "quality")
                    else "fast",
            "timings": timings,
            "audit": {
                "pipeline": "book_pipeline",
                "input_sha256": manifest.get("input_sha256", ""),
                "revision": revision,
                "render_id": render_id,
                "manual_edit": False,
                "automation": "one-pass code pipeline; ffmpeg concat only",
                "started": t_all,
                "finished": time.time(),
            },
            "created": time.time(),
        }
        pub_path = BOOK_VIDEO_DIR / book_id / revision / "published.json"
        book_store.write_json(pub_path, record)
        # `_SafeOutputs` 只公开带发布 sidecar 的 mp4：整书成片也必须走同一门禁。
        try:
            from backend import media_state
            media_state.mark_published(
                final, book_id, qa_sig=asset, audio_source="tts",
                revision=revision, render_id=render_id)
        except Exception as exc:                     # noqa: BLE001
            book_store.append_error(
                {"errors": errors}, f"成片发布记录失败：{exc}")
        if ready:
            book_store.set_current(book_id, record)
            # 旁路索引：发布成功后同步整书到 SQLite/FTS5；失败静默降级。
            try:
                from backend import book_db
                if book_db.available():
                    book_db.upsert_manifest(manifest)
                    if index:
                        book_db.upsert_index(
                            book_id, index, video_id=video_id,
                            render_id=render_id)
            except Exception as exc:                 # noqa: BLE001
                print(f"[book] 数据库索引跳过：{exc}")
        state = "ready" if ready else "incomplete"
        if not check["ok"]:
            state = "incomplete"
        timings["total"] = round(time.time() - t_all, 2)
        book_store.update_job(
            job_id, state=state,
            stage="ready" if ready else "incomplete",
            progress=1.0, per_shot_status=per_shot,
            per_page_status=per_page, errors=errors,
            video_id=video_id, revision=revision, render_id=render_id,
            duration_s=info.get("duration_s"),
            coverage=coverage, index_error=index_error,
            timings=timings,
            mode="quality" if (BOOK_AI_VIDEO or BOOK_VIDEO_MODE == "quality")
                 else "fast",
            finished=time.time())
        print(f"[Book] {book_id} {state}：{final} "
              f"{info.get('duration_s')}s index={interaction_ready} "
              f"problems={check['problems']}")
        return book_store.load_job(job_id) or {}


def start(book_id: str, manifest: dict, *, idempotency_key: str = "",
          force: bool = False, pipeline: BookPipeline | None = None) -> dict:
    p = pipeline or BookPipeline()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        return p.start(book_id, manifest, idempotency_key=idempotency_key,
                       force=force)
    # 同步 CLI/测试：没有事件循环时直接建 job 并跑完。
    existing = book_store.find_job_by_idempotency(idempotency_key)
    if existing and not force:
        return existing
    revision = revision_of(manifest)
    job = book_store.create_job(book_id, revision=revision,
                                idempotency_key=idempotency_key)
    return asyncio.run(p.run(job["job_id"], manifest))
