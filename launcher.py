"""PointAtlas 图形启动器：一个窗口管住后端 / 投影端 / Ollama / 调试台。

## 为什么要有它

现场调试时最耗时的不是改代码，是"哪个窗口在跑、哪个端口被占、到底起来没有"。
之前靠四个命令行窗口 + 手工 `curl /api/health`，出错时只能靠翻日志猜。
这个窗口把这些收敛成一屏：谁在跑、端口通不通、最后几行说了什么。

## 设计取舍

- **只用标准库**（tkinter + subprocess + socket）。多一个依赖就多一个现场
  装不上的风险；PyQt/Web 方案直接排除。
- **不用 shell=True**，命令按列表传。Windows 下带空格的中文路径走 shell 会
  被拆词，这是之前 `启动投影端.cmd` 踩过的坑。
- **UI 线程绝不阻塞**：所有子进程读日志、端口探测都在后台线程，UI 只做
  `after()` 轮询队列。否则拖动窗口就会假死。
- **状态以"端口 + 进程退出码"双证据判断**，不看"我点过启动按钮"——子进程
  秒退（端口被占、缺依赖）时按钮状态会骗人。

## 彩排模式

没有投影仪/没有实体书时，勾上「彩排」即可：
  - `SDL_VIDEODRIVER=dummy` → 虚拟屏（不弹窗、不占第二块屏）
  - `POINTATLAS_CAM_IMAGE=<图片>` → 用一张绘本图代替摄像头
这样 S0→S5 全链路能在没有硬件的情况下跑通，日志照样能看。

用法：双击 `启动器.cmd`，或 `python launcher.py`。
"""
from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parent
CONF_PATH = ROOT / "data" / "launcher.json"

# 默认使用本副本的 Windows 虚拟环境。
DEFAULT_PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
DEFAULT_OLLAMA = r"C:\Users\Administrator\AppData\Local\Programs\Ollama\ollama.exe"

BG = "#1e1f22"
CARD = "#2b2d31"
FG = "#e6e6e6"
DIM = "#9aa0a6"
OK = "#3ddc84"
BAD = "#ff6b6b"
WAIT = "#f5c451"


def _read_dotenv(path: Path) -> dict[str, str]:
    """极简 .env 解析：KEY=VALUE，忽略注释与引号。

    只为了让投影端在 `-m app.main` 启动时也能拿到 POINTATLAS_AUDIO_SR 这类
    真机参数（run_projector.py 原本靠 runpy+load_dotenv 解决，这里自己解析
    就不用依赖 dotenv 是否装了）。
    """
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k:
            out[k] = v
    return out


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.35) -> bool:
    """端口是否有人监听。比 PID 更可靠：子进程秒退时 PID 还在但端口是空的。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def _kill_tree(pid: int) -> None:
    """结束进程树（Windows 下 uvicorn 会派生子进程，只 kill 父进程留僵尸）。"""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, check=False)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class Managed:
    """一个被托管的进程 + 它的日志线程。"""

    def __init__(self, key: str, title: str, port: int | None,
                 launcher: "Launcher"):
        self.key = key
        self.title = title
        self.port = port
        self.app = launcher
        self.popen: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self.started_at = 0.0
        self.last_exit: int | None = None

    # ---- 状态 ----
    def running(self) -> bool:
        if self.popen is None:
            return False
        return self.popen.poll() is None

    def healthy(self) -> bool:
        if self.port is None:
            return self.running()
        return _port_open(self.port)

    def status_text(self) -> str:
        """状态以**端口 + 进程**双证据判断。

        只看"我有没有拉起它"会骗人：用户可能已经用命令行/别的窗口起过后端，
        这时端口是通的、服务能用，界面却显示"未启动"，反而让人以为坏了。
        """
        if self.running():
            if self.port is None:
                return "运行中"
            return "就绪" if _port_open(self.port) else "启动中…"
        if self.port is not None and _port_open(self.port):
            return "已在运行（非本窗口启动）"
        if self.last_exit is not None:
            return f"已退出（代码 {self.last_exit}）"
        return "未启动"

    def status_color(self) -> str:
        if self.running():
            return OK if self.healthy() else WAIT
        # 外部已在运行：同样算"可用"，用绿色，别让人误以为要重启
        if self.port is not None and _port_open(self.port):
            return OK
        return BAD if self.last_exit not in (None, 0) else DIM

    def external(self) -> bool:
        """端口有人监听，但不是本窗口拉起的进程（停不掉，也不该停）。"""
        return (not self.running() and self.port is not None
                and _port_open(self.port))

    # ---- 生命周期 ----
    def start(self, cmd: list[str], env: dict[str, str], cwd: Path) -> bool:
        if self.running():
            return True
        try:
            flags = 0
            if os.name == "nt":
                # 独立进程组：关启动器不连带杀掉正在投影的投影端
                flags = subprocess.CREATE_NEW_PROCESS_GROUP
            self.popen = subprocess.Popen(
                cmd, cwd=str(cwd), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                bufsize=1, creationflags=flags)
        except Exception as exc:                # noqa: BLE001
            self.app.log(self.key, f"[启动失败] {exc}")
            self.last_exit = -1
            return False
        self.started_at = time.time()
        self.last_exit = None
        self.reader = threading.Thread(target=self._pump, daemon=True)
        self.reader.start()
        self.app.log(self.key, f"$ {' '.join(cmd)}")
        return True

    def _pump(self) -> None:
        """后台读子进程输出，逐行塞进队列（UI 线程只消费队列）。"""
        proc = self.popen
        if proc is None or proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                self.app.log(self.key, line.rstrip("\n"))
        except Exception:                       # noqa: BLE001
            pass
        code = proc.wait()
        self.last_exit = code
        self.app.log(self.key, f"— 进程结束，退出码 {code} —")

    def stop(self) -> None:
        if self.popen is None:
            return
        if self.popen.poll() is None:
            _kill_tree(self.popen.pid)
        self.popen = None
        self.app.log(self.key, "— 已停止 —")


class Launcher:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue[tuple[str, str]] = queue.Queue()
        self.cfg = self._load_conf()
        self.env_extra = _read_dotenv(ROOT / ".env")

        root.title("指间万象 PointAtlas · 知乎黑客松 S3")
        root.configure(bg=BG)
        root.geometry("1000x720")
        root.minsize(880, 620)

        self.procs = {
            "ollama": Managed("ollama", "Ollama 模型服务", 11434, self),
            "backend": Managed("backend", "后端（页理解/语音）", 8000, self),
            "projector": Managed("projector", "投影端（纸书交互）", None, self),
        }
        self._build()
        self.root.after(200, self._drain)
        self.root.after(500, self._tick)

    # ---------------------------------------------------------------- 配置
    def _load_conf(self) -> dict:
        try:
            return json.loads(CONF_PATH.read_text(encoding="utf-8"))
        except Exception:                       # noqa: BLE001
            return {}

    def _save_conf(self) -> None:
        data = {
            "python": self.var_py.get().strip(),
            "ollama": self.var_ollama.get().strip(),
            "display": self.var_display.get().strip(),
            "camera": self.var_camera.get().strip(),
            "rehearsal": bool(self.var_rehearsal.get()),
            "image": self.var_image.get().strip(),
            "char_alive": bool(self.var_char.get()),
            "seg": bool(self.var_seg.get()),
        }
        try:
            CONF_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONF_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        except Exception:                       # noqa: BLE001
            pass

    # ---------------------------------------------------------------- 界面
    def _build(self) -> None:
        pad = {"padx": 10, "pady": 4}

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", **pad)
        tk.Label(top, text="路径设置", bg=BG, fg=DIM).pack(anchor="w")

        grid = tk.Frame(top, bg=BG)
        grid.pack(fill="x", pady=(2, 0))
        self.var_py = tk.StringVar(value=self.cfg.get("python") or DEFAULT_PY)
        self.var_ollama = tk.StringVar(
            value=self.cfg.get("ollama") or self._guess_ollama())
        self._row(grid, 0, "Python", self.var_py, self._pick_py)
        self._row(grid, 1, "Ollama", self.var_ollama, self._pick_ollama)

        opts = tk.Frame(self.root, bg=BG)
        opts.pack(fill="x", **pad)
        tk.Label(opts, text="运行参数", bg=BG, fg=DIM).pack(anchor="w")
        line = tk.Frame(opts, bg=BG)
        line.pack(fill="x")

        self.var_display = tk.StringVar(value=str(self.cfg.get("display", "1")))
        self.var_camera = tk.StringVar(value=str(self.cfg.get("camera", "1")))
        tk.Label(line, text="显示器", bg=BG, fg=FG).pack(side="left")
        tk.Entry(line, textvariable=self.var_display, width=4,
                 bg=CARD, fg=FG, insertbackground=FG).pack(side="left", padx=(3, 10))
        tk.Label(line, text="摄像头", bg=BG, fg=FG).pack(side="left")
        tk.Entry(line, textvariable=self.var_camera, width=4,
                 bg=CARD, fg=FG, insertbackground=FG).pack(side="left", padx=(3, 14))

        self.var_rehearsal = tk.BooleanVar(value=bool(self.cfg.get("rehearsal")))
        tk.Checkbutton(line, text="彩排（虚拟屏+图片代替摄像头）",
                       variable=self.var_rehearsal, command=self._toggle_rehearsal,
                       bg=BG, fg=FG, selectcolor=CARD,
                       activebackground=BG, activeforeground=FG
                       ).pack(side="left", padx=(0, 10))

        self.var_char = tk.BooleanVar(value=bool(self.cfg.get("char_alive")))
        tk.Checkbutton(line, text="角色活化", variable=self.var_char,
                       bg=BG, fg=FG, selectcolor=CARD,
                       activebackground=BG, activeforeground=FG
                       ).pack(side="left", padx=(0, 10))
        self.var_seg = tk.BooleanVar(value=bool(self.cfg.get("seg")))
        tk.Checkbutton(line, text="首句分段", variable=self.var_seg,
                       bg=BG, fg=FG, selectcolor=CARD,
                       activebackground=BG, activeforeground=FG
                       ).pack(side="left")

        imgline = tk.Frame(opts, bg=BG)
        imgline.pack(fill="x", pady=(4, 0))
        self.var_image = tk.StringVar(value=self.cfg.get("image") or "")
        tk.Label(imgline, text="彩排图片", bg=BG, fg=FG).pack(side="left")
        tk.Entry(imgline, textvariable=self.var_image, bg=CARD, fg=FG,
                 insertbackground=FG).pack(side="left", fill="x", expand=True,
                                           padx=(4, 4))
        tk.Button(imgline, text="选择…", command=self._pick_image,
                  bg=CARD, fg=FG).pack(side="left")

        # ---- 进程卡片 ----
        cards = tk.Frame(self.root, bg=BG)
        cards.pack(fill="x", **pad)
        self.ui: dict[str, dict] = {}
        for key in ("ollama", "backend", "projector"):
            p = self.procs[key]
            card = tk.Frame(cards, bg=CARD, bd=0)
            card.pack(side="left", fill="x", expand=True, padx=(0, 8))
            head = tk.Frame(card, bg=CARD)
            head.pack(fill="x", padx=10, pady=(8, 0))
            dot = tk.Label(head, text="●", bg=CARD, fg=DIM, font=("Segoe UI", 12))
            dot.pack(side="left")
            tk.Label(head, text=p.title, bg=CARD, fg=FG,
                     font=("Segoe UI", 10, "bold")).pack(side="left", padx=(4, 0))
            stat = tk.Label(card, text="未启动", bg=CARD, fg=DIM, anchor="w")
            stat.pack(fill="x", padx=10)
            port = tk.Label(card, text=(f"端口 {p.port}" if p.port else "—"),
                            bg=CARD, fg=DIM, anchor="w")
            port.pack(fill="x", padx=10)
            btns = tk.Frame(card, bg=CARD)
            btns.pack(fill="x", padx=8, pady=(4, 8))
            start = tk.Button(btns, text="启动", width=6,
                              command=lambda k=key: self.start_one(k),
                              bg="#3a3d42", fg=FG, activebackground="#4a4e55")
            start.pack(side="left")
            stop = tk.Button(btns, text="停止", width=6,
                             command=lambda k=key: self.stop_one(k),
                             bg="#3a3d42", fg=FG, activebackground="#4a4e55")
            stop.pack(side="left", padx=4)
            self.ui[key] = {"dot": dot, "stat": stat, "start": start, "stop": stop}
        # ---- 全局按钮 ----
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", **pad)
        tk.Button(bar, text="▶ 全部启动", command=self.start_all,
                  bg="#2f6f4f", fg="white", activebackground="#3a8a61"
                  ).pack(side="left")
        tk.Button(bar, text="▶ 只启动后端", command=self.start_backend_only,
                  bg="#2f6f4f", fg="white", activebackground="#3a8a61"
                  ).pack(side="left", padx=(6, 0))
        tk.Button(bar, text="■ 全部停止", command=self.stop_all,
                  bg="#7a3b3b", fg="white", activebackground="#954848"
                  ).pack(side="left", padx=6)
        tk.Button(bar, text="↻ 重启后端", command=self.restart_backend,
                  bg="#3a3d42", fg=FG).pack(side="left", padx=(0, 6))
        tk.Button(bar, text="🌐 打开调试台", command=self.open_console,
                  bg="#3a3d42", fg=FG).pack(side="left")
        tk.Button(bar, text="清空日志", command=self.clear_log,
                  bg="#3a3d42", fg=FG).pack(side="right")

        # ---- 日志 ----
        logframe = tk.Frame(self.root, bg=BG)
        logframe.pack(fill="both", expand=True, **pad)
        head = tk.Frame(logframe, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="日志", bg=BG, fg=DIM).pack(side="left")
        self.var_filter = tk.StringVar(value="全部")
        ttk.Combobox(head, textvariable=self.var_filter, width=10,
                     values=["全部", "ollama", "backend", "projector"],
                     state="readonly").pack(side="left", padx=6)
        self.var_autoscroll = tk.BooleanVar(value=True)
        tk.Checkbutton(head, text="自动滚动", variable=self.var_autoscroll,
                       bg=BG, fg=FG, selectcolor=CARD,
                       activebackground=BG, activeforeground=FG
                       ).pack(side="right")

        wrap = tk.Frame(logframe, bg=CARD)
        wrap.pack(fill="both", expand=True, pady=(4, 0))
        self.log_text = tk.Text(wrap, bg="#16171a", fg=FG, insertbackground=FG,
                                wrap="none", bd=0, font=("Consolas", 9))
        self.log_text.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(wrap, command=self.log_text.yview)
        sb.pack(side="right", fill="y")
        self.log_text.configure(yscrollcommand=sb.set, state="disabled")
        # 按进程上色（日志里一眼分出是谁在说话）
        self.log_text.tag_configure("ollama", foreground="#9bb7ff")
        self.log_text.tag_configure("backend", foreground="#9be7b4")
        self.log_text.tag_configure("projector", foreground="#ffd79b")
        self.log_text.tag_configure("sys", foreground=DIM)

        self.set_status("就绪。建议顺序：Ollama → 后端 → 投影端。")
        self._toggle_rehearsal()

    def _row(self, parent, r: int, label: str, var: tk.StringVar, pick) -> None:
        tk.Label(parent, text=label, bg=BG, fg=FG, width=7, anchor="w"
                 ).grid(row=r, column=0, sticky="w")
        tk.Entry(parent, textvariable=var, bg=CARD, fg=FG,
                 insertbackground=FG).grid(row=r, column=1, sticky="ew", padx=4)
        tk.Button(parent, text="…", command=pick, bg=CARD, fg=FG, width=3
                  ).grid(row=r, column=2)
        parent.grid_columnconfigure(1, weight=1)

    # ---------------------------------------------------------------- 交互
    def _guess_ollama(self) -> str:
        for cand in (DEFAULT_OLLAMA,
                     r"C:\Program Files\Ollama\ollama.exe",
                     "ollama"):
            if cand == "ollama" or Path(cand).is_file():
                return cand
        return "ollama"

    def _pick_py(self) -> None:
        p = filedialog.askopenfilename(title="选择 python.exe",
                                       filetypes=[("Python", "python*.exe")])
        if p:
            self.var_py.set(p)

    def _pick_ollama(self) -> None:
        p = filedialog.askopenfilename(title="选择 ollama.exe",
                                       filetypes=[("Ollama", "*.exe")])
        if p:
            self.var_ollama.set(p)

    def _pick_image(self) -> None:
        p = filedialog.askopenfilename(
            title="选择彩排用的绘本图",
            initialdir=str(ROOT / "data" / "official_books"),
            filetypes=[("图片", "*.png *.jpg *.jpeg")])
        if p:
            self.var_image.set(p)

    def _toggle_rehearsal(self) -> None:
        on = bool(self.var_rehearsal.get())
        # 彩排模式必须挑一张图，否则投影端会回落到真实摄像头（可能打不开）
        if on and not self.var_image.get().strip():
            auto = ROOT / "data" / "_e2e" / "book01_p2.png"
            if auto.is_file():
                self.var_image.set(str(auto))

    def log(self, key: str, line: str) -> None:
        self.q.put((key, line))

    def set_status(self, text: str) -> None:
        self.log("sys", text)

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def open_console(self) -> None:
        port = self.procs["backend"].port or 8000
        if not _port_open(port):
            messagebox.showwarning("调试台", "后端还没起来，先启动后端。")
            return
        webbrowser.open(f"http://127.0.0.1:{port}/")

    # ---------------------------------------------------------------- 命令
    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(self.env_extra)          # .env 里的真机参数
        env["PYTHONPATH"] = str(ROOT)
        env["PYTHONUNBUFFERED"] = "1"
        if self.var_char.get():
            env["POINTATLAS_CHARACTER_ALIVE"] = "1"
            env["POINTATLAS_CHARACTER_ANIM"] = "1"
            env["POINTATLAS_CHARACTER_VOICE"] = "1"
        if self.var_seg.get():
            env["POINTATLAS_QA_SEGMENT_TTS"] = "1"
            env["POINTATLAS_QA_SEG_PLAY"] = "1"
        return env

    def _cmd_ollama(self) -> list[str]:
        return [self.var_ollama.get().strip() or "ollama", "serve"]

    def _cmd_backend(self) -> list[str]:
        return [self.var_py.get().strip() or DEFAULT_PY, "-u", "run_web.py"]

    def _cmd_projector(self) -> list[str]:
        env_rehearsal = bool(self.var_rehearsal.get())
        cmd = [self.var_py.get().strip() or DEFAULT_PY, "-u", "-m", "app.main",
               "--display", (self.var_display.get() or "1").strip(),
               "--camera", (self.var_camera.get() or "1").strip(),
               "--backend", "http"]
        if env_rehearsal:
            # 彩排不接硬件：显示索引无意义，但保留参数不影响
            pass
        return cmd

    def _projector_env(self) -> dict[str, str]:
        env = self._env()
        if self.var_rehearsal.get():
            env["SDL_VIDEODRIVER"] = "dummy"
            img = self.var_image.get().strip()
            if img:
                env["POINTATLAS_CAM_IMAGE"] = img
        return env

    # ---------------------------------------------------------------- 控制
    def start_one(self, key: str) -> None:
        p = self.procs[key]
        if key == "ollama":
            cmd, env = self._cmd_ollama(), self._env()
        elif key == "backend":
            cmd, env = self._cmd_backend(), self._env()
        else:
            cmd, env = self._cmd_projector(), self._projector_env()
        if p.start(cmd, env, ROOT):
            self._save_conf()

    def stop_one(self, key: str) -> None:
        self.procs[key].stop()

    def start_backend_only(self) -> None:
        """只拉起模型服务 + 后端，不开投影端：网页调试/纯后端测试用。"""
        self.set_status("正在启动 Ollama（仅后端模式）…")
        self.start_one("ollama")

        def later() -> None:
            self.root.after(0, lambda: self.set_status("正在启动后端…"))
            self.root.after(0, lambda: self.start_one("backend"))

            def wait_backend(tries: int = 40) -> None:
                if _port_open(8000):
                    self.root.after(0, lambda: self.set_status(
                        "后端就绪（未启动投影端），可打开调试台。"))
                    return
                if tries <= 0:
                    self.root.after(0, lambda: self.set_status(
                        "后端 30 s 未就绪（看 backend 日志）"))
                    return
                self.root.after(1000, lambda: wait_backend(tries - 1))

            wait_backend()

        threading.Thread(target=later, daemon=True).start()

    def start_all(self) -> None:
        """按依赖顺序拉起：Ollama（模型）→ 后端（等 health）→ 投影端。

        后端起不来时**不启动投影端**——否则投影端会连不上后端、页理解全降级，
        现场看到的是一堆"看不清"的提示，反而更难判断问题在哪。
        """
        self.set_status("正在启动 Ollama…")
        self.start_one("ollama")

        def later() -> None:
            self.root.after(0, lambda: self.set_status("正在启动后端…"))
            self.root.after(0, lambda: self.start_one("backend"))

            def wait_backend(tries: int = 40) -> None:
                if _port_open(8000):
                    self.root.after(0, lambda: self.set_status(
                        "后端就绪，正在启动投影端…"))
                    self.root.after(0, lambda: self.start_one("projector"))
                    self.root.after(0, lambda: self.set_status("全部启动完成。"))
                    return
                if tries <= 0:
                    self.root.after(0, lambda: self.set_status(
                        "后端 30 s 未就绪，已跳过投影端启动（看 backend 日志）"))
                    return
                self.root.after(1000, lambda: wait_backend(tries - 1))

            wait_backend()

        threading.Thread(target=later, daemon=True).start()

    def stop_all(self) -> None:
        for key in ("projector", "backend", "ollama"):
            self.procs[key].stop()
        self.set_status("已全部停止。")

    def restart_backend(self) -> None:
        self.procs["backend"].stop()
        self.root.after(800, lambda: self.start_one("backend"))

    # ---------------------------------------------------------------- 循环
    def _drain(self) -> None:
        """把队列里的日志刷到 Text（每帧最多 200 行，避免日志洪水卡 UI）。"""
        rows: list[tuple[str, str]] = []
        for _ in range(200):
            try:
                rows.append(self.q.get_nowait())
            except queue.Empty:
                break
        if rows:
            flt = self.var_filter.get()
            self.log_text.configure(state="normal")
            for key, line in rows:
                if flt != "全部" and key != flt and key != "sys":
                    continue
                stamp = time.strftime("%H:%M:%S")
                self.log_text.insert("end", f"{stamp} [{key:9s}] {line}\n", key)
            self.log_text.configure(state="disabled")
            if self.var_autoscroll.get():
                self.log_text.see("end")
        self.root.after(180, self._drain)

    def _tick(self) -> None:
        for key, p in self.procs.items():
            ui = self.ui[key]
            ui["dot"].configure(fg=p.status_color())
            ui["stat"].configure(text=p.status_text(),
                                 fg=(FG if (p.running() or p.external()) else DIM))
            ext = p.external()
            # 外部已占用端口时：不能再启动（会撞端口），也不该由本窗口停掉
            ui["start"].configure(
                state=("disabled" if (p.running() or ext) else "normal"))
            ui["stop"].configure(state=("normal" if p.running() else "disabled"))
            ui["stop"].configure(text=("外部" if ext else "停止"))
        self.root.after(700, self._tick)


def main() -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"无法创建窗口（无图形环境？）：{exc}")
        print("本项目是 Windows 桌面环境使用；服务器/SSH 下请直接用命令行启动。")
        return 1
    Launcher(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
