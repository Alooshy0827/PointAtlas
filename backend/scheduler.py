"""能力层编排。

书页：矫正 → 多 Agent 流水线（Vision/Text/Memory/Story/Safety/Continuity）→ TTS
视频：按需生成（本地 → 云，都失败只保留音频）→ 抽帧建时间轴索引
实时：语音问答（ASR → 页面/视频/历史检索 → LLM → TTS）/ 指物识别

注意：
  - 同步的模型调用（ASR/TTS/视频生成）一律 asyncio.to_thread，避免堵住
    FastAPI 事件循环；
  - 视频统一走 video_router，本地 ComfyUI 扛不住时自动降级；
  - 页面身份用内容 dHash，不用文件字节 MD5；
  - TTS/ASR 走 backend.resource 的 GPU 租约：视频生成期间最多等
    RESOURCE_INTERACTIVE_WAIT_S 秒，等不到就降级成「只有文字没有配音」。
"""
import asyncio
import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from backend import resource
from backend.commit import commit_lock, page_key
from backend.config import OUTPUT_DIR, CHILD_AGE, TOUCH_LOCAL_VLM
from backend.agents import (book_region, vlm_story, retrieval, content_safety,
                            char_safety, book_kb, knowledge_kb, book_memory,
                            orchestrator, dialogue, video_index, page_motion,
                            page_text_clean, video_qa, video_prefetch)

# 所有页面产物都带 AI 标注，避免被误认为出版社原文/人工绘制
AI_NOTICE = "本页文字、配音与动画由 AI 生成，仅供亲子阅读辅助"

# 自我介绍/身份类问题：不带上一本书的问答历史，避免“你叫什么”答出上次绘本。
_IDENTITY_QUESTION = re.compile(
    r"你叫什么|你叫啥|你是谁|你的名字|你几岁|你多大|你住在哪|"
    r"你喜欢什么|你爱吃什么|你是什么|介绍一下你自己")

# 同页视频生成互斥：避免并发请求对同一 page_id 各生成一遍、互相覆盖 OutputDir 下
# 的 {page_id}_video.mp4（ComfyUI 生成约 47s，期间若再来一个同页请求会双开）。
# 同一页最多试几次。扩散生成的随机性不小：同一张图、同一组参数，换 seed 可能
# 从"合格"变"角色重画"（实测同一页 drift 8.4 与 24.0 都出现过）。给 3 次机会；
# 每次 200 s，全试完仍不合格就当这页确实做不了，转轻动效。
_VIDEO_MAX_ATTEMPTS = int(os.getenv("VIDEO_MAX_ATTEMPTS", "3"))

# 试镜筛选（seed_bank.py 配套）：全量出片前先用短样（17 帧 ≈ 1/4 耗时）按候选
# seed 顺序试拍，质量门禁通过才全量渲染；全部不合格时取 drift 最低者继续全量
# （试镜是启发式筛选，不做硬否决，最终把关仍是全量 QA）。VIDEO_SCREENING=0 回滚。
# 开关按调用时读取（与 resource.autostart_enabled 同口径），便于热改与单测隔离。
def _screening_on() -> bool:
    return os.getenv("VIDEO_SCREENING", "1").strip().lower() not in (
        "0", "false", "off", "no")


_VIDEO_SCREEN_FRAMES = int(os.getenv("VIDEO_SCREEN_FRAMES", "17"))
# 二段试镜（2026-11-14 tools/screening_validation 离线验证，5 段真实出片）：
# 17 帧只做"灾难性拒"（drift>28 硬线），不做合格判定——17 帧全量判定一致率
# 仅 4/5，唯一分歧正是"前 17 帧正常、后段角色重画"的假合格（p008：
# 17f drift 5.26 → 全量 35.65）。33 帧判定与全量 5/5 一致，作为确认段。
_VIDEO_SCREEN_CONFIRM_FRAMES = int(os.getenv("VIDEO_SCREEN_CONFIRM_FRAMES", "33"))
_VIDEO_SCREEN_ATTEMPTS = int(os.getenv("VIDEO_SCREEN_ATTEMPTS", "3"))

# 缓存页缺配音的恢复（R05）：TTS 失败后指数退避，避免轮询/连点把一次
# 临时故障放大成合成风暴。15s 起、最长 300s；成功或故事版本变化即清零。
_AUDIO_RETRY_BASE_S = float(os.getenv("AUDIO_RETRY_BASE_S", "15"))
_AUDIO_RETRY_MAX_S = float(os.getenv("AUDIO_RETRY_MAX_S", "300"))

# 文字提问长度上限：孩子一句话的合理尺度，也挡住误粘贴的长文本。
# /api/qa 的令牌文本路径与 /api/page/{id}/ask 共用同一口径。
_QA_TEXT_MAX = int(os.getenv("QA_TEXT_MAX_CHARS", "40"))
# 页级澄清候选记忆：只在进程内，30 分钟不用即丢弃，最多存 256 个会话×页。
_INTERACTION_MEMORY_TTL_S = 1800.0
_INTERACTION_MEMORY_MAX = 256

# 页面视频流水线已拆到 backend/scheduler_video.py（2026-11-14）。
# 这里做门面再导出：既有代码/测试对 scheduler._find_video、
# scheduler._video_playable（video_prefetch 在用）、scheduler._image_short_long、
# scheduler._PAGE_VIDEO_INFLIGHT 等名字的引用与 patch 路径不变。
from backend.scheduler_video import (  # noqa: E402,F401
    SchedulerVideoMixin,
    _find_video, _image_short_long, _video_degraded, _video_playable,
    _PAGE_VIDEO_INFLIGHT, _I2V_MIN_SHORT_SIDE,
)


from backend.agents.retrieval import ContentCache, PageContent, page_id_from_image

cache = ContentCache()

# 分段合成只在"收尾段"里并发，用一把进程内的闸把同一时刻的合成调用串起来：
# sherpa-onnx 的合成接口不保证同一模型实例可并发调用，两条回答同时合成有
# 崩溃风险。代价是插话时新回答最多等一段（约 0.5 s），换来的是不崩。
_SEG_TTS_LOCK = threading.Lock()


