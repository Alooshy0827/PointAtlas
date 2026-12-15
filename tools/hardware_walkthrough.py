"""实机走查：一条命令按顺序检查投影、相机、书页、手部、语音、音效和教程。

只读诊断：不写标定、不改数据；所有证据只写
`data/reports/hw_walkthrough_<YYYYmmdd_HHMMSS>/`。

用法（项目根目录，唯一解释器）：
    python -m tools.hardware_walkthrough --list
    python -m tools.hardware_walkthrough --dry-run
    python -m tools.hardware_walkthrough --display 1 --camera 1
    python -m tools.hardware_walkthrough --only env,projection,camera
    python -m tools.hardware_walkthrough --display 1 --camera 1 \
        --loopback "立体声混音"

默认是交互式：自动项打印指标，人工项按
    回车 = PASS / f = FAIL / s = SKIP
并填一句备注。教程步骤只打印启动命令，由操作员在另一终端启动投影端，
完成后回脚本逐项填写 7 步教程和 5 条交互抽查。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
INTERACTIVE = True


# ============================================================
# 报告
# ============================================================

@dataclass
class Check:
    id: str
    title: str
    status: str = SKIP
    note: str = ""
    metrics: dict = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)


@dataclass
class Report:
    run_id: str
    out_dir: Path
    started_at: str
    host: dict
    argv: list[str]
    results: list[Check] = field(default_factory=list)


STEPS = (
    ("env", "环境与依赖",
     "Python/OS/CPU/RAM/GPU、显示器、音频设备、手部模型、TTS/ASR/SR 权重、"
     "SFX、calib.json、后端 /api/health"),
    ("projection", "投影测试图与安全区",
     "四角标记、安全区、色块/灰阶、64/40/30/24 px 字号、中心十字；"
     "操作员确认四角可见、边缘字清楚、颜色正常"),
    ("camera", "相机枚举与俯拍机位",
     "逐索引抓帧，打印分辨率/FOURCC/清晰度/肤色/书页检出；操作员选中书台相机"),
    ("book", "书页检测、矫正与 OCR",
     "Camera + PageTracker 跑 10 s，保存最清晰页图并跑 OCR；"
     "操作员确认页图完整、OCR 文字正确"),
    ("hand", "手部、捏合与停留",
     "MediaPipe/ONNX 跑 15 s，统计手检出率、捏合比、捏合/停留触发；"
     "操作员确认光点跟手、捏合触发"),
    ("voice", "麦克风、回放与 ASR",
     "录 4 s、回放、ASR（HTTP 优先，本地兜底）、字符覆盖率与 RMS；"
     "可选回环测播放首音"),
    ("tts", "TTS 合成与播放",
     "speak_to_file 合成中文提示句，记录引擎/耗时并播放；操作员确认清楚"),
    ("sfx", "交互音效",
     "SoundBoard 依次播放 7 个 Kenney 音效；操作员确认都能听到、不刺耳"),
    ("live", "投影教程与交互抽查",
     "打印启动命令（POINTATLAS_TUTORIAL=force），操作员完成 7 步教程 + "
     "5 条交互抽查后逐项填写"),
)

STEP_MAP = {sid: (title, desc) for sid, title, desc in STEPS}


def _new_report(args) -> Report:
    run_id = time.strftime("%Y%m%d_%H%M%S")
    if args.out:
        out = Path(args.out)
    else:
        out = ROOT / "data" / "reports" / f"hw_walkthrough_{run_id}"
    out.mkdir(parents=True, exist_ok=True)
    return Report(
        run_id=run_id,
        out_dir=out,
        started_at=time.strftime("%Y-%m-%d %H:%M:%S"),
        host=_host_info(),
        argv=list(sys.argv),
    )


def _add(report: Report, cid: str, status: str, note: str = "",
         metrics: dict | None = None, artifacts: list[str] | None = None) -> Check:
    title, _desc = STEP_MAP.get(cid, (cid, ""))
    chk = Check(cid, title, status, note, metrics or {}, artifacts or [])
    report.results.append(chk)
    print(f"  -> {status}" + (f"  {note}" if note else ""), flush=True)
    return chk


def _jsonable(value):
    """把 Path / numpy 标量 / 数组转成 json 可写类型。"""
    import numpy as np
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def _summary(report: Report) -> dict:
    return {
        "pass": sum(1 for c in report.results if c.status == PASS),
        "fail": sum(1 for c in report.results if c.status == FAIL),
        "skip": sum(1 for c in report.results if c.status == SKIP),
        "blocking": [c.id for c in report.results if c.status == FAIL],
    }


def _metric_brief(metrics: dict) -> str:
    parts = []
    for key, value in metrics.items():
        if isinstance(value, (dict, list, tuple)) or value is None:
            continue
        text = str(value)
        if len(text) > 40:
            text = text[:37] + "..."
        parts.append(f"{key}={text}")
        if len(parts) >= 5:
            break
    return "，".join(parts)


def _write_report(report: Report, ctx: dict) -> Path:
    summary = _summary(report)
    data = {
        "run_id": report.run_id,
        "started_at": report.started_at,
        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "host": report.host,
        "argv": report.argv,
        "context": _jsonable(ctx),
        "results": [
            {
                "id": c.id,
                "title": c.title,
                "status": c.status,
                "note": c.note,
                "metrics": _jsonable(c.metrics),
                "artifacts": c.artifacts,
            }
            for c in report.results
        ],
        "summary": summary,
    }
    json_path = report.out_dir / "report.json"
    json_path.write_text(json.dumps(_jsonable(data), ensure_ascii=False, indent=2),
                         encoding="utf-8")

    lines = [
        "# 实机走查报告",
        "",
        f"- 运行编号：`{report.run_id}`",
        f"- 开始：{report.started_at}",
        f"- 结束：{data['finished_at']}",
        f"- 主机：{report.host.get('os', '')} / CPU {report.host.get('cpu_count')} 核"
        f" / RAM {report.host.get('ram_gb') or '?'} GB",
        f"- 命令：`{' '.join(report.argv)}`",
        f"- 通过：{summary['pass']}，失败：{summary['fail']}，跳过：{summary['skip']}",
        "",
        "## 结果",
        "",
        "| 步骤 | 结果 | 关键指标 | 备注 | 证据 |",
        "|---|---|---|---|---|",
    ]
    for c in report.results:
        metrics = _metric_brief(c.metrics).replace("|", "\\|")
        note = (c.note or "").replace("|", "\\|")
        arts = "<br>".join(c.artifacts) if c.artifacts else ""
        lines.append(f"| {c.title} | **{c.status}** | {metrics} | {note} | {arts} |")
    lines += ["", "## 阻塞项", ""]
    if summary["blocking"]:
        for cid in summary["blocking"]:
            chk = next(c for c in report.results if c.id == cid)
            lines.append(f"- `{cid}` {chk.title}：{chk.note or '未通过'}")
    else:
        lines.append("- 无")
    lines += [
        "",
        "## 通过标准",
        "",
    ]
    for sid, title, desc in STEPS:
        lines.append(f"- **{title}**（`{sid}`）：{desc}")
    lines += [
        "",
        "## 说明",
        "",
        "- 本报告由 `tools/hardware_walkthrough.py` 生成；自动指标 + 操作员确认共同决定 PASS/FAIL/SKIP。",
        "- 回环口径：本机播放 → 回环输入首个非静音样本，不是 `/interact` HTTP 首音。",
        "- 全程不写 `calib.json`、不改 `data/official_fullrun`；投影端教程完成会写 `data/.tutorial_done`。",
    ]
    md_path = report.out_dir / "report.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path


# ============================================================
# 基础探测
# ============================================================

def _host_info() -> dict:
    info = {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "os": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor() or "",
        "cpu_count": os.cpu_count(),
    }
    try:
        from backend import resource as R
        ram = R.ram_gb()
        info["ram"] = _jsonable(ram)
        if isinstance(ram, dict):
            for key, scale in (("total_gb", 1.0), ("total", 1.0), ("total_mb", 1.0 / 1024.0)):
                if ram.get(key):
                    info["ram_gb"] = round(float(ram[key]) * scale, 1)
                    break
    except Exception as exc:                         # noqa: BLE001
        info["ram_error"] = repr(exc)
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=4,
            encoding="utf-8", errors="replace")
        if p.returncode == 0 and p.stdout.strip():
            info["gpu"] = [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]
    except Exception as exc:                         # noqa: BLE001
        info["gpu_error"] = repr(exc)
    return info


def _model_status() -> dict:
    from app import config as C
    paths = {
        "hand_mediapipe": Path(C.HAND_MP_MODEL),
        "hand_onnx": Path(C.MODELS_DIR) / C.HAND_MODEL,
        "sr_model": Path(C.ASSET_ROOT) / "models" / "sr" / "super-resolution-10.onnx",
        "sfx_dir": ROOT / "assets" / "sfx",
        "calib": ROOT / C.CALIB_FILE,
    }
    out = {}
    for name, path in paths.items():
        out[name] = {
            "path": str(path),
            "exists": path.exists(),
            "size": path.stat().st_size if path.is_file() else 0,
        }
    try:
        from backend.agents import tts_cpu, asr_cpu
        out["tts_cpu"] = bool(tts_cpu.available())
        out["asr_cpu"] = bool(asr_cpu.available())
    except Exception as exc:                         # noqa: BLE001
        out["engine_error"] = repr(exc)
    try:
        from backend.agents import ocr_enhance
        out["ocr"] = _jsonable(ocr_enhance.info())
    except Exception as exc:                         # noqa: BLE001
        out["ocr_error"] = repr(exc)
    return out


def _audio_devices() -> list[dict] | dict:
    try:
        import sounddevice as sd
    except Exception as exc:                         # noqa: BLE001
        return {"error": repr(exc)}
    rows = []
    try:
        for idx, dev in enumerate(sd.query_devices()):
            rows.append({
                "index": idx,
                "name": str(dev.get("name", "")),
                "in": int(dev.get("max_input_channels", 0)),
                "out": int(dev.get("max_output_channels", 0)),
                "sr": int(dev.get("default_samplerate", 0) or 0),
            })
    except Exception as exc:                         # noqa: BLE001
        return {"error": repr(exc)}
    return rows


def _monitors() -> list[dict] | dict:
    try:
        from app import display
        return [
            {"index": i, "x": x, "y": y, "w": w, "h": h}
            for i, (x, y, w, h) in enumerate(display.list_monitors())
        ]
    except Exception as exc:                         # noqa: BLE001
        return {"error": repr(exc)}


def _backend_health(url: str) -> dict:
    import urllib.request
    last = {}
    for path in ("/api/health", "/health"):
        try:
            with urllib.request.urlopen(url.rstrip("/") + path, timeout=2.0) as resp:
                body = resp.read(300).decode("utf-8", "replace")
                return {"ok": 200 <= resp.status < 300, "status": resp.status,
                        "path": path, "body": body[:200]}
        except Exception as exc:                     # noqa: BLE001
            last = {"ok": False, "path": path, "error": repr(exc)}
    return last


def _cue(label: str = "") -> None:
    """测试开始前的听觉提醒：低叮=准备，高叮=开始。"""
    try:
        from app import voice
        print(f"  [cue] {label}（低叮=准备，高叮=开始）", flush=True)
        voice.start_cue()
    except Exception as exc:                         # noqa: BLE001
        print(f"  [cue] 提示音不可用：{exc}", flush=True)


def _announce(text: str, out_dir: Path, wait: float = 3.0) -> None:
    """用 TTS 播报操作指令，播完后再留 wait 秒准备时间。"""
    try:
        from app import voice
        from backend.agents import speech
        # pygame.mixer.music 在 Windows 会锁住正在播放的 wav；每次播报使用独立
        # 文件，避免下一轮 TTS 原子替换旧 `_announce.wav` 时 WinError 5。
        path = out_dir / f"_announce_{time.time_ns()}.wav"
        out, _engine = speech.speak_to_file(text, path, language="zh")
        duration = voice.duration(out)
        print(f"  [announce] {text}（播报 {duration:.1f}s + 等待 {wait:.1f}s）",
              flush=True)
        voice.play(out)
        time.sleep(duration + max(0.0, wait))
    except Exception as exc:                         # noqa: BLE001
        print(f"  [announce] 语音播报不可用：{exc}；静默等待 {wait:.1f}s",
              flush=True)
        time.sleep(max(0.0, wait))


def _start_beep() -> None:
    """准备时间结束后的“开始采集”提示音。"""
    try:
        from app import voice
        voice.beep(990.0, 0.2, volume=0.5)
        time.sleep(0.35)
    except Exception:                                # noqa: BLE001
        time.sleep(0.2)


def _resolve_device(name: str, kind: str) -> int | None:
    """设备名/索引 → sounddevice 索引；空字符串返回 None（默认设备）。"""
    if not name:
        return None
    try:
        return int(str(name))
    except ValueError:
        pass
    import sounddevice as sd
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    for idx, dev in enumerate(sd.query_devices()):
        if (str(name).lower() in str(dev.get("name", "")).lower()
                and int(dev.get(key, 0)) > 0):
            return idx
    raise RuntimeError(f"没有找到{kind}设备：{name}")


def _set_default_input(device: int | None):
    """临时把默认输入切到指定麦克风；返回旧值供恢复。"""
    if device is None:
        return None
    import sounddevice as sd
    old = sd.default.device
    out = old[1] if isinstance(old, (tuple, list)) and len(old) > 1 else None
    sd.default.device = (device, out)
    return old


def _restore_default_input(old):
    if old is None:
        return
    import sounddevice as sd
    sd.default.device = old


# ============================================================
# 交互确认
# ============================================================

def _ask_items(items: list[tuple[str, str]]) -> tuple[str, dict, str]:
    """逐项确认；返回 (状态, 子项结果, 备注)。"""
    if not INTERACTIVE:
        return SKIP, {key: None for key, _ in items}, "非交互模式，未做人工确认"
    result = {}
    print("  请逐项确认：", flush=True)
    for key, label in items:
        while True:
            raw = input(f"    {label} [Y/n/s]: ").strip().lower()
            if raw in ("", "y", "yes", "p", "pass"):
                result[key] = True
                break
            if raw in ("n", "no", "f", "fail"):
                result[key] = False
                break
            if raw in ("s", "skip"):
                result[key] = None
                break
            print("      输入 y / n / s")
    if any(v is False for v in result.values()):
        status = FAIL
        failed = [label for (key, label), v in zip(items, result.values()) if v is False]
        note = "未通过：" + "；".join(failed)
    elif all(v is None for v in result.values()):
        status, note = SKIP, "人工项全部跳过"
    else:
        status = PASS
        skipped = [label for (key, label), v in zip(items, result.values()) if v is None]
        note = "跳过：" + "；".join(skipped) if skipped else ""
    return status, result, note


def _ask_index(prompt: str, default: int) -> int:
    if not INTERACTIVE:
        return default
    while True:
        raw = input(f"  {prompt} [{default}]: ").strip()
        if not raw:
            return default
        try:
            return int(raw)
        except ValueError:
            print("  请输入整数索引")


# ============================================================
# 步骤 1：环境
# ============================================================

def step_env(report: Report, ctx: dict, args) -> None:
    print("\n=== [env] 环境与依赖 ===", flush=True)
    host = report.host
    monitors = _monitors()
    models = _model_status()
    audio = _audio_devices()
    health = _backend_health(args.backend_url)

    print(f"  Python {host.get('python')}  CPU {host.get('cpu_count')} 核  "
          f"RAM {host.get('ram_gb') or '?'} GB")
    if host.get("gpu"):
        for line in host["gpu"]:
            print(f"  GPU {line}")
    if isinstance(monitors, dict):
        print(f"  显示器枚举失败：{monitors.get('error')}")
    else:
        for mon in monitors:
            print(f"  显示器[{mon['index']}] {mon['w']}x{mon['h']} "
                  f"origin=({mon['x']},{mon['y']})")
    if isinstance(audio, dict):
        print(f"  音频设备枚举失败：{audio.get('error')}")
    else:
        ins = [d for d in audio if d["in"] > 0]
        outs = [d for d in audio if d["out"] > 0]
        print(f"  音频：输入 {len(ins)} 个 / 输出 {len(outs)} 个")
        for dev in (ins[:6] + outs[:4]):
            print(f"    [{dev['index']}] {dev['name']}  in={dev['in']} out={dev['out']}")
    print(f"  后端 {args.backend_url}/api/health：{health.get('ok')} "
          f"{health.get('error', '')}")
    for name in ("hand_mediapipe", "hand_onnx", "sr_model", "sfx_dir", "calib"):
        item = models.get(name, {})
        print(f"  {name}: exists={item.get('exists')} {item.get('path')}")
    print(f"  TTS/ASR：tts_cpu={models.get('tts_cpu')} "
          f"asr_cpu={models.get('asr_cpu')}")
    print(f"  OCR：{models.get('ocr')}")

    blocking = []
    if isinstance(monitors, dict) or not monitors:
        blocking.append("未枚举到显示器")
    if not (models.get("hand_mediapipe", {}).get("exists")
            or models.get("hand_onnx", {}).get("exists")):
        blocking.append("手部模型缺失")
    status = FAIL if blocking else PASS
    note = "；".join(blocking)

    env = {"host": host, "monitors": monitors, "models": models,
           "audio": audio, "backend": health}
    path = report.out_dir / "env.json"
    path.write_text(json.dumps(_jsonable(env), ensure_ascii=False, indent=2),
                    encoding="utf-8")
    _add(report, "env", status, note, {
        "monitors": len(monitors) if isinstance(monitors, list) else 0,
        "audio_inputs": (sum(1 for d in audio if d.get("in", 0) > 0)
                         if isinstance(audio, list) else 0),
        "backend_ok": bool(health.get("ok")),
    }, [path.name])


# ============================================================
# 步骤 2：投影
# ============================================================

def step_projection(report: Report, ctx: dict, args) -> None:
    print("\n=== [projection] 投影测试图与安全区 ===", flush=True)
    print(f"  投影会在选中的显示器上显示 {args.projection_seconds:.0f} s；"
          "按 SPACE/ESC 可提前结束。")
    _cue("投影测试")
    _announce("请看投影。检查四个角、四档字和颜色。", report.out_dir)
    _start_beep()
    try:
        import pygame
        from app import config as C
        from app import display
    except Exception as exc:                         # noqa: BLE001
        _add(report, "projection", FAIL, f"pygame/display 不可用：{exc!r}")
        return

    screen = None
    try:
        screen, size = display.open_on_monitor(args.display)
        ctx["display_size"] = size
        ox, oy, fw, fh = display.fit_frame(size)
        canvas_w, canvas_h = C.OUT_W, C.OUT_H

        def px(x, y):
            return (int(ox + x * fw / canvas_w), int(oy + y * fh / canvas_h))

        def fsize(value):
            return max(12, int(round(value * fw / canvas_w)))

        def blit_center(text, y, font, color):
            surf = font.render(text, True, color)
            x, yy = px(canvas_w // 2, y)
            screen.blit(surf, (x - surf.get_width() // 2, yy))

        font_title = pygame.font.SysFont(
            "Microsoft YaHei,SimHei,Arial", fsize(C.FONT_SIZE_TITLE))
        font_hint = pygame.font.SysFont(
            "Microsoft YaHei,SimHei,Arial", fsize(C.FONT_SIZE_HINT))
        font_body = pygame.font.SysFont(
            "Microsoft YaHei,SimHei,Arial", fsize(C.FONT_SIZE_BODY))
        font_small = pygame.font.SysFont(
            "Microsoft YaHei,SimHei,Arial", fsize(C.FONT_SIZE_SMALL))
        clock = pygame.time.Clock()
        t0 = time.perf_counter()
        done = False
        while not done:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    done = True
                elif (event.type == pygame.KEYDOWN
                      and event.key in (pygame.K_SPACE, pygame.K_ESCAPE, pygame.K_q)):
                    done = True
            screen.fill((0, 0, 0))
            pygame.draw.rect(screen, (70, 70, 70),
                             pygame.Rect(ox, oy, fw, fh), 2)

            # 四角 L 标记：按 align-inset 内缩，便于对齐灰色垫子四角
            inset = max(0.0, min(0.20, float(args.align_inset)))
            ax0 = ox + int(fw * inset)
            ay0 = oy + int(fh * inset)
            ax1 = ox + fw - int(fw * inset)
            ay1 = oy + fh - int(fh * inset)
            pygame.draw.rect(screen, (90, 90, 90),
                             pygame.Rect(ax0, ay0, ax1 - ax0, ay1 - ay0), 1)
            arm = max(20, fw // 20)
            for cx, cy, sx, sy in (
                    (ax0, ay0, 1, 1), (ax1, ay0, -1, 1),
                    (ax0, ay1, 1, -1), (ax1, ay1, -1, -1)):
                pygame.draw.line(screen, (255, 212, 137), (cx, cy),
                                 (cx + sx * arm, cy), 4)
                pygame.draw.line(screen, (255, 212, 137), (cx, cy),
                                 (cx, cy + sy * arm), 4)

            # 安全区
            left, top, right, bottom = C.PROJ_SAFE_INSETS
            safe = pygame.Rect(
                ox + int(left * fw), oy + int(top * fh),
                int(fw * (1 - left - right)), int(fh * (1 - top - bottom)))
            pygame.draw.rect(screen, (255, 212, 137), safe, 3)

            # 色块
            colors = [
                ("暖白", (255, 246, 224)), ("琥珀", (255, 212, 137)),
                ("青", (140, 226, 214)), ("红", (220, 70, 70)),
                ("绿", (70, 200, 100)), ("蓝", (70, 120, 230)),
            ]
            bw, bh, gap = int(fw * 0.11), int(fh * 0.075), int(fw * 0.012)
            total = len(colors) * bw + (len(colors) - 1) * gap
            start_x = ox + (fw - total) // 2
            for i, (name, color) in enumerate(colors):
                rect = pygame.Rect(start_x + i * (bw + gap), oy + int(fh * 0.14),
                                   bw, bh)
                pygame.draw.rect(screen, color, rect)
                label = font_small.render(name, True, (220, 220, 220))
                screen.blit(label, (rect.x, rect.bottom + 4))

            # 灰阶
            steps = 8
            sw = int(fw * 0.055)
            total = steps * sw
            sx = ox + (fw - total) // 2
            for i in range(steps):
                v = int(255 * i / (steps - 1))
                pygame.draw.rect(screen, (v, v, v),
                                 pygame.Rect(sx + i * sw, oy + int(fh * 0.30),
                                             sw, int(fh * 0.055)))

            blit_center("投影走查：把四角 L 标记对齐灰色垫子", int(fh * 0.03),
                        font_title, (255, 246, 224))
            blit_center("64 px 标题：刘看山陪你读绘本", int(fh * 0.42),
                        font_title, (255, 246, 224))
            blit_center("40 px 提示：把书放到光框中间", int(fh * 0.53),
                        font_hint, (255, 246, 224))
            blit_center("30 px 正文：手指点一点画面里的小狗", int(fh * 0.62),
                        font_body, (235, 235, 235))
            blit_center("24 px 小字：家长可在这里看标定提示", int(fh * 0.69),
                        font_small, (200, 200, 200))

            cx, cy = px(canvas_w // 2, canvas_h // 2)
            pygame.draw.line(screen, (255, 212, 137),
                             (cx - 30, cy), (cx + 30, cy), 2)
            pygame.draw.line(screen, (255, 212, 137),
                             (cx, cy - 30), (cx, cy + 30), 2)

            remain = max(0.0, args.projection_seconds - (time.perf_counter() - t0))
            blit_center("把四角 L 标记对齐灰色垫子四角；再看安全区/色块/灰阶/四档字号",
                        int(fh * 0.80), font_small, (170, 170, 170))
            blit_center(f"检查完按 SPACE/ESC 结束  {remain:0.1f}s", int(fh * 0.87),
                        font_body, (255, 212, 137))
            pygame.display.flip()
            clock.tick(30)
            if remain <= 0:
                done = True

        shot = report.out_dir / "projection_pattern.png"
        try:
            pygame.image.save(screen, str(shot))
        except Exception as exc:                     # noqa: BLE001
            print(f"  截图保存失败：{exc}")
    except Exception as exc:                         # noqa: BLE001
        _add(report, "projection", FAIL, f"投影测试图失败：{exc!r}")
        return
    finally:
        try:
            pygame.display.quit()
        except Exception:                            # noqa: BLE001
            pass

    status, checks, note = _ask_items([
        ("corners", "四角 L 标记都在投影光里，没有被切掉"),
        ("text", "64/40/30/24 px 四档字号从 0.5–1 m 都能看清"),
        ("color", "色块/灰阶/暖白色正常，没有明显偏色或暗角影响阅读"),
    ])
    artifacts = [shot.name] if shot.exists() else []
    _add(report, "projection", status, note,
         {"display": args.display, "size": list(ctx.get("display_size") or []),
          "checks": checks}, artifacts)


# ============================================================
# 步骤 3：相机
# ============================================================

def step_camera(report: Report, ctx: dict, args) -> None:
    print("\n=== [camera] 相机枚举与俯拍机位 ===", flush=True)
    try:
        import cv2
        from app import config as C
        from app import page
        from tools.hw_probe import _grab, _work
    except Exception as exc:                         # noqa: BLE001
        _add(report, "camera", FAIL, f"相机依赖不可用：{exc!r}")
        return

    indices = []
    for part in str(args.camera_indices).split(","):
        part = part.strip()
        if part:
            try:
                indices.append(int(part))
            except ValueError:
                pass
    rows = []
    for idx in indices:
        print(f"  打开相机 index={idx} …", flush=True)
        frame, meta = _grab(idx, n=8)
        if frame is None:
            print(f"    idx {idx}: 打不开或无帧")
            rows.append({"index": idx, "ok": False})
            continue
        work = _work(frame)
        raw_path = report.out_dir / f"camera_raw_{idx}.jpg"
        work_path = report.out_dir / f"camera_work_{idx}.jpg"
        page.save_image(frame, raw_path)
        page.save_image(work, work_path)
        gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
        quad = page._largest_book_contour(gray)
        blur = float(page.blur_score(work))
        skin = float(page.skin_ratio(work))
        ratio = float(page.quad_area(quad) / (C.CAM_W * C.CAM_H)) if quad is not None else 0.0
        w, h, fourcc = meta
        fourcc = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in str(fourcc))
        rows.append({
            "index": idx, "ok": True, "capture": f"{w}x{h}", "fourcc": fourcc,
            "work": f"{C.CAM_W}x{C.CAM_H}", "blur": round(blur, 1),
            "skin": round(skin, 4), "book_found": quad is not None,
            "area_ratio": round(ratio, 4),
            "raw": raw_path.name, "work_file": work_path.name,
        })
        print(f"    idx {idx}: 采集 {w}x{h} {fourcc} -> 工作 {C.CAM_W}x{C.CAM_H}  "
              f"清晰度={blur:.1f} 肤色={skin:.3f} 书页={quad is not None} "
              f"面积={ratio:.3f}")

    ctx["camera_rows"] = rows
    good = [r for r in rows if r.get("ok")]
    if not good:
        _add(report, "camera", FAIL, "没有可用相机", {"rows": rows})
        return
    if any(r["index"] == args.camera for r in good):
        default = args.camera
    else:
        default = max(good, key=lambda r: (r.get("book_found", False), r.get("blur", 0)))["index"]
    ctx["camera"] = _ask_index("用哪台做俯拍书台？索引", default)
    if ctx["camera"] not in {r["index"] for r in good}:
        print(f"  index={ctx['camera']} 没有可用画面，回落到 {default}")
        ctx["camera"] = default
    print(f"  选用相机 index={ctx['camera']}")
    status, checks, note = _ask_items([
        ("view", "选中相机能看到完整书台/桌面，不是内置摄像头或虚拟摄像头"),
        ("exposure", "画面没有严重过曝/欠曝/死帧"),
        ("index", f"选中的相机索引 {ctx['camera']} 正确"),
    ])
    artifacts = []
    for row in rows:
        for key in ("raw", "work_file"):
            if row.get(key):
                artifacts.append(row[key])
    _add(report, "camera", status, note,
         {"selected": ctx["camera"], "rows": rows, "checks": checks},
         artifacts)


# ============================================================
# 步骤 4：书页与 OCR
# ============================================================

def step_book(report: Report, ctx: dict, args) -> None:
    print("\n=== [book] 书页检测、矫正与 OCR ===", flush=True)
    print(f"  请把绘本摊平放到光框中间，手拿开；采集 {args.book_seconds:.0f} s。")
    _cue("书页采集")
    _announce("请把绘本摊平，放到灰色垫子中间，手拿开。", report.out_dir)
    _start_beep()
    try:
        from app import calib as calib_mod
        from app import config as C
        from app import page
        from app.camera import Camera
        from app.page import PageTracker
    except Exception as exc:                         # noqa: BLE001
        _add(report, "book", FAIL, f"书页模块不可用：{exc!r}")
        return

    cam = None
    try:
        cam = Camera(prefer=int(ctx.get("camera", args.camera)))
        calib = calib_mod.Calibration.load(Path(ROOT) / C.CALIB_FILE)
        tracker = PageTracker()
        tracker.set_roi_from_calib(calib)
        deadline = time.perf_counter() + max(3.0, args.book_seconds)
        n = found = 0
        blurs: list[float] = []
        ratios: list[float] = []
        best = None
        best_blur = -1.0
        last_frame = None
        next_print = time.perf_counter() + 1.0
        while time.perf_counter() < deadline:
            ok, frame, _ = cam.read()
            if not ok or frame is None:
                time.sleep(0.01)
                continue
            last_frame = frame.copy()
            now = time.perf_counter()
            obs = tracker.update(frame, now)
            n += 1
            if obs.found:
                found += 1
                blur = float(obs.blur or 0.0)
                blurs.append(blur)
                ratios.append(float(obs.area_ratio or 0.0))
                if obs.warped is not None and blur > best_blur:
                    best = obs.warped.copy()
                    best_blur = blur
            if now >= next_print:
                next_print = now + 1.0
                print(f"    已采 {n} 帧，书页检出 {found}，"
                      f"最近面积占比 {obs.area_ratio:.3f}，清晰度 {obs.blur or 0:.1f}")
    except Exception as exc:                         # noqa: BLE001
        _add(report, "book", FAIL, f"书页采集失败：{exc!r}")
        return
    finally:
        if cam is not None:
            cam.release()

    if best is None:
        best = tracker.snapshot_best()
    if best is None:
        _add(report, "book", FAIL, "未取得书页矫正图", {
            "frames": n, "found": found,
        })
        return

    warped_path = report.out_dir / "book_warped.png"
    page.save_image(best, warped_path)
    raw_path = report.out_dir / "book_raw.jpg"
    if last_frame is not None:
        page.save_image(last_frame, raw_path)
    elif tracker.last_warped is not None:
        page.save_image(tracker.last_warped, raw_path)

    ocr_rows: list[dict] = []
    ocr_note = ""
    try:
        print("  跑 OCR（首次可能加载模型）…", flush=True)
        from backend.agents import ocr_enhance
        t0 = time.perf_counter()
        ocr_rows = ocr_enhance.lines(best, min_score=0.45) or []
        ocr_s = time.perf_counter() - t0
        for row in ocr_rows[:5]:
            print(f"    OCR {row.get('score', 0):.3f}  {row.get('text', '')}")
        if not ocr_rows:
            ocr_note = "OCR 未返回文本"
    except Exception as exc:                         # noqa: BLE001
        ocr_note = f"OCR 失败：{exc!r}"
        ocr_s = 0.0
        print(f"  {ocr_note}")

    ocr_path = report.out_dir / "ocr_lines.json"
    ocr_path.write_text(json.dumps(_jsonable({
        "lines": ocr_rows, "elapsed_s": round(ocr_s, 2),
    }), ensure_ascii=False, indent=2), encoding="utf-8")

    status, checks, note = _ask_items([
        ("page", "书页完整、四角都在画面内，没有裁掉页边"),
        ("warp", "矫正页图没有明显透视变形/弯曲/模糊"),
        ("ocr", "OCR 至少有一行与书页文字一致"),
    ])
    if found == 0:
        status = FAIL
        note = ("未检出书页；" + note).strip("；")
    elif ocr_note and status == PASS:
        note = ocr_note
    metrics = {
        "frames": n,
        "found_ratio": round(found / max(1, n), 3),
        "blur_median": round(sorted(blurs)[len(blurs) // 2], 1) if blurs else None,
        "area_ratio_median": round(sorted(ratios)[len(ratios) // 2], 4) if ratios else None,
        "ocr_lines": len(ocr_rows),
        "ocr_elapsed_s": round(ocr_s, 2) if "ocr_s" in locals() else None,
        "checks": checks,
    }
    artifacts = [warped_path.name, ocr_path.name]
    if raw_path.exists():
        artifacts.append(raw_path.name)
    _add(report, "book", status, note, metrics, artifacts)


# ============================================================
# 步骤 5：手部 / 捏合 / 停留
# ============================================================

def step_hand(report: Report, ctx: dict, args) -> None:
    print("\n=== [hand] 手部、捏合与停留 ===", flush=True)
    print(f"  请把书放好，伸出手指指一个对象并捏一下；采集 {args.hand_seconds:.0f} s。")
    _cue("手部测试")
    _announce("请把食指伸到书上，指住一个图案停一到两秒，再捏合三次。",
              report.out_dir)
    _start_beep()
    try:
        import cv2
        import numpy as np
        from app import calib as calib_mod
        from app import config as C
        from app import hand, page
        from app.camera import Camera
        from app.page import PageTracker
    except Exception as exc:                         # noqa: BLE001
        _add(report, "hand", FAIL, f"手部模块不可用：{exc!r}")
        return

    cam = None
    try:
        calib = calib_mod.Calibration.load(Path(ROOT) / C.CALIB_FILE)
        tracker = hand.create_tracker()
        pinch = hand.PinchTapDetector()
        dwell = hand.DwellTracker()
        tip_filter = hand.OneEuroFilter2D()
        page_tracker = PageTracker()
        page_tracker.set_roi_from_calib(calib)
        cam = Camera(prefer=int(ctx.get("camera", args.camera)))
        deadline = time.perf_counter() + max(5.0, args.hand_seconds)
        t0 = time.perf_counter()
        n = n_hand = n_pinch = n_dwell = 0
        ratios: list[float] = []
        sources: set[str] = set()
        trace: list[dict] = []
        annotated = None
        last_hand_t = 0.0
        obs = None
        while time.perf_counter() < deadline:
            ok, frame, _ = cam.read()
            if not ok or frame is None:
                time.sleep(0.01)
                continue
            now = time.perf_counter()
            n += 1
            if n % 2 == 0:
                obs = page_tracker.update(frame, now)
            hr = tracker.detect(frame)
            rec = {
                "t": round(now - t0, 3),
                "found": bool(obs and obs.found),
                "hand": hr is not None,
            }
            if hr is not None:
                n_hand += 1
                last_hand_t = now
                sources.add(str(hr.source))
                rec.update({"source": hr.source, "tip": [round(hr.tip[0], 1),
                                                         round(hr.tip[1], 1)],
                            "pinch": None if hr.pinch is None else round(hr.pinch, 3)})
                if hr.pinch is not None:
                    ratios.append(float(hr.pinch))
                event = pinch.update(hr.pinch, now)
                if event.pressed:
                    n_pinch += 1
                    rec["pinch_pressed"] = True
                tx, ty = tip_filter.update(hr.tip[0], hr.tip[1], now)
                rec["tip_filtered"] = [round(tx, 1), round(ty, 1)]
                if calib is not None and obs is not None and obs.quad is not None:
                    mm = calib.finger_to_mm([(tx, ty)])[0]
                    d = dwell.update((float(mm[0]), float(mm[1])), now)
                    rec["mm"] = [round(float(mm[0]), 1), round(float(mm[1]), 1)]
                    rec["dwell"] = round(d.progress, 2)
                    if d.triggered:
                        n_dwell += 1
                        rec["dwell_fired"] = True
                    uv = page.camera_to_page(obs.quad, [(tx, ty)])[0]
                    rec["uv"] = [round(float(uv[0]), 3), round(float(uv[1]), 3)]
                else:
                    d = dwell.peek(now)
                    rec["dwell"] = round(d.progress, 2)
                if annotated is None:
                    annotated = frame.copy()
                    if hr.landmarks is not None:
                        for lm in hr.landmarks:
                            cv2.circle(annotated, (int(lm[0]), int(lm[1])),
                                       3, (0, 255, 0), -1)
                    x, y, w, h = hr.bbox
                    cv2.rectangle(annotated, (x, y), (x + w, y + h),
                                  (255, 180, 0), 2)
                    cv2.circle(annotated, (int(hr.tip[0]), int(hr.tip[1])),
                               10, (0, 180, 255), 2)
                    label = f"{hr.source}"
                    if hr.pinch is not None:
                        label += f" pinch={hr.pinch:.2f}"
                    cv2.putText(annotated, label, (12, 34),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                                (0, 255, 255), 2, cv2.LINE_AA)
            else:
                recent = (now - last_hand_t) <= C.HAND_MISS_GRACE_S
                d = dwell.peek(now) if recent else dwell.update(None, now)
                rec["dwell"] = round(d.progress, 2)
            trace.append(rec)
    except Exception as exc:                         # noqa: BLE001
        _add(report, "hand", FAIL, f"手部采集失败：{exc!r}")
        return
    finally:
        if cam is not None:
            cam.release()

    trace_path = report.out_dir / "hand_trace.json"
    trace_path.write_text(json.dumps(_jsonable(trace), ensure_ascii=False),
                          encoding="utf-8")
    artifacts = [trace_path.name]
    if annotated is not None:
        ann_path = report.out_dir / "hand_annotated.jpg"
        cv2.imwrite(str(ann_path), annotated)
        artifacts.append(ann_path.name)

    ratios_sorted = sorted(ratios)
    min_ratio = ratios_sorted[0] if ratios_sorted else None
    med_ratio = ratios_sorted[len(ratios_sorted) // 2] if ratios_sorted else None
    print(f"  帧={n} 手检出={n_hand}({n_hand / max(1, n):.0%}) "
          f"来源={sorted(sources)} 捏合事件={n_pinch} 停留触发={n_dwell}")
    if min_ratio is not None:
        print(f"  捏合比 min={min_ratio:.3f} median={med_ratio:.3f} "
              f"阈值 on<={C.PINCH_ON_RATIO:.2f} off>={C.PINCH_OFF_RATIO:.2f}")
    else:
        print(f"  当前手部后端不提供 pinch 比值（阈值 on<={C.PINCH_ON_RATIO:.2f}）")

    status, checks, note = _ask_items([
        ("stable", "手/指尖能被稳定检出，不是时有时无"),
        ("align", "指尖位置与投影光点/高亮基本一致"),
        ("pinch", "捏合能触发点击，或停留 1.2 s 能触发"),
        ("no_false", "没有明显误触、连触或光标乱跳"),
    ])
    if n_hand == 0:
        status = FAIL
        note = ("未检出手；" + note).strip("；")
    elif not ratios and status == PASS:
        note = "当前后端无 pinch 比值，捏合项仅人工确认；建议检查 MediaPipe 权重"
    metrics = {
        "frames": n,
        "hand_ratio": round(n_hand / max(1, n), 3),
        "sources": sorted(sources),
        "pinch_min": None if min_ratio is None else round(min_ratio, 3),
        "pinch_median": None if med_ratio is None else round(med_ratio, 3),
        "pinch_events": n_pinch,
        "dwell_events": n_dwell,
        "calib": calib is not None,
        "checks": checks,
    }
    _add(report, "hand", status, note, metrics, artifacts)


# ============================================================
# 步骤 6：麦克风 / 回放 / ASR
# ============================================================

def _char_overlap(expected: str, actual: str) -> float:
    def chars(text):
        return {c for c in text if c.isalnum() or "\u4e00" <= c <= "\u9fff"}
    exp = chars(expected)
    got = chars(actual)
    if not exp:
        return 0.0
    return len(exp & got) / float(len(exp))


def _measure_loopback(device: int, play_path: Path, out_path: Path) -> dict:
    """播放 play_path，从回环输入取第一个非静音样本。"""
    import numpy as np
    import sounddevice as sd
    from app import voice
    try:
        from tools.measure_first_audio import _first_sound
    except Exception as exc:                         # noqa: BLE001
        return {"ok": False, "error": f"首音工具不可用：{exc!r}"}

    info = sd.query_devices(device, "input")
    sr = int(info.get("default_samplerate") or 48000)
    need = int(sr * (voice.duration(play_path) + 3.0)) + int(sr * 1.0)
    rec = np.zeros(max(need, sr * 2), dtype="float32")
    pos = 0

    def callback(indata, _frames, _time_info, _status):
        nonlocal pos
        n = min(len(indata), len(rec) - pos)
        if n > 0:
            rec[pos:pos + n] = indata[:n, 0]
            pos += n

    with sd.InputStream(device=device, channels=1, samplerate=sr,
                        dtype="float32", callback=callback):
        time.sleep(0.6)
        start = pos
        voice.play(play_path)
        time.sleep(voice.duration(play_path) + 1.0)

    quiet = rec[:max(1, start)]
    win = max(1, int(sr * 0.01))
    n = quiet.size // win
    if n > 0:
        rms = np.sqrt(np.mean(quiet[:n * win].reshape(n, win) ** 2, axis=1))
        noise = float(np.median(rms))
    else:
        noise = 0.0
    threshold = min(0.05, max(0.01, noise * 4.0))
    first = _first_sound(rec[:max(1, pos)], sr, start / sr, threshold)
    latency = None if first is None else max(0.0, first - start / sr)
    voice.write_audio(out_path, rec[:max(1, pos)], sr)
    return {
        "ok": latency is not None,
        "latency_ms": None if latency is None else int(latency * 1000),
        "noise_rms": round(noise, 5),
        "threshold": round(threshold, 5),
        "sr": sr,
        "file": out_path.name,
    }


def step_voice(report: Report, ctx: dict, args) -> None:
    print("\n=== [voice] 麦克风、回放与 ASR ===", flush=True)
    try:
        from app import voice
        from backend.agents import speech
    except Exception as exc:                         # noqa: BLE001
        _add(report, "voice", FAIL, f"语音模块不可用：{exc!r}")
        return

    old_default = None
    rec = None
    try:
        mic = _resolve_device(args.mic, "input") if args.mic else None
        old_default = _set_default_input(mic)
        rec = voice.Recorder()
        if not rec.available:
            _add(report, "voice", FAIL, "麦克风不可用（被占用/未插入/sounddevice 缺失）")
            return
        print(f"  请说：{args.expected}", flush=True)
        _cue("麦克风录音")
        _announce("请说：刘看山，讲一讲这一页。听到下一声提示后开始说。",
                  report.out_dir)
        _start_beep()
        rec.start()
        time.sleep(max(1.0, args.voice_seconds))
        mic_path = report.out_dir / "mic.wav"
        rec.stop_to_file(mic_path)
    except Exception as exc:                         # noqa: BLE001
        _add(report, "voice", FAIL, f"录音失败：{exc!r}")
        return
    finally:
        _restore_default_input(old_default)

    try:
        duration = voice.duration(mic_path)
        data, sr = voice.read_audio(mic_path)
        rms = voice.rms(data)
    except Exception as exc:                         # noqa: BLE001
        _add(report, "voice", FAIL, f"录音文件不可读：{exc!r}")
        return
    print(f"  录音 {duration:.2f}s  RMS={rms:.4f}  -> {mic_path.name}")
    if duration < 0.5 or rms < 0.005:
        _add(report, "voice", FAIL,
             "录音过短或几乎无声；检查麦克风/设置 POINTATLAS_AUDIO_SR=44100",
             {"duration_s": round(duration, 2), "rms": round(rms, 5)})
        return

    voice.play(mic_path)
    time.sleep(duration + 0.6)

    asr_text = ""
    asr_engine = ""
    asr_s = 0.0
    asr_error = ""
    want = args.asr
    health = {"ok": False}
    if want in ("auto", "http"):
        health = _backend_health(args.backend_url)
    if want == "auto":
        want = "http" if health.get("ok") else "local"
    if want == "off":
        asr_error = "按 --asr off 跳过"
    elif want == "http":
        if not health.get("ok"):
            asr_error = f"后端不可用：{health.get('error') or health}"
        else:
            try:
                import requests
                t0 = time.perf_counter()
                with open(mic_path, "rb") as fh:
                    resp = requests.post(
                        args.backend_url.rstrip("/") + "/api/asr",
                        files={"audio": (mic_path.name, fh, "audio/wav")},
                        timeout=90)
                resp.raise_for_status()
                asr_text = str((resp.json() or {}).get("text") or "").strip()
                asr_engine = "http"
                asr_s = time.perf_counter() - t0
            except Exception as exc:                 # noqa: BLE001
                asr_error = f"HTTP ASR 失败：{exc!r}"
                want = "local"
    if want == "local" and not asr_text:
        try:
            print("  本地 ASR（首次可能加载 5–30 s）…", flush=True)
            t0 = time.perf_counter()
            asr_text = str(speech.transcribe_text(mic_path, language="zh") or "").strip()
            asr_engine = "local"
            asr_s = time.perf_counter() - t0
            asr_error = ""
        except Exception as exc:                     # noqa: BLE001
            asr_error = f"本地 ASR 失败：{exc!r}"
    if asr_text:
        print(f"  ASR({asr_engine}, {asr_s:.2f}s)：{asr_text!r}")
    else:
        print(f"  ASR 无文本：{asr_error or '未返回'}")

    loop = {"ok": False, "error": "未指定 --loopback"}
    if args.loopback:
        try:
            loop_idx = _resolve_device(args.loopback, "input")
            print(f"  回环 {args.loopback} -> 播放 {mic_path.name} …", flush=True)
            loop = _measure_loopback(int(loop_idx), mic_path,
                                     report.out_dir / "loopback.wav")
            print(f"  回环首音：{loop.get('latency_ms')} ms "
                  f"(threshold={loop.get('threshold')})")
        except Exception as exc:                     # noqa: BLE001
            loop = {"ok": False, "error": repr(exc)}
            print(f"  回环失败：{exc}")

    overlap = _char_overlap(args.expected, asr_text) if asr_text else 0.0
    status, checks, note = _ask_items([
        ("playback", "回放清楚，没有断音/爆音"),
        ("asr", "ASR 文本基本正确（至少关键词对得上）"),
        ("noise", "录音底噪/距离可接受，不需要凑得很近"),
    ])
    if loop.get("latency_ms") is not None and int(loop["latency_ms"]) > 2000:
        status = FAIL
        note = ("回环首音超过 2000 ms；" + note).strip("；")
    if not asr_text and want != "off":
        status = FAIL
        note = ("ASR 未返回文本；" + note).strip("；")
    metrics = {
        "duration_s": round(duration, 2),
        "rms": round(rms, 5),
        "asr_engine": asr_engine,
        "asr_text": asr_text,
        "asr_error": asr_error,
        "asr_s": round(asr_s, 2),
        "expected": args.expected,
        "char_overlap": round(overlap, 3),
        "loopback": loop,
        "checks": checks,
    }
    artifacts = [mic_path.name]
    if loop.get("file"):
        artifacts.append(str(loop["file"]))
    _add(report, "voice", status, note, metrics, artifacts)


# ============================================================
# 步骤 7：TTS
# ============================================================

def step_tts(report: Report, ctx: dict, args) -> None:
    print("\n=== [tts] TTS 合成与播放 ===", flush=True)
    _cue("TTS 测试")
    try:
        from app import voice
        from backend.agents import speech
    except Exception as exc:                         # noqa: BLE001
        _add(report, "tts", FAIL, f"TTS 模块不可用：{exc!r}")
        return
    text = "你好呀，我是刘看山。把书放到光里，我们开始读吧。"
    path = report.out_dir / "tts.wav"
    try:
        print(f"  合成：{text}", flush=True)
        t0 = time.perf_counter()
        out_path, engine = speech.speak_to_file(text, path, language="zh")
        synth_s = time.perf_counter() - t0
        out_path = Path(out_path)
        duration = voice.duration(out_path)
        print(f"  引擎={engine} 合成={synth_s:.2f}s 时长={duration:.2f}s "
              f"-> {out_path.name}")
        voice.play(out_path)
        time.sleep(duration + 0.6)
    except Exception as exc:                         # noqa: BLE001
        _add(report, "tts", FAIL, f"TTS 合成/播放失败：{exc!r}")
        return

    status, checks, note = _ask_items([
        ("clear", "声音清楚，没有破音/卡顿/吞字"),
        ("speed", "语速适合 5–12 岁孩子，能听清"),
        ("volume", "音量合适，不刺耳也不太小"),
    ])
    if duration < 0.5:
        status = FAIL
        note = ("合成音频过短；" + note).strip("；")
    _add(report, "tts", status, note, {
        "engine": engine,
        "synth_s": round(synth_s, 2),
        "duration_s": round(duration, 2),
        "text": text,
        "checks": checks,
    }, [out_path.name])


# ============================================================
# 步骤 8：音效
# ============================================================

def step_sfx(report: Report, ctx: dict, args) -> None:
    print("\n=== [sfx] 交互音效 ===", flush=True)
    _cue("音效测试")
    _announce("现在逐个播放七个音效，请听。", report.out_dir)
    try:
        from app import sfx as sfx_mod
    except Exception as exc:                         # noqa: BLE001
        _add(report, "sfx", FAIL, f"音效模块不可用：{exc!r}")
        return
    board = sfx_mod.SoundBoard()
    if not board.preload():
        _add(report, "sfx", FAIL, "音效初始化失败（assets/sfx 缺失或混音器不可用）")
        return
    played = []
    for name in sfx_mod.FILES:
        print(f"  播放 {name} …", flush=True)
        ok = board.play(name, volume=1.0, cooldown=0.0)
        played.append({"name": name, "ok": bool(ok)})
        print(f"  播放 {name}: {'OK' if ok else 'FAIL'}")
        time.sleep(0.9)
    status, checks, note = _ask_items([
        ("audible", "7 个音效都能听到"),
        ("comfort", "音量/音色不刺耳，不抢故事声"),
        ("sync", "点击/翻页/成功音效与动作对得上"),
    ])
    if not all(row["ok"] for row in played):
        status = FAIL
        note = ("有音效播放失败；" + note).strip("；")
    _add(report, "sfx", status, note, {
        "sounds": played, "checks": checks,
    })


# ============================================================
# 步骤 9：投影教程与交互抽查
# ============================================================

def step_live(report: Report, ctx: dict, args) -> None:
    print("\n=== [live] 投影教程与交互抽查 ===", flush=True)
    py = sys.executable
    cmd = (
        "$env:POINTATLAS_TUTORIAL=\"force\"\n"
        f"& \"{py}\" -m app.main --display {args.display} "
        f"--camera {ctx.get('camera', args.camera)} --backend http --debug"
    )
    print("  请在另一个终端运行（后端没起就把 --backend http 改成 auto）：")
    print("  " + cmd.replace("\n", "\n  "), flush=True)
    print("  教程中按 N 下一步、ESC 跳过；教程结束后按 ESC 退出投影端。")
    _cue("教程与交互抽查")
    _announce("现在开始投影教程，请在另一个终端启动投影端。", report.out_dir)
    if not INTERACTIVE:
        _add(report, "live", SKIP, "非交互模式，未执行投影教程", {"command": cmd})
        return
    input("  完成 7 步教程和 5 条交互抽查后，回车继续填写结果...")

    status, checks, note = _ask_items([
        ("t_welcome", "教程第 1 步：欢迎页出现，刘看山开口说话"),
        ("t_place", "教程第 2 步：放书光框出现，放书后自动进入下一步"),
        ("t_listen", "教程第 3 步：听故事有声音"),
        ("t_point", "教程第 4 步：指一指/捏一下被识别并有反馈"),
        ("t_turn", "教程第 5 步：翻页被识别并进入新页"),
        ("t_ask", "教程第 6 步：直接提问得到回答"),
        ("t_done", "教程第 7 步：完成页出现"),
        ("i_next", "交互抽查：“下一页”能翻页"),
        ("i_what", "交互抽查：“这是什么？”能回答"),
        ("i_why", "交互抽查：“为什么……”能回答"),
        ("i_back", "交互抽查：“翻回去”能回到上一页"),
        ("i_where", "交互抽查：先指一个对象，再问“它在哪里？”能定位"),
    ])
    live_path = report.out_dir / "live.json"
    live_path.write_text(json.dumps(_jsonable({
        "command": cmd, "checks": checks,
    }), ensure_ascii=False, indent=2), encoding="utf-8")
    _add(report, "live", status, note, {
        "tutorial_mode": "force",
        "camera": ctx.get("camera", args.camera),
        "checks": checks,
    }, [live_path.name])


# ============================================================
# 入口
# ============================================================

def _selected(args) -> list[tuple[str, str, str]]:
    only = {s.strip() for s in str(args.only).split(",") if s.strip()}
    skip = {s.strip() for s in str(args.skip).split(",") if s.strip()}
    unknown = (only | skip) - set(STEP_MAP)
    if unknown:
        raise SystemExit(f"未知步骤：{', '.join(sorted(unknown))}；"
                         f"可选：{', '.join(STEP_MAP)}")
    return [(sid, title, desc) for sid, title, desc in STEPS
            if (not only or sid in only) and sid not in skip]


def cmd_list(args) -> int:
    print("== 主机 ==")
    print(json.dumps(_jsonable(_host_info()), ensure_ascii=False, indent=2))
    print("\n== 显示器 ==")
    print(json.dumps(_jsonable(_monitors()), ensure_ascii=False, indent=2))
    print("\n== 模型/权重/标定 ==")
    print(json.dumps(_jsonable(_model_status()), ensure_ascii=False, indent=2))
    print("\n== 音频设备 ==")
    devices = _audio_devices()
    if isinstance(devices, dict):
        print(json.dumps(devices, ensure_ascii=False, indent=2))
    else:
        for dev in devices:
            print(f"  [{dev['index']}] {dev['name']}  in={dev['in']} "
                  f"out={dev['out']} sr={dev['sr']}")
    print("\n== 后端 ==")
    print(json.dumps(_backend_health(args.backend_url), ensure_ascii=False, indent=2))
    return 0


def cmd_dry(args) -> int:
    report = _new_report(args)
    for sid, title, desc in STEPS:
        report.results.append(Check(sid, title, SKIP, "dry-run：未执行",
                                    {"pass_criteria": desc}, []))
    ctx = {"display": args.display, "camera": args.camera,
           "camera_rows": [], "display_size": None}
    md = _write_report(report, ctx)
    print("\n== 实机走查步骤（dry-run） ==")
    for sid, title, desc in STEPS:
        print(f"  [{sid:10s}] {title}")
        print(f"      {desc}")
    print(f"\n报告：{md}")
    print("实机命令：")
    print(f"  & \"{sys.executable}\" -m tools.hardware_walkthrough "
          f"--display {args.display} --camera {args.camera}")
    return 0


def main(argv=None) -> int:
    global INTERACTIVE
    from app._console import harden_stdio
    harden_stdio()

    ap = argparse.ArgumentParser(
        description="PointAtlas 实机走查：投影/相机/书页/手部/语音/教程")
    ap.add_argument("--list", action="store_true", help="只枚举设备与依赖")
    ap.add_argument("--dry-run", action="store_true", help="不碰硬件，打印步骤与标准")
    ap.add_argument("--display", type=int, default=1, help="投影显示器索引")
    ap.add_argument("--camera", type=int, default=1, help="默认/首选相机索引")
    ap.add_argument("--camera-indices", default="0,1,2,3",
                    help="相机枚举索引，逗号分隔")
    ap.add_argument("--backend-url", default="http://127.0.0.1:8000",
                    help="后端地址，用于 /api/health 与 /api/asr")
    ap.add_argument("--asr", default="auto",
                    choices=["auto", "http", "local", "off"],
                    help="ASR 路径：auto 优先 HTTP，失败本地；off 跳过")
    ap.add_argument("--mic", default="", help="麦克风设备索引或名称")
    ap.add_argument("--loopback", default="",
                    help="回环输入设备索引或名称（如“立体声混音”）")
    ap.add_argument("--expected", default="刘看山，讲一讲这一页",
                    help="语音步骤期望孩子说的话")
    ap.add_argument("--projection-seconds", type=float, default=12.0)
    ap.add_argument("--align-inset", type=float, default=0.02,
                    help="四角对齐标记相对画面边缘的内缩比例，默认 2%%")
    ap.add_argument("--book-seconds", type=float, default=10.0)
    ap.add_argument("--hand-seconds", type=float, default=15.0)
    ap.add_argument("--voice-seconds", type=float, default=4.0)
    ap.add_argument("--only", default="", help="只跑这些步骤，逗号分隔")
    ap.add_argument("--skip", default="", help="跳过这些步骤，逗号分隔")
    ap.add_argument("--non-interactive", action="store_true",
                    help="人工项自动记 SKIP，适合先跑自动指标")
    ap.add_argument("--out", default="", help="自定义报告目录")
    args = ap.parse_args(argv)

    if args.list:
        return cmd_list(args)
    if args.dry_run:
        return cmd_dry(args)

    INTERACTIVE = not args.non_interactive
    report = _new_report(args)
    ctx = {"display": args.display, "camera": args.camera,
           "camera_rows": [], "display_size": None}
    funcs = {
        "env": step_env,
        "projection": step_projection,
        "camera": step_camera,
        "book": step_book,
        "hand": step_hand,
        "voice": step_voice,
        "tts": step_tts,
        "sfx": step_sfx,
        "live": step_live,
    }
    print(f"== PointAtlas 实机走查 {report.run_id} ==")
    print(f"   报告目录：{report.out_dir}")
    print(f"   模式：{'交互' if INTERACTIVE else '非交互'}  "
          f"显示器={args.display} 相机={args.camera}")

    for sid, title, _desc in _selected(args):
        try:
            funcs[sid](report, ctx, args)
        except KeyboardInterrupt:
            _add(report, sid, SKIP, "操作员中断")
            break
        except Exception as exc:                     # noqa: BLE001
            _add(report, sid, FAIL, f"异常：{exc!r}")
            traceback.print_exc()

    md = _write_report(report, ctx)
    summary = _summary(report)
    print("\n== 汇总 ==")
    for chk in report.results:
        print(f"  {chk.status:4s}  {chk.title}"
              + (f"  {chk.note}" if chk.note else ""))
    print(f"\n  通过 {summary['pass']} / 失败 {summary['fail']} / "
          f"跳过 {summary['skip']}")
    print(f"  报告：{md}")
    return 1 if summary["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
