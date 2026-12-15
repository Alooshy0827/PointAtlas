"""指间万象 - 项目启动脚本"""
import os
import socket
import sys
import time
from pathlib import Path

from app._console import harden_stdio
harden_stdio()

# 加载 .env
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env")

# 云端 Key 只影响兜底：页理解/故事默认走本地 Ollama，不需要 DEEPSEEK_API_KEY。
if not os.getenv("DEEPSEEK_API_KEY"):
    print("[run_web] 未设置 DEEPSEEK_API_KEY：仅云端 VLM/LLM 兜底不可用；"
          "页理解与故事默认走本地 Ollama"
          "（OLLAMA_VLM_MODEL / OLLAMA_LLM_MODEL，见 .env.example）")

import uvicorn

from app.proc_guard import kill_stale_siblings


def port_available(host: str = "127.0.0.1", port: int = 8000) -> bool:
    """启动前试占端口。

    旧 PointAtlas 实例占着 8000 时，/api/health 会返回 200 让投影端静默连到
    旧代码/旧权重；uvicorn 自己起不来也只是丢一个难懂的 OSError。
    这里不加 SO_REUSEADDR（Windows 下会允许重复绑定导致误判）。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError as exc:
            print(f"[run_web] 端口 {host}:{port} 不可用：{exc}")
            return False
    return True


if __name__ == "__main__":
    # 默认仅本机回环：服务无鉴权，/outputs 会暴露会话录音与页图，全网卡默认等于
    # 把儿童录音/页图直接暴露给局域网任意设备。需要平板/投影机经局域网访问时，
    # 才显式设 POINTATLAS_HOST=0.0.0.0，且仅限受信任局域网（见 .env.example）。
    host = (os.getenv("POINTATLAS_HOST") or "127.0.0.1").strip()
    port = int(os.getenv("POINTATLAS_PORT") or "8000")
    # 重开就生效：先结束占着同一个端口的旧后端（含 venv 启动器），再做端口自检。
    kill_stale_siblings(("run_web.py",), label="后端进程")
    for _ in range(10):
        if port_available(host=host, port=port):
            break
        time.sleep(0.2)
    else:
        print(f"[run_web] 请先关闭占用 {port} 端口的旧进程，"
              "或修改 PORT 后重新启动；不要连到旧实例上演示")
        sys.exit(2)
    if host in ("0.0.0.0", "::"):
        # 显式全网卡：仅限受信任局域网，服务仍无鉴权，/outputs 会暴露会话录音与页图。
        print(f"[run_web] 监听 {host}:{port}（局域网全网卡、无鉴权，/outputs 暴露"
              "会话录音与页图）；仅在受信任局域网内演示使用")
    # reload=True 会开子进程：CosyVoice/FunASR 的 4.5 GB 权重会被重复加载，
    # 而且 torch 模型在 reload 后容易卡住。开发期需要热重载时再手动打开。
    uvicorn.run(
        "backend.main:app",
        host=host,
        port=port,
        reload=False,
        # 明确单 worker：SessionStore / /api/live 小黑板 / 页缓存都是进程内状态，
        # 多 worker 会让网页轮询落到不同进程，表现成“投影端明明在线但网页没同步”。
        # 需要扩容时应先把这些状态外置（Redis/DB），不要只改这个数字。
        workers=1,
    )
