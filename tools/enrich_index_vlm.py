"""把 Qwen3-VL 抽出的实体合并进已发布索引（不重渲染视频）。

用法：
    python -m tools.enrich_index_vlm --book-id 9709eacc4f48 \
        --entities data/reports/vlm_entities_9709eacc4f48_targeted.json \
                   data/reports/vlm_entities_9709eacc4f48_targeted_b.json

行为：
- 按 page_id 找所属场景，实体 visible 时间取该场景 start/end；
- 只追加新实体，不改原有实体；索引先备份为 index.json.bak_<时间>；
- 同步把实体名写进场景 keywords，提升“找到……的画面”命中率。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--book-id", required=True)
    ap.add_argument("--entities", nargs="+", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    from backend import book_store

    record = book_store.load_current(args.book_id) or {}
    index_path = Path(str(record.get("index_path") or ""))
    if not index_path.is_file():
        print(f"[enrich] 索引不存在：{index_path}")
        return 2
    index = json.loads(index_path.read_text(encoding="utf-8"))
    pages = {str(p.get("page_id")): p for p in
             (book_store.load_manifest(args.book_id) or {}).get("pages", [])}

    # page_id -> scene
    scene_of = {}
    for s in index.get("scenes") or []:
        for pid in s.get("page_ids") or []:
            scene_of[str(pid)] = s

    existing = {(str(e.get("name")), str(e.get("entity_id")))
                for e in index.get("entities") or []}
    added = 0
    for path in args.entities:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for row in data.get("pages") or []:
            pid = str(row.get("page_id") or "")
            scene = scene_of.get(pid)
            if scene is None:
                print(f"[enrich] 跳过无场景页 {pid}")
                continue
            start = int(scene.get("start_ms") or 0)
            end = int(scene.get("end_ms") or start + 3000)
            for i, obj in enumerate(row.get("objects") or []):
                name = str(obj.get("name") or "").strip()
                box = obj.get("bbox") or []
                if not name or len(box) < 4:
                    continue
                eid = f"vlm:{pid}:{i}"
                if (name, eid) in existing:
                    continue
                index.setdefault("entities", []).append({
                    "entity_id": eid,
                    "name": name,
                    "aliases": [name],
                    "desc": str(obj.get("desc") or name),
                    "kind": "object",
                    "source": "qwen3-vl",
                    "visible": [{
                        "start_ms": start,
                        "end_ms": end,
                        "bbox_xywh_norm": [round(float(v), 4) for v in box[:4]],
                        "page_id": pid,
                    }],
                })
                existing.add((name, eid))
                added += 1
                # 场景关键词补名称，提升“找到……的画面”命中
                keys = scene.setdefault("keywords", [])
                if name not in keys:
                    keys.append(name)
    print(f"[enrich] 新增实体 {added} 个；索引 {index_path}")
    if args.dry_run:
        return 0
    backup = index_path.with_name(
        f"{index_path.name}.bak_{time.strftime('%Y%m%d_%H%M%S')}")
    shutil.copy2(index_path, backup)
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    print(f"[enrich] 备份 → {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
