"""云端 API 使用确认闸（计费保护）。

用户要求：不管云端视频还是云端 VLM/LLM，**每次启用前都要明确确认**，
不能悄悄产生费用。

env
---
CLOUD_CONFIRM = prompt（默认）| auto | deny

- prompt：首次使用某类云端能力时在终端问一次；同一进程内同类只问一次。
  非交互环境（stdout 重定向、无 tty）无法询问 → 视为拒绝，并提示改用 auto。
- auto：直接放行（仍打印计费提示），供无人值守批处理显式预授权。
- deny：一律拒绝，云端路径整体关闭。

CLOUD_CONFIRM_AUTO = 逗号分隔类别（vlm,llm,video；all = 全部）
prompt/非交互模式下，列出的类别直接放行、不再询问（其余仍拒绝/询问）。

对外只暴露 confirm_cloud() 与 CloudDenied；调用方在发出网络请求前调用，
返回 False 时按"云端不可用"降级，不要吞掉本地已有结果。
"""
from __future__ import annotations

import os
import sys
import threading

_LABELS = {
    "vlm": "云端视觉理解（页理解）",
    "llm": "云端文本模型（提示词/故事）",
    "video": "云端视频生成",
}

_approved: set[str] = set()
_lock = threading.Lock()


class CloudDenied(RuntimeError):
    """用户未授权云端调用；调用方应降级到本地/静态页，而不是当成故障。"""


def _mode() -> str:
    return (os.getenv("CLOUD_CONFIRM", "prompt") or "prompt").strip().lower()


def is_approved(category: str) -> bool:
    """本进程内该类云端能力是否已获授权（不询问、不打印）。"""
    with _lock:
        return category in _approved


def approve_for_session(category: str) -> None:
    """批处理入口在拿到用户一次性确认后调用，免去逐次询问。"""
    with _lock:
        _approved.add(category)


def confirm_cloud(category: str, detail: str = "") -> bool:
    """使用云端前调用。True=已授权；False=拒绝（调用方须降级）。"""
    label = _LABELS.get(category, category)
    mode = _mode()

    if mode in ("deny", "no", "off", "0", "false"):
        print(f"[cloud] {label} 已被 CLOUD_CONFIRM=deny 关闭")
        return False

    if is_approved(category):
        return True

    if mode in ("auto", "yes", "on", "1", "true"):
        print(f"[cloud] {label} 由 CLOUD_CONFIRM=auto 放行{detail}")
        approve_for_session(category)
        return True

    # 分类预授权要在询问之前判断：交互终端里也不能因为 CLOUD_CONFIRM_AUTO
    # 写了 vlm 还去弹一次问题（批处理脚本的 stdin 往往是空管道，会直接 EOF）。
    if _auto_listed(category):
        return True

    # prompt 模式：要求真实终端，避免日志重定向下 input() 卡死或 EOF 崩栈
    try:
        interactive = bool(sys.stdin and sys.stdin.isatty())
    except Exception:
        interactive = False
    if not interactive:
        print(f"[cloud] ⚠ 需要调用{label}{detail}，但当前不是交互终端，无法确认。"
              f"已跳过云端。若要预授权，请在 .env 设 CLOUD_CONFIRM=auto"
              f"（或本轮只对某类授权：CLOUD_CONFIRM_AUTO=vlm,video）")
        return False

    try:
        ans = input(f"[cloud] 即将调用{label}{detail}，会产生云端费用。继续？[y/N] ")
    except (EOFError, KeyboardInterrupt):
        print(f"\n[cloud] 未确认，跳过{label}")
        return False
    if str(ans or "").strip().lower() not in ("y", "yes", "是", "1"):
        print(f"[cloud] 已拒绝{label}")
        return False
    approve_for_session(category)
    return True


def _auto_listed(category: str) -> bool:
    """支持按类别预授权：CLOUD_CONFIRM_AUTO=vlm,video（不含 llm）。

    给批处理脚本用：允许页理解走云端，但不允许视频自动烧钱。
    """
    raw = (os.getenv("CLOUD_CONFIRM_AUTO", "") or "").strip().lower()
    if not raw:
        return False
    items = {x.strip() for x in raw.replace(";", ",").split(",") if x.strip()}
    if category in items or "all" in items:
        print(f"[cloud] {_LABELS.get(category, category)} 由 "
              f"CLOUD_CONFIRM_AUTO={raw} 预授权")
        approve_for_session(category)
        return True
    return False


def status() -> dict:
    """诊断用：当前模式与已授权类别。"""
    return {"mode": _mode(), "approved": sorted(_approved)}
