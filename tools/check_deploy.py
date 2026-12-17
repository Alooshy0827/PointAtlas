"""Preflight the standalone explore app. Run with --json for a machine-readable report."""
import argparse
import asyncio
from importlib import import_module
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = ("fastapi", "uvicorn", "starlette", "pydantic", "python_multipart", "PIL", "httpx", "dotenv", "jieba")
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
    requirements = ROOT / "requirements-explore.txt"
    if requirements.is_file():
        drift = []
        for line in requirements.read_text(encoding="utf-8").splitlines():
            pin = line.partition("#")[0].strip()
            if "==" in pin:
                package, expected = pin.split("==")
                if version(package) != expected:
                    drift.append(pin)
        if drift:
            return "warn", "请按 requirements-explore.txt 同步依赖 " + ", ".join(drift)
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


def check_marquee():
    from backend.explore_web import FRONTEND
    from tools.install_marquee import missing_assets

    missing = missing_assets(FRONTEND / "assets")
    if missing:
        return "warn", "精确抠图未就绪，使用区域聚焦。缺失或校验失败：" + "、".join(missing)
    return "ok", "浏览器抠图模型与运行库 SHA-256 校验通过"


def check_vision(*, deep=False):
    from backend.agents import point_vision

    provider = os.getenv("POINTATLAS_VISION_PROVIDER", "").strip().lower() or "local"
    if provider in {"deepseek", "qwen", "bailian"}:
        try:
            _, model, headers, _ = point_vision._cloud_vision_config(provider)
        except point_vision.PointNameUnavailable:
            return "fail", f"{provider} 视觉凭证或工作空间配置无效"
        # A local preflight must never send an image to a paid cloud provider.
        key = headers["Authorization"].removeprefix("Bearer ")
        if not model.isprintable() or len(model) > 100 or model == key or (len(key) >= 6 and key in model):
            return "fail", "视觉模型名称异常，请核对配置"
        return "ok", f"{provider} 视觉配置已读取，模型 {model}。仅检查配置，未调用云端"
    if provider != "local":
        return "fail", "POINTATLAS_VISION_PROVIDER 须为 local、qwen 或 deepseek"

    model = point_vision.MODEL_DIR
    weights = [model / name for name in ("language.gguf", "vision.gguf")]
    if not any(path.exists() for path in weights):
        preferred = point_vision.ROOT / "models" / "qwen3-vl-4b"
        if any((preferred / path.name).exists() for path in weights):
            return "fail", "qwen3-vl-4b 权重不完整或大小不符，请核对 README 中两份文件"
        return ("fail" if deep else "warn"), "未安装本机识图模型，可手动填写名称或从灵感卡探索"
    problems = [f"{model.name}/{path.name} 缺失、为空或无法读取"
                for path in weights if not readable_file(path)]
    server = "llama-server.exe" if os.name == "nt" else "llama-server"
    binary = model / "llama-b12602" / server
    if not binary.is_file():
        binary = point_vision.ENGINE_DIR / server
    if not executable(binary):
        problems.append(f"{server} 缺失或不可执行")
    if problems:
        return "fail", "，".join(problems)
    if not deep:
        return "ok", f"{model.name} 权重可读，{server} 有执行权限。实际启动与推理请使用 --deep"

    from PIL import Image
    from backend.explore_web import FRONTEND

    with TemporaryDirectory(prefix="pointatlas-preflight-") as tmp:
        sample = Path(tmp) / "sample.png"
        with Image.open(FRONTEND / "assets" / "sample-coffee.png") as image:
            image.thumbnail((320, 320))
            image.save(sample)
        with point_vision.local_model(log_path=Path(tmp) / "vision.log"):
            if not point_vision.available():
                return "fail", "本机识图服务未能就绪，请核对权重、运行库与可用内存"
            try:
                label = asyncio.run(point_vision.point_name(str(sample), .5, .5, provider="local"))
            except point_vision.PointNameUnavailable:
                return "fail", "本机识图已启动，但示例图推理未返回有效结果"
            if not label:
                return "warn", "本机识图已响应，但未认出示例图，请检查识图效果"
    return "ok", "本机识图已实际启动，示例图成功返回名称"


