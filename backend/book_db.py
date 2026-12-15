"""整书索引的 SQLite + FTS5 存储（可选增强层，默认 auto）。

设计口径：
- 主链路仍是 JSON；本模块只做旁路索引。POINTATLAS_DB=json 直接全关；
  auto 时数据库可用才启用，任何读写失败都静默返回 False / []，不影响主链路。
- 每个线程一个连接（threading.local），开 WAL + foreign_keys。
- 所有写操作单事务；异常只打印一次，strict=True 时才抛给调用方。
- texts_fts 用 FTS5 external content(texts)：优先 trigram，退化 unicode61，
  本机没有 FTS5 时退回普通表 + LIKE。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_TABLES = ("books", "pages", "scenes", "entities", "entity_visible", "texts", "jobs")

_local = threading.local()
_init_lock = threading.Lock()
_avail_cache: dict[str, bool] = {}
_fts_state: dict[str, str] = {}   # db 路径 -> 'trigram' | 'unicode61' | ''
_warned: set[str] = set()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books(
  book_id TEXT PRIMARY KEY,
  title TEXT,
  language TEXT,
  page_count INTEGER DEFAULT 0,
  body_page_count INTEGER DEFAULT 0,
  revision TEXT,
  updated_at REAL,
  manifest_json TEXT
);
CREATE TABLE IF NOT EXISTS pages(
  book_id TEXT NOT NULL,
  page_id TEXT NOT NULL,
  pdf_page_number INTEGER,
  page_kind TEXT,
  story_text TEXT,
  narration_text TEXT,
  source_text_full TEXT,
  image_path TEXT,
  page_json TEXT,
  PRIMARY KEY(book_id, page_id),
  FOREIGN KEY(book_id) REFERENCES books(book_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_pages_book ON pages(book_id);
CREATE TABLE IF NOT EXISTS scenes(
  book_id TEXT NOT NULL,
  scene_id TEXT NOT NULL,
  page_id TEXT,
  start_ms INTEGER,
  end_ms INTEGER,
  caption TEXT,
  page_text TEXT,
  keywords_json TEXT,
  kind TEXT,
  video_id TEXT,
  render_id TEXT,
  PRIMARY KEY(book_id, scene_id),
  FOREIGN KEY(book_id) REFERENCES books(book_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_scenes_book ON scenes(book_id);
CREATE TABLE IF NOT EXISTS entities(
  book_id TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  name TEXT,
  aliases_json TEXT,
  desc TEXT,
  kind TEXT,
  page_id TEXT,
  PRIMARY KEY(book_id, entity_id),
  FOREIGN KEY(book_id) REFERENCES books(book_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_entities_book ON entities(book_id);
CREATE TABLE IF NOT EXISTS entity_visible(
  book_id TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  shot_id TEXT NOT NULL,
  start_ms INTEGER,
  end_ms INTEGER,
  bbox_json TEXT,
  track_json TEXT,
  PRIMARY KEY(book_id, entity_id, shot_id),
  FOREIGN KEY(book_id) REFERENCES books(book_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_entity_visible_book ON entity_visible(book_id);
CREATE TABLE IF NOT EXISTS texts(
  book_id TEXT NOT NULL,
  text_id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  start_ms INTEGER,
  end_ms INTEGER,
  bbox_json TEXT,
  aux TEXT,
  UNIQUE(book_id, text, start_ms),
  FOREIGN KEY(book_id) REFERENCES books(book_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_texts_book ON texts(book_id);
CREATE TABLE IF NOT EXISTS jobs(
  job_id TEXT PRIMARY KEY,
  book_id TEXT,
  state TEXT,
  revision TEXT,
  payload_json TEXT,
  updated_at REAL
);
"""

