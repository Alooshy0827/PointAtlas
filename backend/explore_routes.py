"""Private, short-lived exploration sessions for the web and camera clients."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import re
import secrets
import tempfile
import time
from typing import Literal

import httpx

from anyio import CancelScope, create_task_group
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile
from starlette.responses import StreamingResponse
from backend import explore_example
from backend.agents.companion_memory import CompanionMemory
from backend.agents.content_safety import contains_private_disclosure, is_explore_safe
from backend.agents.native_cache import FrameVisionCache
from backend.agents.planets import classify_labels, public_planets
from backend.agents import journal_related, treasure_map
from backend.explore_asr import MAX_ASR_BYTES, AsrUnavailable, remote_asr_enabled, transcribe_bailian_asr
from backend.explore_speech import fetch_bailian_speech, read_limited, speech_provider, split_speech_segments
from backend.explore_limits import capacity
from backend.explore_voice import SpeechSlots
from backend.explore_timing import PointTiming, timed
from backend.provenance import attach_source_md5, source_md5

LOG = logging.getLogger(__name__)
router = APIRouter(prefix="/api/explore")
MAX_FILE_BYTES = 8 * 1024 * 1024
SPEECH_PORT = 17860
MAX_SPEECH_CHARS = 440
MAX_SPEECH_BYTES = 3 * 1024 * 1024
# The web client's 25 s includes admission, response serialization and transport.
_POINT_BUDGET = 21.0
_RETRY_COMMAND = re.compile(
    r"^(?:(?:好的|好吧|请|麻烦|帮我|那|好|行|嗯|再)[，,\s]*){0,3}"
    r"(?:再试一次|重试|重新试(?:一)?[次下]|再查(?:一)?[次下]|再来(?:一)?[次遍]|"
    r"再看(?:一)?[次下]|重新查(?:一)?[次下]|重来)(?:吧|呀|啊|哦|呢)?[。！？!?，,\s]*$"
)


def remote_speech_enabled():
    return os.getenv("POINTATLAS_REMOTE_TTS", "").strip().lower() in {"1", "true", "on", "yes"}


async def fetch_remote_speech(text):
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(25, connect=1)) as client:
            async with client.stream(
                "POST", f"http://127.0.0.1:{SPEECH_PORT}/speech", json={"text": text},
                headers={"X-PointAtlas-Speech": "1"},
            ) as source:
                source.raise_for_status()
                if source.headers.get("content-type") != "audio/wav":
                    raise ValueError("invalid audio type")
                parts = await read_limited(source, MAX_SPEECH_BYTES)
                if not parts.startswith(b"RIFF") or parts[8:12] != b"WAVE":
                    raise ValueError("invalid WAV")
                return parts
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(503, "定制语音暂时不可用。") from exc


def stale():
    return HTTPException(409, "画面或指认已更新，请重新指一处。")


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0, le=2**53 - 1)
    selection: int = Field(gt=0, le=2**53 - 1)


class SpeechSelection(Selection):
    segment: int | None = Field(default=None, ge=0, le=5)


class PerspectiveRequest(Selection):
    perspective_id: str = Field(min_length=1, max_length=32)


class HotspotsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(gt=0, le=2**53 - 1)


class QuizRequest(Selection):
    pass


class Point(Selection):
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)
    request_id: str = Field(min_length=1, max_length=128)
    question: str = Field(default="", max_length=200)
    interaction: Literal["confirm", "direct"] = "confirm"
    rename: bool = False
    emotion: str = Field(default="", max_length=32)
    zoomed: bool = False
    live_capture: bool = False
    inspiration: str = Field(default="", max_length=38)
    hotspot_id: str = Field(default="", max_length=12, pattern=r"^(?:h[1-4])?$")


class MemorySync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    long_term: list[dict] | None = None
    persona: dict | None = None
    override_style: Literal["auto", "science", "story", "balanced"] | None = None
    override_pace: Literal["auto", "active", "gentle", "quiet"] | None = None
    reset: bool = False
    treasure_history: list[dict] | None = None
    active_quest: dict | None = None
    clear_active_quest: bool = False
    treasure_event: dict | None = None


@dataclass(frozen=True)
class Inspiration:
    title: str
    label: str


@dataclass
class Frame:
    data: bytes
    width: int
    height: int
    digest: bytes
    native_cache: FrameVisionCache = field(default_factory=FrameVisionCache)
    labels: dict[tuple[int, int], dict] = field(default_factory=dict)
    hotspots: list[dict] | None = None
    example: str = ""


def prepare_frame(data: bytes, previous: Frame | None = None) -> Frame:
    """Keep points aligned with browser orientation and discard private metadata."""
    if not data or len(data) > MAX_FILE_BYTES:
        raise HTTPException(413 if data else 422, "请选择 8 MB 以内的图片。")
    digest = sha256(data).digest()
    if previous is not None and digest == previous.digest:
        return previous
    try:
        with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000 or image.width < 2 or image.height < 2:
                raise HTTPException(422, "图片尺寸不合适，请缩小或重拍。")
            ImageOps.exif_transpose(image, in_place=True)
            image.thumbnail((2048, 2048))
            if image.has_transparency_data:
                rgba = image if image.mode == "RGBA" else image.convert("RGBA")
                image = Image.new("RGB", rgba.size, "white")
                image.paste(rgba, mask=rgba.getchannel("A"))
            elif image.mode != "RGB":
                image = image.convert("RGB")
            image.info.clear()
            output = BytesIO()
            image.save(output, "JPEG", quality=88, exif=b"", icc_profile=None)
            return Frame(output.getvalue(), image.width, image.height, digest)
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise HTTPException(422, "图片无法读取，请选择 JPEG、PNG 或 WebP。") from exc


async def inspect_detail(*args, **kwargs):
    from backend.agents.object_detail import inspect_detail as inspect
    return await inspect(*args, **kwargs)


async def explain_detail(*args, **kwargs):
    from backend.agents.explanation import explain_detail as explain
    return await explain(*args, **kwargs)


async def explain_perspective_source(*args, **kwargs):
    from backend.agents.explanation import explain_perspective
    return await explain_perspective(*args, **kwargs)


async def scan_frame_hotspots(frame: Frame) -> list[dict]:
    from backend.agents.point_vision import scan_hotspots
    with tempfile.TemporaryDirectory(prefix="pointatlas-hotspots-") as directory:
        path = Path(directory) / "frame.jpg"
        path.write_bytes(frame.data)
        return await scan_hotspots(str(path))


async def generate_quiz_for_source(*, label: str, source: dict) -> dict | None:
    from backend.agents.zhida_narrator import generate_zhihu_quiz
    return await generate_zhihu_quiz(label=label, source=source)


async def get_hot_inspirations() -> list[dict]:
    from backend.agents.zhihu_search import fetch_hot_inspirations
    return await fetch_hot_inspirations(limit=3)


def _public_perspectives(items: list[dict] | None, active_id: str = "p0") -> list[dict]:
    out: list[dict] = []
    for item in items or ():
        if not isinstance(item, dict) or not item.get("id") or not item.get("author"):
            continue
        ev = str(item.get("evidence") or "").strip()
        if not ev:
            # 没有可读依据的视角，点了也只会弹「没能切过去」——压根别放进卡片
            continue
        row = {
            "id": str(item["id"]),
            "lens": str(item.get("lens") or "principle"),
            "lens_label": str(item.get("lens_label") or "行家拆解"),
            "kind": str(item.get("kind") or "science"),
            "author": str(item["author"]),
            "title": str(item.get("title") or ""),
            "excerpt": ev[:88] + ("…" if len(ev) > 88 else ""),
            "url": str(item.get("url") or ""),
            "active": str(item["id"]) == active_id,
        }
        digest = source_md5(row)
        if digest:
            row["source_md5"] = digest
        out.append(row)
    return out


async def analyze_frame_scene(frame: Frame):
    from backend.agents.object_detail import analyze_scene
    with tempfile.TemporaryDirectory(prefix="pointatlas-scene-") as directory:
        path = Path(directory) / "frame.jpg"
        path.write_bytes(frame.data)
        return await analyze_scene(str(path), frame.native_cache)


class PointRun:
    """Concurrent retries share the worker and its short sequence of progress events."""

    def __init__(self, session, point, previous, answer, *, deadline=None):
        self.events = []
        self.changed = asyncio.Event()
        self.terminal = asyncio.Event()
        self.readers = 0
        self.streamed = False
        self.interrupted = False
        self.recognized = None
        self.timeout_result = None
        loop = asyncio.get_running_loop()
        self.deadline = deadline if deadline is not None else loop.time() + _POINT_BUDGET
        self.timer = loop.call_at(self.deadline, self.expire, session, point)
        self.memory_generation = session.memory_generation
        self.timing = PointTiming(session.local_slot, self.progress)
        with self.timing.activate():
            self.task = asyncio.create_task(resolve(session, point, previous, answer, self))
        session.track(self.task)
        self.task.add_done_callback(self.finished)

    def expire(self, session, point):
        # Release both readers promptly. The worker retains its queue slot while
        # the provider cleans up, even if it catches cancellation and returns late.
        if self.interrupted or self.task.done() or session.run is not self:
            return
        detail, question, prior = self.recognized or ({}, "", None)
        label = detail.get("label", "")
        self.timeout_result = {
            "version": point.version, "selection": point.selection, "status": "unavailable",
            "detail": label, "region": detail.get("bbox"), "mode": "observation",
            "text": (f"我认出了「{label}」，但讲解还没准备好。" if label else "这次识别等得有点久。")
                    + "请再试一次，或换个地方指一指。",
            "narration": "none", "sources": [], "options": [], "query": "",
        }
        if self.memory_generation == session.memory_generation:
            _keep_point(session, point, detail, question)
            session.explanation = prior
            session.last_status = "unavailable"
            session.last_question = _safe_question(question)
        self.terminal.set()
        self.changed.set()
        self.task.cancel()

    async def progress(self, event, data):
        self.check_current()
        self.timing.mark(event)
        self.events.append((event, data))
        self.changed.set()

    def finished(self, task):
        self.timer.cancel()
        self.recognized = None
        if not task.cancelled():
            task.exception()  # An interrupted worker can finish after its last reader leaves.
        self.changed.set()
        self.terminal.set()
        self.timing.report(task, self.interrupted)

    def cancel(self):
        self.timer.cancel()
        self.interrupted = True
        self.events.clear()
        if not self.task.done() and not self.task.cancelling():
            self.task.cancel()
        self.changed.set()
        self.terminal.set()

    def check_current(self):
        if self.interrupted or self.timeout_result is not None:
            raise stale()

    async def result(self):
        # Native cleanup may continue after a stop. Wake remaining JSON readers
        # as soon as this selection is invalidated, just like streaming readers.
        await self.terminal.wait()
        if not self.interrupted and self.timeout_result is not None:
            return self.timeout_result
        self.check_current()
        if self.task.cancelled():
            raise HTTPException(503, "探索服务暂时未响应，请再试一次。")
        try:
            return self.task.result()
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "探索服务暂时未响应，请再试一次。") from exc

    @asynccontextmanager
    async def reader(self, session, *, stream=False):
        self.readers += 1
        if stream:
            self.streamed = True
        try:
            yield
        finally:
            self.readers -= 1
            # Preserve detached JSON-only retries. Once streaming, keep working
            # only while another JSON or SSE client still needs this selection.
            if self.streamed and not self.readers and not self.terminal.is_set() and not self.task.done():
                if session.run is self:
                    session.run = None
                self.cancel()
                with CancelScope(shield=True):
                    await asyncio.gather(self.task, return_exceptions=True)


def _points_busy():
    return HTTPException(429, "大家都在探索，请稍后再试。", headers={"Retry-After": "2"})


class PointQueue:
    """One FIFO per server. Each distinct selection holds a slot until its worker finishes."""

    def __init__(self, limit=24, backlog=32, timeout=7):
        self.limit, self.backlog, self.timeout = limit, backlog, timeout
        self.running = 0
        self.waiting = deque()

    @classmethod
    def configured(cls):
        queue = cls()
        queue.limit = capacity("POINTATLAS_POINT_CONCURRENCY", queue.limit, 40)
        queue.backlog = capacity("POINTATLAS_POINT_BACKLOG", queue.backlog, 160)
        queue.timeout = capacity("POINTATLAS_POINT_WAIT_SECONDS", queue.timeout, 10)
        return queue

    def wake_next(self):
        if self.waiting and self.running < self.limit:
            turn = self.waiting[0].turn
            if not turn.done():
                turn.set_result(None)

    def finished(self, task):
        self.running -= 1
        self.wake_next()

    def start(self, point, session, *, deadline=None):
        run = start_point(point, session, deadline=deadline)
        self.running += 1
        run.task.add_done_callback(self.finished)
        return run


class WaitingPoint:
    """A queued selection can have multiple readers but only one place in line."""

    def __init__(self, point, session):
        self.point = point
        self.session = session
        self.readers = 0
        loop = asyncio.get_running_loop()
        self.turn = loop.create_future()
        now = loop.time()
        self.point_deadline = now + _POINT_BUDGET
        self.deadline = min(self.point_deadline, now + session.point_queue.timeout)
        session.waiting_point = self
        session.point_queue.waiting.append(self)

    def remove(self, *, wake=True):
        self.turn.cancel()
        self.session.waiting_point = None
        self.session.point_queue.waiting.remove(self)
        if wake:
            self.session.point_queue.wake_next()

    async def wait(self, request):
        # The request body was already parsed. Watch for disconnects even
        # before SSE response headers, while a 429 can still be returned.
        self.readers += 1
        disconnected = asyncio.create_task(request.receive())
        try:
            remaining = self.deadline - asyncio.get_running_loop().time()
            done, _ = await asyncio.wait((self.turn, disconnected), timeout=remaining,
                                         return_when=asyncio.FIRST_COMPLETED)
            if disconnected in done or self.turn.cancelled():
                raise stale()
            if self.turn not in done:
                raise _points_busy()
            session = self.session
            if session.waiting_point is not self:
                # Another reader claimed this slot first, or the user moved on.
                if session.run is not None and session.operation == self.point:
                    return session.run
                raise stale()
            # No await until the slot is accounted for. The previous selection
            # can now be interrupted without cancelling the granted ticket.
            self.remove(wake=False)
            try:
                return session.point_queue.start(self.point, session, deadline=self.point_deadline)
            finally:
                session.point_queue.wake_next()
        finally:
            disconnected.cancel()
            self.readers -= 1
            if not self.readers and self.session.waiting_point is self:
                self.remove()
            with CancelScope(shield=True):
                await asyncio.gather(disconnected, return_exceptions=True)


@dataclass
class Dialogue:
    """Last successful answer. No request, worker, bearer or live session."""
    answer: dict
    detail: dict
    point: tuple[float, float]
    explanation: dict | None
    question: str
    live_capture: bool
    frame: Frame | None
    inspiration: Inspiration | None
    memory: CompanionMemory

    def restore(self, session):
        session.dialogue = self
        session.version = self.answer["version"]
        session.selection = self.answer["selection"]
        session.point, session.detail = self.point, self.detail
        session.last_status, session.last_question = "ok", self.question
        session.frame, session.inspiration = self.frame, self.inspiration
        session.explanation, session.memory = self.explanation, self.memory
        session.active_answer = (session.version, session.selection, self.answer)


@dataclass
class Session:
    touched: float = field(default_factory=time.monotonic)
    page_key: str = field(default="", repr=False)
    claimed: bool = False
    dialogue: Dialogue | None = field(default=None, repr=False)
    closed: bool = False
    version: int = 0
    selection: int = 0
    frame: Frame | None = None
    inspiration: Inspiration | None = None
    operation: Point | None = None
    run: PointRun | None = None
    point: tuple[float, float] | None = None
    detail: dict | None = None
    explanation: dict | None = None
    active_answer: tuple[int, int, dict] | None = None
    quiz_cache: dict[tuple[int, str, str, str], dict] = field(default_factory=dict)
    # 按会话缓存其他视角的讲述，切换答主时可直接复用。
    perspective_cache: dict[tuple[int, int, str], dict] = field(default_factory=dict)
    perspective_tasks: list[asyncio.Task] = field(default_factory=list, repr=False)
    topic_tasks: dict[str, asyncio.Task] = field(default_factory=dict, repr=False, compare=False)
    last_status: str = ""
    last_question: str = ""
    first_tellings: dict[tuple[str, str, str, str, bool, str | None], dict] = field(default_factory=dict)
    memory: CompanionMemory = field(default_factory=CompanionMemory)
    memory_generation: int = 0
    custom_sources: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)
    workers: set[asyncio.Task] = field(default_factory=set, repr=False)
    local_slot: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1), repr=False)
    local_flows: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2), repr=False)
    scene_task: asyncio.Task | None = field(default=None, repr=False)
    scene_deferred: bool = False
    speech_tasks: dict[tuple[int, int, int | None], asyncio.Task] = field(default_factory=dict, repr=False)
    speech_readers: dict[asyncio.Task, int] = field(default_factory=dict, repr=False)
    asr_task: asyncio.Task | None = field(default=None, repr=False)
    request_windows: dict[str, deque] = field(default_factory=dict, repr=False, compare=False)
    point_queue: PointQueue = field(default_factory=PointQueue, repr=False, compare=False)
    waiting_point: WaitingPoint | None = field(default=None, repr=False, compare=False)

    # workers is shared for shutdown. Idle eviction must only consider this
    # session's requests and its own work, including disconnected decoders.
    active_requests: int = field(default=0, repr=False, compare=False)
    active_tasks: set[asyncio.Task] = field(default_factory=set, repr=False, compare=False)

    @contextmanager
    def hold(self):
        self.active_requests += 1
        try:
            yield
        finally:
            self.active_requests -= 1

    def track(self, task):
        self.workers.add(task)
        self.active_tasks.add(task)
        task.add_done_callback(self.workers.discard)
        task.add_done_callback(self.active_tasks.discard)

    def cancel_speech(self):
        for task in self.speech_tasks.values():
            if not task.done():
                task.cancel()
        self.speech_tasks.clear()

    def cancel_perspective_warm(self):
        for task in self.perspective_tasks:
            if not task.done() and not task.cancelling():
                task.cancel()
        self.perspective_tasks = []
        self.perspective_cache.clear()

    def interrupt(self):
        if self.waiting_point is not None:
            self.waiting_point.remove()
        self.cancel_speech()
        self.cancel_perspective_warm()
        if self.asr_task is not None and not self.asr_task.done() and not self.asr_task.cancelling():
            self.asr_task.cancel()
        if self.run is not None:
            self.run.cancel()
        self.run = None
        self.operation = None

    def cancel_scene(self):
        if self.scene_task is not None and not self.scene_task.done():
            self.scene_task.cancel()
        self.scene_task = None
        self.scene_deferred = False

    @property
    def live_capture(self):
        return self.operation.live_capture if self.operation else bool(self.dialogue and self.dialogue.live_capture)

    def save_answer(self, answer):
        # A client can refer to an answer, never supply its own evidence.
        if (not self.page_key or answer.get("status") != "ok" or not self.detail
                or self.detail.get("private_text") or not self.memory.photo_turns
                or (self.frame and self.frame.example)):
            return
        answer["dialogue"] = secrets.token_hex(16)
        self.dialogue = Dialogue(answer, self.detail, self.point, self.explanation, self.last_question,
                                 self.live_capture, self.frame, self.inspiration, self.memory)

    async def completed_answer(self, selection):
        if selection.version != self.version or selection.selection != self.selection:
            raise stale()
        if self.run is not None and self.run.terminal.is_set():
            return await self.run.result()
        if self.run is None and self.active_answer and self.active_answer[:2] == (self.version, self.selection):
            return self.active_answer[2]
        raise stale()

    def switch_subject(self, version: int, subject: Frame | Inspiration):
        self.dialogue = None
        # Reading an example leaves the previous photo's working memory untouched.
        # The next ordinary photo can archive it as usual.
        example = isinstance(subject, Frame) and subject.example
        if not example and (self.frame is not None or self.inspiration is not None):
            self.memory.archive_current_photo()
        self.interrupt()
        self.cancel_scene()
        self.forget_detail()
        self.first_tellings.clear()
        self.quiz_cache.clear()
        self.version, self.selection = version, 0
        self.frame = subject if isinstance(subject, Frame) else None
        self.inspiration = subject if isinstance(subject, Inspiration) else None
        if self.frame is not None and not example:
            self.warm_scene(self.frame)

    def warm_scene(self, frame: Frame):
        """Pre-analyze the uploaded whole image locally in the background before the first click."""
        self.cancel_scene()
        from backend.agents import point_vision
        # Cloud vision must never leave the server on bare upload before the user taps a detail.
        if (frame.native_cache.scene_ready
                or point_vision.point_name_provider() != "local"
                or not point_vision.available()):
            return

        async def _noop(event, data):
            pass

        async def run_warm():
            # Never enqueue a whole room of speculative scene calls ahead
            # of taps. The same analysis can run on demand at the first tap.
            if self.local_flows.locked() or self.local_slot.locked():
                self.scene_deferred = True
                return
            async with self.local_flows:
                await self._read_scene(frame)

        with PointTiming(self.local_slot, _noop).activate():
            task = asyncio.create_task(run_warm())
        self.scene_task = task
        self.track(task)

    async def _read_scene(self, frame):
        try:
            await analyze_frame_scene(frame)
        except Exception:
            # Scene hints are optional. Cancellation still propagates.
            pass

    @asynccontextmanager
    async def detail_turn(self, frame, run):
        if self.scene_task is None:
            # Cloud providers and installations without a local model.
            yield
            return
        if not self.scene_task.done() and not frame.native_cache.scene_ready:
            await asyncio.shield(self.scene_task)
        # Allow image preparation to overlap one inference, but finish a
        # photo's scene + detail before starting another wave of scenes.
        queued = self.local_flows.locked()
        if queued:
            await run.progress("stage", {"stage": "vision_queue"})
        with timed("local_wait"):
            await self.local_flows.acquire()
        try:
            if queued:
                await run.progress("stage", {"stage": "vision"})
            if self.scene_deferred and not frame.native_cache.scene_ready:
                await self._read_scene(frame)
                if self.frame is frame:
                    self.scene_deferred = False
            yield
        finally:
            self.local_flows.release()

    def forget_detail(self):
        self.cancel_speech()
        self.detail = self.point = self.explanation = self.active_answer = None
        self.last_status = self.last_question = ""

    def close(self):
        self.closed = True
        for task in self.topic_tasks.values():
            task.cancel()
        self.topic_tasks.clear()
        self.cancel_scene()
        self.interrupt()


# A page that never received its first response cannot authenticate a release.
# Limit that window without changing the idle timeout for an active exploration.
UNCLAIMED_SECONDS = 30
EVICTION_IDLE_SECONDS = 120
RELOAD_SECONDS = 60
DIALOGUE_SECONDS = 300
DIALOGUE_IMAGE_BYTES = 64 * 1024 * 1024


class Sessions:
    def __init__(self, clock=time.monotonic, ttl=20 * 60, limit=None):
        self.clock = clock
        self.ttl = ttl
        self.limit = capacity("POINTATLAS_SESSION_LIMIT", 128, 256) if limit is None else limit
        self.entries: dict[str, Session] = {}
        # Ordinary releases retain only quota history. A separate bounded
        # handoff requires the client to confirm the last completed answer.
        self.dialogues: dict[str, tuple[float, Dialogue]] = {}
        self.reloads: dict[str, tuple[float, dict[str, deque]]] = {}
        self.point_queue = PointQueue.configured()
        # Workers can outlive the selection or session while native cleanup runs.
        self.workers: set[asyncio.Task] = set()
        self.local_slot = asyncio.Semaphore(1)
        self.local_flows = asyncio.Semaphore(2)

    def expire(self):
        now = self.clock()
        for key, session in list(self.entries.items()):
            ttl = min(self.ttl, UNCLAIMED_SECONDS) if session.page_key and not session.claimed else self.ttl
            if session.touched <= now - ttl:
                self.entries.pop(key).close()
        for key, (expires, _) in list(self.reloads.items()):
            if expires <= now:
                del self.reloads[key]
        for key, (expires, _) in list(self.dialogues.items()):
            if expires <= now:
                del self.dialogues[key]

    def create(self):
        self.expire()
        if len(self.entries) >= self.limit:
            cutoff = self.clock() - EVICTION_IDLE_SECONDS
            candidates = ((s.touched, key) for key, s in self.entries.items()
                          if s.touched <= cutoff and not s.active_requests
                          and not s.active_tasks and s.waiting_point is None)
            oldest = min(candidates, key=lambda item: item[0], default=None)
            if oldest is None:
                raise HTTPException(429, "体验人数较多，请稍后再试。", headers={"Retry-After": "5"})
            self.release(oldest[1])
        token = secrets.token_urlsafe(32)
        self.entries[token] = Session(touched=self.clock(), workers=self.workers, local_slot=self.local_slot,
                                      local_flows=self.local_flows, point_queue=self.point_queue)
        return token

    def _page_token(self, key: str):
        return next((token for token, s in self.entries.items() if s.page_key == key), None) if key else None

    def start_page(self, page_key: str, resume_key: str, dialogue: str = ""):
        self.expire()
        if (self._page_token(page_key) or page_key in self.reloads
                or page_key in self.dialogues or page_key == resume_key):
            raise HTTPException(409, "页面已更新，请重新进入。")
        # A reload can arrive before the old page's Beacon. Retire that
        # generation first so there is no overlap even at full capacity.
        old = self._page_token(resume_key)
        if old:
            self.release(old, dialogue)
        token = self.create()
        session = self.entries[token]
        session.page_key = page_key
        prior = self.reloads.pop(resume_key, None)
        if prior is not None:
            session.request_windows = prior[1]
        saved = self.dialogues.pop(resume_key, None)
        if saved and secrets.compare_digest(saved[1].answer["dialogue"], dialogue):
            saved[1].restore(session)
        return token, prior is not None

    def release_pending(self, key: str, dialogue: str = ""):
        # The document went away before it had a bearer. A late cancellation
        # must never touch an already claimed or replaced session.
        token = self._page_token(key)
        if token and not self.entries[token].claimed:
            self.release(token, dialogue)

    def _park(self, session, dialogue):
        saved = session.dialogue
        if not saved or not dialogue or not secrets.compare_digest(saved.answer["dialogue"], dialogue):
            return
        frame = saved.frame
        size = len(frame.data) if frame else 0
        if size > DIALOGUE_IMAGE_BYTES:
            return
        if frame:
            # Keep the normalized JPEG and small hints, not native buffers or OCR.
            saved.frame = Frame(frame.data, frame.width, frame.height, frame.digest)
            saved.frame.native_cache.scene_terms = list(frame.native_cache.scene_terms)
            saved.frame.native_cache.scene_ready = frame.native_cache.scene_ready
            saved.frame.labels = dict(frame.labels)
            saved.frame.hotspots = frame.hotspots
        used = sum(len(d.frame.data) for _, d in self.dialogues.values() if d.frame)
        while self.dialogues and (len(self.dialogues) >= self.limit or used + size > DIALOGUE_IMAGE_BYTES):
            _, evicted = self.dialogues.pop(next(iter(self.dialogues)))
            if evicted.frame:
                used -= len(evicted.frame.data)
        deadline = min(self.clock() + DIALOGUE_SECONDS, session.touched + self.ttl)
        self.dialogues[session.page_key] = deadline, saved

    def release(self, token: str, dialogue: str = ""):
        session = self.entries.pop(token, None)
        if session is not None:
            session.close()
            if session.page_key and session.touched > self.clock() - self.ttl:
                # A second refresh may precede even the response to /session.
                # Preserve only an already confirmed, matching turn in that case.
                self._park(session, dialogue)
                if not session.claimed and session.page_key not in self.dialogues:
                    return
                if len(self.reloads) >= 2 * self.limit:
                    del self.reloads[next(iter(self.reloads))]
                self.reloads[session.page_key] = (self.clock() + RELOAD_SECONDS, session.request_windows)

    def lookup(self, auth: str, *, touch=True):
        self.expire()
        scheme, _, token = auth.partition(" ")
        session = self.entries.get(token) if scheme.lower() == "bearer" else None
        if session is None:
            raise HTTPException(401, "请重新开始探索。")
        if touch:
            session.touched = self.clock()
            session.claimed = True
        return session

    def close(self):
        for session in self.entries.values():
            session.close()
        self.entries.clear()
        self.reloads.clear()
        self.dialogues.clear()


async def current_session(request: Request, authorization: str = Header(default="")):
    session = request.app.state.sessions.lookup(authorization)
    with session.hold():
        yield session


class PageStart(BaseModel):
    dialogue: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    page_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    resume_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


@router.post("/session")
async def create_session(request: Request, body: PageStart | None = None):
    pool = request.app.state.sessions
    if body and body.page_key:
        token, resumed = pool.start_page(body.page_key, body.resume_key or "", body.dialogue or "")
        session = pool.entries[token]
        result = {"token": token, "version": session.version, "resumed": resumed}
        if body.dialogue:
            result["continued"] = session.dialogue is not None
        return result
    return {"token": pool.create(), "version": 0}


class SessionRelease(BaseModel):
    dialogue: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=128)


class PendingRelease(BaseModel):
    dialogue: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    model_config = ConfigDict(extra="forbid")
    page_key: str = Field(pattern=r"^[a-f0-9]{64}$")


@router.post("/session/release", status_code=204)
async def release_beacon(body: SessionRelease | PendingRelease, request: Request):
    # sendBeacon cannot set Authorization. A late or duplicate release is harmless.
    pool = request.app.state.sessions
    if isinstance(body, PendingRelease):
        pool.release_pending(body.page_key, body.dialogue or "")
    else:
        pool.release(body.token, body.dialogue or "")


@router.delete("/session", status_code=204)
async def release_session(request: Request, authorization: str = Header(default="")):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "请重新开始探索。")
    request.app.state.sessions.release(token)


@router.post("/image")
async def upload_image(request: Request, session: Session = Depends(current_session)):
    examples = request.query_params.getlist("example")
    if examples and examples != [explore_example.EXAMPLE]:
        raise HTTPException(422, "请选择已有的示例照片。")
    example = examples[0] if examples else ""
    async with request.form(max_files=1, max_fields=1) as form:
        file = form.get("file")
        try:
            version = int(form["version"])
            if not 0 < version < 2**53:
                raise ValueError
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(422, "画面版本无效。") from exc
        if version < session.version:
            raise stale()
        if not isinstance(file, UploadFile):
            raise HTTPException(422, "请上传图片。")
        raw = await file.read(MAX_FILE_BYTES + 1)
    decoders = request.app.state.decoders
    await decoders.acquire()
    if session.closed or version < session.version:
        decoders.release()
        if session.closed:
            raise HTTPException(401, "请重新开始探索。")
        raise stale()
    previous = session.frame if version == session.version else None
    worker = asyncio.create_task(asyncio.to_thread(prepare_frame, raw, previous))

    def decoded(task):
        # A disconnected request cannot stop an in-flight Pillow thread. Return
        # capacity only when that thread actually finishes.
        decoders.release()
        if not task.cancelled():
            task.exception()

    worker.add_done_callback(decoded)
    session.track(worker)
    frame = await asyncio.shield(worker)
    if session.closed:
        raise HTTPException(401, "请重新开始探索。")
    if version < session.version:
        raise stale()
    if example and frame.digest != explore_example.DIGEST:
        raise HTTPException(422, "请使用原始屋檐示例照片。")
    if version == session.version:
        if session.frame is None or frame.digest != session.frame.digest or example != session.frame.example:
            raise stale()
    else:
        frame.example = example
        session.switch_subject(version, frame)
    result = {"version": version, "width": frame.width, "height": frame.height}
    if example:
        result["example"] = example
    return result


async def get_detail(frame: Frame, point: Point, hint: str, *, explored_objects=()):
    # Use a server-generated path; the model needs a local file only during recognition.
    with tempfile.TemporaryDirectory(prefix="pointatlas-detail-") as directory:
        path = Path(directory) / "frame.jpg"
        path.write_bytes(frame.data)
        # The native reader handles cancellation while it owns this file. Once
        # the crop is in memory, stale model requests should stop immediately.
        if point.interaction == "direct":
            return await inspect_detail(str(path), point.x, point.y, hint, direct=True,
                                        native_cache=frame.native_cache,
                                        prefer_detail=point.zoomed,
                                        explored_objects=explored_objects)
        return await inspect_detail(str(path), point.x, point.y, hint)


def _photo_answer(visual, *, cause_unknown=False):
    if not visual:
        return {"status": "no_match", "kind": "observation", "narration": "none", "source": None,
                "text": "这次没看清，试试放大照片，再点一下你想看的地方。"}
    text = visual[1]
    if cause_unknown:
        text += "只看照片还不能确定原因。"
    return {"status": "observed", "kind": "observation", "narration": "visual_observation",
            "source": None, "text": text}


def _safe_question(question):
    return (question if question and not contains_private_disclosure(question)
            and is_explore_safe(question, stage="input", age=7) else "")


def _selected_hotspot(frame, point):
    """A scan button names a topic that the child explicitly chose on this frame."""
    if (not point.hotspot_id or point.interaction != "direct" or point.question
            or point.zoomed or point.rename or not frame.hotspots):
        return None
    from backend.agents.object_detail import safe_open_noun
    for spot in frame.hotspots:
        if (spot["id"] == point.hotspot_id and spot["x"] == point.x and spot["y"] == point.y
                and (label := safe_open_noun(spot["label"]))):
            # A short pin label can refer to different things in different scenes.
            # Keep only vetted visual context, never the generated teaser.
            return {"status": "recognized", "label": label, "object": "", "open_label": True,
                    "method": "hotspot", "point_target": "object",
                    "scene_context": safe_open_noun(spot.get("context", "")),
                    "domain": spot.get("domain", "")}
    return None


def _drill_detail(parent):
    detail = {**parent, "label": parent["sub_detail"], "object": parent["label"],
              "method": "point_name", "point_hierarchy": True}
    if parent.get("point_target") == "object":
        detail["point_target"] = "part"
    detail.pop("sub_detail")
    detail.pop("sub_detail_query", None)
    if "sub_detail_bbox" in detail:
        detail["bbox"] = detail.pop("sub_detail_bbox")
    return detail


def _keep_point(session, point, detail, question):
    """Remember a recognized detail for button and voice retries, never a partial telling."""
    frame = session.frame
    stable_label = (not point.zoomed and not point.hotspot_id
                    and (detail.get("point_target") or not detail.get("point_hierarchy") or detail.get("sub_detail")))
    if (frame is not None and point.interaction == "direct" and not question and detail.get("status") == "recognized"
            and (stable_label or detail.get("method") == "child_confirmed")):
        pixel = round(point.x * (frame.width - 1)), round(point.y * (frame.height - 1))
        if pixel not in frame.labels and len(frame.labels) >= 64:
            del frame.labels[next(iter(frame.labels))]
        frame.labels[pixel] = detail
    session.point = (point.x, point.y)
    session.detail = {k: v for k, v in detail.items()
                      if k not in {"previous_explanation", "preferred_kind", "photo_context"}} or None


async def resolve(session: Session, point: Point, previous: dict | None, prior_answer: dict | None,
                  run: PointRun):
    if session.frame is not None and session.frame.example == explore_example.EXAMPLE:
        # Use the same per-session selection, cancellation and stream machinery.
        # Only keep a topic key for follow-ups, never write the example to memory.
        question = point.question.strip()
        if not point.rename and _RETRY_COMMAND.fullmatch(question):
            question = session.last_question
        topic = (prior_answer or {}).get("example_topic")
        result, topic = await explore_example.answer(point, question, topic, run.progress)
        run.check_current()
        if run.memory_generation == session.memory_generation:
            session.point = (point.x, point.y)
            session.detail = {"label": result["detail"], "bbox": result["region"],
                              "status": "recognized" if result["detail"] else "unclear"}
            session.explanation = {"example_topic": topic}
            session.last_status = result["status"]
            session.last_question = _safe_question(question)
        return result

    from backend.agents.narration_audit import audit_narration_rules
    from backend.agents.zhida_narrator import safe_followup_context

    question = point.question.strip() or point.inspiration
    frame = session.frame
    inspiration = session.inspiration
    if frame is not None:
        from backend.agents import photo_followup
        if not inspiration and photo_followup.private_photo_question(question):
            # A local refusal must not send the text to search, framing or memory.
            return {"version": point.version, "selection": point.selection, "status": "no_match",
                    "visual_issue": "privacy", "detail": (previous or {}).get("label", ""),
                    "region": (previous or {}).get("bbox"), "mode": "observation", "narration": "none",
                    "text": "让我们保护大家的隐私吧。你可以指一件物品，问问它的颜色或形状。",
                    "sources": [], "options": [], "query": ""}
        pixel = round(point.x * (frame.width - 1)), round(point.y * (frame.height - 1))
    is_retry_cmd = bool(question and not point.rename and _RETRY_COMMAND.fullmatch(question))
    drill = (previous if point.rename and previous and previous.get("sub_detail")
             and question == previous.get("sub_detail_query") else None)
    if point.rename:
        # A correction starts a new topic even at the same pixel. The prior
        # answer belongs to the old label and cannot ground the next question.
        previous = prior_answer = None
    if inspiration is not None:
        # The card illustration is decorative. Ground both the initial question
        # and later turns in the selected topic without running photo recognition.
        detail = {"status": "recognized", "label": inspiration.label, "object": ""}
        if is_retry_cmd:
            question = session.last_question or inspiration.title
        if previous and prior_answer:
            detail["previous_explanation"] = prior_answer
    elif drill:
        detail = _drill_detail(drill)
        question = ""
    elif is_retry_cmd:
        # Repeat the failed follow-up when there is one, otherwise retry the
        # lookup for this point without sending the command to the narrator.
        question = session.last_question if session.last_status in {"unavailable", "no_match"} else ""
        if previous and previous.get("status") == "recognized":
            detail = dict(previous)
            if question and prior_answer:
                detail["previous_explanation"] = prior_answer
            if not question:
                prior_answer = None
        else:
            previous = None
            detail = None
            await run.progress("stage", {"stage": "vision"})
            with timed("vision"):
                explored_objects = set(session.memory.photo_items)
                detail = await get_detail(frame, point, "", explored_objects=explored_objects)
    elif previous and question and previous["status"] == "recognized":
        detail = dict(previous)
        if prior_answer:
            detail["previous_explanation"] = prior_answer
    elif previous and question and question in previous.get("candidates", []):
        context = previous.get("candidate_objects", {}).get(question, previous.get("object", ""))
        detail = {**previous, "status": "recognized", "label": question, "object": context, "confirmed": True}
        question = ""
    else:
        hint = question if point.rename or (previous and previous["status"] != "recognized") else ""
        detail = _selected_hotspot(frame, point)
        if detail is None and point.interaction == "direct" and not hint and not point.zoomed:
            detail = frame.labels.get(pixel)
            if detail and detail.get("sub_detail") and detail["label"] in session.memory.photo_items:
                # The same tap can reuse the validated part and its own box.
                detail = _drill_detail(detail) if detail.get("point_target") == "object" else None
        if detail is None:
            await run.progress("stage", {"stage": "vision"})
            with timed("vision"):
                async with session.detail_turn(frame, run):
                    explored_objects = set(session.memory.photo_items)
                    detail = await get_detail(frame, point, hint, explored_objects=explored_objects)
        if hint:
            question = ""
            if detail.get("method") != "child_confirmed" or detail["status"] != "recognized":
                detail = {**detail, "status": "unclear", "label": "", "candidates": [],
                          "prompt": "可以填一个物品或部位的名字，也可以再指一处。"}
        elif point.interaction == "direct":
            if detail["status"] == "needs_confirmation":
                detail = {**detail, "status": "unclear", "label": "", "candidates": [],
                          "prompt": "从这个角度，看山只看到了它的一小部分，还没认出来。"}
        elif detail["status"] == "recognized":
            label = detail["label"]
            detail = {**detail, "status": "needs_confirmation", "candidates": [label],
                      "prompt": f"你想了解的是{label}吗？"}
    visual = None
    visual_intent = ""
    if frame is not None and question and previous and not inspiration and not point.rename:
        visual_intent = photo_followup.visual_intent(detail, question)
        if visual_intent:
            run.recognized = (detail, question, prior_answer)
            await run.progress("stage", {"stage": "vision"})
            with timed("followup_vision"):
                visual = await photo_followup.observe(frame.data, point, detail, question)
            run.check_current()
            if visual and visual[0] != detail["label"]:
                # A neighbouring subject has its own source. Never carry over
                # the previous author's evidence or bounding box to it.
                subject = visual[0]
                owner = detail.get("object") or detail["label"]
                detail = {"label": subject, "status": "recognized", "method": "point_name",
                          "object": owner if owner != subject and subject == detail.get("sub_detail") else ""}
                prior_answer = None
    scene_terms = frame.native_cache.scene_terms if frame is not None else []
    status = detail["status"]
    result = {
        "version": point.version, "selection": point.selection,
        "detail": detail.get("label", ""), "region": detail.get("bbox"),
        "mode": "observation", "narration": "none", "sources": [], "options": [], "query": "",
    }
    explanation = None
    matched = False
    if status == "recognized":
        run.recognized = (detail, question, prior_answer)
        if detail.get("point_target") == "part" and detail.get("object"):
            result["object_name"] = detail["object"]
        await run.progress("recognized", {"detail": result["detail"], "region": result["region"]})
        key = (detail.get("object", ""), detail["label"], detail.get("scene_context", ""),
               detail.get("domain", ""), point.live_capture, detail.get("point_target"))
        persona = session.memory.persona
        content_style = persona.content_style
        preferred_kind = content_style if content_style in {"science", "story"} else ""
        cached_telling = (
            session.first_tellings.get(key)
            if (not question and not is_retry_cmd and not preferred_kind)
            else None
        )
        explanation = cached_telling
        if visual_intent == "look":
            explanation = _photo_answer(visual)
            if not visual:
                result["visual_issue"] = "unclear"
        if explanation is None:
            query_detail = dict(detail)
            if (not question and detail.get("point_target") == "part"
                    and detail.get("point_hierarchy") and detail.get("object")):
                query_detail["allow_owner_context"] = True
            if preferred_kind:
                query_detail["preferred_kind"] = preferred_kind
            query_detail["persona_style"] = content_style
            query_detail["live_capture"] = point.live_capture
            if question and previous and not is_retry_cmd:
                from backend.agents.narration_audit import specific_followup
                prior_question = session.last_question
                if not specific_followup(question):
                    prior_question = next((
                        turn["question"] for turn in reversed(session.memory.photo_turns)
                        if turn["detail"] == detail["label"] and turn["question"]
                        and turn.get("narration") not in {"attribution", "visual_observation"}
                        and specific_followup(turn["question"])
                    ), "")
                if prior_question and safe_followup_context(prior_question):
                    query_detail["prior_question"] = prior_question
            if point.emotion:
                query_detail["emotion"] = point.emotion
            if question or session.memory.long_term or session.memory.treasure_history:
                photo_ctx = session.memory.build_photo_context(
                    detail["label"], question, scene_terms or detail.get("scene_context", ""))
                if photo_ctx:
                    query_detail["photo_context"] = photo_ctx
            # Keep the request deadline server-side. The search and narration
            # layers share it with recognition, even after waiting in the queue.
            query_detail["deadline"] = run.deadline
            # Only the general question goes to search and narration. Keep
            # the observed location out of third-party prompts and citations.
            reason = photo_followup.location_and_reason(question) if visual_intent == "cause" else None
            explanation = await explain_detail(query_detail, reason[1] if reason else question, on_progress=run.progress)
            if reason and not visual and explanation["status"] in {"matched", "fallback"}:
                result["visual_note"] = "照片里的具体位置我没看清。"
            if visual and visual_intent == "cause":
                if explanation["status"] in {"matched", "fallback"}:
                    # Keep the observation separate from the cited claim.
                    result["visual_note"] = visual[1]
                else:
                    explanation = _photo_answer(visual, cause_unknown=True)
        source = explanation.get("source")
        if isinstance(source, dict):
            traced = attach_source_md5(source)
            if traced is not source:
                source = traced
                explanation = {**explanation, "source": source}
        matched = explanation["status"] == "matched" and source is not None
        is_fallback = (
            explanation["status"] == "fallback"
            and source is None
            and explanation.get("narration") == "third_party_ai"
        )
        observed = (explanation["status"] == "observed" and source is None
                    and explanation.get("narration") == "visual_observation")
        result.update(status="ok" if (matched or is_fallback or observed) else (
            "unavailable" if explanation["status"] == "unavailable" else "no_match"),
            text=explanation["text"], mode=explanation["kind"], narration=explanation.get("narration", "none"),
            sources=[source] if matched else [], query=explanation.get("query", ""))
        if explanation.get("source_subject"):
            result["source_subject"] = explanation["source_subject"]
        if result.get("visual_note"):
            # Only the general explanation carries a citation.
            result["text"] = result["visual_note"] + "说到原因，" + result["text"]
        if result["status"] == "unavailable" and explanation.get("search_access_unavailable"):
            result["search_access_unavailable"] = True
        if matched and isinstance(source, dict) and source.get("source_md5"):
            result["source_md5"] = source["source_md5"]
        if matched and explanation.get("zhihu_question"):
            result["zhihu_question"] = explanation["zhihu_question"]
            result["zhihu_question_url"] = explanation.get("zhihu_question_url", "")
        if matched and explanation.get("perspectives"):
            active_id = explanation.get("active_perspective_id", "p0")
            result["perspectives"] = _public_perspectives(explanation["perspectives"], active_id)
    else:
        cached_telling = None
        result.update(status="clarify" if status == "needs_confirmation" else "unclear",
                      options=detail.get("candidates", []),
                      text=detail.get("prompt") or "可以告诉我你指的细节叫什么吗？")
        if result["status"] == "unclear" and detail.get("vision_unavailable"):
            result["vision_unavailable"] = True
    from backend.agents.guide_dialogue import _other_scene_hint, build_followups, build_guidance
    from backend.agents.zhida_narrator import generate_companion_framing, qwen_followup_available, sourced_guide
    photo_issue = detail.get("photo_quality", "ok")
    if photo_issue != "ok":
        result["photo_quality"] = photo_issue
    sub_detail = detail.get("sub_detail", "") if not question else ""
    if sub_detail:
        result["sub_detail"] = sub_detail
        result["sub_detail_query"] = detail.get("sub_detail_query") or sub_detail
    run.check_current()
    guide = ""
    if result["status"] == "ok" and result["narration"] != "attribution":
        guide_ok = explanation.get("guide_ok", True)
        guide = explanation.get("guide", "") if guide_ok else ""
        if matched and guide and not sourced_guide(guide, result["text"], result["detail"]):
            guide = ""
            explanation = {**explanation, "guide": ""}
        if (guide_ok and not guide and result["narration"] not in {"third_party_ai", "visual_observation"}
                and run.memory_generation == session.memory_generation and qwen_followup_available()):
            prev_items = [item for item in session.memory.photo_items if item and item != result["detail"]]
            other_item = _other_scene_hint(result["detail"], scene_terms)
            need_intro = (not question and cached_telling is None
                          and result["narration"] in {"zhida", "qwen", "excerpt"})
            # Optional framing must not consume the last second of an audited answer.
            intro = ""
            # A verified answer should not wait another full provider call for
            # optional banter. Follow-ups already had a chance to supply a guide.
            if not question and asyncio.get_running_loop().time() < run.deadline - 1:
                try:
                    async with asyncio.timeout_at(min(run.deadline - 1, asyncio.get_running_loop().time() + 1.8)):
                        intro, guide = await generate_companion_framing(
                            label=result["detail"],
                            spoken_text=result.get("text", ""),
                            mode=result["mode"],
                            # A creative definition is not part of the checked
                            # passage. For Qwen, introduce only the visual label.
                            need_intro=need_intro and result["narration"] != "qwen",
                            sub_detail=sub_detail,
                            other_item=other_item,
                            prev_item=prev_items[-1] if prev_items else "",
                            persona_style=session.memory.persona.content_style,
                            pace=session.memory.persona.prompt_pace,
                            emotion=point.emotion,
                            live_capture=point.live_capture,
                        )
                except TimeoutError:
                    pass
            # Framing arrives after the audited telling. Check both fields before
            # concatenating, caching or recording them in conversation memory.
            framing = audit_narration_rules(text=intro or result["text"], guide=guide,
                                            live_capture=point.live_capture)
            if not framing.passed or result["narration"] == "qwen":
                intro = ""
            if not framing.guide_ok:
                guide = ""
            elif matched:
                guide = sourced_guide(guide, result["text"], result["detail"], sub_detail,
                                      other_item, prev_items[-1] if prev_items else "")
            if not intro and need_intro and result["detail"] and not result["text"].startswith(f"这是{result['detail']}"):
                intro = f"这是{result['detail']}。"
            if intro and not result["text"].startswith(intro):
                result["text"] = intro + result["text"]
                if isinstance(explanation, dict):
                    explanation = {**explanation, "text": result["text"], **({"guide": guide} if guide else {})}
            elif guide and isinstance(explanation, dict):
                explanation = {**explanation, "guide": guide}
    run.check_current()
    if inspiration and result["status"] == "no_match":
        guide = "还没找到能回答这个问题的原文。你可以换个问法，或点另一张卡片。"
    # 设备不可用时正文已有填名提示，不能在朗读中又让孩子放大、重拍。
    if (not guide and not result.get("visual_issue") and not result.get("vision_unavailable")
            and not result.get("search_access_unavailable")):
        guide = build_guidance(
            status=result["status"], mode=result["mode"], label=result["detail"],
            question=question, narration=result["narration"],
            scene_terms=scene_terms, photo_issue=photo_issue,
            persona=session.memory.persona, emotion=point.emotion,
            photo_items=session.memory.photo_items, sub_detail=sub_detail,
            live_capture=point.live_capture,
        )
    remember = run.memory_generation == session.memory_generation
    if remember and status == "recognized" and not detail.get("private_text") and not question:
        if session.memory.quest_matches(result["detail"]):
            result["quest_matched"] = True
        if (result["status"] == "ok" and not session.memory.photo_turns
                and session.memory.persona.prompt_pace != "quiet"):
            # Initial narrations are evidence-only. Put a brief greeting in the
            # guide, never in the source, cached telling, or search query.
            if result.get("quest_matched"):
                guide = "和我们的寻宝目标对上了！" + guide
            elif session.memory.treasure_history:
                hits = session.memory.recall_relevant(result["detail"])
                if hits and hits[0]["kind"] == "treasure" and hits[0]["matched_item"]:
                    guide = f"我还记得寻宝时找到过的「{hits[0]['matched_item']}」。" + guide
    if result["status"] == "ok" and remember:
        session.memory.record_turn(
            detail=result["detail"], question=question, text=result["text"],
            guide=guide, mode=result["mode"], narration=result["narration"],
            scene_terms=scene_terms, emotion=point.emotion,
            observe=cached_telling is None,
        )
    if remember:
        session.last_status = result["status"]
        session.last_question = _safe_question(question)
    if guide:
        result["guide"] = guide
    if result["status"] == "ok":
        fb_followups = (
            explanation.get("followups")
            if isinstance(explanation, dict) and result["narration"] == "third_party_ai"
            else None
        )
        result["followups"] = fb_followups or build_followups(
            result["mode"], result["detail"], question,
            narration=result["narration"], persona=session.memory.persona,
        )
    _keep_point(session, point, detail, question)
    if not remember:
        return result
    # Keep the last grounded narration after an outage, an unanswerable question,
    # or a request to see the source. Later questions can still refer to that turn.
    session.explanation = prior_answer
    if (matched or (result["status"] == "ok" and result["narration"] in {"third_party_ai", "visual_observation"}
                    and not explanation.get("source_inquiry"))) and result["narration"] != "attribution":
        repeating_excerpt = (matched and result["narration"] == "excerpt" and prior_answer
                             and explanation["source"] == prior_answer.get("source"))
        if not repeating_excerpt:
            session.explanation = explanation
        if (matched and not question and result["narration"] in {"zhida", "qwen"}
                and content_style == session.memory.persona.content_style):
            if key not in session.first_tellings and len(session.first_tellings) >= 32:
                del session.first_tellings[next(iter(session.first_tellings))]
            session.first_tellings[key] = {k: v for k, v in explanation.items() if k != "guide"}
    # 其他视角也走同一讲解通道，提前生成以减少切换时的等待。
    if matched and isinstance(session.explanation, dict) and session.explanation.get("perspectives"):
        _warm_perspectives(
            session, session.explanation["perspectives"],
            result.get("source_subject") or (session.detail or {}).get("label") or result.get("detail") or "这个细节",
            session.explanation.get("query", ""),
        )
    if not question or session.last_question:
        session.save_answer(result)
        if "dialogue" in result:
            # The UI otherwise fetches this same public snapshot after each answer.
            return {**result, "memory": session.memory.to_public_dict()}
    return result


def _validate_point(point: Point, session: Session) -> Inspiration | None:
    if point.rename and (point.interaction != "direct" or not point.question.strip()):
        raise HTTPException(422, "请输入要改成的物品或部位名称。")
    if point.inspiration:
        if point.rename or point.live_capture or point.zoomed or point.interaction != "direct":
            raise HTTPException(422, "灵感问题不需要选图或改名。")
        if point.version > session.version:
            from backend.agents.zhihu_search import inspiration_label
            label = inspiration_label(point.inspiration)
            if not label:
                raise HTTPException(422, "这张灵感卡已更新，请刷新后再试。")
            return Inspiration(point.inspiration, label)
        if session.inspiration is None or session.inspiration.title != point.inspiration:
            raise stale()
    elif session.frame is None:
        raise stale()
    if point.version != session.version or point.selection < session.selection:
        raise stale()
    if point.selection == session.selection and point != session.operation:
        raise stale()
    if (point.interaction == "direct" and point.question.strip() and not point.rename
            and session.inspiration is None and session.point != (point.x, point.y)):
        raise stale()
    return None


def start_point(point: Point, session: Session, *, deadline=None) -> PointRun:
    if session.run is not None and point == session.operation:
        return session.run
    card = _validate_point(point, session)
    if card is not None:
        session.switch_subject(point.version, card)
    same_detail = bool(point.question.strip()) and (
        session.inspiration is not None or session.point == (point.x, point.y)
    )
    previous = session.detail if same_detail else None
    answer = session.explanation if same_detail else None
    session.interrupt()
    session.active_answer = None
    if not same_detail:
        session.forget_detail()
    session.selection = point.selection
    session.operation = point
    session.run = PointRun(session, point, previous, answer, deadline=deadline)
    return session.run


async def admit_point(point: Point, session: Session, request: Request) -> PointRun:
    if session.run is not None and point == session.operation:
        return session.run
    queue = session.point_queue
    if queue.running < queue.limit and not queue.waiting:
        return queue.start(point, session)
    # Reject bad or stale selections immediately. Revalidate after the wait
    # before changing the subject, the active explanation or any memory.
    _validate_point(point, session)
    pending = session.waiting_point
    if pending is not None:
        if point == pending.point:
            return await pending.wait(request)
        if (point.version, point.selection) <= (pending.point.version, pending.point.selection):
            raise stale()
        pending.remove()
    if len(queue.waiting) >= queue.backlog:
        raise _points_busy()
    pending = WaitingPoint(point, session)
    queue.wake_next()
    return await pending.wait(request)


@router.post("/point")
async def submit_point(point: Point, request: Request, response: Response, session: Session = Depends(current_session)):
    run = await admit_point(point, session, request)
    trace_header = {"X-PointAtlas-Trace": run.timing.trace}
    response.headers.update(trace_header)
    async with run.reader(session):
        try:
            return await run.result()
        except HTTPException as exc:
            # FastAPI constructs a new response for an exception.
            raise HTTPException(exc.status_code, exc.detail, headers={**(exc.headers or {}), **trace_header}) from exc


def sse(event, data):
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def point_events(run: PointRun, cached: bool):
    cursor = 0
    try:
        while not run.interrupted:
            if cursor < len(run.events):
                event, data = run.events[cursor]
                cursor += 1
                if not cached or event == "recognized":
                    yield sse(event, data)
            elif run.terminal.is_set():
                break
            else:
                run.changed.clear()
                try:
                    await asyncio.wait_for(run.changed.wait(), timeout=8.0)
                except TimeoutError:
                    if not run.interrupted and not run.task.done():
                        yield ": keepalive\n\n"
        result = await run.result()
        yield sse("result", result)
    except HTTPException as exc:
        yield sse("error", {"status": exc.status_code, "detail": exc.detail})


class PointStream(StreamingResponse):
    def __init__(self, session, run):
        self.session = session
        self.run = run
        super().__init__(point_events(run, cached=run.task.done()),
                         media_type="text/event-stream",
                         headers={"X-Accel-Buffering": "no", "X-PointAtlas-Trace": run.timing.trace})

    async def __call__(self, scope, receive, send):
        async with self.run.reader(self.session, stream=True):
            # Watch receive even on ASGI 2.4+, where a blocked provider may leave
            # no outgoing writes on which to detect a disconnect.
            async with create_task_group() as group:
                async def watch_disconnect():
                    await self.listen_for_disconnect(receive)
                    group.cancel_scope.cancel()

                group.start_soon(watch_disconnect)
                try:
                    await self.stream_response(send)
                except OSError:
                    pass  # ASGI send on a closed connection.
                finally:
                    group.cancel_scope.cancel()
                    with CancelScope(shield=True):
                        await self.body_iterator.aclose()


@router.post("/point/stream")
async def stream_point(point: Point, request: Request, session: Session = Depends(current_session)):
    return PointStream(session, await admit_point(point, session, request))


def _strip_author_for_speech(text: str, answer: dict) -> str:
    """Keep Zhihu author attribution visible in UI text, but omit author/article meta-words in spoken TTS for immersion."""
    if answer.get("narration") == "attribution":
        return text
    cleaned = text
    authors = [
        str(src.get("author") or "").strip()
        for src in (answer.get("sources") or [])
        if isinstance(src, dict) and str(src.get("author") or "").strip()
    ]
    author_patterns = [re.escape(a) for a in dict.fromkeys(authors)]
    if not author_patterns and answer.get("narration") in {"zhida", "qwen", "excerpt"}:
        author_patterns.append(r"[^，。！？：:\s]{1,32}")
    for pat in author_patterns:
        cleaned = re.sub(rf"结合知乎作者{pat}的(?:解释|分享)来说[，,：:]\s*", "", cleaned)
        cleaned = re.sub(rf"知乎作者{pat}(?:这样解释|写过这样一段经历|说的是原文里的那张照片)[。.]?\s*", "", cleaned)
        cleaned = re.sub(rf"知乎作者{pat}在《[^《》]{{1,45}}》里讲了这样一个例子[。.]?\s*", "", cleaned)
        cleaned = re.sub(rf"知乎作者{pat}介绍过(?:一件叫《[^《》]{{1,30}}》的作品|这样一个例子)[。.]?\s*", "", cleaned)
        cleaned = re.sub(
            rf"知乎作者{pat}写道[：:]\s*“(.+)”[。.]?\s*$",
            lambda m: m[1] if m[1].endswith(("。", "！", "？", ".", "!", "?")) else m[1] + "。",
            cleaned, flags=re.S,
        )
        cleaned = re.sub(rf"知乎作者{pat}写道[：:]\s*", "", cleaned)
    # Also remove residual meta-references ("作者", "原文") in the remaining body so speech feels natural.
    cleaned = re.sub(r"在(?:这位)?作者(?:讲的|提到的|写到的)?这个例子里[，,]?", "在这个例子里，", cleaned)
    cleaned = re.sub(r"原文把([^，。！？]{1,8})比作", r"有人把\1比作", cleaned)
    cleaned = re.sub(r"原文(?:里|中)?(?:说|写道|提到|讲到|写着)[，,：:]?\s*", "", cleaned)
    # Replace standalone "这位作者" / "作者" (but not "知乎作者讲过" if kept in legacy unit tests).
    replaced_once = False

    def _replace_author(match):
        nonlocal replaced_once
        if not replaced_once:
            replaced_once = True
            return "有位朋友"
        return "这位朋友"

    cleaned = re.sub(r"(?<!知乎)(?<![创原合著改译写编])(?:这位)?作者(?=说|写|提到|讲|分享|介绍|解释|回忆|认为|发现|举例|告诉|在|觉得)", _replace_author, cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned or text


async def _synthesize_speech(spoken: str, gate: SpeechSlots, *,
                             continuation: bool = False, trim_trailing: bool = False) -> bytes:
    provider = speech_provider()
    # Give simultaneous requests a chance to submit first clips before the
    # speculative tasks consume idle capacity.
    if continuation:
        await asyncio.sleep(0)
    async with gate.slot(continuation=continuation):
        if provider == "loopback":
            try:
                async with asyncio.timeout(25):
                    return await fetch_remote_speech(spoken)
            except TimeoutError:
                raise HTTPException(503, "定制语音暂时不可用。") from None
        if provider == "bailian":
            try:
                if continuation or trim_trailing:
                    return await fetch_bailian_speech(
                        spoken, MAX_SPEECH_BYTES,
                        trim_leading=continuation, trim_trailing=trim_trailing,
                    )
                return await fetch_bailian_speech(spoken, MAX_SPEECH_BYTES)
            except (httpx.HTTPError, TimeoutError, ValueError):
                raise HTTPException(503, "定制语音暂时不可用。") from None
        raise HTTPException(503, "定制语音暂时不可用。")


async def _wait_for_speech(request: Request, session: Session, primary: asyncio.Task,
                           prefetch: list[asyncio.Task]):
    """A stopped browser must not keep paying for unobserved synthesis."""
    if primary.done():
        return primary.result()

    async def disconnected():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    readers = session.speech_readers
    readers[primary] = readers.get(primary, 0) + 1
    watcher = asyncio.create_task(disconnected())
    try:
        ready, _ = await asyncio.wait((primary, watcher), return_when=asyncio.FIRST_COMPLETED)
        if primary not in ready:
            raise stale()
        return primary.result()
    finally:
        watcher.cancel()
        readers[primary] -= 1
        if not readers[primary]:
            del readers[primary]
            if not primary.done() or primary.cancelled() or primary.exception() is not None:
                # Another request may already be listening to a prefetched part.
                for task in (primary, *prefetch):
                    if task not in readers and not task.done() and not task.cancelling():
                        task.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.post("/speech")
async def speak_answer(selection: SpeechSelection, request: Request, session: Session = Depends(current_session)):
    if not remote_speech_enabled():
        raise HTTPException(404)
    run = session.run
    answer = await session.completed_answer(selection)
    active = session.active_answer
    if active is not None and active[:2] == (selection.version, selection.selection):
        answer = active[2]

    def superseded():
        # Switching authors replaces the narration without changing the point.
        return session.run is not run or session.active_answer is not active

    raw_text = (answer.get("text") or "").strip()
    if answer.get("status") not in {"ok", "unclear", "no_match", "unavailable", "clarify"} or not 0 < len(raw_text) <= MAX_SPEECH_CHARS:
        raise HTTPException(422, "当前内容暂不支持语音生成。")
    text = _strip_author_for_speech(raw_text, answer)
    raw_guide = (answer.get("guide") or "").strip()
    guide = raw_guide if raw_guide and len(text) + len(raw_guide) + 1 <= MAX_SPEECH_CHARS else ""
    gate = request.app.state.remote_speech

    if selection.segment is None:
        # Legacy playback and first clips share the same queue.
        segments = [f"{text} {guide}" if guide else text]
    else:
        segments = split_speech_segments(text, guide)
        if selection.segment >= len(segments):
            raise HTTPException(404, "语音分段不存在。")

    def ensure_segment(idx: int | None) -> asyncio.Task:
        key = (selection.version, selection.selection, idx)
        existing = session.speech_tasks.get(key)
        if existing is not None and not existing.cancelled() and not existing.cancelling():
            if not existing.done() or existing.exception() is None:
                return existing
        index = 0 if idx is None else idx
        task = asyncio.create_task(_synthesize_speech(
            segments[index], gate, continuation=index > 0, trim_trailing=index < len(segments) - 1,
        ))
        session.speech_tasks[key] = task
        session.track(task)

        def discard_uncached(done):
            failed = done.cancelled() or done.exception() is not None
            if (idx is None or failed) and session.speech_tasks.get(key) is done:
                del session.speech_tasks[key]

        task.add_done_callback(discard_uncached)
        return task

    primary = ensure_segment(selection.segment)
    # Under load the client will still request continuations when clip 0
    # arrives. Duplicate readers share both the clip and any pending prefetches.
    tails = range(1, len(segments)) if selection.segment == 0 else ()
    prefetch = [ensure_segment(i) for i in tails if not gate.locked()
                or (selection.version, selection.selection, i) in session.speech_tasks]

    try:
        wav = await _wait_for_speech(request, session, primary, prefetch)
    except asyncio.CancelledError:
        if not asyncio.current_task().cancelling() and superseded():
            raise stale() from None
        raise
    except HTTPException:
        if superseded():
            raise stale() from None
        raise
    except Exception:
        if superseded():
            raise stale() from None
        raise HTTPException(503, "定制语音暂时不可用。") from None
    if superseded():
        raise stale()
    if selection.segment is None:
        return Response(wav, media_type="audio/wav")
    headers = {
        "X-PointAtlas-Speech-Segments": str(len(segments)),
        "X-PointAtlas-Speech-Index": str(selection.segment),
        "X-PointAtlas-Speech-Chars": str(len(segments[selection.segment])),
    }
    return Response(wav, media_type="audio/wav", headers=headers)


@router.post("/asr")
async def transcribe_voice(request: Request, session: Session = Depends(current_session)):
    if not remote_asr_enabled():
        raise HTTPException(404)
    stamp = session.version, session.selection
    async with request.form(max_files=1, max_fields=0) as form:
        audio = form.get("audio")
        if not isinstance(audio, UploadFile):
            raise HTTPException(422, "请先录一段语音再发送。")
        raw = await audio.read(MAX_ASR_BYTES + 1)
        declared = audio.content_type or ""
    if not raw or len(raw) > MAX_ASR_BYTES:
        raise HTTPException(413 if raw else 422, "语音太长或为空，请说 15 秒以内的话。")
    gate = request.app.state.remote_asr
    if session.closed or stamp != (session.version, session.selection):
        raise stale()
    busy = "语音识别正在忙，稍等一下再说吧。"
    if session.asr_task is not None:
        raise HTTPException(429, busy, headers={"Retry-After": "1"})

    async def transcribe():
        # Register the task before queueing it so stop, a new picture or a
        # disconnect can cancel a waiting recording as well as a running one.
        try:
            # RequestLimits bounds ASR + image uploads at 24 and the session
            # admits only one recording. Allow four waves ahead of a 20-person
            # burst at the default four slots without increasing provider load.
            async with asyncio.timeout(12):
                await gate.acquire()
        except TimeoutError:
            raise HTTPException(429, busy, headers={"Retry-After": "2"}) from None
        try:
            if session.closed or stamp != (session.version, session.selection):
                raise stale()
            return await transcribe_bailian_asr(raw, declared)
        finally:
            gate.release()

    task = asyncio.create_task(transcribe())
    session.asr_task = task
    session.track(task)

    async def cancel_on_disconnect():
        while (await request.receive())["type"] != "http.disconnect":
            pass
        task.cancel()

    try:
        async with create_task_group() as group:
            group.start_soon(cancel_on_disconnect)
            try:
                result, = await asyncio.gather(task, return_exceptions=True)
            finally:
                group.cancel_scope.cancel()
    finally:
        session.asr_task = None
    if isinstance(result, asyncio.CancelledError) or session.closed or stamp != (session.version, session.selection):
        raise stale()
    if isinstance(result, ValueError):
        raise HTTPException(422, "这段语音没能读懂，可以靠近麦克风再说一次。")
    if isinstance(result, (AsrUnavailable, httpx.HTTPError, TimeoutError)):
        raise HTTPException(503, "语音识别暂时不可用，可以直接打字提问。")
    if isinstance(result, BaseException):
        raise result
    return result


@router.get("/memory")
async def get_memory(session: Session = Depends(current_session)):
    return {
        "memory": session.memory.to_public_dict(),
        "welcome": session.memory.welcome_for_new_photo(),
    }


@router.post("/memory")
async def sync_memory(body: MemorySync, session: Session = Depends(current_session)):
    effect = None
    if body.reset:
        # Queued work has not captured a memory generation yet. Discard it
        # so a pre-reset click cannot repopulate the new, empty journal.
        if session.waiting_point is not None:
            session.waiting_point.remove()
        session.custom_sources.clear()
        session.memory_generation += 1
        session.dialogue = None
        session.active_answer = None
        session.memory.reset()
        session.cancel_perspective_warm()
        session.quiz_cache.clear()
        session.first_tellings.clear()
        session.explanation = None
        session.last_status = session.last_question = ""
    else:
        state = body.model_dump(include={"long_term", "persona", "treasure_history"}, exclude_none=True)
        if state:
            session.memory.load_client_state(state)
            if body.persona is not None:
                session.first_tellings.clear()
        if body.clear_active_quest:
            session.memory.active_quest = None
        elif body.active_quest is not None:
            # A client-supplied author cannot establish attribution. Only trust a
            # previously retrieved map entry with the same identity and target.
            quest = body.active_quest
            key = (quest.get("id"), quest.get("target"))
            author = ""
            if all(isinstance(value, str) for value in key):
                author = session.custom_sources.get(key, "")
                for item in (treasure_map._cache or {}).get("items", ()):
                    if (item["id"], item["target"]) == key and item.get("zhihu_ready"):
                        author = item.get("zhihu_author", "")
                        break
            session.memory.set_active_quest(quest, verified_author=author)
        if body.treasure_event is not None:
            effect = session.memory.record_treasure_found(body.treasure_event)
            if effect["added"]:
                session.first_tellings.clear()
        if body.override_style is not None or body.override_pace is not None:
            session.memory.persona.apply_overrides(
                override_style=body.override_style,
                override_pace=body.override_pace,
            )
            session.first_tellings.clear()
    result = await get_memory(session)
    if effect is not None:
        result["treasure_effect"] = effect
    return result


@router.post("/stop")
async def stop(selection: Selection, session: Session = Depends(current_session)):
    if session.waiting_point is not None:
        waiting = session.waiting_point.point
        if selection.version != waiting.version or selection.selection <= waiting.selection:
            raise stale()
        if waiting.version != session.version:
            # This card never replaced the previous photo or topic.
            session.waiting_point.remove()
            return {"ok": True}
    if selection.version != session.version or selection.selection < session.selection:
        raise stale()
    if selection.selection == session.selection and session.operation is not None:
        raise stale()
    session.interrupt()
    session.selection = selection.selection
    return {"ok": True}


def _warm_perspectives(session: Session, perspectives: list, label: str, query: str):
    """后台串行准备其他视角的讲述，只在当前图片和选择仍有效时缓存。"""
    active_id = (session.explanation or {}).get("active_perspective_id", "p0")
    pending = [
        p for p in perspectives or ()
        if isinstance(p, dict) and p.get("id") and p.get("evidence") and p.get("author")
        and p["id"] != active_id
    ]
    if not pending:
        return
    key_base = (session.version, session.selection)
    style = session.memory.persona.content_style
    live = session.live_capture
    generation = session.memory_generation

    def expired():
        return (session.closed or (session.version, session.selection) != key_base
                or session.memory_generation != generation)

    async def warm_all():
        # Delay and serialize background perspective warming so it never collides
        # with an immediate user follow-up or triggers Zhihu QPS rate limiting.
        await asyncio.sleep(1.5)
        for idx, p in enumerate(pending):
            if expired():
                return
            if idx > 0:
                await asyncio.sleep(0.8)
            out = None
            for attempt in (0, 1):
                if expired():
                    return
                try:
                    out = await explain_perspective_source(p, label, query=query, persona_style=style, live_capture=live)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    LOG.warning("perspective_warm failed attempt=%s error=%s", attempt, type(error).__name__)
                    out = None
                if isinstance(out, dict) and out.get("status") == "matched":
                    break
                if attempt == 0:
                    LOG.info("perspective_warm retry")
                    await asyncio.sleep(0.8)
            if expired():
                return
            if isinstance(out, dict) and out.get("status") == "matched":
                session.perspective_cache[(key_base[0], key_base[1], str(p["id"]))] = out

    task = asyncio.create_task(warm_all())
    session.track(task)
    session.perspective_tasks.append(task)


@router.post("/perspective")
async def switch_perspective(body: PerspectiveRequest, session: Session = Depends(current_session)):
    """Switch to another real Zhihu author perspective from the current search batch."""
    run = session.run
    if not isinstance(session.explanation, dict):
        raise stale()
    previous = session.explanation
    base = dict(await session.completed_answer(body))
    # These describe the prior turn. Never replay stale client memory when
    # switching authors or carry the previous confirmation into a new reply.
    base.pop("memory", None)
    base.pop("dialogue", None)
    if not base.get("sources"):
        raise stale()
    perspectives = previous.get("perspectives") or []
    picked = next((p for p in perspectives if isinstance(p, dict) and p.get("id") == body.perspective_id), None)
    if picked is None:
        raise HTTPException(404, "未找到对应的知乎视角。")
    selected = (session.detail or {}).get("label") or base.get("detail") or "这个细节"
    label = base.get("source_subject") or selected
    query = previous.get("query", "")
    live = session.live_capture
    cache_key = (body.version, body.selection, body.perspective_id)
    explanation = session.perspective_cache.get(cache_key)
    if explanation is None:
        explanation = await explain_perspective_source(
            picked, label, query=query,
            persona_style=session.memory.persona.content_style,
            live_capture=live,
        )
    if session.closed or session.run is not run or session.explanation is not previous:
        raise stale()
    source = explanation.get("source")
    if isinstance(source, dict):
        traced = attach_source_md5(source)
        if traced is not source:
            source = traced
            explanation = {**explanation, "source": source}
    matched = explanation.get("status") == "matched" and source is not None
    if not matched:
        raise HTTPException(422, explanation.get("text") or "这个视角暂时无法讲述。")
    session.perspective_cache[cache_key] = explanation
    if label != selected:
        explanation = {**explanation, "text": f"这一篇也讲的是{label}。{explanation['text']}"}
    base.update(
        status="ok",
        text=explanation["text"],
        mode=explanation["kind"],
        narration=explanation.get("narration", "zhida"),
        sources=[source],
        perspectives=_public_perspectives(perspectives, body.perspective_id),
    )
    base.pop("source_md5", None)
    if source.get("source_md5"):
        base["source_md5"] = source["source_md5"]
    from backend.agents.guide_dialogue import build_followups, build_guidance
    base["guide"] = build_guidance(
        status="ok", mode=base["mode"], label=label, narration=base["narration"],
        question=session.last_question, persona=session.memory.persona, live_capture=live,
        photo_items=session.memory.photo_items, sub_detail=base.get("sub_detail", ""),
        scene_terms=session.frame.native_cache.scene_terms if session.frame is not None else [],
    )
    base["followups"] = build_followups(
        base["mode"], label, session.last_question, narration=base["narration"], persona=session.memory.persona,
    )
    session.explanation = {
        **previous,
        "guide": base["guide"],
        "kind": explanation["kind"],
        "text": explanation["text"],
        "source": source,
        "narration": explanation.get("narration", "zhida"),
        "active_perspective_id": body.perspective_id,
    }
    session.memory.replace_photo_answer(detail=selected, text=base["text"], guide=base["guide"], mode=base["mode"])
    session.cancel_speech()
    session.active_answer = (body.version, body.selection, base)
    session.save_answer(base)
    return base


@router.post("/hotspots")
async def discover_hotspots(body: HotspotsRequest, session: Session = Depends(current_session)):
    """Scan the current uploaded photo once for 3-4 interactive curiosity hotspots."""
    if body.version != session.version or session.frame is None:
        raise stale()
    frame = session.frame
    if frame.example:
        return {"version": body.version, "example": frame.example, "hotspots": explore_example.hotspots()}
    if frame.hotspots is None:
        hotspots = await scan_frame_hotspots(frame)
        if session.closed or body.version != session.version or session.frame is not frame:
            raise stale()
        frame.hotspots = hotspots
    return {"version": body.version, "hotspots": [
        {k: v for k, v in spot.items() if k in ("id", "x", "y", "label", "teaser")}
        for spot in frame.hotspots
    ]}


@router.post("/quiz")
async def build_quiz(body: QuizRequest, session: Session = Depends(current_session)):
    """Generate a grounded 3-option Zhihu trivia challenge for the active discovery."""
    run = session.run
    if not isinstance(session.explanation, dict):
        raise stale()
    previous = session.explanation
    source = previous.get("source")
    result = await session.completed_answer(body)
    if result.get("example") == explore_example.EXAMPLE:
        if result["status"] != "ok" or not previous.get("example_topic"):
            return {"example": explore_example.EXAMPLE, "available": False}
        return explore_example.quiz(previous["example_topic"])
    if not result.get("sources") or not isinstance(source, dict) or not source.get("evidence"):
        return {"available": False}
    label = result.get("source_subject") or (session.detail or {}).get("label") or result.get("detail") or "这个细节"
    cache_key = (body.version, label, source_md5(source) or source.get("url", ""), source["evidence"])
    if cache_key in session.quiz_cache:
        return dict(session.quiz_cache[cache_key])
    quiz = await generate_quiz_for_source(label=label, source=source)
    if session.closed or session.run is not run or session.explanation is not previous:
        raise stale()
    if not quiz:
        return {"available": False}
    if len(session.quiz_cache) >= 24:
        del session.quiz_cache[next(iter(session.quiz_cache))]
    session.quiz_cache[cache_key] = quiz
    return dict(quiz)


@router.get("/inspirations")
async def zhihu_inspirations():
    """Return 3 child-safe curiosity sparks from Zhihu Hot (cached, zero login)."""
    items = await get_hot_inspirations()
    return {"items": items}


class TopicRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=38)
    # Older clients send the hot-list URL. It is neither a lookup target nor evidence.
    url: str = Field(default="", max_length=2048)


TOPIC_TIMEOUT = 15.0
_TOPIC_POST = re.compile(
    r"https://(?:(?:www\.)?zhihu\.com/(?:question/[0-9]+/)?answer/[0-9]+|zhuanlan\.zhihu\.com/p/[0-9]+)"
    r"/?(?:[?#][^\s\\<>\"\x00-\x1f]*)?"
)


def _topic_empty(status: Literal["no_match", "unavailable"]):
    message = ("暂时连不上讲解服务，请稍后重试。" if status == "unavailable"
               else "这次没找到能回答这个问题的知乎原文。可以看看另一张卡片。")
    return {"status": status, "mode": "observation", "narration": "none",
            "text": message, "guide": "", "sources": []}


def _topic_result(answer: dict):
    from backend.agents.source_match import _safe

    def safe_text(value):
        if not isinstance(value, str) or contains_private_disclosure(value) or not is_explore_safe(value):
            return ""
        return value.strip()

    status = answer.get("status")
    if status == "unavailable":
        return _topic_empty("unavailable")
    text = safe_text(answer.get("text"))
    if not text:
        return _topic_empty("no_match")
    guide = safe_text(answer.get("guide")) if answer.get("guide_ok", True) else ""
    source = answer.get("source")
    mode = answer.get("kind")
    narration = answer.get("narration", "none")
    if status == "fallback" and source is None and mode == "companion" and narration == "third_party_ai":
        sources = []
    elif (status == "matched" and mode in ("story", "science") and isinstance(source, dict)
          and narration in ("zhida", "qwen", "excerpt", "none")):
        url = source.get("url")
        fields = {"title": source.get("title"), "author": source.get("author"),
                  "excerpt": source.get("evidence") or source.get("excerpt")}
        if (not isinstance(url, str) or not _TOPIC_POST.fullmatch(url)
                or not all(isinstance(s, str) and _safe(s.strip()) for s in fields.values())):
            return _topic_empty("no_match")
        sources = [{**fields, "url": url}]
    else:
        return _topic_empty("no_match")
    return {"status": "ok", "mode": mode, "narration": narration,
            "text": text, "guide": guide, "sources": sources}


async def _explain_topic(title: str, label: str):
    # No frame, previous explanation, photo memory or point state crosses this boundary.
    try:
        async with asyncio.timeout(TOPIC_TIMEOUT):
            answer = await explain_detail({"status": "recognized", "label": label, "object": ""}, title)
            return _topic_result(answer)
    except Exception as exc:
        LOG.warning("topic explanation unavailable (%s)", type(exc).__name__)
        return _topic_empty("unavailable")


@router.post("/topic/explain")
async def explain_topic(body: TopicRequest, session: Session = Depends(current_session)):
    """Explain only a server-issued inspiration, without replacing the active photo."""
    from backend.agents.zhihu_search import inspiration_label

    title = body.title.strip()
    label = inspiration_label(title)
    if not label:
        raise HTTPException(422, "这张灵感卡已更新，请刷新后再试。")
    task = session.topic_tasks.get(title)
    if task is None:
        task = asyncio.create_task(_explain_topic(title, label))
        session.topic_tasks[title] = task
        session.track(task)
        task.add_done_callback(lambda _: session.topic_tasks.pop(title, None))
    # One cancelled reader must not cancel another reader's query.
    try:
        result = await asyncio.shield(task)
    except asyncio.CancelledError:
        if not session.closed:
            raise
        raise HTTPException(401, "请重新开始探索。") from None
    if session.closed:
        raise HTTPException(401, "请重新开始探索。")
    return result


class ClassifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    labels: list[str] = Field(min_length=1, max_length=24)


@router.get("/planets")
async def list_planets():
    """印章星球的定义。星球以服务端为准，前端不维护关键词表。"""
    return {"planets": public_planets()}


@router.post("/topic/classify")
async def classify_topic(body: ClassifyRequest, session: Session = Depends(current_session)):
    """把印章名称归入主题星球。规则优先，必要时用知乎搜索辅助细分。"""
    result = await classify_labels(body.labels)
    if not result:
        raise HTTPException(422, "需要至少一枚印章的名称。")
    return {"planets": result}


class DiscoverTreasureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    scene: str = ""


@router.get("/treasure-map")
async def list_treasures(request: Request, refresh: bool = False):
    if refresh:
        request.app.state.sessions.lookup(request.headers.get("authorization", ""))
    return await treasure_map.get_treasure_map(refresh=refresh, min_refresh_age=300)


@router.post("/treasure-map/discover")
async def discover_treasure(body: DiscoverTreasureRequest, session: Session = Depends(current_session)):
    try:
        item = await treasure_map.discover_custom_treasure(body.query, body.scene)
    except ValueError as exc:
        raise HTTPException(422, treasure_map.INPUT_HINT) from exc
    if item.get("zhihu_ready") and item.get("zhihu_author"):
        if len(session.custom_sources) >= 32:
            session.custom_sources.pop(next(iter(session.custom_sources)))
        session.custom_sources[item["id"], item["target"]] = item["zhihu_author"]
    return {"item": item, "bounty": item["bounty"]}


class JournalRelatedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=40)
    exclude_url: str = ""
    question: str = ""


@router.post("/journal/related")
async def related_journal_posts(body: JournalRelatedRequest, session: Session = Depends(current_session)):
    """为探索手记检索 2–3 篇不同的真实知乎延伸阅读原帖。"""
    try:
        items = await journal_related.fetch_related_posts(
            body.label,
            exclude_url=body.exclude_url,
            question=body.question,
            limit=3,
        )
    except ValueError as exc:
        raise HTTPException(422, journal_related.INPUT_HINT) from exc
    return {"items": items}
