"""整书持久化：BookManifest、GenerationJob、PublishedVideo 指针。

所有 JSON 都原子写（独立 tmp + os.replace），job 状态可重启恢复。
单进程边界：并发写同一 book/job 需要上层持有 `commit.commit_lock` 或单写者
部署；本模块只保证单文件原子替换，不宣称跨进程事务。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from backend.config import BOOKS_IMPORT_DIR, JOBS_DIR, BOOK_SCHEMA_VERSION


def new_id(prefix: str) -> str:
    return f"{prefix}_{int(time.time())}_{uuid.uuid4().hex[:8]}"


def write_json(path: Path, payload) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


# ---------------- BookManifest ----------------

def book_dir(book_id: str) -> Path:
    safe = "".join(ch for ch in str(book_id) if ch.isalnum() or ch in "_-")[:64]
    return BOOKS_IMPORT_DIR / (safe or "book")


def manifest_path(book_id: str) -> Path:
    return book_dir(book_id) / "manifest.json"


def save_manifest(manifest: dict) -> Path:
    manifest = dict(manifest)
    manifest.setdefault("schema_version", BOOK_SCHEMA_VERSION)
    manifest["updated"] = time.time()
    return write_json(manifest_path(manifest["book_id"]), manifest)


def load_manifest(book_id: str) -> dict | None:
    data = read_json(manifest_path(book_id))
    return data if isinstance(data, dict) else None


def current_path(book_id: str) -> Path:
    return book_dir(book_id) / "current.json"


def load_current(book_id: str) -> dict | None:
    data = read_json(current_path(book_id))
    return data if isinstance(data, dict) else None


def set_current(book_id: str, record: dict) -> Path:
    return write_json(current_path(book_id), record)


# ---------------- GenerationJob ----------------

def job_path(job_id: str) -> Path:
    safe = "".join(ch for ch in str(job_id) if ch.isalnum() or ch in "_-")[:80]
    return JOBS_DIR / f"{safe or 'job'}.json"


def create_job(book_id: str, *, revision: str, kind: str = "book_video",
               idempotency_key: str = "", **extra) -> dict:
    job = {
        "job_id": new_id("job"),
        "book_id": book_id,
        "revision": revision,
        "kind": kind,
        "idempotency_key": idempotency_key or "",
        "state": "queued",
        "stage": "queued",
        "progress": 0.0,
        "per_page_status": {},
        "per_shot_status": {},
        "attempts": {},
        "errors": [],
        "created": time.time(),
        "updated": time.time(),
        **extra,
    }
    save_job(job)
    return job


def save_job(job: dict) -> Path:
    job = dict(job)
    job["updated"] = time.time()
    job.setdefault("job_id", new_id("job"))
    return write_json(job_path(job["job_id"]), job)


def load_job(job_id: str) -> dict | None:
    data = read_json(job_path(job_id))
    return data if isinstance(data, dict) else None


def find_job_by_idempotency(key: str) -> dict | None:
    if not key:
        return None
    for p in JOBS_DIR.glob("job_*.json"):
        data = read_json(p)
        if isinstance(data, dict) and data.get("idempotency_key") == key:
            return data
    return None


def update_job(job_id: str, **fields) -> dict | None:
    job = load_job(job_id)
    if job is None:
        return None
    job.update(fields)
    job["updated"] = time.time()
    save_job(job)
    return job


def append_error(job: dict, message: str, **extra) -> None:
    err = {"time": time.time(), "message": str(message)[:500], **extra}
    job.setdefault("errors", []).append(err)