_FTS_TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS texts_ai AFTER INSERT ON texts BEGIN
  INSERT INTO texts_fts(rowid, text) VALUES (new.text_id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS texts_ad AFTER DELETE ON texts BEGIN
  INSERT INTO texts_fts(texts_fts, rowid, text) VALUES ('delete', old.text_id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS texts_au AFTER UPDATE ON texts BEGIN
  INSERT INTO texts_fts(texts_fts, rowid, text) VALUES ('delete', old.text_id, old.text);
  INSERT INTO texts_fts(rowid, text) VALUES (new.text_id, new.text);
END;
"""


# ---------------- 配置 / 状态 ----------------

def db_path() -> Path:
    """默认 data/pointatlas.sqlite3；POINTATLAS_DB_PATH 优先。"""
    raw = os.getenv("POINTATLAS_DB_PATH", "").strip()
    if raw:
        return Path(raw).expanduser()
    data_dir = os.getenv("POINTATLAS_DATA_DIR", "").strip()
    base = Path(data_dir) if data_dir else ROOT / "data"
    return base / "pointatlas.sqlite3"


def mode() -> str:
    """json | sqlite | auto（默认 auto，非法值按 auto）。"""
    raw = os.getenv("POINTATLAS_DB", "auto").strip().lower()
    if raw in ("sqlite", "json", "auto"):
        return raw
    if raw in ("0", "off", "false", "no", "disabled"):
        return "json"
    if raw in ("1", "on", "true", "yes"):
        return "sqlite"
    return "auto"


def enabled() -> bool:
    return mode() != "json"


def _strict_on(strict: bool) -> bool:
    if strict:
        return True
    return os.getenv("POINTATLAS_DB_STRICT", "") not in ("", "0", "false", "no")


def _warn(key: str, exc: BaseException) -> None:
    """同一类错误只打印一次，避免刷屏。"""
    if key in _warned:
        return
    _warned.add(key)
    print(f"[book_db] {key} 失败，已回退：{type(exc).__name__}: {exc}",
          file=sys.stderr)


# ---------------- 连接 / 建表 ----------------

def _conn() -> sqlite3.Connection:
    path = db_path()
    key = str(path)
    conn = getattr(_local, "conn", None)
    if conn is not None and getattr(_local, "path", "") == key:
        return conn
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(key, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        with _init_lock:
            _ensure_schema(conn, key)
    except Exception:
        conn.close()
        raise
    _local.conn = conn
    _local.path = key
    return conn


def _detect_tokenizer(conn: sqlite3.Connection) -> str:
    """trigram 优先，其次 unicode61；都不支持返回空串（走 LIKE）。"""
    for tok in ("trigram", "unicode61"):
        try:
            # 上次异常退出可能留下探测表，先清掉
            conn.execute("DROP TABLE IF EXISTS _fts_probe")
            conn.execute(f"CREATE VIRTUAL TABLE _fts_probe USING fts5(x, tokenize='{tok}')")
        except sqlite3.Error:
            continue
        try:
            conn.execute("DROP TABLE _fts_probe")
        except sqlite3.Error:
            pass
        return tok
    return ""


def _tokenizer_from_sql(sql: str) -> str:
    text = (sql or "").lower()
    if "trigram" in text:
        return "trigram"
    if "unicode61" in text:
        return "unicode61"
    return ""


def _ensure_schema(conn: sqlite3.Connection, key: str) -> None:
    conn.executescript(_SCHEMA)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(books)")}
    if "manifest_json" not in cols:      # 旧库补列
        conn.execute("ALTER TABLE books ADD COLUMN manifest_json TEXT")
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='texts_fts'").fetchone()
    if row is None:
        tok = _detect_tokenizer(conn)
        if tok:
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE texts_fts USING fts5("
                    "text, content='texts', content_rowid='text_id', "
                    f"tokenize='{tok}')")
                conn.executescript(_FTS_TRIGGERS)
                conn.execute("INSERT INTO texts_fts(texts_fts) VALUES('rebuild')")
            except sqlite3.Error:
                tok = ""
        _fts_state[key] = tok
    else:
        _fts_state[key] = _tokenizer_from_sql(row[0])
    _avail_cache[key] = True


@contextmanager
def _transaction(conn: sqlite3.Connection):
    """with _transaction(conn): ... —— 单事务，异常回滚。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    try:
        conn.execute("COMMIT")
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def close() -> None:
    """关闭当前线程连接（测试或进程退出用）。"""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except sqlite3.Error:
            pass
    _local.conn = None
    _local.path = ""


# ---------------- 生命周期 ----------------

def init(strict: bool = False) -> bool:
    """建库建表（幂等）；失败返回 False。"""
    if not enabled():
        return False
    key = str(db_path())
    try:
        _conn()
        return True
    except Exception as exc:
        _avail_cache[key] = False
        _warn("init", exc)
        if _strict_on(strict):
            raise
        return False


def available(strict: bool = False) -> bool:
    """数据库是否可用（auto 模式下失败即视为不可用）。"""
    if not enabled():
        return False
    if _avail_cache.get(str(db_path())):
        return True
    return init(strict=strict)


def status() -> dict:
    """轻量状态摘要，供健康检查/日志使用。"""
    path = db_path()
    ok = available()
    return {
        "mode": mode(),
        "enabled": enabled(),
        "available": bool(ok),
        "db_path": str(path),
        "db_exists": path.exists(),
        "fts": bool(ok and _fts_state.get(str(path))),
        "fts_tokenizer": _fts_state.get(str(path), "") if ok else "",
    }


# ---------------- 工具 ----------------

def _as_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_json(value, default: str = "") -> str:
    """列表/字典转 JSON 字符串；已是字符串则原样保留。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return default


def _loads(raw, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------- 写入 ----------------

def upsert_manifest(manifest: dict, strict: bool = False) -> bool:
    """整书清单落库（books + pages），同 book 覆盖，单事务。"""
    if not available(strict=strict):
        return False
    try:
        if not isinstance(manifest, dict) or not manifest.get("book_id"):
            raise ValueError("manifest 缺少 book_id")
        book_id = str(manifest["book_id"])
        pages = manifest.get("pages")
        pages = pages if isinstance(pages, list) else []
        revision = str(manifest.get("revision")
                       or (manifest.get("input_sha256") or "")[:12] or "")
        updated = float(manifest.get("updated") or time.time())
        rows = []
        for pg in pages:
            if not isinstance(pg, dict) or not pg.get("page_id"):
                continue
            rows.append((
                book_id, str(pg["page_id"]), _as_int(pg.get("pdf_page_number")),
                str(pg.get("page_kind") or ""), str(pg.get("story_text") or ""),
                str(pg.get("narration_text") or ""),
                str(pg.get("source_text_full") or ""),
                str(pg.get("image_path") or ""),
                json.dumps(pg, ensure_ascii=False),
            ))
        conn = _conn()
        with _transaction(conn):
            conn.execute(
                "INSERT INTO books(book_id,title,language,page_count,"
                "body_page_count,revision,updated_at,manifest_json) "
                "VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(book_id) DO UPDATE SET title=excluded.title,"
                "language=excluded.language,page_count=excluded.page_count,"
                "body_page_count=excluded.body_page_count,"
                "revision=excluded.revision,updated_at=excluded.updated_at,"
                "manifest_json=excluded.manifest_json",
                (book_id, str(manifest.get("title") or ""),
                 str(manifest.get("source_language")
                     or manifest.get("language") or ""),
                 _as_int(manifest.get("page_count"), len(rows)),
                 _as_int(manifest.get("body_page_count")), revision, updated,
                 json.dumps(manifest, ensure_ascii=False)))
            conn.execute("DELETE FROM pages WHERE book_id=?", (book_id,))
            conn.executemany(
                "INSERT INTO pages(book_id,page_id,pdf_page_number,page_kind,"
                "story_text,narration_text,source_text_full,image_path,page_json) "
                "VALUES(?,?,?,?,?,?,?,?,?)", rows)
        return True
    except Exception as exc:
        _warn("upsert_manifest", exc)
        if _strict_on(strict):
            raise
        return False


def upsert_index(book_id: str, index: dict, video_id: str = "",
                 render_id: str = "", strict: bool = False) -> bool:
    """整书索引落库（scenes/entities/entity_visible/texts），同书覆盖。"""
    if not available(strict=strict):
        return False
    try:
        if not book_id or not isinstance(index, dict):
            raise ValueError("book_id/index 非法")
        book_id = str(book_id)
        vid = str(video_id or index.get("video_id") or "")
        rid = str(render_id or index.get("render_id") or "")
        scenes = [s for s in (index.get("scenes") or []) if isinstance(s, dict)]
        entities = [e for e in (index.get("entities") or []) if isinstance(e, dict)]
        texts = [t for t in (index.get("texts") or []) if isinstance(t, dict)]

        scene_rows, entity_rows, visible_rows, text_rows = [], [], [], []
        for sc in scenes:
            page_ids = sc.get("page_ids")
            page_id = ""
            if isinstance(page_ids, list) and page_ids:
                page_id = str(page_ids[0] or "")
            elif sc.get("page_id"):
                page_id = str(sc["page_id"])
            scene_id = str(sc.get("scene_id") or "")
            if not scene_id:
                continue
            scene_rows.append((
                book_id, scene_id, page_id, _as_int(sc.get("start_ms")),
                _as_int(sc.get("end_ms")), str(sc.get("caption") or ""),
                str(sc.get("page_text") or ""),
                _as_json(sc.get("keywords"), "[]"),
                str(sc.get("kind") or ""),
                str(sc.get("video_id") or vid),
                str(sc.get("render_id") or rid),
            ))
        for ent in entities:
            entity_id = str(ent.get("entity_id") or ent.get("name") or "")
            if not entity_id:
                continue
            visible = ent.get("visible")
            visible = visible if isinstance(visible, list) else []
            for vis in visible:
                if not isinstance(vis, dict):
                    continue
                shot_id = str(vis.get("shot_id") or vis.get("scene_id") or "")
                bbox = vis.get("bbox_xywh_norm", vis.get("bbox"))
                track = {k: v for k, v in vis.items() if k not in (
                    "shot_id", "scene_id", "start_ms", "end_ms",
                    "bbox_xywh_norm", "bbox")}
                visible_rows.append((
                    book_id, entity_id, shot_id, _as_int(vis.get("start_ms")),
                    _as_int(vis.get("end_ms")), _as_json(bbox, ""),
                    _as_json(track, ""),
                ))
            entity_rows.append((
                book_id, entity_id, str(ent.get("name") or entity_id),
                _as_json(ent.get("aliases"), "[]"), str(ent.get("desc") or ""),
                str(ent.get("kind") or ""), str(ent.get("page_id") or "")))
        for t in texts:
            text = str(t.get("text") or "")
            if not text:
                continue
            aux = {k: t[k] for k in ("scene_id", "page_id", "source", "source_bbox")
                   if t.get(k)}
            text_rows.append((
                book_id, text, _as_int(t.get("start_ms")), _as_int(t.get("end_ms")),
                _as_json(t.get("bbox_xywh_norm", t.get("bbox")), ""),
                _as_json(aux, ""),
            ))

        conn = _conn()
        with _transaction(conn):
            conn.execute(
                "INSERT OR IGNORE INTO books(book_id,page_count,body_page_count,"
                "updated_at) VALUES(?,0,0,?)", (book_id, time.time()))
            conn.execute("DELETE FROM entity_visible WHERE book_id=?", (book_id,))
            conn.execute("DELETE FROM entities WHERE book_id=?", (book_id,))
            conn.execute("DELETE FROM scenes WHERE book_id=?", (book_id,))
            conn.execute("DELETE FROM texts WHERE book_id=?", (book_id,))
            conn.executemany(
                "INSERT INTO scenes(book_id,scene_id,page_id,start_ms,end_ms,"
                "caption,page_text,keywords_json,kind,video_id,render_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)", scene_rows)
            conn.executemany(
                "INSERT INTO entities(book_id,entity_id,name,aliases_json,desc,"
                "kind,page_id) VALUES(?,?,?,?,?,?,?)", entity_rows)
            conn.executemany(
                "INSERT INTO entity_visible(book_id,entity_id,shot_id,start_ms,"
                "end_ms,bbox_json,track_json) VALUES(?,?,?,?,?,?,?)", visible_rows)
            conn.executemany(
                "INSERT OR IGNORE INTO texts(book_id,text,start_ms,end_ms,"
                "bbox_json,aux) VALUES(?,?,?,?,?,?)", text_rows)
        return True
    except Exception as exc:
        _warn("upsert_index", exc)
        if _strict_on(strict):
            raise
        return False


# ---------------- 读取 ----------------

def load_manifest(book_id: str, strict: bool = False) -> dict | None:
    """还原整书清单：优先整份 manifest_json，缺列时从 books+pages 拼。"""
    if not book_id or not available(strict=strict):
        return None
    try:
        conn = _conn()
        row = conn.execute(
            "SELECT manifest_json FROM books WHERE book_id=?", (str(book_id),)
        ).fetchone()
        if row is None:
            return None
        data = _loads(row["manifest_json"], None)
        if isinstance(data, dict):
            return data
        head = conn.execute("SELECT * FROM books WHERE book_id=?",
                            (str(book_id),)).fetchone()
        manifest = {k: head[k] for k in head.keys() if k != "manifest_json"}
        pages = conn.execute(
            "SELECT page_json FROM pages WHERE book_id=? ORDER BY rowid",
            (str(book_id),)).fetchall()
        manifest["pages"] = [p for p in (_loads(p["page_json"], None) for p in pages)
                             if isinstance(p, dict)]
        return manifest
    except Exception as exc:
        _warn("load_manifest", exc)
        if _strict_on(strict):
            raise
        return None


def _text_row(row: sqlite3.Row) -> dict:
    return {
        "text": row["text"],
        "start_ms": row["start_ms"],
        "end_ms": row["end_ms"],
        "bbox_xywh_norm": _loads(row["bbox_json"], None),
    }


def _fts_expr(query: str) -> str:
    """按空白切词并逐词加引号，避免 MATCH 语法注入/报错。"""
    terms = [t for t in re.split(r"\s+", query.strip()) if t]
    if not terms:
        return ""
    return " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)


def _fts_search(conn, book_id: str, query: str, limit: int) -> list[dict]:
    expr = _fts_expr(query)
    if not expr:
        return []
    rows = conn.execute(
        "SELECT t.text, t.start_ms, t.end_ms, t.bbox_json "
        "FROM texts_fts JOIN texts t ON t.text_id = texts_fts.rowid "
        "WHERE texts_fts MATCH ? AND t.book_id = ? "
        "ORDER BY bm25(texts_fts), t.start_ms LIMIT ?",
        (expr, book_id, limit)).fetchall()
    return [_text_row(r) for r in rows]


def _like_search(conn, book_id: str, query: str, limit: int) -> list[dict]:
    pattern = "%" + _escape_like(query) + "%"
    rows = conn.execute(
        "SELECT text, start_ms, end_ms, bbox_json FROM texts "
        "WHERE book_id = ? AND text LIKE ? ESCAPE '\\' "
        "ORDER BY start_ms LIMIT ?",
        (book_id, pattern, limit)).fetchall()
    return [_text_row(r) for r in rows]


def search_text(book_id: str, query: str, limit: int = 5,
                strict: bool = False) -> list[dict]:
    """整书文字检索：FTS 优先，短词/无命中/报错时 LIKE 兜底。"""
    if not book_id or not isinstance(query, str) or not query.strip():
        return []
    if not available(strict=strict):
        return []
    q = query.strip()
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 5
    try:
        conn = _conn()
        tok = _fts_state.get(str(db_path()), "")
        rows: list[dict] = []
        # trigram 需要 ≥3 个字符才有索引项，更短的词直接 LIKE。
        short = tok == "trigram" and len(re.sub(r"\s+", "", q)) < 3
        if tok and not short:
            try:
                rows = _fts_search(conn, str(book_id), q, limit)
            except sqlite3.Error as exc:
                _warn("fts_query", exc)
                rows = []
        if not rows:
            rows = _like_search(conn, str(book_id), q, limit)
        return rows
    except Exception as exc:
        _warn("search_text", exc)
        if _strict_on(strict):
            raise
        return []


def search_entities(book_id: str, query: str, limit: int = 5,
                    strict: bool = False) -> list[dict]:
    """实体检索：name / aliases / desc 模糊匹配，完全同名优先。"""
    if not book_id or not isinstance(query, str) or not query.strip():
        return []
    if not available(strict=strict):
        return []
    q = query.strip()
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 5
    try:
        conn = _conn()
        pattern = "%" + _escape_like(q) + "%"
        rows = conn.execute(
            'SELECT entity_id, name, aliases_json, "desc", kind, page_id '
            'FROM entities WHERE book_id = ? AND (name LIKE ? ESCAPE \'\\\' '
            'OR aliases_json LIKE ? ESCAPE \'\\\' '
            'OR "desc" LIKE ? ESCAPE \'\\\') '
            'ORDER BY CASE WHEN name = ? THEN 0 '
            'WHEN name LIKE ? ESCAPE \'\\\' THEN 1 ELSE 2 END, '
            'length(name) LIMIT ?',
            (str(book_id), pattern, pattern, pattern, q, pattern, limit)).fetchall()
        return [{
            "entity_id": r["entity_id"],
            "name": r["name"],
            "aliases": _loads(r["aliases_json"], []),
            "desc": r["desc"],
            "kind": r["kind"],
            "page_id": r["page_id"],
        } for r in rows]
    except Exception as exc:
        _warn("search_entities", exc)
        if _strict_on(strict):
            raise
        return []


def stats(strict: bool = False) -> dict:
    """各表行数、db 文件大小、FTS 是否可用。"""
    path = db_path()
    out = {
        "ok": False,
        "mode": mode(),
        "db_path": str(path),
        "db_bytes": 0,
        "fts": False,
        "fts_tokenizer": "",
        "rows": {name: 0 for name in _TABLES},
    }
    if not available(strict=strict):
        return out
    try:
        conn = _conn()
        for name in _TABLES:
            out["rows"][name] = conn.execute(
                f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        try:
            out["db_bytes"] = path.stat().st_size if path.exists() else 0
        except OSError:
            out["db_bytes"] = 0
        key = str(path)
        out["fts_tokenizer"] = _fts_state.get(key, "")
        out["fts"] = bool(out["fts_tokenizer"])
        out["ok"] = True
        return out
    except Exception as exc:
        _warn("stats", exc)
        if _strict_on(strict):
            raise
        return out


def clear(book_id: str | None = None, strict: bool = False) -> bool:
    """清理单本或全库；texts 删除由触发器同步 FTS。"""
    if not available(strict=strict):
        return False
    try:
        conn = _conn()
        with _transaction(conn):
            if book_id:
                target = str(book_id)
                for name in ("entity_visible", "entities", "scenes", "texts",
                             "pages", "jobs"):
                    conn.execute(f"DELETE FROM {name} WHERE book_id=?", (target,))
                conn.execute("DELETE FROM books WHERE book_id=?", (target,))
            else:
                for name in ("entity_visible", "entities", "scenes", "texts",
                             "pages", "jobs", "books"):
                    conn.execute(f"DELETE FROM {name}")
        return True
    except Exception as exc:
        _warn("clear", exc)
        if _strict_on(strict):
            raise
        return False
