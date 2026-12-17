"""Build only the judge-facing web edition. Run with a clean requirements-explore venv."""
import argparse
import ast
import hashlib
from importlib.util import resolve_name
from pathlib import Path
import platform
import sys
import sysconfig
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
START = "00-一键体验指间万象.cmd"
GUIDE = "01-评委体验指南.html"
VIDEO = "frontend/home/demo/pointatlas.mp4"


def files(directory, skip=()):
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or path.name.startswith(".") or path.name in skip or path.name == "__pycache__":
            continue
        if path.is_dir():
            yield from files(path, skip)
        elif path.is_file() and path.suffix.lower() not in {".pyc", ".pyo", ".log", ".pem", ".db", ".bak", ".key", ".map"}:
            yield path


def web_modules(root):
    """Include imports in lazy code paths, without the old console entry point."""
    pending = ["backend.explore_web"]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        path = root.joinpath(*name.split(".")).with_suffix(".py")
        package = name.rpartition(".")[0]
        if not path.is_file():
            path = path.with_suffix("") / "__init__.py"
            if not path.is_file():
                continue
            package = name
        yield path
        if "." in name:
            pending.append(name.rpartition(".")[0])
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    base = resolve_name("." * node.level + base, package)
                if base == "backend" or base.startswith("backend."):
                    pending.append(base)
                    pending.extend(base + "." + alias.name for alias in node.names if alias.name != "*")
            elif isinstance(node, ast.Import):
                pending.extend(alias.name for alias in node.names if alias.name.startswith("backend."))


def iter_files(root):
    for item in (START, GUIDE, "启动探索网页.command", "tools/launch_experience.py", "run_explore.py",
                 "requirements-explore.txt", "frontend/explore.html", "backend/agents/public_nouns.txt",
                 "backend/agents/macos_vision.m", "pointatlas-home/package.json", "pointatlas-home/package-lock.json",
                 "pointatlas-home/vite.config.js", "pointatlas-home/sync-home.mjs", "pointatlas-home/index.html"):
        yield root / item
    yield from web_modules(root)
    for folder in ("frontend/assets", "frontend/home", "pointatlas-home/src", "pointatlas-home/public"):
        for path in files(root / folder, {"models", "node_modules", "vendor"}):
            if path.suffix.lower() in {".js", ".mjs", ".vue", ".css", ".ts", ".txt", ".html", ".json", ".md", ".woff2",
                                        ".ttf", ".mp4", ".png", ".webp", ".jpg", ".jpeg", ".svg", ".ico", ".glb", ".wasm"}:
                yield path


def include_runtime(z):
    """Portable CPython, isolated sys.path and redistributable web dependencies."""
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64") or sys.prefix == sys.base_prefix:
        raise SystemExit("请在只安装 requirements-explore.txt 的 Windows x64 虚拟环境中打包。")
    base = Path(sys.base_prefix)
    version = "python%d%d" % sys.version_info[:2]
    for name in ("python.exe", "python3.dll", version + ".dll", "LICENSE.txt", "vcruntime140.dll", "vcruntime140_1.dll"):
        z.write(base / name, "runtime/" + name)
    z.writestr("runtime/" + version + "._pth", ".\nDLLs\nLib\nLib/site-packages\n..\n")
    for folder in ("DLLs", "Lib"):
        skip = {"site-packages", "test", "tests", "idlelib", "ensurepip", "tkinter", "turtledemo", "venv"}
        for path in files(base / folder, skip):
            if folder == "DLLs" and (path.name.startswith(("_test", "_tkinter", "tcl")) or path.suffix not in {".pyd", ".dll"}):
                continue
            z.write(path, "runtime/" + path.relative_to(base).as_posix())
    packages = Path(sysconfig.get_path("purelib"))
    allowed = set("annotated_doc annotated_types anyio certifi click colorama dotenv fastapi h11 httpcore httpx idna jieba multipart opentelemetry opentelemetry_api PIL pillow pydantic pydantic_core python_dotenv python_multipart starlette typing_extensions typing_inspection uvicorn sniffio".split())
    for path in files(packages):
        rel = path.relative_to(packages)
        module = rel.parts[0].split("-")[0].split(".")[0]
        if module not in allowed or path.name in {"direct_url.json", "RECORD"}:
            continue
        z.write(path, "runtime/Lib/site-packages/" + rel.as_posix())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--windows", action="store_true", help="随源码打包 Windows x64 运行环境")
    opts = parser.parse_args()
    DIST.mkdir(exist_ok=True)
    name = "PointAtlas-评委离线体验-Windows-x64" if opts.windows else "PointAtlas-网页源码"
    out = DIST / (name + ".zip")
    temp = out.with_suffix(".partial")
    for required in [VIDEO, "frontend/assets/sample-eaves.jpg", "frontend/home/index.html",
                     "frontend/assets/explore.js", "pointatlas-home/src/main.js"]:
        if not (ROOT / required).is_file():
            raise SystemExit("缺少 " + required + "，请先构建主页并检查演示资源。")
    with ZipFile(temp, "w", ZIP_DEFLATED, compresslevel=5) as z:
        for path in sorted(set(iter_files(ROOT))):
            rel = path.relative_to(ROOT).as_posix()
            if not path.is_file() or not path.resolve().is_relative_to(ROOT):
                raise ValueError(rel)
            if rel.endswith(".command"):
                info = ZipInfo.from_file(path, rel)
                info.create_system = 3
                info.external_attr = 0o100755 << 16
                z.writestr(info, path.read_bytes())
            else:
                z.write(path, rel)
        if opts.windows:
            include_runtime(z)
        z.writestr("README.md", (ROOT / "docs" / "网页源码包说明.md").read_bytes())
    with ZipFile(temp) as z:
        bad = z.testzip()
        if bad:
            raise ValueError(bad)
    temp.replace(out)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    out.with_suffix(".sha256").write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    print(f"{out}  {out.stat().st_size / 1024**2:.1f} MB  {digest}")


if __name__ == "__main__":
    main()