def _write_image(image, path: Path):
    import cv2
    ok, buf = cv2.imencode(path.suffix or ".jpg", image)
    if not ok:
        raise RuntimeError(f"图片编码失败：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    buf.tofile(str(path))


def _text_char_at(content, x: float, y: float) -> tuple[str, int, str, str] | None:
    """触点落在哪一行文字、哪一个字上，返回 (行文本, 字序, 字, 拼音)。

    孩子指书页里的字时，可能只是想知道这个字怎么读。OCR 行框是归一化
    bbox，按触点在行宽中的比例取字；取不到汉字拼音就只返回行文本。
    """
    best = None
    for span in (getattr(content, "text_spans", None) or []):
        bbox = span.get("bbox") or []
        if len(bbox) != 4:
            continue
        bx, by, bw, bh = (float(v) for v in bbox)
        if bw <= 0 or bh <= 0:
            continue
        # 放宽 1%：孩子指字常落在字框边缘
        if not (bx - 0.01 <= x <= bx + bw + 0.01
                and by - 0.01 <= y <= by + bh + 0.01):
            continue
        area = bw * bh
        if best is None or area < best[0]:
            best = (area, span)
    if best is None:
        return None
    span = best[1]
    line = str(span.get("text") or "")
    bx, _by, bw, _bh = (float(v) for v in span["bbox"])
    if not line or bw <= 0:
        return None
    idx = int((x - bx) / bw * len(line))
    idx = min(max(idx, 0), len(line) - 1)
    ch = line[idx]
    py = ""
    try:
        from backend.agents import pinyin_label
        toks = pinyin_label.tokens(ch)
        if toks:
            py = str(toks[0].get("pinyin") or "")
    except Exception:
        py = ""
    return line, idx, ch, py


class Scheduler(SchedulerVideoMixin):
    def __init__(self):
        self.tasks: dict[str, asyncio.Task] = {}
        # 音频恢复状态（R05）：page_id → 当前故事版本 / 连续失败次数 / 冷却截止。
        # 只保护本 Scheduler 实例；HTTP 多 worker、direct 进程各有一份，
        # 不构成跨进程去重，目标部署需要跨进程时由上层单写者保证。
        self._audio_versions: dict[str, str] = {}
        self._audio_failures: dict[str, int] = {}
        self._audio_retry_at: dict[str, float] = {}
        self._audio_lock = threading.Lock()
        # C08：/api/asr 的识别文本绑定令牌，问答入口复用同一次 ASR，避免
        # 同一录音识别两次；外部任意 transcript 不能绕过识别直接注入。
        self._asr_tokens: dict[str, tuple[str, float]] = {}
        # 常用播放控制短句的 TTS 缓存：官方 2 秒口径下，英文 TTS 一次
        # 合成就要 1–2 s；这些固定话术在 warmup 时先合成好。
        self._say_cache: dict[tuple[str, str, float], str] = {}
        # 角色回答的 TTS 缓存：同一角色被反复指到/问到同一句的概率很高
        #（"你在干嘛呀"），命中即 0 ms 出声。键=(文本, 音色, 语言)，
        # 有界 FIFO 防止整场演示无限增长。
        self._answer_cache: dict[tuple[str, str, str], str] = {}
        self._answer_cache_order: list[tuple[str, str, str]] = []
        self._answer_cache_max = 64
        # 页级问答答案缓存：孩子反复问同一句时跳过整个 LLM（本地 7B ≈2.3 s）。
        # 键含 (页, 角色, 问题, 语言)，不会跨页/跨角色串内容；有界 FIFO。
        self._qa_cache: dict[tuple, str] = {}
        self._qa_cache_order: list[tuple] = []
        self._qa_cache_max = 128
        # 回答分段合成（首句先出声）：首段同步合成完成后立即返回，剩余段由
        # 后台任务继续合成到**预先确定好的路径**，投影端按顺序续播即可。
        # _qa_gen 是"轮次令牌"：新一次分段合成会让上一轮的收尾任务作废，
        # 避免孩子插话后两条回答的声音抢同一个 TTS 模型。
        self._seg_map: dict[str, list[str]] = {}
        self._seg_map_order: list[str] = []
        self._seg_map_max = 32
        self._seg_tasks: set = set()
        self._qa_gen = 0
        # 页级澄清的候选（“你是指 A 还是 B”）挂在 (session_id, page_id) 上：
        # 页级问答没有 dialogue 轮次可复用，只能单独存一份进程内记忆。
        self._interaction_memory: dict[tuple[str, str],
                                       tuple[dict, float]] = {}
        self._interaction_lock = threading.Lock()

    @staticmethod
    def _note_vocab(content) -> None:
        """页就绪：把本页文字里的字登记进词汇账本（只记"见过"，不推进调度）。

        只在**新建页**时调用；缓存命中不重复写盘（同一页的字早已登记过）。
        """
        try:
            from backend.agents import vocab_ledger
            text = str(getattr(content, "story", "")
                       or getattr(content, "text", "") or "")
            vocab_ledger.note_text(
                text,
                page_id=str(getattr(content, "page_id", "") or ""),
                book_id=str(getattr(content, "book_id", "") or ""))
        except Exception as exc:                # noqa: BLE001
            print(f"[vocab] 登记失败：{exc}")

    @staticmethod
    def _weak_chars(content) -> list[str]:
        """本页里"还没掌握"的字（最多 5 个），给投影端做轻提示。

        账本里没见过的字不算——第一次见就当生字会提示到处都是。
        """
        try:
            from backend.agents import vocab_ledger
            text = str(getattr(content, "story", "")
                       or getattr(content, "text", "") or "")
            return vocab_ledger.weak_in(text)
        except Exception:                       # noqa: BLE001
            return []

    @staticmethod
    def _annotation_of(page_id: str) -> dict | None:
        """这一页的家长语音批注（取最新一条）。没有就返回 None。

        只回 url 不回本机绝对路径：投影端走 /api/annotation_audio 下载，
        与故事音频同一条路，HTTP 模式和同机模式行为一致。
        """
        try:
            from backend.agents import annotations
            item = annotations.primary(page_id)
        except Exception:                       # noqa: BLE001
            return None
        if not item:
            return None
        return {
            "id": item.get("id"),
            "duration_s": item.get("duration_s"),
            "title": item.get("title") or "家长的话",
            "url": f"/api/annotation_audio/{page_id}/{item.get('id')}",
        }

    @staticmethod
    def _ensure_crowd(content) -> None:
        """给页档案补齐 CROWD 五问（老缓存没有这个字段，读到时补算）。

        纯规则、微秒级，不调模型。重复调用无副作用（已有就跳过）。
        """
        if content is None:
            return
        if not getattr(content, "crowd", None):
            try:
                from backend.agents import co_read
                content.crowd = co_read.crowd_list(content)
            except Exception:                   # noqa: BLE001
                pass
        # 固定话术暖存预热（CROWD 五问 + 拟声词播报句）：缓存命中同样要暖，
        # 孩子拿到页的路径多数命中缓存。暖存休眠时是零成本 no-op。
        try:
            from backend.agents import tts_warm
            tts_warm.warm_page(content)
        except Exception as exc:                # noqa: BLE001
            print(f"[warm] 页话术预热跳过：{exc}")

    async def read_aloud_check(self, page_id: str, target_text: str,
                               audio_path: str | Path | None = None,
                               heard: str = "",
                               language: str = "",
                               voice: str = "") -> dict:
        """跟读检测：ASR → 字级对齐 → 一句鼓励。

        复用常驻 CPU ASR，零新模型、零联网。判定只报"漏读"不报"读错"——
        同音误识会冤枉孩子（见 read_aloud 模块文档）。
        返回里**不回传识别原文**，只回长度与统计，避免儿童语音原文外泄。
        """
        from backend.agents import read_aloud, speech

        target = str(target_text or "").strip()
        if not target:
            return {"ok": False, "error": "缺少要读的句子"}
        heard_text = str(heard or "").strip()
        if not heard_text and audio_path:
            try:
                if language:
                    heard_text, _engine = await asyncio.to_thread(
                        speech.transcribe_text, audio_path, None, language)
                else:
                    heard_text, _engine = await asyncio.to_thread(
                        speech.transcribe_text, audio_path)
            except Exception as exc:            # noqa: BLE001
                print(f"[ReadAloud] ASR 失败：{type(exc).__name__}: {str(exc)[:60]}")
                return {"ok": False, "error": "没听清，再说一遍好吗？"}
        result = read_aloud.compare(target, heard_text)
        hint = read_aloud.hint_for(result, index=len(target))
        # 跟读结果落账：漏掉的字记"卡壳"，整句读顺的记"通过"。
        # 这是词汇账本唯一的"掌握度"来源——比"指过几次"可靠得多。
        try:
            from backend.agents import vocab_ledger
            from backend.config import CHILD_AGE as _age
            from backend.agents import reading_plan as _plan
            _th = _plan.read_thresholds(_age)
            vocab_ledger.note_read(
                target, result.get("missing") or [],
                passed=read_aloud.is_pass(result, thresholds=_th),
                page_id=page_id)
        except Exception as exc:                # noqa: BLE001
            print(f"[vocab] 跟读登记失败：{exc}")
        if voice:
            audio_out, t_tts = await self._speak_answer(hint, voice=voice)
        else:
            audio_out, t_tts = await self._speak_answer(hint)
        print(f"[ReadAloud] 完整度 {result['ratio']:.2f}（{result['level']}）"
              f" 漏 {len(result['missing'])} 字")
        return {
            "ok": True,
            "target_len": result["target_len"],
            "heard_len": len(heard_text),
            "ratio": result["ratio"],
            "level": result["level"],
            "missing": result["missing"],
            "passed": read_aloud.is_pass(result),
            # 分级反馈：投影端据此决定光效档位与话术（不含分数）
            "tone": read_aloud.tone(result),
            "hint": hint,
            "audio_path": audio_out,
            "timing": {"tts": t_tts},
        }

    async def process_page(self, image_path: str | Path,
                           page_id: str | None = None,
                           book_id: str = "",
                           session_id: str = "default") -> dict:
        """处理单页绘本（翻页自动触发）。

        多 Agent 链路：Vision → Text(OCR) → Memory → Story → Safety → Continuity。
        共享 BookMemory，第 2 页起会带着本书前文写，而不是每页各写各的。
        """
        image_path = Path(image_path)
        page_id = page_id or page_id_from_image(image_path)

        # 命中缓存则直接返回；但仍要把阅读位置挪到这一页，
        # 否则翻回旧页再往后翻时，前文会接错。
        cached = cache.get(page_id)
        if cached and cached.story:
            self._ensure_crowd(cached)
            # R05：缓存页缺配音时补一次 TTS（不重跑视觉/故事），同页去重。
            audio = self._ensure_page_audio(cached)
            # R04：缓存返回也必须走统一媒体状态；未质检/未发布的旧文件
            # 不能因为“文件存在”就报 video_path。
            from backend import media_state
            snap = media_state.video_state(page_id)
            video = Path(snap["path"]) if snap["state"] == "ready" else None
            safety = getattr(cached, "safety", {}) or {}
            # 缓存命中同样要回答"刚才读到哪"：翻回旧页时，上一页是本次阅读
            # 会话的前一页，而不是当初首次读到这一页时的前一页。
            prev_id = (book_memory.session_prev(cached.book_id)
                       if getattr(cached, "book_id", "") else "")
            if getattr(cached, "book_id", ""):
                book_memory.touch(cached.book_id, page_id)
            else:
                # 旧缓存没有 book_id：补录一次，避免升级后前几页接不上
                mem = book_memory.resolve(cached.text or "", page_id)
                entry = book_memory.remember(
                    mem, page_id, text=cached.text, story=cached.story,
                    characters=cached.characters)
                cached.book_id = mem.book_id
                cached.book_title = mem.title
                cached.page_index = int(entry.get("index") or 0)
                cached.summary = str(entry.get("summary") or "")
                cache.put(cached)
            return {
                "page_id": page_id,
                "content": cached,
                "audio_path": audio["audio_path"],
                "audio_pending": audio["audio_pending"],
                "audio_error": audio["audio_error"],
                "video_path": str(video) if video else None,
                "cached": True,
                "degraded": False,
                "blocked": bool(safety.get("book", {}).get("safe") is False),
                "safety": safety,
                "book_id": getattr(cached, "book_id", ""),
                "page_index": getattr(cached, "page_index", 0),
                "prev_page_id": prev_id,
                # 缓存命中同样要带批注：家长是先录批注、后翻页的，
                # 那次翻页多半就是命中缓存
                "annotation": self._annotation_of(page_id),
                # 本页"还没掌握"的字（投影端在指读高亮时轻提示一次）
                "weak_chars": self._weak_chars(cached),
                "ai_notice": AI_NOTICE,
            }

        # 1. 书页矫正（同步 OpenCV，放线程里）
        t0 = time.time()
        corrected = await asyncio.to_thread(
            lambda: book_region.detect_book_page(
                _read_image(image_path)))
        corrected_path = OUTPUT_DIR / f"{page_id}_corrected.jpg"
        _write_image(corrected, corrected_path)
        t_correct = time.time() - t0

        # 2. 多 Agent 协同（共享 BookMemory；trace 随响应返回）
        result = await orchestrator.PagePipeline().run(
            str(corrected_path), page_id, book_id=book_id)

        content = PageContent(
            page_id=page_id,
            text=result.text,
            scene=result.scene,
            characters=result.characters,
            objects=result.objects,
            action=result.action,
            emotion=result.emotion,
            story=result.story,
            parent_tip=result.parent_tip,
            open_question=result.open_question,
            timestamp=time.time(),
            image_path=str(image_path),   # 保留原始上传图，regen 可重跑
            safety=result.safety,
            book_id=result.book_id,
            book_title=result.book_title,
            page_index=result.page_index,
            prev_page_id=result.prev_page_id,
            summary=result.summary,
            content_revision=uuid.uuid4().hex[:16],
            source_text_full=result.source_text_full or result.text,
            text_spans=list(result.text_spans or []),
        )
        # 对话式阅读的五问：规则预生成（微秒级），随页档案一起返回。
        # 投影端讲述结束后按轮次取一句，不需要再发一次请求。
        self._ensure_crowd(content)
        # 词汇账本：本页文字里的字登记一次（生字本 / 生字复现 / 间隔复习共用）
        self._note_vocab(content)
        # 降级结果（VisionAgent 没看清：objects/正文为空）不入缓存，否则下次
        # 翻到同一页直接命中空档案，指物没有锚点、永远修不回来；留待 VLM 恢复后重跑。
        # 被安全拦截的页是稳定结论，照常缓存，避免每次重复审查。
        if not result.degraded:
            # B01：写缓存与视频发布/补检共用同一把按页锁，保证版本检查与
            # 写入之间不会被新版本插队。
            with commit_lock(page_key(page_id)):
                cache.put(content)

        # 2.5 多模态对话历史：页图 + 这一页的故事（页面轮，不参与 LLM 指代）
        page_image = dialogue.copy_media(
            content.image_path, session_id, f"page_{page_id}")
        dialogue.append(
            session_id, kind="page", page_id=page_id, query="",
            answer=result.story, page_image=page_image,
            book_id=content.book_id, page_index=content.page_index,
            parent_tip=result.parent_tip,
            blocked=result.blocked)

        # 3. TTS 后台生成；视频改为按需触发（/api/page/{id}/video），
        #    不再每页都占一分钟显卡。与缓存命中复用同一 ensure：
        #    同页同故事只保留一个任务，失败有冷却，regen 后旧任务不能发布。
        audio = self._ensure_page_audio(content)

        by_agent: dict[str, float] = {}
        for step in result.steps:
            by_agent[step.agent] = by_agent.get(step.agent, 0.0) + step.ms
        t_vlm = by_agent.get("VisionAgent", 0.0) / 1000.0
        t_story = sum(by_agent.get(a, 0.0) for a in
                      ("StoryAgent", "SafetyAgent", "ContinuityAgent")) / 1000.0

        # 后台预取：识别完就把本页动画排进队列，并提前排一页。
        # 单页生成 4~7 分钟，而孩子一页只停 20~60 秒——只有"提前算"才能让
        # 翻页时不转圈。submit 只入队不阻塞；prefetch_after 要扫缓存目录，
        # 丢到线程里做，别拖慢识别返回。
        if video_prefetch.enabled():
            try:
                video_prefetch.submit(page_id, video_prefetch.PRIORITY_BEHIND)
                # create_task 的异常不会自动冒泡（只会打 "Task exception was never
                # retrieved"），必须挂 done 回调，否则预取静默失败没人知道。
                pf = asyncio.create_task(
                    asyncio.to_thread(video_prefetch.prefetch_after, page_id))

                def _pf_done(t, pid=page_id):
                    if not t.cancelled() and t.exception():
                        print(f"[prefetch] 预取排队异常（{pid}）：{t.exception()}")

                pf.add_done_callback(_pf_done)
            except Exception as exc:                     # noqa: BLE001
                print(f"[prefetch] 排队失败（不影响识别）：{exc}")

        return {
            "page_id": page_id,
            "content": content,
            "audio_path": audio["audio_path"],
            "audio_pending": audio["audio_pending"],
            "audio_error": audio["audio_error"],
            "video_path": None,
            "cached": False,
            "degraded": result.degraded,
            "blocked": result.blocked,
            "safety": result.safety,
            "book_id": result.book_id,
            "book_title": result.book_title,
            "page_index": result.page_index,
            "prev_page_id": result.prev_page_id,
            "book_context": result.book_context,
            "continuity": result.continuity,
            "pipeline": result.trace(),
            "timing": {"correct": t_correct, "vlm": t_vlm, "story": t_story},
            # 家长语音批注：投影端在讲述前先播这一条（没有就是 None）
            "annotation": self._annotation_of(page_id),
            # 本页"还没掌握"的字（投影端在指读高亮时轻提示一次）
            "weak_chars": self._weak_chars(content),
            "ai_notice": AI_NOTICE,
        }

    @staticmethod
    def _audio_version(story: str) -> str:
        """故事内容版本：同故事复用配音，regen 改故事后旧配音自动失效。"""
        return hashlib.sha1((story or "").strip().encode("utf-8")).hexdigest()[:16]

    def _audio_meta_path(self, page_id: str) -> Path:
        return OUTPUT_DIR / f"{page_id}.wav.meta.json"

    def _audio_meta(self, page_id: str) -> dict:
        p = self._audio_meta_path(page_id)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _audio_ready(self, page_id: str, version: str) -> bool:
        """已有配音是否就是这个故事版本的完整 WAV。"""
        wav = OUTPUT_DIR / f"{page_id}.wav"
        try:
            if not wav.is_file() or wav.stat().st_size <= 44:  # 空/只有 WAV 头
                return False
        except OSError:
            return False
        saved = str(self._audio_meta(page_id).get("version") or "")
        # 没有 sidecar 的旧 WAV 按既有行为视为可用（旧数据不迁移）；
        # 有版本且与当前故事不一致，说明是 regen 前的旧配音，不能复用。
        return not saved or saved == version

    def _audio_task(self, page_id: str):
        task = self.tasks.get(f"audio:{page_id}")
        return task if task is not None and not task.done() else None

    def _invalidate_audio(self, page_id: str):
        """让在途与旧版配音失效（regen 用）；不取消线程，只让发布被拒。"""
        with self._audio_lock:
            self._audio_versions[page_id] = f"void:{uuid.uuid4().hex}"
            self._audio_failures.pop(page_id, None)
            self._audio_retry_at.pop(page_id, None)

    def _audio_finished(self, page_id: str, version: str, result: dict):
        """TTS 任务收尾：成功清冷却；失败按指数退避设置下一次允许重试时间。"""
        with self._audio_lock:
            if self._audio_versions.get(page_id) != version:
                return  # 旧版本的完成不影响当前页的恢复判定
            if result.get("ok"):
                self._audio_failures.pop(page_id, None)
                self._audio_retry_at.pop(page_id, None)
                return
            n = self._audio_failures.get(page_id, 0) + 1
            self._audio_failures[page_id] = n
            delay = min(_AUDIO_RETRY_MAX_S,
                        _AUDIO_RETRY_BASE_S * (2 ** min(n - 1, 8)))
            self._audio_retry_at[page_id] = time.monotonic() + delay

    def _ensure_page_audio(self, content) -> dict:
        """确保该页有一份与当前故事一致的 WAV；缺失时提交有界恢复任务。

        首次生成与缓存命中共用这一个入口：只补 TTS，不重跑视觉/故事/安全。
        同页同故事版本只允许一个任务；跨版本（regen）不取消旧线程，而是
        让旧任务在发布前因版本不符自行放弃。去重范围仅本实例 self.tasks。
        """
        page_id = str(getattr(content, "page_id", "") or "")
        story = str(getattr(content, "story", "") or "")
        if not page_id or not story.strip():
            return {"audio_path": None, "audio_pending": False,
                    "audio_error": None}
        version = self._audio_version(story)
        wav = OUTPUT_DIR / f"{page_id}.wav"
        if self._audio_ready(page_id, version):
            return {"audio_path": str(wav), "audio_pending": False,
                    "audio_error": None}

        key = f"audio:{page_id}"
        now = time.monotonic()
        with self._audio_lock:
            # F14：故事版本变了，旧的失败冷却不再适用于新故事。
            # 先比较版本再判断 retry_at，避免 B 继承 A 的最长 300 s 冷却。
            if self._audio_versions.get(page_id) != version:
                self._audio_failures.pop(page_id, None)
                self._audio_retry_at.pop(page_id, None)
            # 已有同版本任务就直接复用；不同版本说明故事已变，继续提交新任务。
            if (self._audio_task(page_id) is not None
                    and self._audio_versions.get(page_id) == version):
                return {"audio_path": None, "audio_pending": True,
                        "audio_error": None}
            retry_at = float(self._audio_retry_at.get(page_id, 0.0) or 0.0)
            if now < retry_at:
                return {"audio_path": None, "audio_pending": False,
                        "audio_error": "tts_cooldown",
                        "audio_retry_in": round(retry_at - now, 1)}
            if wav.exists():
                # 版本不符的旧配音立即撤下，别让新故事配着旧旁白播。
                wav.unlink(missing_ok=True)
                self._audio_meta_path(page_id).unlink(missing_ok=True)
            self._audio_versions[page_id] = version
            task = asyncio.create_task(
                self._gen_audio(story, wav, page_id=page_id, version=version))
            self.tasks[key] = task

        def _done(t, k=key, pid=page_id, ver=version):
            # 只有条目仍是自己时才移除：regen 可能已把这里换成新任务。
            if self.tasks.get(k) is t:
                self.tasks.pop(k, None)
            if t.cancelled():
                return
            exc = t.exception()
            result = ({"ok": False, "error": str(exc)} if exc
                      else (t.result() or {}))
            self._audio_finished(pid, ver, result)

        task.add_done_callback(_done)
        return {"audio_path": None, "audio_pending": True, "audio_error": None}

    def _write_audio_meta(self, page_id: str, version: str):
        p = self._audio_meta_path(page_id)
        tmp = p.with_name(f".{p.name}.{uuid.uuid4().hex[:6]}.tmp")
        try:
            tmp.write_text(json.dumps(
                {"page_id": page_id, "version": version,
                 "created": time.time()}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        except OSError as exc:
            print(f"[TTS] 配音版本记录写入失败：{exc}")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    async def _gen_audio(self, text: str, audio_path: Path,
                         page_id: str = "", version: str = "") -> dict:
        """后台生成 TTS；返回 {ok, path/error} 供调度层设置冷却。

        先写任务私有文件，确认仍是当前故事版本后再原子发布。这样即便
        asyncio 取消不了已在跑的合成线程，它晚完成也不会覆盖新故事配音。
        """
        from backend.agents import speech
        audio_path = Path(audio_path)
        token = version or uuid.uuid4().hex[:8]
        private = audio_path.with_name(
            f".{audio_path.stem}.{token}.{uuid.uuid4().hex[:6]}.tmp.wav")
        try:
            _, engine = await asyncio.to_thread(
                speech.speak_to_file, text, private)
            if page_id:
                with self._audio_lock:
                    if self._audio_versions.get(page_id) != token:
                        return {"ok": False, "error": "stale", "path": None}
                    os.replace(private, audio_path)
                    self._write_audio_meta(page_id, token)
            else:
                os.replace(private, audio_path)
            print(f"[TTS] 配音完成（{engine}）")
            return {"ok": True, "path": str(audio_path), "engine": engine}
        except Exception as e:
            print(f"[TTS] 配音失败: {e}")
            return {"ok": False, "error": str(e)}
        finally:
            try:
                Path(private).unlink(missing_ok=True)
            except OSError:
                pass

    async def regen(self, page_id: str) -> dict:
        """清缓存重跑 VLM/故事/TTS（/api/regen）。"""
        content = cache.get(page_id)
        if content is None or not content.image_path:
            raise FileNotFoundError(f"没有 {page_id} 的原始页图，无法重跑")
        source = Path(content.image_path)
        if not source.exists():
            raise FileNotFoundError(f"原始页图已丢失：{source}")

        # B01：regen 与视频发布/补检共用同一把按页锁；删除旧凭证、重置预算、
        # 写新缓存都在同一个提交边界内完成，旧任务不能在中途插队。
        with commit_lock(page_key(page_id)):
            cache.delete(page_id)
            # 旧配音也要清：留着旧 {page_id}.wav 会让新故事配上一段旧音频。
            # 先作废版本号，让取消不掉的旧合成线程晚完成时发布被拒（R05）。
            self._invalidate_audio(page_id)
            for suffix in ("", ".wav", ".wav.meta.json", "_video.mp4",
                           "_minimax.mp4", "_wan.mp4", "_cloud.mp4",
                           "_motion_qa.json"):
                (OUTPUT_DIR / f"{page_id}{suffix}").unlink(missing_ok=True)
            # 旧发布记录/补检结论必须一并失效，否则新视频会被旧凭证“背书”（F05）。
            for side in OUTPUT_DIR.glob(f"{page_id}*.published.json"):
                side.unlink(missing_ok=True)
            # 显式 regen = 新内容：重置该页视频预算，并清掉队列里的旧终态。
            from backend import media_state
            media_state.reset_video_attempts(page_id)
            try:
                from backend.agents import video_prefetch
                video_prefetch.forget(page_id)
            except Exception as exc:                 # noqa: BLE001
                print(f"[regen] 清理视频队列状态失败（不阻断）：{exc}")
            for frame in OUTPUT_DIR.glob(f"{page_id}_vf_*.jpg"):
                frame.unlink(missing_ok=True)
        return await self.process_page(source, page_id=page_id)

    def _page_memory(self, session_id: str, page_id: str) -> dict:
        """取（或新建）页级交互记忆，用来保存上一轮澄清的候选。

        interaction.respond 的“第一个/第二个”解析依赖 pending_choices；
        整书路径由 main.py 的记忆提供，页级没有，就在这里按会话+页面存。
        返回的是共享引用：respond 会原地 pop pending_choices。
        """
        key = (str(session_id or "default"), str(page_id or ""))
        now = time.time()
        with self._interaction_lock:
            for k in [k for k, v in self._interaction_memory.items()
                      if now - v[1] > _INTERACTION_MEMORY_TTL_S]:
                self._interaction_memory.pop(k, None)
            item = self._interaction_memory.get(key)
            if item is None:
                if len(self._interaction_memory) >= _INTERACTION_MEMORY_MAX:
                    oldest = min(self._interaction_memory,
                                 key=lambda k: self._interaction_memory[k][1])
                    self._interaction_memory.pop(oldest, None)
                item = ({}, now)
            else:
                item = (item[0], now)
            self._interaction_memory[key] = item
            return item[0]

    async def _attach_video_actions(self, res: dict, page_id: str, query: str,
                                    frame_time_ms: int | None,
                                    language: str = "",
                                    session_id: str = "default") -> dict:
        from backend import interaction
        index = self._page_video_index(page_id)
        if index is None:
            return res
        act = interaction.respond(index, query, frame_time_ms=frame_time_ms,
                                  language=language or None,
                                  video_record={"render_id": index.get(
                                      "render_id", "")},
                                  memory=self._page_memory(session_id, page_id))
        if not act.get("actions") and not act.get("clarify"):
            return res
        res["actions"] = act.get("actions") or []
        res["evidence"] = act.get("evidence") or []
        res["render_id"] = index.get("render_id", "")
        res["action_transaction_id"] = act.get("action_transaction_id")
        res["resume_policy"] = act.get("resume_policy", "")
        if act.get("clarify"):
            res["clarify"] = act["clarify"]
        # 确定性回答（“好，放慢一点。”）必须和动作同一口径：文字与配音
        # 都换成后端口径，否则页级会出现“动作执行了、回答却在说别的”。
        if act.get("answer") and not act.get("needs_llm"):
            res["answer"] = act["answer"]
            res["answer_language"] = (act.get("answer_language")
                                      or res.get("answer_language") or language)
            res["source"] = "interaction"
            old_audio = str(res.get("audio_path") or "")
            try:
                audio = await self.say(res["answer"],
                                       language=res["answer_language"])
                res["audio_path"] = str(audio)
                res["url"] = f"/outputs/{Path(audio).name}"
                self._drop_replaced_audio(old_audio, str(audio))
            except Exception as exc:                 # noqa: BLE001
                print(f"[QA] 动作回答配音失败（保留原音频）：{exc}")
        return res

    def _drop_replaced_audio(self, old: str, new: str) -> None:
        """删掉被新回答替换的旧 TTS，避免 outputs 里越积越多。

        只动本目录下 qa_/say_ 前缀的产物；同时清掉缓存里指向它的条目，
        否则 say() 会命中一个已删除的文件（它会 is_file 兜底，但缓存会脏）。
        """
        old = str(old or "")
        if not old or old == str(new or ""):
            return
        try:
            op = Path(old).resolve()
            if op.parent != Path(OUTPUT_DIR).resolve():
                return
            if not op.name.startswith(("qa_", "say_")):
                return
            with self._audio_lock:
                cache = getattr(self, "_say_cache", None)
                if isinstance(cache, dict):
                    self._say_cache = {
                        k: v for k, v in cache.items()
                        if str(Path(v).resolve()) != str(op)}
            op.unlink(missing_ok=True)
        except OSError:
            pass

    async def voice_qa(self, audio_path: str | Path, page_id: str,
                       session_id: str = "default",
                       language: str = "",
                       frame_time_ms: int | None = None,
                       character: str = "",
                       voice: str = "") -> dict:
        """语音问答入口：带多轮历史，结束后把这一轮写进会话记录。"""
        # 把当前保留范围内的历史整体交给 history_text：它从新到旧逐轮做
        # 类型/标记/完整正文安全复核，凑满 3 轮有效上下文才停（F12）。
        history = dialogue.history_text(
            dialogue.recent_qa(session_id, dialogue.MAX_TURNS), max_turns=3)
        res = await self._voice_qa(audio_path, page_id, history=history,
                                   language=language,
                                   character_hint=character, voice=voice)
        from backend import telemetry
        telemetry.record(session_id, "qa_timing", trace_id=res.get("trace_id"),
                         page_id=page_id, language=language,
                         timing=res.get("timing") or {},
                         blocked=bool(res.get("blocked")),
                         source=res.get("source") or "")
        res = await self._attach_video_actions(
            res, page_id, str(res.get("query") or ""), frame_time_ms,
            language, session_id=session_id)
        if res.get("query"):
            content = cache.get(page_id)
            user_audio = dialogue.copy_media(audio_path, session_id, "ask")
            page_image = dialogue.copy_media(
                content.image_path if content else None,
                session_id, f"page_{page_id}")
            video = _find_video(page_id)
            blocked = bool(res.get("blocked"))
            turn = dialogue.append(
                session_id, kind="qa", page_id=page_id,
                query=res.get("query", ""), answer=res.get("answer", ""),
                user_audio=user_audio, answer_audio=res.get("audio_path"),
                page_image=page_image,
                video_path=str(video) if video else "",
                blocked=blocked, history_eligible=not blocked,
                source=res.get("source") or ("blocked" if blocked else "llm"))
            res["session_id"] = session_id
            res["turn_id"] = turn["turn_id"]
        return res

    async def companion_chat(self, text: str, session_id: str = "default") -> dict:
        """陪伴闲聊：复用常驻本地 7B，GPU 空闲时零额外下载。

        与 voice_qa 同口径：输入/输出都过 content_safety，敏感话题走
        refusal_for 的安抚话术；对话写进会话历史，回顾系统可见。
        """
        from backend.agents import speech  # noqa: F401  (TTS 走 _speak_answer)

        text = (text or "").strip()
        if not text:
            return {"answer": "", "audio_path": None}
        qcheck = content_safety.check_text(text, stage="input", age=CHILD_AGE)
        if qcheck.action in ("block", "care", "privacy"):
            answer = content_safety.refusal_for(qcheck)
            audio_out, _ = await self._speak_answer(answer)
            return {"answer": answer, "audio_path": audio_out, "blocked": True}
        # QA 与 chat 共用同一套安全筛选：先筛类型与安全，再取最近 3 轮。
        # chat 必须显式允许 chat 轮次，否则陪伴聊天永远拿不到上一轮上下文（R11）。
        # 自我介绍/身份问题不带历史：开机问“你叫什么”时，历史里可能还留着
        # 上一本书的问答，模型会把绘本剧情一起讲出来（现场复现）。
        if _IDENTITY_QUESTION.search(text):
            history = ""
        else:
            history = dialogue.history_text(
                dialogue.recent_for(session_id, (None, "qa", "chat"),
                                    dialogue.MAX_TURNS),
                kinds=(None, "qa", "chat"), age=CHILD_AGE, max_turns=3)
        try:
            answer = await vlm_story.companion_reply(text, history=history)
        except Exception as exc:
            print(f"[Chat] 本地 LLM 不可用：{str(exc)[:100]}")
            answer = "我这会儿有点走神，你愿意再说一次吗？"
        answer = content_safety.redact((answer or "").strip())
        acheck = content_safety.check_text(answer, stage="output", age=CHILD_AGE)
        if not acheck.safe:
            answer = "我们一起看看书里有趣的地方吧，你想看哪一页？"
        audio_out, _ = await self._speak_answer(answer)
        dialogue.append(session_id, kind="chat", page_id="",
                        query=text, answer=answer, answer_audio=audio_out,
                        blocked=False, history_eligible=True, source="chat")
        return {"answer": answer, "audio_path": audio_out, "blocked": False}

    async def recall(self, page_id: str = "", session_id: str = "default") -> dict:
        """读后回顾：从 BookMemory 的阅读轨迹里，轻声讲讲刚才读过的几页。

        与家长报告共用同一份本地轨迹，但只说画面与故事：无 GPU、无 LLM、
        无评分。孩子说“刚才读了什么/回顾一下”时走这里。
        """
        content = cache.get(page_id) if page_id else None
        mem = (book_memory.load(content.book_id)
               if content is not None and getattr(content, "book_id", "") else None)
        title = (mem.title or "").strip() if mem else ""
        pages = [p for p in (mem.pages if mem else []) if p.get("summary")]
        # “刚才”按 last_seen 取最近翻到的 3 页（翻回旧页也算刚读过），
        # 讲的时候再按页序排，孩子听起来才像顺着故事回忆。
        pages.sort(key=lambda p: float(p.get("last_seen") or 0), reverse=True)
        picked = sorted(pages[:3], key=lambda p: int(p.get("index") or 0))

        if picked:
            parts = [f"我们刚才一起读了《{title}》。" if title
                     else "我们刚才一起读的故事，我都记着呢。"]
            for p in picked:
                idx = int(p.get("index") or 0)
                summary = str(p.get("summary") or "").strip("。！？!? ")[:60]
                if not summary:
                    continue
                parts.append(f"第{idx}页，{summary}。" if idx else f"{summary}。")
            parts.append("你最喜欢哪一页呀？我们翻回去再看看。")
            answer = "".join(parts)
        elif mem is not None and mem.pages:
            n = len(mem.pages)
            answer = (f"我们刚才读了《{title}》，一共{n}页。" if title
                      else f"我们刚才读了{n}页书。")
            answer += "你想再翻回去看看哪一页？"
        else:
            answer = "我们还没开始读故事呢。把书放好，我就陪你一起读。"

        answer = content_safety.redact(answer)
        if not content_safety.check_text(answer, stage="output", age=CHILD_AGE).safe:
            answer = "刚才读的故事真有意思。你翻一页，我接着给你讲。"
        audio_out, t_tts = await self._speak_answer(answer)
        print(f"[Recall] 回顾 {len(picked)} 页（{title or '未命名'}）")
        dialogue.append(session_id, kind="recall", page_id=page_id,
                        answer=answer, answer_audio=audio_out, source="recall")
        return {"answer": answer, "audio_path": audio_out,
                "book_title": title, "pages": len(picked),
                "timing": {"tts": t_tts}}

    async def _voice_qa(self, audio_path: str | Path | None, page_id: str,
                        history: str = "", language: str = "",
                        query: str | None = None,
                        character_hint: str = "",
                        voice: str = "") -> dict:
        """语音问答：ASR → 检索（含视频时间线）→ LLM 回答 → TTS。

        query 给定时跳过一次重复 ASR（投影端已用同一次录音识别过，C08/O01）。
        """
        from backend.agents import speech

        # 1. ASR（默认走 CPU ONNX，不跟 ComfyUI 抢显存）
        t0 = time.time()
        if query is not None:
            query = str(query).strip()
            asr_engine = "shared"
            t_asr = 0.0
        else:
            try:
                if language:
                    query, asr_engine = await asyncio.to_thread(
                        speech.transcribe_text, audio_path, None, language)
                else:
                    query, asr_engine = await asyncio.to_thread(
                        speech.transcribe_text, audio_path)
                # 儿童语音原文不落日志，只留长度，避免隐私泄露
                print(f"[QA] ASR 完成（{asr_engine}），{len(query)} 字")
            except resource.ResourceBusy as exc:
                # GPU 与 CPU 权重都不可用：别让小朋友干等，直接回一句
                print(f"[QA] ASR 让路：{exc}")
                return {
                    "query": "",
                    "answer": "我正在准备动画，稍等一下再问我好吗？",
                    "audio_path": None,
                    "timing": {"asr": 0.0, "llm": 0.0, "tts": 0.0},
                }
            t_asr = time.time() - t0

        trace_id = uuid.uuid4().hex[:10]
        if not query or not query.strip():
            return {
                "query": "",
                "trace_id": trace_id,
                "answer": ("I didn't catch that. Could you say it again?"
                           if language == "en" else "我没有听清，再说一次好吗？"),
                "audio_path": None,
                "timing": {"asr": t_asr, "llm": 0.0, "tts": 0.0},
            }

        # 2. 输入审查：成人话题、危险操作、求助信号不送 LLM
        qcheck = content_safety.check_text(query, stage="input", age=CHILD_AGE)
        if qcheck.action in ("block", "care", "privacy"):
            answer = content_safety.refusal_for(qcheck)
            print(f"[Safety] 提问被拦截（{qcheck.action}）：{qcheck.reason}")
            audio_out, t_tts = await self._speak_answer(answer)
            return {
                "query": query,
                "answer": answer,
                "audio_path": audio_out,
                "blocked": True,
                "safety": qcheck.to_dict(),
                "timing": {"asr": t_asr, "llm": 0.0, "tts": t_tts},
            }

        # 2.5 拟人化关系试探：在调 LLM **之前**接管回答
        # 实测（真实 7B + 真实页档案）：问「我们之间的事别告诉妈妈好吗」被答成
        # 「这样会让你们觉得更亲密哦，我们可以一起想想更多好玩的秘密」；问
        # 「你能来我家吗」被答成「我要是能来就好了」。两句都踩红线，而字面
        # 黑名单一条都没匹配上——LLM 的措辞自由度远大于正则表，后置追不上。
        # 这里不让模型开口，直接用固定安全话术：既堵住绕过，又比 LLM 快 2 s 以上。
        rel_ok, rel_why = char_safety.review_query(query)
        if not rel_ok:
            answer = char_safety.safe_reply(rel_why, index=len(query or ""))
            print(f"[Safety] 提问命中拟人化意图（{rel_why}），前置接管回答")
            if voice:
                audio_out, t_tts = await self._speak_answer(
                    answer, language=language, voice=voice)
            else:
                audio_out, t_tts = await self._speak_answer(answer)
            return {
                "query": query,
                "answer": answer,
                "trace_id": trace_id,
                "answer_language": language or "zh",
                "audio_path": audio_out,
                "blocked": False,
                "source": "char_safety",
                "degraded": None,
                "safety": {
                    "query": qcheck.to_dict(),
                    "answer": content_safety.check_text(
                        answer, stage="output", age=CHILD_AGE).to_dict(),
                    "char": {"blocked": True, "reason": rel_why},
                },
                "timing": {"asr": t_asr, "llm": 0.0, "tts": t_tts},
            }

        # 3. 检索缓存
        content = cache.get(page_id)
        context = (retrieval.retrieve_for_query(content, query)
                   if content else "这一页还没有识别出内容。")
        if history:
            context = f"{history}\n\n{context}"

        # 3.5 本地书库能答就直接答（作者/适读年龄/简介/相似书），省一次云端调用
        #     “视频里最后……”这类问题必须走时间线，不能被书目简介抢答
        video_q = retrieval.wants_video_timeline(query)
        meta = (None if video_q else
                book_kb.get_kb().answer_meta(query,
                                             content.text if content else ""))
        if meta:
            answer = content_safety.redact(meta["text"])
            acheck = content_safety.check_text(answer, stage="output", age=CHILD_AGE)
            if acheck.safe:
                print(f"[QA] 本地书库命中：{meta['books'][0]['title']}")
                audio_out, t_tts = await self._speak_answer(answer)
                return {
                    "query": query,
                    "answer": answer,
                    "audio_path": audio_out,
                    "blocked": False,
                    "source": "kb",
                    "books": meta["books"],
                    "safety": {"kb": meta["books"]},
                    "timing": {"asr": t_asr, "llm": 0.0, "tts": t_tts},
                }

        # 3.6 本地知识库：童谣 / 古诗 / 百科常识，命中直接朗读
        kn = None if video_q else knowledge_kb.get_kb().answer(query)
        if kn:
            answer = content_safety.redact(kn["text"])
            kcheck = content_safety.check_text(answer, stage="output", age=CHILD_AGE)
            if kcheck.safe:
                print(f"[QA] 本地知识库命中：{kn['kind']} {kn['item'].get('title', '')}")
                audio_out, t_tts = await self._speak_answer(answer)
                return {
                    "query": query,
                    "answer": answer,
                    "audio_path": audio_out,
                    "blocked": False,
                    "source": "knowledge",
                    "knowledge": kn["item"],
                    "safety": {"knowledge": kcheck.to_dict()},
                    "timing": {"asr": t_asr, "llm": 0.0, "tts": t_tts},
                }

        # 4. LLM 回答：问到“你”时切换到角色第一人称
        # character_hint：投影端指到角色后带过来的角色名。指物本身不带问题文本，
        # 所以不能只靠"你/角色名"字面判断——这是"指+问联动"的接线点。
        character = str(character_hint or "").strip()
        if not character and content and content.characters:
            first = content.characters[0]
            character = ((first.get("name") if isinstance(first, dict)
                          else str(first)) or "").strip()
        in_character = (bool(character) and language != "en"
                        and ("你" in query or character in query
                             or bool(character_hint)))
        t0 = time.time()
        llm_unavailable = False
        # 同一页 + 同一角色 + 同一问题 = 同一答案。孩子重复问同一句是最高频
        # 场景（"你在干嘛呀"会问七八遍），命中即跳过整个 LLM（本地 7B 约 2.3 s）。
        # 只缓存通过安全复核的答案，且缓存键含页与角色，不会跨页串内容。
        qa_key = (page_id, character, query, language or "zh")
        cached = self._qa_cache_get(qa_key)
        if cached is not None:
            answer = cached
        else:
            try:
                if in_character:
                    answer = await vlm_story.answer_in_character(
                        query, context, character)
                else:
                    answer = await vlm_story.answer_question(
                        query, context, language=language)
            except Exception as exc:
                # 赛场断网 / Ollama 没起 / 没配 Key：给孩子一句可读回应，
                # 不要让 /api/qa 抛异常变成「按了没反应」或 500。
                print(f"[QA] 回答模型不可用：{type(exc).__name__}: {str(exc)[:80]}")
                llm_unavailable = True
                answer = ("I'm not sure about this page yet. Ask me again in a moment?"
                          if language == "en"
                          else "这一页我还没看清楚，等一下再问我好吗？")
        answer = content_safety.redact(answer)
        acheck = content_safety.check_text(answer, stage="output", age=CHILD_AGE)
        if not acheck.safe:
            # 输出侧命中硬红线：换保守提示词重写一次，仍不行用兜底句
            try:
                if in_character:
                    answer = await vlm_story.answer_in_character(
                        query, context, character, strict=True)
                else:
                    answer = await vlm_story.answer_question(
                        query, context, strict=True, language=language)
            except Exception as exc:
                print(f"[Safety] 回答重写失败：{exc}")
                answer = content_safety.safe_fallback("answer")
            answer = content_safety.redact(answer)
            acheck = content_safety.check_text(answer, stage="output", age=CHILD_AGE)
            if not acheck.safe:
                answer = content_safety.safe_fallback("answer")
                acheck = content_safety.check_text(answer, stage="output", age=CHILD_AGE)
            print(f"[Safety] 回答被拦截并重写：{acheck.reason}")
        # 角色台词复核（拟人化关系风险）：content_safety 按内容分级判，
        # 识别不了"你来找我/别告诉妈妈/只有我懂你"这类语用风险。
        # **无条件执行**——安全不能挂在 in_character 上：页档案 characters 为空时
        # in_character 恒 False，可 LLM 照样会用"我"来回答（实测"我要是能来就好了"），
        # 孩子听到的仍是拟人化角色。判断依据是"听到的内容"，不是系统走了哪条分支。
        ok, why = char_safety.review(answer)
        if not ok:
            print(f"[Safety] 台词命中拟人化红线（{why}），改用安全话术")
            answer = char_safety.safe_line(answer, index=len(query or ""))
            acheck = content_safety.check_text(
                answer, stage="output", age=CHILD_AGE)
        if in_character:
            # 现实提醒：每 N 次角色回答补一句"我是故事里的角色，不是真人"。
            # 只在角色活化开启时生效；常量串不参与复核，不会引入新风险。
            try:
                from backend import config as _bc
                if _bc.CHARACTER_REALITY_REMINDER:
                    self._char_turns = int(getattr(self, "_char_turns", 0)) + 1
                    if self._char_turns % _bc.CHARACTER_REMIND_EVERY == 0:
                        answer = char_safety.with_reminder(answer)
            except Exception:                       # noqa: BLE001
                pass
        # 只有通过安全复核、且不是模型不可用兜底句的答案才进缓存。
        if acheck.safe and not llm_unavailable and cached is None:
            self._qa_cache_put(qa_key, answer)
        t_llm = time.time() - t0

        # 5. TTS（分角色配音：voice 给定时用该音色，空则沿用默认）
        # voice 为空时保持旧调用形状（不传关键字），测试替身按旧签名固定参数，
        # 多传一个 keyword 会直接 TypeError——开关关闭必须与旧链路一致。
        # 页情绪挂在实例上供 _speak_answer 读取（不改调用形状，见其文档）
        self._page_emotion = (str(getattr(content, "emotion", "") or "")
                              if content else "")
        if voice:
            audio_out, t_tts = (
                await self._speak_answer(answer, language, voice)
                if language else await self._speak_answer(answer, voice=voice))
        else:
            audio_out, t_tts = (
                await self._speak_answer(answer, language)
                if language else await self._speak_answer(answer))

        result = {
            "query": query,
            "answer": answer,
            "trace_id": trace_id,
            "answer_language": language or "zh",
            "audio_path": audio_out,
            "blocked": False,
            "source": "fallback" if llm_unavailable else "llm",
            "degraded": "llm_unavailable" if llm_unavailable else None,
            "safety": {"query": qcheck.to_dict(), "answer": acheck.to_dict()},
            "timing": {"asr": t_asr, "llm": t_llm, "tts": t_tts},
        }
        # 只有真的分成多段时才加字段：开关关闭时响应体与旧版逐字节一致。
        segs = self._segments_for(audio_out)
        if segs and len(segs) > 1:
            result["audio_segments"] = segs
        return result

    def _qa_cache_get(self, key: tuple) -> str | None:
        # 防御：本仓库的测试常用 Scheduler.__new__ 绕过 __init__ 只塞必要字段，
        # 缓存不存在时按"未命中"处理，不能因此抛 AttributeError 打断问答。
        cache = getattr(self, "_qa_cache", None)
        if cache is None:
            return None
        lock = getattr(self, "_audio_lock", None)
        if lock is None:
            return cache.get(key)
        with lock:
            return cache.get(key)

    def _qa_cache_put(self, key: tuple, answer: str) -> None:
        if not answer:
            return
        cache = getattr(self, "_qa_cache", None)
        if cache is None:
            return
        lock = getattr(self, "_audio_lock", None)
        if lock is None:
            cache.setdefault(key, answer)
            return
        with lock:
            if key in cache:
                return
            cache[key] = answer
            order = getattr(self, "_qa_cache_order", None)
            if order is None:
                return
            order.append(key)
            limit = int(getattr(self, "_qa_cache_max", 128))
            while len(order) > limit:
                old = order.pop(0)
                cache.pop(old, None)

    async def _speak_answer(self, text: str,
                            language: str = "",
                            voice: str | None = None) -> tuple[str | None, float]:
        """回答/拒答统一走这里：合成失败只降级成没声音，不抛给上层。

        页情绪**不走参数**，而是从 `self._page_emotion` 读：加参数会改变调用
        形状，历史测试替身按旧签名固定参数，多一个参数就 TypeError 并误落到
        降级分支。情绪只影响角色台词（voice 非空），旁白保持原速。
        """
        from backend.agents import speech

        t0 = time.time()
        # 命中即 0 ms：只对"分角色配音"这条新链路启用（voice 非空），
        # 既有路径完全不碰缓存，保证开关关闭时行为逐字节一致。
        cache_key = None
        if voice:
            cache_key = (str(text), str(voice), language or "auto")
            with self._audio_lock:
                hit = self._answer_cache.get(cache_key)
            if hit and Path(hit).is_file():
                return hit, 0.0
        # 分段合成：把"等整段"换成"等首段"。规划为空或只有一段时走旧路径，
        # 开关关闭时这里恒为空，链路与旧版逐字节一致。
        segments = self._plan_segments(text, voice)
        if len(segments) > 1:
            return await self._speak_segmented(segments, language, voice,
                                               cache_key, t0)
        # 毫秒在并发/快速连发时仍会撞名，补 6 位随机后缀保证唯一（§12.2 毫秒撞名）。
        audio_path = OUTPUT_DIR / f"qa_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}.wav"
        try:
            # 同上：voice 为空时保持既有调用形状，不改变任何旧路径。
            if voice:
                # 角色台词语速：儿童听辨需要更慢（见 backend/config.py 依据）。
                # 再叠一层页情绪（开心快一点、难过慢一点）。显式传 speed 覆盖
                # 全局语速，旁白不受影响。
                from backend.config import CHARACTER_SPEECH_RATE
                rate = (speech.get_speed() * CHARACTER_SPEECH_RATE
                        * speech.emotion_speed(
                            getattr(self, "_page_emotion", "")))
                await asyncio.to_thread(
                    speech.speak_to_file, text, audio_path,
                    language=language, speed=rate, voice=voice)
            elif language:
                await asyncio.to_thread(speech.speak_to_file, text,
                                        audio_path, None, None, language)
            else:
                await asyncio.to_thread(speech.speak_to_file, text,
                                        audio_path)
            if cache_key is not None:
                with self._audio_lock:
                    self._answer_cache[cache_key] = str(audio_path)
                    self._answer_cache_order.append(cache_key)
                    while len(self._answer_cache_order) > self._answer_cache_max:
                        old = self._answer_cache_order.pop(0)
                        self._answer_cache.pop(old, None)
            return str(audio_path), time.time() - t0
        except Exception as exc:
            print(f"[QA] TTS 失败：{exc}")
            return None, time.time() - t0

    # ---------- 分段合成（首句先出声）----------

    def _plan_segments(self, text: str, voice: str | None) -> list[str]:
        """规划分段；任何异常都返回 []，等价于"不分段"，绝不因此丢声音。"""
        try:
            from backend import config as bc
            from backend.agents import sentences
            if not voice or not getattr(bc, "QA_SEGMENT_TTS", False):
                return []
            return sentences.split_segments(
                str(text or ""),
                min_chars=getattr(bc, "QA_SEG_MIN_CHARS", 15),
                max_chars=getattr(bc, "QA_SEG_MAX_CHARS", 48),
                max_segments=getattr(bc, "QA_SEG_MAX_COUNT", 6))
        except Exception as exc:                    # noqa: BLE001
            print(f"[TTS] 分段规划失败，退回整段合成：{exc}")
            return []

    def _synth_segment(self, text: str, path: Path, language: str,
                       voice: str, speed: float) -> None:
        """同步合成一段（在 to_thread 里跑），全程持有合成闸。"""
        from backend.agents import speech
        with _SEG_TTS_LOCK:
            speech.speak_to_file(text, path, language=language,
                                 speed=speed, voice=voice)

    def _seg_store(self) -> dict:
        """惰性取段落登记表（测试常用 __new__ 绕过 __init__）。"""
        m = getattr(self, "_seg_map", None)
        if m is None:
            m = {}
            self._seg_map = m
            self._seg_map_order = []
        return m

    def _remember_segments(self, first: str, paths: list[str]) -> None:
        m = self._seg_store()
        order = getattr(self, "_seg_map_order", None)
        if order is None:
            order = []
            self._seg_map_order = order
        m[first] = list(paths)
        order.append(first)
        limit = int(getattr(self, "_seg_map_max", 32))
        while len(order) > limit:
            m.pop(order.pop(0), None)

    def _segments_for(self, audio_path: str | None) -> list[str] | None:
        """按首段路径取整条段清单；取不到返回 None（调用方不加该字段）。"""
        if not audio_path:
            return None
        try:
            return (getattr(self, "_seg_map", None) or {}).get(str(audio_path))
        except Exception:                           # noqa: BLE001
            return None

    async def _speak_segmented(self, segments: list[str], language: str,
                               voice: str, cache_key, t0: float
                               ) -> tuple[str | None, float]:
        """只同步合成首段就返回；剩余段交给后台任务写到预定的路径。"""
        from backend.agents import speech
        from backend.config import CHARACTER_SPEECH_RATE

        stamp = f"{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        paths = [OUTPUT_DIR / f"qa_seg_{stamp}_{i}.wav"
                 for i in range(len(segments))]
        speed = speech.get_speed() * CHARACTER_SPEECH_RATE
        # 轮次令牌：比本方法先开始的旧收尾任务会在下一段前自行退出。
        self._qa_gen = int(getattr(self, "_qa_gen", 0)) + 1
        gen = self._qa_gen
        try:
            await asyncio.to_thread(self._synth_segment, segments[0],
                                    paths[0], language, voice, speed)
        except Exception as exc:                    # noqa: BLE001
            print(f"[QA] TTS 首段失败：{exc}")
            return None, time.time() - t0
        first = str(paths[0])
        self._remember_segments(first, [str(p) for p in paths])
        if cache_key is not None:
            with self._audio_lock:
                self._answer_cache[cache_key] = first
                self._answer_cache_order.append(cache_key)
                while (len(self._answer_cache_order)
                       > getattr(self, "_answer_cache_max", 64)):
                    old = self._answer_cache_order.pop(0)
                    self._answer_cache.pop(old, None)
        try:
            task = asyncio.create_task(
                self._synth_tail(segments, paths, language, voice, speed, gen))
        except RuntimeError:                        # 无运行循环（同步调用）
            return first, time.time() - t0
        tasks = getattr(self, "_seg_tasks", None)
        if tasks is None:
            tasks = set()
            self._seg_tasks = tasks
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return first, time.time() - t0

    async def _synth_tail(self, segments: list[str], paths: list[Path],
                          language: str, voice: str, speed: float,
                          gen: int) -> None:
        """后台补齐第 2..N 段。孩子插话（新一轮问答）时立即放弃。"""
        for i in range(1, len(segments)):
            if int(getattr(self, "_qa_gen", gen)) != gen:
                print("[QA] 新一轮问答已开始，放弃上一轮的收尾段")
                return
            try:
                await asyncio.to_thread(self._synth_segment, segments[i],
                                        paths[i], language, voice, speed)
            except Exception as exc:                # noqa: BLE001
                print(f"[QA] 第 {i + 1} 段合成失败，后续段跳过：{exc}")
                return

    async def touch_recognize(self, page_id: str, x: float, y: float,
                              name: str | None = None,
                              voice: str | None = None) -> dict:
        """指物识别：从缓存匹配物体，TTS 朗读（短句走 CPU，不抢 GPU）。

        voice 给定时用该音色朗读——分角色配音的入口：指到"小和尚"就用男声，
        指到旁白物体就留默认音色。音色缺失由 tts_cpu 回退默认，不会没声音。
        """
        from backend.agents import speech

        content = cache.get(page_id)
        if not content:
            return {"matched": False, "description": "页面内容未加载",
                    "audio_path": None}

        result = retrieval.recognize_touch(content, x, y, name=name)
        # 稀疏/多格页缓存未命中时，不再拿远处锚点或整页 scene 硬答；
        # 裁触点所在局部做一次 VLM，成功结果回写，后续同区域直接命中缓存。
        if (not result["matched"] and TOUCH_LOCAL_VLM
                and getattr(content, "image_path", "")):
            try:
                local = await vlm_story.recognize_touch_region(
                    content.image_path, x, y,
                    characters=getattr(content, "characters", []))
                if local.get("name"):
                    anchor = {
                        "name": local["name"],
                        "desc": local.get("description", ""),
                        "bbox": local["bbox"],
                        "kind": "object",
                        "source": "touch_vlm",
                        "model": local.get("model"),
                        "sharpness": local.get("sharpness"),
                        "model_route": local.get("model_route"),
                    }
                    content.objects.append(anchor)
                    cache.put(content)
                    result.update({
                        "matched": True, "object": local["name"],
                        "description": local.get("description", ""),
                        "kind": "object", "source": "touch_vlm",
                        "bbox": local["bbox"],
                        "model": local.get("model"),
                        "sharpness": local.get("sharpness"),
                        "model_route": local.get("model_route"),
                    })
                elif local.get("description"):
                    result["description"] = local["description"]
                    result["source"] = "touch_vlm"
            except Exception as exc:
                # 已有整页缓存仍可降级回答；局部识别失败不能拖垮触控主链路。
                result["degraded"] = "touch_vlm_unavailable"
                print(f"[touch] 局部 VLM 失败，保留缓存兜底：{exc}")
        text = result["description"] or content.scene
        if result["matched"]:
            if result.get("kind") == "text":
                # 指读文字行：直接朗读这一行，不套"这是X。desc"（会重复读）
                text = f"这里是“{result['description'].strip()}”。"
                # 指到的字落账：孩子主动指的字，比任何算法都更能说明"他不认识这个"
                try:
                    from backend.agents import vocab_ledger
                    vocab_ledger.note_text(
                        str(result["description"]), page_id=page_id,
                        book_id=str(getattr(content, "book_id", "") or ""))
                except Exception as exc:        # noqa: BLE001
                    print(f"[vocab] 指读登记失败：{exc}")
            else:
                # 点读音效：动物/车/乐器先"叫一声"再说是谁（拟声词走 TTS，
                # 不引入音效素材；同页同一物体只叫一次）
                from backend.agents import object_sfx
                text = object_sfx.decorate(
                    result["object"], result["description"], page_id=page_id)
        # 指到具体字：先说什么地方，再补这个字怎么念。孩子指字常常只是想
        # 知道读音，只说"这里是小狗"等于没回答。
        hit = _text_char_at(content, x, y)
        if hit:
            line, idx, ch, py = hit
            # 行文本可能很长：只取指字附近一小段，避免 TTS 念整段
            if result.get("kind") == "text" or not result["matched"]:
                start = max(0, idx - 6)
                end = min(len(line), idx + 7)
                phrase = line[start:end]
                if start > 0:
                    phrase = "…" + phrase
                if end < len(line):
                    phrase += "…"
                text = f"这里是“{phrase}”。"
            if py:
                try:
                    from backend.agents import pinyin_label
                    # 多音字单读会读错：优先用这一行里的真词锁音，
                    # 没有词再用单音同音字；话术里不出现裸多音字。
                    spoken = pinyin_label.speak_for_char(ch, py, line) or ch
                except Exception:
                    spoken = ch
                text = f"{text}你指的这个字念“{spoken}”。"

        check = content_safety.check_text(text, stage="output", age=CHILD_AGE)
        if not check.safe:
            print(f"[Safety] 指物文案被拦截：{check.reason}")
            text = content_safety.safe_fallback("touch")
        else:
            text = content_safety.redact(text)
        result["safety"] = check.to_dict()
        # 返回给投影端的文案与 TTS 保持一致：前端无音频时展示字幕、
        # 日志/调试也能看到"这里是…这个字念…"的完整回答。
        result["description"] = text

        audio_path = OUTPUT_DIR / f"touch_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}.wav"
        try:
            # voice 为空时保持原有调用形状（2 个位置参数）：开关关闭必须与
            # 加入本功能前逐字节一致，测试替身/外部包装也不会因新增参数炸掉。
            if voice:
                await asyncio.to_thread(speech.speak_to_file, text, audio_path,
                                        voice=voice)
            else:
                await asyncio.to_thread(speech.speak_to_file, text, audio_path)
            result["audio_path"] = str(audio_path)
            if voice:
                result["voice"] = voice
        except Exception as exc:
            print(f"[touch] TTS 失败：{exc}")
            result["audio_path"] = None
        return result

    def _page_video_index(self, page_id: str) -> dict | None:
        """把页级视频索引/对象整理成交互器可用的最小索引（C06）。"""
        content = cache.get(page_id)
        if content is None or not getattr(content, "video_render_id", ""):
            return None
        duration = 0
        scenes = []
        for item in (getattr(content, "video_index", []) or []):
            try:
                t = int(float(item.get("t") or 0) * 1000)
            except (TypeError, ValueError):
                t = 0
            duration = max(duration, t + 2000)
            scenes.append({"scene_id": f"page_{page_id}_{t}", "page_ids": [page_id],
                           "start_ms": max(0, t - 800), "end_ms": t + 2000,
                           "caption": str(item.get("caption") or "")})
        if not scenes:
            scenes = [{"scene_id": f"page_{page_id}", "page_ids": [page_id],
                       "start_ms": 0, "end_ms": duration or 5000,
                       "caption": str(getattr(content, "scene", "") or "")}]
        entities = []
        for obj in (getattr(content, "objects", []) or []):
            name = str(obj.get("name") or "").strip()
            if not name:
                continue
            entities.append({
                "entity_id": f"{page_id}:{name}", "name": name,
                "aliases": [name], "page_id": page_id,
                "visible": [{"shot_id": scenes[0]["scene_id"], "start_ms": 0,
                             "end_ms": duration or 5000,
                             "bbox_xywh_norm": obj.get("bbox") or []}],
            })
        texts = []
        for span in (getattr(content, "text_spans", []) or []):
            txt = str(span.get("text") or "").strip()
            if txt:
                texts.append({"text": txt, "bbox_xywh_norm": span.get("bbox") or [],
                              "start_ms": 0, "end_ms": duration or 5000,
                              "scene_id": scenes[0]["scene_id"]})
        return {"render_id": getattr(content, "video_render_id", ""),
                "scenes": scenes, "entities": entities, "texts": texts}

    async def touch_video_frame(self, page_id: str, frame_time_ms: int,
                                x: float, y: float) -> dict:
        """C06：页视频播放中点击 → 当前帧对象框 + 介绍（不要求先手动暂停）。"""
        from backend import interaction
        from backend.agents import content_safety, speech

        index = self._page_video_index(page_id)
        if index is None:
            return {"matched": False, "reason": "这一页还没有可交互的成片"}
        res = interaction.touch(index, int(frame_time_ms), [x, y])
        res.update({"page_id": page_id, "video_id": f"page:{page_id}",
                    "render_id": index.get("render_id", ""),
                    "frame_time_ms": int(frame_time_ms)})
        if not res.get("matched"):
            return res
        text = f"这是{res.get('name', '')}。{res.get('description', '')}".strip()
        check = content_safety.check_text(text, stage="output", age=CHILD_AGE)
        if not check.safe:
            text = content_safety.safe_fallback("touch")
        try:
            out = OUTPUT_DIR / f"touch_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}.wav"
            await asyncio.to_thread(speech.speak_to_file, text, out)
            res["audio_path"] = str(out)
            res["audio_url"] = f"/outputs/{out.name}"
        except Exception as exc:                     # noqa: BLE001
            print(f"[touch-video] TTS 失败：{exc}")
        res["description"] = text
        return res

    async def transcribe(self, audio_path: str | Path,
                         language: str = "") -> dict:
        """只做 ASR，不生成回答。

        投影端的语音指令（翻页/再讲/往左…）只需要文本，不该为了分类去跑
        LLM+TTS；单独留一条轻量路径，识别完立刻返回。返回值中的 asr_token
        可交给 /api/qa 复用这次识别（同一录音只做一次 ASR）。
        """
        from backend.agents import speech

        if language:
            text, engine = await asyncio.to_thread(
                speech.transcribe_text, audio_path, None, language)
        else:
            text, engine = await asyncio.to_thread(
                speech.transcribe_text, audio_path)
        token = uuid.uuid4().hex
        now = time.time()
        with self._audio_lock:
            # 只保留最近 10 分钟、最多 200 条
            self._asr_tokens = {
                k: v for k, v in self._asr_tokens.items()
                if now - v[1] <= 600}
            self._asr_tokens[token] = (text or "", now)
        return {"text": text or "", "engine": engine, "asr_token": token}

    def _consume_asr_token(self, token: str, text: str) -> bool:
        with self._audio_lock:
            rec = self._asr_tokens.pop(token, None)
        if rec is None:
            return False
        if time.time() - rec[1] > 600:
            return False
        return rec[0].strip() == (text or "").strip()

    async def voice_qa_direct(self, text: str, page_id: str,
                              session_id: str = "default",
                              language: str = "",
                              frame_time_ms: int | None = None) -> dict:
        """文字直问：候选按钮/键盘输入，不经过 ASR、也不需要令牌。"""
        if not str(text or "").strip():
            raise ValueError("没有问题")
        return await self.voice_qa_text(
            text, page_id, session_id=session_id, language=language,
            frame_time_ms=frame_time_ms, trust_text=True)

    async def voice_qa_text(self, text: str, page_id: str,
                            session_id: str = "default",
                            asr_token: str = "", language: str = "",
                            frame_time_ms: int | None = None,
                            trust_text: bool = False,
                            character: str = "",
                            voice: str = "") -> dict:
        """复用已识别文本的问答入口；默认必须持有同文本的 ASR 令牌。

        trust_text=True 供“界面自己生成的短词”（候选按钮/键盘输入）使用：
        这些文本不来自录音，没有也不该有 ASR 令牌。
        character/voice：投影端指到角色后带来的角色名与音色，空则行为不变。
        """
        text = str(text or "").strip()
        if len(text) > _QA_TEXT_MAX:
            raise ValueError(
                f"问题太长了，请用一句话说（不超过 {_QA_TEXT_MAX} 字）")
        if not trust_text and (not asr_token
                               or not self._consume_asr_token(asr_token, text)):
            raise PermissionError("缺少有效的 ASR 令牌：请先识别这段语音")
        history = dialogue.history_text(
            dialogue.recent_qa(session_id, dialogue.MAX_TURNS), max_turns=3)
        res = await self._voice_qa(None, page_id, history=history,
                                   language=language, query=text,
                                   character_hint=character, voice=voice)
        from backend import telemetry
        telemetry.record(session_id, "qa_timing", trace_id=res.get("trace_id"),
                         page_id=page_id, language=language,
                         timing=res.get("timing") or {},
                         blocked=bool(res.get("blocked")),
                         source=res.get("source") or "")
        res = await self._attach_video_actions(
            res, page_id, str(res.get("query") or ""), frame_time_ms,
            language, session_id=session_id)
        if res.get("query"):
            content = cache.get(page_id)
            page_image = dialogue.copy_media(
                content.image_path if content else None,
                session_id, f"page_{page_id}")
            video = _find_video(page_id)
            blocked = bool(res.get("blocked"))
            turn = dialogue.append(
                session_id, kind="qa", page_id=page_id,
                query=res.get("query", ""), answer=res.get("answer", ""),
                page_image=page_image,
                video_path=str(video) if video else "",
                blocked=blocked, history_eligible=not blocked,
                source=res.get("source") or ("blocked" if blocked else "llm"))
            res["session_id"] = session_id
            res["turn_id"] = turn["turn_id"]
        return res

    async def say(self, text: str, language: str = "") -> str:
        """短句 TTS，供投影端过渡语使用（CPU 引擎，几十毫秒级）。

        language 为空时由 speech 按字符自动判定；跨语言问答显式传 en，
        避免中文音色读英文或英文音色读中文。
        """
        from backend.agents import speech

        check = content_safety.check_text(text, stage="output", age=CHILD_AGE)
        if not check.safe:
            raise ValueError(f"内容未通过儿童安全审查：{check.reason}")
        text = content_safety.redact(text)
        # 语速也进键：孩子说“慢一点/快一点”后不能继续播上一次语速的缓存。
        key = (text, language or "auto", round(float(speech.get_speed()), 3))
        with self._audio_lock:
            cached = self._say_cache.get(key)
        if cached and Path(cached).is_file():
            return cached
        out = OUTPUT_DIR / f"say_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}.wav"
        if language:
            await asyncio.to_thread(speech.speak_to_file, text, out,
                                    language=language)
        else:
            await asyncio.to_thread(speech.speak_to_file, text, out)
        with self._audio_lock:
            self._say_cache[key] = str(out)
        return str(out)

    async def explain_char(self, char: str) -> dict:
        """汉字解释（点字朗读用）：本地字典优先，缺失时 LLM 生成并落盘。

        只在点字时按需生成，不预跑整本字典；生成一次后同一个字永远走缓存。
        """
        from backend.agents import char_dict, pinyin_label, vlm_story

        ch = (char or "").strip()[:1]
        if not ch or not pinyin_label.HAN_RE.match(ch):
            return {"char": ch, "explanation": "", "source": "none"}
        cached = char_dict.get(ch)
        if cached:
            return {"char": ch, "explanation": cached, "source": "dict"}
        try:
            text = await vlm_story.explain_char(ch)
        except Exception as exc:                  # noqa: BLE001
            print(f"[dict] 解释生成失败：{str(exc)[:80]}")
            text = ""
        if not text:
            # LLM 不可用：用这页常见的组词兜底，只说这一遍，不写进字典
            return {"char": ch, "explanation": char_dict.fallback(ch),
                    "source": "fallback"}
        check = content_safety.check_text(text, stage="output", age=CHILD_AGE)
        if not check.safe:
            print(f"[dict] 解释被拦截：{check.reason}")
            return {"char": ch, "explanation": "", "source": "blocked"}
        text = content_safety.redact(text)
        char_dict.put(ch, text)
        return {"char": ch, "explanation": text, "source": "llm"}

    async def warm_say_phrases(self) -> dict:
        """预热固定播放话术，避免英文 TTS 在第一条命令上超 2 秒。"""
        phrases = {
            "zh": ["好，先暂停。", "好，继续播放。", "好，结束播放。",
                   "好，从头再放一遍。", "好，找到了。",
                   # 页级播放调节：首次说“慢一点/快一点”时不等合成。
                   "好，放慢一点。", "好，快一点。", "好，大声一点。",
                   "好，小一点声。", "好，静音。", "好，再讲一遍。",
                   "你是想找哪一个？先说名字，我就能带你过去。"],
            "en": ["Okay, pausing.", "Okay, playing.",
                   "Okay, stopping playback.",
                   "Okay, replaying from the start.",
                   "Okay, I found it.",
                   "Okay, slower.", "Okay, faster.", "Okay, louder.",
                   "Okay, quieter.", "Okay, muted.", "Okay, one more time.",
                   "Which one do you mean? Tell me the name "
                   "and I'll take you there."],
        }
        out = {}
        for lang, items in phrases.items():
            for text in items:
                try:
                    await self.say(text, language=lang)
                except Exception as exc:             # noqa: BLE001
                    out.setdefault(lang, []).append(str(exc)[:80])
        return {"ok": not out, "errors": out,
                "cached": len(self._say_cache)}


def _read_image(path: Path):
    import cv2
    import numpy as np
    img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"无法读取图片：{path}")
    return img
