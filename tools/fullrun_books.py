"""三本组委会绘本全量跑：多 Agent 协同 + 共享记忆 + 页间连贯 逐页验证。

不抽样：把每本 contact sheet（6x4=24 格）切成逐页图，按页序喂 /api/page，
让 BookMemory 真正累积前文，检查 Memory/Continuity/Safety/降级/延迟。
再走 TTS→ASR→QA 闭环、多模态历史、家长报告。全部打真实后端（Ollama 本地模型）。

contact sheet 文件名与内容不符，按内容映射：
    contact_1 -> 小王子(xiaowangzi)  contact_2 -> 你看起来好像很好吃(nihaochi)
    contact_3 -> 三个和尚(sangeshang)

用法：
    python -m tools.fullrun_books --split-only      # 只切页
    python -m tools.fullrun_books                   # 切页 + 三本全量
    python -m tools.fullrun_books --book sangeshang --limit 6
    python -m tools.fullrun_books --no-qa           # 跳过语音问答闭环
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import httpx
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PDF_TEST = ROOT / "data" / "books" / "pdf_test"
OUT = ROOT / "data" / "diag" / "fullrun"
COLS, ROWS = 6, 4

# 按内容（而非文件名）映射 contact sheet -> book_id
SHEETS = {
    "xiaowangzi": "contact_1_nihaochi.png",
    "nihaochi": "contact_2_sangeheshang.png",
    "sangeshang": "contact_3_xiaowangzi.png",
}
HIRES = {
    "nihaochi": ["nihaochi_p007.jpg", "nihaochi_p008.jpg"],
    "sangeshang": ["sangeshang_p009.jpg", "sangeshang_p010.jpg",
                   "sangeshang_p011.jpg"],
    "xiaowangzi": ["xiaowangzi_p008.jpg", "xiaowangzi_p009.jpg"],
}
QUESTIONS = [
    "这一页讲了什么？",
    "画面里有谁？",
    "接下来会发生什么？",
]


def split_books() -> dict[str, list[Path]]:
    pages: dict[str, list[Path]] = {}
    for book, sheet in SHEETS.items():
        dst = OUT / book
        dst.mkdir(parents=True, exist_ok=True)
        with Image.open(PDF_TEST / sheet) as im:
            im = im.convert("RGB")
            w, h = im.size
            cw, ch = w / COLS, h / ROWS
            files = []
            for r in range(ROWS):
                for c in range(COLS):
                    idx = r * COLS + c + 1
                    cell = im.crop((int(c * cw), int(r * ch),
                                    int((c + 1) * cw), int((r + 1) * ch)))
                    p = dst / f"p{idx:02d}.jpg"
                    cell.save(p, quality=92)
                    files.append(p)
        for name in HIRES.get(book, []):
            src = PDF_TEST / name
            if src.exists():
                shutil.copyfile(src, dst / f"hires_{name}")
        pages[book] = files
        print(f"[split] {book}: {len(files)} 页 + {len(HIRES.get(book, []))} 高清")
    return pages


def _post_page(cli: httpx.Client, path: Path, book: str, sess: str) -> dict:
    with open(path, "rb") as f:
        r = cli.post("/api/page",
                     files={"image": (path.name, f, "image/jpeg")},
                     data={"book_id": f"pdf:{book}", "session_id": sess},
                     timeout=240.0)
    r.raise_for_status()
    return r.json()


def _qa_loop(cli: httpx.Client, page_id: str, sess: str, q: str) -> dict:
    t = cli.post("/api/tts", data={"text": q}, timeout=120.0)
    t.raise_for_status()
    audio = Path(t.json()["audio_path"])
    with open(audio, "rb") as f:
        r = cli.post("/api/qa", files={"audio": (audio.name, f, "audio/wav")},
                     data={"page_id": page_id, "session_id": sess},
                     timeout=240.0)
    r.raise_for_status()
    return r.json()


def run_book(cli: httpx.Client, book: str, files: list[Path],
             limit: int | None, do_qa: bool) -> dict:
    sess = f"fullrun_{book}"
    rows = []
    prev_id = ""
    chain_ok = True
    idx_ok = True
    last_idx = 0
    seen_ids: set[str] = set()   # 内容寻址：同图重复出现时是"翻回旧页"，不算链断
    dup_pages = 0
    t_book = time.perf_counter()
    use = files[:limit] if limit else files
    for i, p in enumerate(use, 1):
        t0 = time.perf_counter()
        try:
            res = _post_page(cli, p, book, sess)
        except Exception as exc:
            rows.append({"page": p.name, "error": str(exc)[:160]})
            print(f"[{book} {i:02d}] ERROR {exc}")
            continue
        dt = time.perf_counter() - t0
        ct = res.get("content") or {}
        pid = res.get("page_id") or ct.get("page_id") or ""
        idx = int(res.get("page_index") or ct.get("page_index") or 0)
        revisit = pid in seen_ids
        if revisit:
            # 源册里出现同一张图（或同一页被翻回来）：缓存命中返回原页号，
            # 这是内容寻址的正确结果，不该判成记忆链断裂/页序回退。
            dup_pages += 1
        else:
            if prev_id and res.get("prev_page_id") != prev_id:
                chain_ok = False
            if idx <= last_idx:
                idx_ok = False
            last_idx = idx
        seen_ids.add(pid)
        prev_id = pid
        steps = {s["agent"]: s for s in res.get("pipeline", [])}
        cont = res.get("continuity") or {}
        vision_note = steps.get("VisionAgent", {}).get("note", "")
        degraded = bool(ct.get("degraded")) or "降级" in vision_note
        rows.append({
            "page": p.name, "page_id": pid, "index": idx,
            "prev": res.get("prev_page_id", ""),
            "revisit": revisit,
            "ms": round(dt * 1000),
            "story_len": len(ct.get("story") or ""),
            "chars": [c.get("name") for c in ct.get("characters") or []],
            "objects": len(ct.get("objects") or []),
            "blocked": bool(res.get("blocked")),
            "degraded": degraded,
            "cont_changed": bool(cont.get("changed")),
            "cont_issues": cont.get("issues") or [],
            "vision": vision_note,
            "story_ms": steps.get("StoryAgent", {}).get("ms", 0),
            "safety": ((ct.get("safety") or res.get("safety") or {})
                       .get("story", {}).get("safe")),
        })
        print(f"[{book} {i:02d}] idx={idx} {dt:5.1f}s story={len(ct.get('story') or '')}字 "
              f"obj={len(ct.get('objects') or [])} deg={degraded} "
              f"cont={cont.get('changed')}")
    qa_rows = []
    if do_qa and rows and rows[-1].get("page_id"):
        pid = rows[-1]["page_id"]
        for q in QUESTIONS:
            try:
                t0 = time.perf_counter()
                qa = _qa_loop(cli, pid, sess, q)
                qa_rows.append({"q": q, "ms": round((time.perf_counter() - t0) * 1000),
                                "answer": (qa.get("answer") or "")[:120],
                                "source": qa.get("source"),
                                "degraded": qa.get("degraded")})
                print(f"[{book} QA] {q} -> {(qa.get('answer') or '')[:60]}")
            except Exception as exc:
                qa_rows.append({"q": q, "error": str(exc)[:160]})
    hist = cli.get(f"/api/session/{sess}/history", params={"limit": 50},
                   timeout=60.0).json()
    return {
        "book": book, "pages": len(rows), "errors": sum("error" in r for r in rows),
        "memory_chain_ok": chain_ok, "index_monotonic": idx_ok,
        "total_s": round(time.perf_counter() - t_book, 1),
        "degraded_pages": sum(r.get("degraded") for r in rows),
        "blocked_pages": sum(r.get("blocked") for r in rows),
        "cont_changed_pages": sum(r.get("cont_changed") for r in rows),
        "duplicate_pages": dup_pages,
        "rows": rows, "qa": qa_rows, "history_turns": len(hist.get("turns") or []),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split-only", action="store_true")
    ap.add_argument("--book", choices=list(SHEETS))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--no-qa", action="store_true")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    pages = split_books()
    if a.split_only:
        return 0
    books = [a.book] if a.book else list(SHEETS)
    results = []
    with httpx.Client(base_url=a.base_url) as cli:
        for b in books:
            results.append(run_book(cli, b, pages[b], a.limit, not a.no_qa))
    (OUT / "metrics.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== 汇总 ===")
    for r in results:
        print(f"{r['book']}: pages={r['pages']} err={r['errors']} "
              f"chain={r['memory_chain_ok']} idx={r['index_monotonic']} "
              f"deg={r['degraded_pages']} blocked={r['blocked_pages']} "
              f"cont={r['cont_changed_pages']} dup={r['duplicate_pages']} "
              f"qa={len(r['qa'])} "
              f"hist={r['history_turns']} {r['total_s']}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())