def check_optional():
    from backend.explore_asr import remote_asr_enabled
    from backend.explore_routes import remote_speech_enabled
    from backend.explore_speech import speech_provider
    from backend.zhihu_oauth import load_oauth_config

    oauth = load_oauth_config()
    problems = []
    if not oauth.enabled and (oauth.app_id or oauth.app_key or oauth.redirect_uri):
        problems.append("知乎登录配置不完整")
    if remote_speech_enabled():
        provider = speech_provider()
        if provider not in {"loopback", "bailian"}:
            problems.append("朗读服务类型无效")
        elif provider == "bailian" and not all(os.getenv(key, "").strip() for key in
                                              ("POINTATLAS_BAILIAN_TTS_API_KEY", "POINTATLAS_BAILIAN_TTS_VOICE")):
            problems.append("百炼朗读缺少凭证或音色")
    if (os.getenv("POINTATLAS_REMOTE_ASR", "").strip().lower() in {"1", "true", "yes", "on"}
            and not remote_asr_enabled()):
        problems.append("语音追问已开启，但未配置转写凭证")
    if problems:
        return "warn", "，".join(problems)
    enabled = [name for name, active in (("朗读", remote_speech_enabled()),
               ("语音追问", remote_asr_enabled()), ("知乎登录", oauth.enabled)) if active]
    return "ok", "已启用的可选配置（未联网）：" + ("、".join(enabled) or "无")


def check_zhihu_cli():
    from backend.agents.zhihu_api import api_available
    from backend.agents.zhihu_search import SearchUnavailable, cli_path

    try:
        binary = cli_path()
    except SearchUnavailable:
        return "fail", "POINTATLAS_ZHIHU_CLI 须为绝对路径"
    if not executable(binary):
        if api_available():
            return "warn", "未找到可执行的知乎 CLI，已配置开放平台 HTTP 备用通道（未联网）"
        if not binary.exists() and not os.getenv("POINTATLAS_ZHIHU_CLI", "").strip():
            return "warn", "未安装知乎 CLI 且未配置 HTTP 凭证，暂时无法检索知乎原文"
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
    routes = [("GET", "/", 302), ("GET", "/home/", 200), ("GET", "/explore-page", 200),
              ("GET", "/api/explore/health", 200)]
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
                elif path == "/" and response.headers.get("location") != "/home/":
                    problems.append("根路径未跳转到 /home/")
                elif path == "/explore-page" and 'id="call"' not in response.text:
                    problems.append("探索页缺少 #call，主页无法加载探索界面")
                elif path == "/home/":
                    # HTML alone can return 200 after deploying an incomplete Vite bundle.
                    entries = re.findall(r'(?:src|href)="\./assets/([\w.-]+\.(?:js|css))"', response.text)
                    if not any(name.endswith(".js") for name in entries):
                        problems.append("主页缺少入口脚本，请重新构建主页")
                    for name in entries:
                        asset = await client.get("/home/assets/" + name)
                        if asset.status_code != 200 or not asset.content:
                            problems.append(f"主页资源 {name} 缺失或为空，请重新构建主页")
    if problems:
        return "fail", "；".join(problems)
    return "ok", (f"根路径跳转到主页，探索页、主页、健康检查、{len(ASSETS)} 个白名单资源及创建会话均返回 200，"
                  f"{len(DISABLED_ROUTES)} 条禁用路径均返回 404")


def run_checks(*, deep=False):
    checks = []
    for name, probe in (("python", check_environment), ("assets", check_assets),
                        ("vision", lambda: check_vision(deep=deep)), ("zhihu_cli", check_zhihu_cli),
                        ("marquee", check_marquee), ("optional", check_optional),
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
    parser.add_argument("--deep", action="store_true", help="在 local 模式下实际启动本机模型并测试示例图")
    args = parser.parse_args(argv)
    checks = run_checks(deep=args.deep)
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
