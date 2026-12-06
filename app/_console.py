"""控制台/重定向输出加固。

Windows 下 stdout 接到真实控制台时本就是 UTF-8（PEP 528），但一旦被重定向到
管道/文件（日志、CI、启动器、采集脚本），编码退回 locale（简体中文 = GBK）。
此时打印 emoji（⚠️✅❌）或 LLM/OCR 回来的生僻字会抛 UnicodeEncodeError，
把标定告警、后端启动、自检汇总这类正常流程直接打断。

统一在入口把 stdout/stderr 重设为 UTF-8：它能编码任意 Unicode 字符，从根上
消除这类崩溃，且不改变真实控制台下的显示。无法重设的流（被替换成非
TextIOWrapper）静默跳过，绝不让加固本身成为新的故障点。
"""

from __future__ import annotations

import sys


def harden_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass