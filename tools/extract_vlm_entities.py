"""用本地 Qwen3-VL 对指定页做实体抽取，产出可复核 JSON。

用法：
    python -m tools.extract_vlm_entities --book-id 9709eacc4f48 \
        --pages 15,21,25,27 --model qwen3-vl:8b

注意：Qwen3-VL 默认 thinking 会把 token 花在推理上，vlm_story 已按模型名
自动关闭 think 并放大 num_predict（4096/6144），单页约 40 s。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", required=True)
    ap.add_argument("--pages", default="", help="PDF 页码，逗号分隔")
    ap.add_argument("--empty-only", action="store_true",
                    help="自动选正文少于 10 字的页")
    ap.add_argument("--model", default="qwen3-vl:8b")
    ap.add_argument("--targets", default="",
                    help="定向找这些目标，如“旧书,男孩,小鸟,朋友”")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)

    os.environ["OLLAMA_VLM_MODEL"] = args.model
    os.environ.setdefault("VLM_TIMEOUT_S", "120")

    from backend import book_store
    from backend.agents import vlm_story

    manifest = book_store.load_manifest(args.book_id) or {}
    pages = list(manifest.get("pages") or [])
    if args.empty_only:
        picks = [p for p in pages
                 if len(str(p.get("story_text") or "").strip()) < 10]
    else:
        wanted = {int(x) for x in args.pages.split(",") if x.strip()}
        picks = [p for p in pages if int(p.get("pdf_page_number") or 0) in wanted]
    if not picks:
        print("[vlm] 没有匹配页")
        return 2

    out = Path(args.out) if args.out else (
        ROOT / "data" / "reports" / f"vlm_entities_{args.book_id}.json")
    rows = []
    for p in picks:
        img = p.get("image_path")
        row = {"pdf_page_number": p.get("pdf_page_number"),
               "page_id": p.get("page_id"), "image_path": img}
        if not img or not Path(img).exists():
            row["error"] = "image_missing"
            rows.append(row)
            continue
        t0 = time.time()
        try:
            if args.targets:
                b64 = vlm_story._encode_image(img)
                system = (
                    "你在看儿童绘本的一页。请重点找这些目标："
                    f"{args.targets}。只输出 JSON："
                    '{"scene":"一句话场景","objects":[{"name":"目标名",'
                    '"desc":"一句话描述","bbox":[x1,y1,x2,y2]}]}；'
                    "bbox 用 0~1000 坐标系，找不到就返回空 objects。"
                    "不要输出解释。")
                raw = asyncio.run(
                    vlm_story._call_ollama_vlm(b64, system=system))
                data = vlm_story._normalize_vlm_result(raw)
            else:
                data = asyncio.run(
                    vlm_story.vlm_understand_page(img, ocr_rows=[]))
            row.update({"ms": int((time.time() - t0) * 1000),
                        "scene": data.get("scene", ""),
                        "objects": data.get("objects") or []})
            print(f"[vlm] p{p.get('pdf_page_number')} "
                  f"{row['ms']}ms objects={[o.get('name') for o in row['objects']]}")
        except Exception as exc:                     # noqa: BLE001
            row["error"] = f"{type(exc).__name__}: {exc}"
            print(f"[vlm] p{p.get('pdf_page_number')} 失败：{exc}")
        rows.append(row)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"book_id": args.book_id, "model": args.model,
                               "pages": rows}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"[vlm] → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
