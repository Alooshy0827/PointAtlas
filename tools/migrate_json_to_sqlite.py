"""把已有整书 JSON 产物灌入 SQLite + FTS5 索引（幂等，可重复执行）。

用法：
  python tools/migrate_json_to_sqlite.py
  python tools/migrate_json_to_sqlite.py --data-dir data --db data/pointatlas.sqlite3
  python tools/migrate_json_to_sqlite.py --dry-run

扫描：
  <data-dir>/books/imported/*/manifest.json      -> books + pages
  <data-dir>/output/books/*/*/index.json         -> scenes/entities/texts
同 book 覆盖写入，重复执行不会产生重复行。
"""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import book_db  # noqa: E402

_VIDEO_FILES = ("published.json", "current.json", "book.mp4.published.json")


def read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def manifest_paths(data_dir: Path) -> list[Path]:
    return sorted((Path(data_dir) / "books" / "imported").glob("*/manifest.json"))


def index_paths(data_dir: Path) -> list[Path]:
    return sorted((Path(data_dir) / "output" / "books").glob("*/*/index.json"))


def video_id_of(index_path: Path) -> str:
    """索引目录内的 published/current 记录了成片 id。"""
    for name in _VIDEO_FILES:
        data = read_json(index_path.parent / name)
        if isinstance(data, dict) and data.get("video_id"):
            return str(data["video_id"])
    return ""


def _dict_items(value) -> list:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def run(data_dir: Path, dry_run: bool) -> int:
    """导入并返回失败文件数；dry-run 只统计。"""
    if not dry_run:
        if not book_db.init():
            print("[book_db] 数据库不可用，请检查 POINTATLAS_DB / POINTATLAS_DB_PATH",
                  file=sys.stderr)
            return 1

    # dry-run 下按 book 覆盖语义汇总，避免重复书重复计数
    counted = {name: {} for name in ("books", "pages", "scenes", "entities", "texts")}
    failures = 0

    for path in manifest_paths(data_dir):
        manifest = read_json(path)
        if not isinstance(manifest, dict) or not manifest.get("book_id"):
            print(f"[跳过] manifest 非法：{path}", file=sys.stderr)
            failures += 1
            continue
        book_id = str(manifest["book_id"])
        pages = _dict_items(manifest.get("pages"))
        if dry_run:
            counted["books"][book_id] = 1
            counted["pages"][book_id] = len(pages)
            print(f"[manifest] {book_id} pages={len(pages)}  <- {path}")
            continue
        ok = book_db.upsert_manifest(manifest)
        print(f"[manifest] {book_id} pages={len(pages)} {'ok' if ok else '失败'}")
        failures += 0 if ok else 1

    for path in index_paths(data_dir):
        index = read_json(path)
        if not isinstance(index, dict) or not index.get("book_id"):
            print(f"[跳过] index 非法：{path}", file=sys.stderr)
            failures += 1
            continue
        book_id = str(index["book_id"])
        render_id = str(index.get("render_id") or path.parent.name)
        video_id = video_id_of(path)
        scenes = _dict_items(index.get("scenes"))
        entities = _dict_items(index.get("entities"))
        texts = _dict_items(index.get("texts"))
        if dry_run:
            counted["books"][book_id] = 1
            counted["scenes"][book_id] = len(scenes)
            counted["entities"][book_id] = len(entities)
            counted["texts"][book_id] = len(texts)
            print(f"[index] {book_id} render_id={render_id} "
                  f"scenes={len(scenes)} entities={len(entities)} texts={len(texts)}"
                  f"  <- {path}")
            continue
        ok = book_db.upsert_index(book_id, index, video_id=video_id,
                                  render_id=render_id)
        print(f"[index] {book_id} render_id={render_id} "
              f"scenes={len(scenes)} entities={len(entities)} texts={len(texts)} "
              f"{'ok' if ok else '失败'}")
        failures += 0 if ok else 1

    if dry_run:
        totals = {name: sum(vals.values()) for name, vals in counted.items()}
    else:
        rows = book_db.stats().get("rows", {})
        totals = {name: rows.get(name, 0) for name in counted}

    tag = "（dry-run，未写库）" if dry_run else ""
    print("合计{tag}：books={books} pages={pages} scenes={scenes} "
          "entities={entities} texts={texts}".format(tag=tag, **totals))
    if not dry_run:
        print(f"数据库：{book_db.db_path()}")
    return failures


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="JSON 整书产物 -> SQLite 索引")
    parser.add_argument("--data-dir", default=os.getenv("POINTATLAS_DATA_DIR", "")
                        or str(ROOT / "data"), help="data 目录（默认 <项目>/data）")
    parser.add_argument("--db", default="", help="数据库路径（默认 data/pointatlas.sqlite3）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = parser.parse_args(argv)

    if args.db:
        os.environ["POINTATLAS_DB_PATH"] = str(Path(args.db).expanduser())
    # 迁移工具的唯一目的就是写库，显式开启（覆盖 POINTATLAS_DB=json）
    os.environ["POINTATLAS_DB"] = "sqlite"

    failures = run(Path(args.data_dir), args.dry_run)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
