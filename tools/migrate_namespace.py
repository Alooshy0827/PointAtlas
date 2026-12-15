"""停机后从项目根目录运行。默认只检查，--apply 才会写入。"""
from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

from dotenv import dotenv_values
from dotenv.parser import parse_stream

ROOT = Path(__file__).resolve().parents[1]
TARGET = "POINTATLAS"
DB = "pointatlas.sqlite3"


def translate(raw: bytes, prefix: str) -> bytes:
    """只改键名与变量引用，保留空白、引号、换行、BOM 和无关的值。"""
    text = raw.decode("utf-8-sig")
    entries = list(parse_stream(io.StringIO(text)))
    names = {e.key for e in entries if e.key}
    ref = re.compile(r"\$\{" + re.escape(prefix) + r"_(?=[A-Za-z0-9_])")
    out = []
    for e in entries:
        if e.error:
            raise ValueError(f".env 第 {e.original.line} 行无法解析")
        line = e.original.string
        if not e.key and line.lstrip().startswith("#"):
            # 示例文件包含默认关闭的配置。用户日后取消注释时也应读到新键。
            line = line.replace(prefix + "_", TARGET + "_").replace(prefix.lower() + ".sqlite3", DB)
        elif e.key:
            if e.key.startswith(prefix + "_"):
                new = TARGET + e.key[len(prefix):]
                if new in names:
                    raise ValueError(f"新旧键同时存在，请先合并 {new}")
                line = line.replace(e.key, new, 1)
            line = ref.sub("${" + TARGET + "_", line)
            if e.key in (prefix + "_DB_PATH", TARGET + "_DB_PATH") and e.value:
                old = prefix.lower() + ".sqlite3"
                if Path(e.value).name == old:
                    line = line.replace(e.value, e.value[:-len(old)] + DB, 1)
        out.append(line)
    return "".join(out).encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")


def _database(src: Path, dst: Path) -> None:
    # 通过 SQLite 读取已提交事务，包括尚未写回主文件的 WAL 页。
    with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old, \
            closing(sqlite3.connect(dst)) as new:
        if old.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ValueError("原数据库完整性检查失败")
        old.backup(new)
        if new.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("索引副本完整性检查失败")


def _same_database(src: Path, dst: Path) -> bool:
    # backup 会改变 SQLite 页头计数，不能直接比较两个数据库的文件哈希。
    with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as a, \
            closing(sqlite3.connect(dst.as_uri() + "?mode=ro", uri=True)) as b:
        return all(x == y for x, y in zip_longest(a.iterdump(), b.iterdump()))


def migrate(root: Path, prefix: str, *, apply: bool = False, cache_dir: Path | None = None):
    prefix = prefix.upper().removesuffix("_")
    if not re.fullmatch("[A-Z][A-Z0-9_]{0,63}", prefix) or prefix == TARGET:
        raise ValueError("请提供原配置前缀，勿带路径或配置值")
    root = root.resolve()
    env = root / ".env"
    if env.is_symlink():
        raise ValueError("请在配置文件所在的实际目录中迁移")
    raw = env.read_bytes() if env.exists() else b""
    updated = translate(raw, prefix)
    values = dotenv_values(stream=io.StringIO(updated.decode("utf-8-sig")))
    inherited = [k for k in os.environ if k.startswith(prefix + "_")]
    if inherited:
        raise ValueError(f"当前进程仍有 {len(inherited)} 个旧前缀变量，请先更新系统或服务配置")

    def setting(key: str) -> str:
        return os.environ.get(key, values.get(key)) or ""

    data = root / (setting("POINTATLAS_DATA_DIR") or "data")
    custom = setting("POINTATLAS_DB_PATH").strip()
    target = root / Path(custom).expanduser() if custom else data / DB
    old_name = prefix.lower()
    old_db = target.with_name(old_name + ".sqlite3")
    if target.name == old_db.name:
        raise ValueError("请先更新系统中的 POINTATLAS_DB_PATH 文件名")
    # 只有默认命名的索引参与迁移，用户指定的其他库保持原位置。
    writes: list[tuple[Path, Path | bytes]] = []
    if target.name == DB and old_db.is_file():
        writes.append((target, old_db))
    writes.append((data / ".video-seed-v1", f"[{old_name}-style-v1]\n".encode("ascii")))
    if cache_dir is not None:
        src = cache_dir / (old_name + "_audio")
        dest = cache_dir / "pointatlas_audio"
        if src.is_symlink() or dest.is_symlink():
            raise ValueError("音频缓存目录不能是符号链接")
        writes.extend((dest / p.name, p) for p in sorted(src.glob("*.wav")))
        wav = cache_dir / (old_name + "_pinyin.wav")
        if wav.is_file():
            writes.append((cache_dir / "pointatlas_pinyin.wav", wav))
    if updated != raw:
        writes.append((root / ".env.pre-pointatlas", raw))

    pending = []
    for dst, source in writes:
        if dst.is_symlink() or (isinstance(source, Path) and
                                (source.is_symlink() or not source.is_file())):
            raise ValueError("迁移只接受普通文件")
        if not dst.exists():
            pending.append((dst, source))
            continue
        if dst == target:
            same = _same_database(source, dst)
        else:
            same = dst.read_bytes() == (source.read_bytes() if isinstance(source, Path) else source)
        if not same:
            raise ValueError(f"目标 {dst.name} 已存在且内容不同，未覆盖")

    if apply:
        for dst, source in pending:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
                staged = Path(tmp) / "copy"
                staged.touch(mode=0o600)
                if dst == target:
                    _database(source, staged)
                elif isinstance(source, Path):
                    shutil.copyfile(source, staged)
                else:
                    staged.write_bytes(source)
                os.link(staged, dst)  # 目标在预检后出现时同样拒绝覆盖
        if updated != raw:
            # 所有依赖就位后再原子切换配置，避免进程读到半份文件。
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                staged = Path(tmp) / ".env"
                staged.touch(mode=0o600)
                staged.write_bytes(updated)
                if env.is_symlink() or env.read_bytes() != raw:
                    raise ValueError("迁移期间 .env 已变化，未覆盖")
                os.replace(staged, env)
    return len(pending), updated != raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-prefix", required=True, help="原环境变量前缀，不含末尾下划线")
    parser.add_argument("--cache-dir", type=Path, help="可选，存放旧音频缓存的临时目录")
    parser.add_argument("--apply", action="store_true", help="写入副本并更新 .env")
    args = parser.parse_args()
    try:
        count, changed = migrate(ROOT, args.from_prefix, apply=args.apply, cache_dir=args.cache_dir)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"迁移中止：{exc}\n")
    print("已执行" if args.apply else "预览", f"新增 {count} 个文件，.env",
          "需要更新" if changed and not args.apply else "已更新" if changed else "无需更新")


if __name__ == "__main__":
    main()
