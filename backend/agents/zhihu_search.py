"""Bounded, read-only access to the installed official Zhihu CLI."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys


class SearchUnavailable(Exception):
    """No backend details or credentials should be exposed to the browser."""


def cli_path() -> Path:
    override = os.getenv("POINTATLAS_ZHIHU_CLI")
    if override:
        candidate = Path(override).expanduser()
        if not candidate.is_absolute():
            raise SearchUnavailable("invalid_cli_path")
        return candidate
    if sys.platform == "darwin":
        home = Path.home() / "Library/Application Support/zhihu-cli"
    elif sys.platform == "win32":
        home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ZhihuCLI"
    else:
        home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "zhihu-cli"
    home = Path(os.getenv("ZHIHU_CLI_HOME", str(home)))
    return home / "current" / ("zhihu-cli.exe" if sys.platform == "win32" else "zhihu-cli")


async def search_posts(query: str) -> list[dict]:
    try:
        timeout = max(1., min(30., float(os.getenv("POINTATLAS_ZHIHU_TIMEOUT", "10"))))
        proc = await asyncio.create_subprocess_exec(
            str(cli_path()), "search", "zhihu", "--query", query, "--count", "5",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
    except (OSError, ValueError) as exc:
        raise SearchUnavailable("cli_unavailable") from exc
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise SearchUnavailable("timeout") from exc
    try:
        result = json.loads(stdout)
        if proc.returncode or result.get("Code") != 0:
            raise SearchUnavailable("search_unavailable")
        items = result["Data"]["Items"]
        if not isinstance(items, list):
            raise ValueError("items")
        return [i for i in items if isinstance(i, dict)][:5]
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise SearchUnavailable("invalid_response") from exc
