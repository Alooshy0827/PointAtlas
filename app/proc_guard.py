"""启动时清理同一脚本的旧实例。

实机现场经常出现：改了代码重新启动，旧的后端/投影端还活着（相机、投影窗口、
8000 端口仍被占），新进程要么抢不到设备、要么连到旧代码上，表现就是"改了没生效"。
这里在入口处按命令行匹配找出同脚本进程，保留自己与自己的父进程链，其余全部结束。

为什么用 PowerShell 而不是 psutil：投影端实际由系统 Python 执行（venv 的
python.exe 只是启动器），而 psutil 只装在 venv 里，不能依赖。

只在 Windows 生效；查询/结束失败一律静默（不能因为清理失败拖垮正常启动）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _query_processes() -> list[dict]:
    """列出 python 进程的 pid / 父 pid / 命令行（失败返回空）。"""
    script = (
        "@(Get-CimInstance Win32_Process -Filter "
        "\"Name='python.exe' or Name='pythonw.exe'\" | "
        "Select-Object ProcessId,ParentProcessId,CommandLine) | "
        "ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=10,
            creationflags=CREATE_NO_WINDOW)
    except Exception:
        return []
    text = (out.stdout or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return data if isinstance(data, list) else [data]


def _ancestors(rows: list[dict], pid: int) -> set[int]:
    """自身 + 父进程链：venv 启动器是"父 python"，不能把自己的启动器杀掉。"""
    parents = {}
    for row in rows:
        try:
            parents[int(row["ProcessId"])] = int(row["ParentProcessId"])
        except (KeyError, TypeError, ValueError):
            continue
    keep = {pid}
    cur = pid
    for _ in range(8):                      # 深度上限，防异常数据死循环
        cur = parents.get(cur)
        if not cur or cur in keep:
            break
        keep.add(cur)
    return keep


def pick_stale(rows: list[dict], pid: int, patterns) -> list[int]:
    """从进程表里挑出要结束的旧实例：命令行命中且不是自己/父进程。

    patterns 是命令行关键字（大小写不敏感），例如后端用 "run_web.py"，
    投影端用 "app.main" 与 "_run_projector"。
    """
    keep = _ancestors(rows, pid)
    keys = tuple(p.lower() for p in patterns if p)
    stale: list[int] = []
    for row in rows:
        try:
            other = int(row["ProcessId"])
        except (KeyError, TypeError, ValueError):
            continue
        if other in keep:
            continue
        cmd = str(row.get("CommandLine") or "").lower()
        if not cmd:
            continue
        if any(k in cmd for k in keys):
            stale.append(other)
    return sorted(stale)


def kill_stale_siblings(patterns, label: str = "实例") -> list[int]:
    """结束同脚本的旧进程，返回被结束的 pid 列表（失败静默）。"""
    if os.name != "nt":
        return []
    pid = os.getpid()
    stale = pick_stale(_query_processes(), pid, patterns)
    if not stale:
        return []
    ids = ",".join(str(p) for p in stale)
    script = f"Stop-Process -Id {ids} -Force -ErrorAction SilentlyContinue"
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=10,
            creationflags=CREATE_NO_WINDOW)
        print(f"[proc] 已结束旧{label}：pid={ids}", flush=True)
    except Exception:
        return []
    return stale
