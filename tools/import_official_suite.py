"""C09：把官方绘本素材目录导入为稳定的测试 manifest。

输入目录约定（官方素材包）：
    <root>/绘本素材/中文绘本01.pdf
    <root>/绘本素材/中文绘本01.txt
    <root>/绘本素材/中文绘本01/01(必选).wav ...

输出 JSON 行字段：query_id、audio_path、audio_sha256、task_type、required、
script_order、expected_action_kind。TXT 只控制顺序与必选标记，不作为识别结果。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_REQUIRED = re.compile(r"[（(]\s*必选\s*[)）]")
_CLICK = re.compile(r"^\s*\[点击\]\s*(.+)$")
_NUM = re.compile(r"^\s*(\d+)\s*[.、]\s*(.*)$")


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _audio_for(folder: Path, num: int) -> Path | None:
    """官方文件名有 `01(必选).wav`、也有 `01.wav.wav` 这类双后缀。"""
    if not folder.is_dir():
        return None
    cands = []
    for p in folder.iterdir():
        if not p.is_file():
            continue
        m = re.match(rf"^{num:02d}(?:[（(].*?[)）])?\.?wav", p.name, re.I)
        if m:
            cands.append(p)
    return sorted(cands, key=lambda p: len(p.name))[0] if cands else None


def _task_type(text: str) -> str:
    low = text.lower()
    if any(w in low for w in ("暂停", "继续", "播放", "pause", "play",
                              "resume", "continue")):
        return "playback"
    if "[点击]" in low or "点击" in low or "click" in low:
        return "click"
    if any(w in low for w in ("找到", "查找", "高亮", "where", "find",
                              "highlight")):
        return "locate"
    if any(w in low for w in ("为什么", "what", "why", "who", "怎么")):
        return "qa"
    return "qa"


def _action_kind(text: str) -> str:
    if "[点击]" in text or "点击" in text or "click" in text.lower():
        return "touch"
    if "高亮" in text or "highlight" in text.lower():
        return "highlight"
    if any(w in text for w in ("找到", "查找", "where", "find")):
        return "seek"
    return "answer"


def import_suite(dataset: Path, out: Path) -> dict:
    base = dataset / "绘本素材" if (dataset / "绘本素材").is_dir() else dataset
    rows = []
    errors = []
    books = []
    for pdf in sorted(base.glob("*.pdf")):
        stem = pdf.stem
        txt = base / f"{stem}.txt"
        folder = base / stem
        script = txt.read_text(encoding="utf-8", errors="ignore") if txt.exists() else ""
        lines = [ln for ln in script.splitlines() if ln.strip()]
        books.append({"book": stem, "pdf": str(pdf), "pdf_sha256": _sha(pdf),
                      "script": str(txt) if txt.exists() else "",
                      "audio_dir": str(folder), "queries": 0})
        for idx, raw in enumerate(lines, 1):
            required = bool(_REQUIRED.search(raw))
            clean = _REQUIRED.sub("", raw).strip()
            click = _CLICK.match(clean)
            if click and rows and rows[-1]["book"] == stem:
                # [点击] 是上一条 query 的操作步骤，不单独算一条语音；
                # 但它自己的（必选）必须并到上一条，否则“必选点击”会被漏录。
                click_text = _REQUIRED.sub("", click.group(1)).strip()
                rows[-1]["click_text"] = click_text
                rows[-1]["click_required"] = required
                rows[-1]["has_click"] = True
                if required:
                    rows[-1]["required"] = True
                continue
            text = click.group(1).strip() if click else clean
            m = _NUM.match(text)
            if m:
                num = int(m.group(1))
                text = m.group(2).strip()
            else:
                num = idx
            audio = _audio_for(folder, num)
            if audio is None:
                errors.append(f"{stem}: 第 {num} 条缺少音频")
                continue
            order = len([r for r in rows if r["book"] == stem]) + 1
            rows.append({
                "query_id": f"{stem}_{order:03d}",
                "book": stem,
                "audio_number": num,
                "audio_path": str(audio),
                "audio_sha256": _sha(audio),
                "script_text": text,
                "task_type": _task_type(raw),
                "required": required,
                "script_order": idx,
                "expected_action_kind": _action_kind(raw),
                "has_click": bool(click),
                "click_text": "",
                "click_required": False,
                "query_language": ("en" if re.search(r"[A-Za-z]", text)
                                   and not re.search(r"[\u3400-\u9fff]", text)
                                   else "zh"),
            })
            books[-1]["queries"] += 1
    ids = [r["query_id"] for r in rows]
    dup = sorted({x for x in ids if ids.count(x) > 1})
    if dup:
        errors.append(f"query_id 重复：{dup[:5]}")
    manifest = {"dataset": str(dataset), "books": books, "rows": rows,
                "errors": errors,
                "summary": {"books": len(books), "queries": len(rows),
                            "required": sum(1 for r in rows if r["required"]),
                            "errors": len(errors)}}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"[Suite] {len(books)} 本 / {len(rows)} 条 -> {out}；"
          f"错误 {len(errors)}")
    for e in errors[:10]:
        print("  -", e)
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(ROOT / "data" / "official_suite"))
    ap.add_argument("--out", default=str(ROOT / "data" / "eval"
                                          / "official_suite.json"))
    args = ap.parse_args(argv)
    m = import_suite(Path(args.dataset), Path(args.out))
    return 1 if m["summary"]["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
