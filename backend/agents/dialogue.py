"""带语音与图片的多模态对话历史。

每轮记录：孩子的录音、ASR 文本、页图、回答文本、回答音频、当前页视频。
文件放在 `data/output/sessions/<session_id>/turns.json`，媒体复制到同目录
的 `media/`，这样 `/api/session/{id}/history` 能直接给浏览器 URL。

LLM 只吃最近 3 轮的 Q&A 文本（用于理解“他/这个/刚才”的指代），
图片和音频留在历史里供回看，不重复塞进提示词。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from backend.config import OUTPUT_DIR

SESSION_ROOT = OUTPUT_DIR / "sessions"
# 送模型的短窗口（3 轮由调用方另限）；持久审计保留当前会话完整记录（C09）。
MAX_TURNS = 30
FULL_KEEP = os.getenv("POINTATLAS_HISTORY_FULL", "1") not in (
    "0", "false", "off", "no")
ARCHIVE_NAME = "turns_all.jsonl"
_LOCK = threading.RLock()


def _slug(session_id: str) -> str:
    safe = re.sub(r"[^\w.-]+", "_", session_id or "default").strip("_")[:40]
    # "." / ".." 作为整段会穿越到会话根目录之外，必须当成非法回落 default。
    if safe in ("", ".", ".."):
        return "default"
    return safe


def session_dir(session_id: str) -> Path:
    return SESSION_ROOT / _slug(session_id)


def _turns_path(session_id: str) -> Path:
    return session_dir(session_id) / "turns.json"


def _read(session_id: str) -> list[dict]:
    try:
        data = json.loads(_turns_path(session_id).read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write(session_id: str, turns: list[dict]):
    path = _turns_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(turns, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def _drop_media(turn: dict, session_id: str):
    """被挤出的旧轮：只删会话目录里自己复制的那份，不碰全局输出。"""
    root = session_dir(session_id).resolve()
    for key in ("user_audio", "page_image", "answer_audio", "video_path"):
        try:
            path = Path(str(turn.get(key) or "")).resolve()
            if root in path.parents:
                path.unlink(missing_ok=True)
        except Exception:
            continue


def append(session_id: str, **fields) -> dict:
    """追加一轮；turns.json 保留最近 MAX_TURNS（供模型/兼容旧接口），
    turns_all.jsonl 保留完整审计（C09）。完整模式下不删除旧媒体。"""
    with _LOCK:
        turns = _read(session_id)
        turn = {
            "turn_id": uuid.uuid4().hex[:10],
            "ts": time.time(),
            **fields,
        }
        turns.append(turn)
        keep = turns[-MAX_TURNS:]
        if not FULL_KEEP:
            for old in turns[:-MAX_TURNS]:
                _drop_media(old, session_id)
        _write(session_id, keep)
        if FULL_KEEP:
            path = session_dir(session_id) / ARCHIVE_NAME
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(turn, ensure_ascii=False) + "\n")
        return turn


def all_turns(session_id: str, limit: int = 50,
              offset: int = 0) -> dict:
    """分页读取当前会话完整记录（最新在前）。"""
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))
    rows: list[dict] = []
    path = session_dir(session_id) / ARCHIVE_NAME
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
    except OSError:
        rows = _read(session_id)
    rows.reverse()
    page = rows[offset:offset + limit]
    return {"session_id": session_id, "total": len(rows),
            "offset": offset, "limit": limit, "turns": page,
            "has_more": offset + len(page) < len(rows)}


def recent(session_id: str, limit: int = 3) -> list[dict]:
    limit = max(0, int(limit))
    if not limit:
        return []
    with _LOCK:
        return _read(session_id)[-limit:]


def recent_for(session_id: str, kinds, limit: int = 3) -> list[dict]:
    """按 kind 过滤后再取最近几轮。

    与 recent() 的区别：page/recall 等事件不占对话上下文名额。R11 的
    companion_chat 需要同时接受 qa/chat，而 voice_qa 仍只取 qa。
    """
    limit = max(0, int(limit))
    if not limit:
        return []
    wanted = tuple(kinds)
    with _LOCK:
        turns = [t for t in _read(session_id) if t.get("kind") in wanted]
        return turns[-limit:]


def recent_qa(session_id: str, limit: int = 3) -> list[dict]:
    """只取最近几轮问答；翻页事件不占用指代上下文名额。"""
    return recent_for(session_id, ("qa",), limit)


# 被安全策略拒绝的轮次：即使旧数据没有 history_eligible 字段，也必须识别。
_BLOCKED_SOURCES = frozenset({"blocked", "privacy", "care", "safety", "refusal"})


def _history_eligible(turn: dict, kinds) -> bool:
    if turn.get("kind") not in kinds:
        return False
    if turn.get("history_eligible") is False:
        return False
    if turn.get("blocked") is True:
        return False
    if str(turn.get("source") or "").strip().lower() in _BLOCKED_SOURCES:
        return False
    return True


def _safe_history_text(text: str, stage: str, age: int | None) -> str | None:
    """在进入模型上下文前复核**完整原文**；不安全返回 None。

    必须先检查再截断：手机号/住址若落在 max_chars 之后，先截断会把它变成
    “看起来安全”的半句，反而漏过隐私检查。
    """
    if not text:
        return ""
    from backend.agents import content_safety
    check = content_safety.check_text(text, stage=stage, age=age)
    if check.action in ("block", "care", "privacy"):
        return None
    return content_safety.redact(text)


def history_text(turns: list[dict], max_chars: int = 80,
                 kinds=None, age: int | None = None,
                 max_turns: int = 3) -> str:
    """把最近几轮对话压成给 LLM 的指代上下文。

    - 只接受 kinds 内的轮次；默认保持旧行为（None/qa）。
    - 被 blocked/privacy/care 拒绝的轮次不进入模型历史；旧格式记录靠
      source/blocked 字段与逐条安全复核双重兜底。
    - **从新到旧扫描，先做类型/标记/完整正文安全复核，凑满 max_turns 轮
      合格记录再停**，最后按时间顺序输出并截断字符。被拒/隐私记录既不
      进入模型，也不能占掉有效上下文名额（F12）；隐私检查发生在截断之前。
    """
    wanted = (None, "qa") if kinds is None else tuple(kinds)
    limit = max(0, int(max_turns))
    if not limit:
        return ""
    picked: list[tuple[str, str]] = []
    for turn in reversed(turns):
        if len(picked) >= limit:
            break
        if not _history_eligible(turn, wanted):
            continue
        query = _safe_history_text(
            str(turn.get("query") or "").strip(), "input", age)
        answer = _safe_history_text(
            str(turn.get("answer") or "").strip(), "output", age)
        if query is None or answer is None:
            continue
        if not query and not answer:
            continue
        picked.append((query, answer))
    picked.reverse()
    lines: list[str] = []
    for query, answer in picked:
        if query:
            lines.append("孩子：" + query[:max_chars])
        if answer:
            lines.append("你：" + answer[:max_chars])
    if not lines:
        return ""
    return "之前的对话（帮助理解“他/这个/刚才”的指代，不要照抄）：\n" + "\n".join(lines)


def copy_media(src: str | Path | None, session_id: str, prefix: str) -> str | None:
    """把临时录音/页图复制进会话目录，避免主流程清理临时文件后历史里断链。"""
    if not src:
        return None
    source = Path(src)
    if not source.exists():
        return None
    media = session_dir(session_id) / "media"
    media.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower() or ".bin"
    name = f"{_slug(prefix)}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:4]}{suffix}"
    dest = media / name
    try:
        shutil.copy2(source, dest)
        return str(dest)
    except Exception as exc:
        print(f"[History] 复制 {source} 失败：{exc}")
        return None
