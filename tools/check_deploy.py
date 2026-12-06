"""Preflight the standalone explore app. Run with --json for a machine-readable report."""
import argparse
import asyncio
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = ("fastapi", "uvicorn", "starlette", "PIL", "httpx", "dotenv")
DISABLED_ROUTES = ("/outputs/test.jpg", "/api/state", "/api/health", "/frontend/index.html",
                   "/assets/mascot-front.png", "/docs", "/redoc", "/openapi.json", "/.env")


def check_environment():
    problems = []
    for name in DEPENDENCIES:
        try:
            module = import_module(name)
        except Exception:
            problems.append(f"{name} 无法导入")
            continue
        if name == "dotenv":
            try:
                module.load_dotenv(ROOT / ".env")
            except (OSError, ValueError):
                problems.append("项目 .env 无法读取")
    if problems:
        return "fail", "，".join(problems)
    return "ok", "可导入 " + ", ".join(DEPENDENCIES)


def readable_file(path):
    try:
        if path.is_file():
            with path.open("rb") as stream:
                return bool(stream.read(1))
    except OSError:
        pass
    return False


def check_assets():
    from backend.explore_web import ASSETS, FRONTEND

    files = [FRONTEND / "explore.html", *(FRONTEND / "assets" / name for name in sorted(ASSETS))]
    unreadable = [path.name for path in files if not readable_file(path)]
    if unreadable:
        return "fail", "缺失、为空或无法读取：" + ", ".join(unreadable)
    return "ok", f"首页和 {len(ASSETS)} 个白名单资源均可读取"


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def check_vision():
    from backend.agents import point_vision

    provider = os.getenv("POINTATLAS_VISION_PROVIDER", "").strip().lower() or "local"
    if provider == "deepseek":
        if point_vision.point_name_available("deepseek"):
            return "ok", "DeepSeek 服务端 API Key 已设置"
        return "fail", "DeepSeek 需要 POINTATLAS_DEEPSEEK_API_KEY 或 DEEPSEEK_API_KEY"
    if provider in {"qwen", "bailian"}:
        if point_vision.point_name_available("qwen"):
            try:
                point_vision._cloud_vision_config("qwen")
            except point_vision.PointNameUnavailable:
                return "fail", "Qwen 视觉服务端凭证或工作空间配置无效"
            return "ok", "阿里云百炼 Qwen 视觉服务 API Key 已设置"
        return "fail", "Qwen 视觉需要 POINTATLAS_QWEN_VISION_API_KEY 或 POINTATLAS_BAILIAN_TTS_API_KEY"
    if provider != "local":
        return "fail", "POINTATLAS_VISION_PROVIDER 须为 local、qwen 或 deepseek"

    model = point_vision.MODEL_DIR
    problems = [f"{model.name}/{name} 缺失、为空或无法读取" for name in ("language.gguf", "vision.gguf")
                if not readable_file(model / name)]
    server = "llama-server.exe" if os.name == "nt" else "llama-server"
    engine = point_vision.ENGINE_DIR
    binary = model / engine.name / server
    if not binary.is_file():
        binary = engine / server
    if not executable(binary):
        problems.append(f"{server} 缺失或不可执行")
    if problems:
        return "fail", "，".join(problems)
    return "ok", f"本地模型 {model.name} 的两份权重可读，{server} 可执行"


def check_zhihu_cli():
    from backend.agents.zhihu_search import SearchUnavailable, cli_path

    try:
        binary = cli_path()
    except SearchUnavailable:
        return "fail", "POINTATLAS_ZHIHU_CLI 须为绝对路径"
    if not executable(binary):
        return "fail", "知乎 CLI 缺失或不可执行，请核对安装位置或 POINTATLAS_ZHIHU_CLI"
    # The official CLI uses "version"; older wrappers may use "--version".
    # Keep diagnostics out of the report for either convention.
    try:
        for argument in ("--version", "version"):
            probe = subprocess.run([str(binary), argument], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
            if probe.returncode == 0:
                return "ok", "知乎 CLI 可执行，版本检测成功"
    except subprocess.TimeoutExpired:
        return "warn", "知乎 CLI 已找到，版本检测超时"
    except OSError:
        return "fail", "知乎 CLI 文件存在，但系统无法执行"
    return "warn", f"知乎 CLI 可执行，版本检测退出码为 {probe.returncode}"


async def check_asgi():
    import httpx
    from backend.explore_web import ASSETS, create_app

    app = create_app()
    routes = [("GET", "/", 200)]
    routes.extend(("GET", f"/assets/{name}", 200) for name in sorted(ASSETS))
    routes.extend(("GET", path, 404) for path in DISABLED_ROUTES)
    routes.append(("POST", "/api/explore/session", 200))
    problems = []
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://preflight") as client:
            for method, path, expected in routes:
                response = await client.request(method, path)
                if response.status_code != expected:
                    problems.append(f"{method} {path} 返回 {response.status_code}，预期 {expected}")
    if problems:
        return "fail", "；".join(problems)
    return "ok", (f"首页、{len(ASSETS)} 个白名单资源及创建会话均返回 200，"
                  f"{len(DISABLED_ROUTES)} 条禁用路径均返回 404")


def run_checks():
    checks = []
    for name, probe in (("python", check_environment), ("assets", check_assets),
                        ("vision", check_vision), ("zhihu_cli", check_zhihu_cli),
                        ("asgi", lambda: asyncio.run(check_asgi()))):
        try:
            status, message = probe()
        except Exception as exc:
            # Exception messages can contain environment values, paths or response bodies.
            status, message = "fail", f"无法完成检查（{type(exc).__name__}），请核对依赖及项目文件"
        checks.append({"name": name, "status": status, "message": message})
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description="指间万象探索网页部署前自检")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式的检查结果")
    args = parser.parse_args(argv)
    checks = run_checks()
    counts = {level: sum(check["status"] == level for check in checks) for level in ("ok", "warn", "fail")}
    status = "fail" if counts["fail"] else "warn" if counts["warn"] else "ok"
    if args.json:
        print(json.dumps({"status": status, "counts": counts, "checks": checks}, ensure_ascii=False))
    else:
        for check in checks:
            print(f"[{check['status']}] {check['name']}  {check['message']}")
        print(f"汇总：{counts['ok']} ok，{counts['warn']} warn，{counts['fail']} fail")
    return int(bool(counts["fail"]))


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
