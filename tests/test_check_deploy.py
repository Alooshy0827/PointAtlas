"""Offline checks for the explore launcher and deployment preflight."""
import asyncio
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from starlette.responses import PlainTextResponse

from backend import explore_web
from backend.agents import point_vision
import run_explore
from tools import check_deploy, install_marquee


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, clear=True))

    def test_defaults_environment_and_cli_precedence(self):
        args = run_explore.parse_args([])
        self.assertEqual((args.host, args.port, args.proxy_headers), ("127.0.0.1", 18765, False))
        os.environ.update(POINTATLAS_EXPLORE_HOST="0.0.0.0", POINTATLAS_EXPLORE_PORT="8800",
                          POINTATLAS_PROXY_HEADERS="TRUE")
        args = run_explore.parse_args([])
        self.assertEqual((args.host, args.port, args.proxy_headers), ("0.0.0.0", 8800, True))
        os.environ.update(POINTATLAS_EXPLORE_PORT="invalid", POINTATLAS_PROXY_HEADERS="false")
        args = run_explore.parse_args(["--host", "::1", "--port", "8900", "--proxy-headers"])
        self.assertEqual((args.host, args.port, args.proxy_headers), ("::1", 8900, True))

    def test_transport_limit_does_not_add_session_workers(self):
        for value, expected in (("512", 512), ("63", 1024), ("2049", 1024), ("bad", 1024)):
            with self.subTest(value=value), patch.dict(os.environ, POINTATLAS_HTTP_CONCURRENCY=value):
                self.assertEqual(run_explore.http_concurrency(), expected)

    def test_invalid_settings_stop_before_launch(self):
        for name, value in (("POINTATLAS_EXPLORE_PORT", "http"), ("POINTATLAS_EXPLORE_PORT", "65536"),
                            ("POINTATLAS_PROXY_HEADERS", "maybe")):
            with self.subTest(name=name, value=value), patch.dict(os.environ, {name: value}), \
                    redirect_stderr(StringIO()), self.assertRaises(SystemExit) as caught:
                run_explore.parse_args([])
            self.assertEqual(caught.exception.code, 2)

    def test_dotenv_and_process_environment_reach_uvicorn(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / ".env").write_text("POINTATLAS_EXPLORE_HOST=::1\nPOINTATLAS_EXPLORE_PORT=8181\n"
                                   "POINTATLAS_PROXY_HEADERS=true\nPOINTATLAS_HTTP_CONCURRENCY=768\n", encoding="utf-8")
        os.environ["POINTATLAS_EXPLORE_PORT"] = "8282"
        with patch.object(run_explore, "__file__", str(root / "run_explore.py")), patch("uvicorn.run") as run:
            run_explore.main([])
        self.assertEqual(run.call_args.kwargs, {"host": "::1", "port": 8282, "proxy_headers": True,
                                                "workers": 1, "limit_concurrency": 768, "access_log": False})


class DeployTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(check_deploy, "ROOT", self.root))
        # The fixture binary handles --version only. Keep ASGI's auth check offline and separate.
        self.enterContext(patch("backend.explore_health._cli_status", return_value="unknown"))
        self.enterContext(patch.dict(os.environ, {"POINTATLAS_ZHIHU_CLI": sys.executable,
                                                 "POINTATLAS_VISION_PROVIDER": "deepseek",
                                                 "DEEPSEEK_API_KEY": "fixture-only-key"}, clear=True))

    def report(self, *args):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            code = check_deploy.main(list(args))
        for marker in ("fixture-only-key", "fixture-cli-credential", "fixture-private-response"):
            self.assertNotIn(marker, output.getvalue() + errors.getvalue())
        return code, output.getvalue()

    def test_success_and_json_schema(self):
        with patch.object(install_marquee, "missing_assets", return_value=[]):
            code, output = self.report("--json")
        report = json.loads(output)
        self.assertEqual((code, report["status"], report["counts"]), (0, "ok", {"ok": 7, "warn": 0, "fail": 0}))
        self.assertEqual({c["name"] for c in report["checks"]},
                         {"python", "assets", "vision", "zhihu_cli", "marquee", "optional", "asgi"})
        self.assertTrue(all(c["status"] == "ok" for c in report["checks"]))

    def test_missing_dependency_and_key_fail_without_aborting_other_checks(self):
        real_import = check_deploy.import_module

        def missing(name):
            if name == "uvicorn":
                raise ImportError("fixture-only-key")
            return real_import(name)

        with patch.object(check_deploy, "import_module", side_effect=missing), \
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": " "}):
            code, output = self.report("--json")
        report = json.loads(output)
        self.assertEqual((code, report["status"], report["counts"]["fail"]), (1, "fail", 2))
        results = {c["name"]: c for c in report["checks"]}
        self.assertIn("uvicorn", results["python"]["message"])
        self.assertEqual(results["vision"]["status"], "fail")
        self.assertEqual(results["asgi"]["status"], "ok")

    def test_deepseek_specific_key_and_unknown_provider(self):
        del os.environ["DEEPSEEK_API_KEY"]
        os.environ["POINTATLAS_DEEPSEEK_API_KEY"] = "fixture-only-key"
        self.assertEqual(check_deploy.check_vision()[0], "ok")
        os.environ["POINTATLAS_VISION_PROVIDER"] = "fixture-only-key"
        status, message = check_deploy.check_vision()
        self.assertEqual(status, "fail")
        self.assertNotIn("fixture-only-key", message)

    def test_local_weights_and_shared_executable(self):
        os.environ["POINTATLAS_VISION_PROVIDER"] = "local"
        model = self.root / "qwen3-vl-4b"
        engine = self.root / "point-vision" / "llama-b12602"
        model.mkdir()
        engine.mkdir(parents=True)
        self.enterContext(patch.object(point_vision, "MODEL_DIR", model))
        self.enterContext(patch.object(point_vision, "ENGINE_DIR", engine))
        (model / "language.gguf").write_bytes(b"weights")
        status, message = check_deploy.check_vision()
        self.assertEqual(status, "fail")
        self.assertIn("vision.gguf", message)
        self.assertIn("llama-server", message)
        (model / "vision.gguf").write_bytes(b"projector")
        server = engine / ("llama-server.exe" if os.name == "nt" else "llama-server")
        server.touch()
        server.chmod(0o755)
        self.assertEqual(check_deploy.check_vision()[0], "ok")
        with patch.object(check_deploy.os, "access", return_value=False):
            self.assertEqual(check_deploy.check_vision()[0], "fail")

    def test_windows_cli_overrides_need_no_user_profile(self):
        from backend.agents.zhihu_search import cli_path
        with (patch.object(sys, "platform", "win32"),
              patch.object(Path, "home", side_effect=RuntimeError("no profile")),
              patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}, clear=True)):
            self.assertEqual(cli_path(), self.root / "ZhihuCLI/current/zhihu-cli.exe")
            os.environ["ZHIHU_CLI_HOME"] = str(self.root / "custom")
            self.assertEqual(cli_path(), self.root / "custom/current/zhihu-cli.exe")
            os.environ["POINTATLAS_ZHIHU_CLI"] = str(self.root / "special.exe")
            self.assertEqual(cli_path(), self.root / "special.exe")

    def test_clean_checkout_can_start_degraded_but_cannot_claim_deep_success(self):
        with (
            patch.dict(os.environ, {"ZHIHU_CLI_HOME": str(self.root)}, clear=True),
            patch.object(point_vision, "ROOT", self.root),
            patch.object(point_vision, "MODEL_DIR", self.root / "models" / "point-vision"),
            patch.object(install_marquee, "missing_assets", return_value=["u2netp.onnx"]),
        ):
            code, output = self.report("--json")
            self.assertEqual(code, 0)
            self.assertEqual({c["name"] for c in json.loads(output)["checks"] if c["status"] == "warn"},
                             {"vision", "zhihu_cli", "marquee"})
            self.assertEqual(self.report("--json", "--deep")[0], 1)

    def test_deep_local_starts_and_stops_private_probe(self):
        os.environ["POINTATLAS_VISION_PROVIDER"] = "local"
        model = self.root / "models" / "point-vision"
        engine = model / "llama-b12602"
        engine.mkdir(parents=True)
        for name in ("vision.gguf", "language.gguf"):
            (model / name).write_bytes(b"fixture")
        binary = engine / ("llama-server.exe" if os.name == "nt" else "llama-server")
        binary.touch()
        binary.chmod(0o755)
        with (
            patch.object(point_vision, "MODEL_DIR", model),
            patch.object(point_vision, "ENGINE_DIR", engine),
            patch.object(point_vision, "local_model", return_value=nullcontext()) as launch,
            patch.object(point_vision, "available", return_value=False) as available,
            patch.object(point_vision, "point_name", return_value="咖啡杯") as predict,
        ):
            self.assertEqual(check_deploy.check_vision()[0], "ok")
            launch.assert_not_called()
            self.assertEqual(check_deploy.check_vision(deep=True)[0], "fail")
            predict.assert_not_awaited()
            available.return_value = True
            self.assertEqual(check_deploy.check_vision(deep=True)[0], "ok")
            self.assertEqual(predict.await_args.kwargs["provider"], "local")
            self.assertFalse(Path(predict.await_args.args[0]).exists())
            self.assertFalse(launch.call_args.kwargs["log_path"].parent.exists())
            predict.side_effect = point_vision.PointNameUnavailable("fixture-private-response")
            self.assertEqual(check_deploy.check_vision(deep=True)[0], "fail")

    def test_optional_configuration_and_package_drift_not_silent(self):
        (self.root / "requirements-explore.txt").write_text("pillow==0.0.0", encoding="utf-8")
        os.environ.update(POINTATLAS_REMOTE_ASR="1", POINTATLAS_REMOTE_TTS="1",
                          POINTATLAS_TTS_PROVIDER="bailian", ZHIHU_OAUTH_APP_ID="fixture-private-response")
        self.assertEqual(check_deploy.check_environment()[0], "warn")
        status, detail = check_deploy.check_optional()
        self.assertEqual(status, "warn")
        for name in ("知乎登录", "语音追问", "百炼朗读"):
            self.assertIn(name, detail)
        self.assertNotIn("fixture-private-response", detail)

    def test_asset_download_verifies_before_install_and_preserves_existing_files(self):
        import httpx
        data = b"test-model"
        name = "models/demo.onnx"
        files = {name: ("https://test.invalid/model", len(data), sha256(data).hexdigest())}
        with patch.object(install_marquee, "FILES", files), patch.object(httpx, "stream") as fetch:
            def respond(payload):
                fetch.return_value = nullcontext(httpx.Response(200, request=httpx.Request(
                    "GET", "https://test.invalid/model"), content=payload))

            self.assertEqual(install_marquee.missing_assets(self.root), [name])
            respond(b"bad-model!")
            with self.assertRaises(ValueError):
                install_marquee.install(self.root, name)
            self.assertFalse((self.root / name).exists())
            respond(data)
            install_marquee.install(self.root, name)
            self.assertFalse(install_marquee.missing_assets(self.root))
            (self.root / name).write_bytes(b"keep")
            with self.assertRaises(ValueError):
                install_marquee.install(self.root, name)
            self.assertEqual((self.root / name).read_bytes(), b"keep")

    def test_missing_assets_fail_file_and_asgi_checks(self):
        with patch.object(explore_web, "FRONTEND", self.root):
            status, message = check_deploy.check_assets()
            self.assertEqual(status, "fail")
            for name in explore_web.ASSETS:
                self.assertIn(name, message)
            status, message = asyncio.run(check_deploy.check_asgi())
            self.assertEqual(status, "fail")
            self.assertIn("/assets/sample-eaves.jpg 返回 404", message)

    def test_asgi_detects_exposed_route_without_showing_body(self):
        app = explore_web.create_app()

        @app.get("/api/health")
        async def exposed():
            return PlainTextResponse("fixture-private-response")

        with patch.object(explore_web, "create_app", return_value=app):
            code, output = self.report()
        self.assertEqual(code, 1)
        self.assertIn("GET /api/health 返回 200，预期 404", output)

    def test_home_index_without_hashed_assets_fails(self):
        home = self.root / "home"
        home.mkdir()
        (home / "index.html").write_text(
            '<script src="./assets/index-missing.js"></script><link href="./assets/index-missing.css">',
            encoding="utf-8",
        )
        with patch.object(explore_web, "FRONTEND", self.root):
            status, message = asyncio.run(check_deploy.check_asgi())
        self.assertEqual(status, "fail")
        self.assertIn("index-missing.js", message)
        self.assertIn("index-missing.css", message)

    def test_cli_path_failures_redact_values(self):
        for binary in ("fixture-cli-credential", str(self.root / "fixture-cli-credential")):
            with self.subTest(), patch.dict(os.environ, {"POINTATLAS_ZHIHU_CLI": binary}):
                code, output = self.report()
                self.assertEqual(code, 1)
                self.assertIn("[fail] zhihu_cli", output)

    def test_optional_version_failure_is_a_warning(self):
        timeout = subprocess.TimeoutExpired("fixture-cli-credential", 5)
        with patch.object(subprocess, "run", side_effect=timeout) as probe:
            code, output = self.report("--json")
        self.assertEqual((code, json.loads(output)["status"]), (0, "warn"))
        self.assertEqual(probe.call_args.args[0], [sys.executable, "--version"])
        for stream in ("stdin", "stdout", "stderr"):
            self.assertEqual(probe.call_args.kwargs[stream], subprocess.DEVNULL)

    def test_official_version_subcommand_is_accepted_after_usage_error(self):
        for code in (1, 2):
            with self.subTest(code=code), patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], code), subprocess.CompletedProcess([], 0),
            ]) as probe:
                status, _ = check_deploy.check_zhihu_cli()
                self.assertEqual(status, "ok")
                self.assertEqual([call.args[0][-1] for call in probe.call_args_list], ["--version", "version"])

    def test_qwen_preflight_reports_unusable_workspace_without_echoing_it(self):
        with patch.dict(os.environ, {"POINTATLAS_VISION_PROVIDER": "qwen",
                                    "POINTATLAS_QWEN_VISION_API_KEY": "fixture-only-key",
                                    "POINTATLAS_QWEN_VISION_WORKSPACE": "fixture/private"}):
            status, message = check_deploy.check_vision()
        self.assertEqual(status, "fail")
        self.assertNotIn("fixture/private", message)


if __name__ == "__main__":
    unittest.main()
