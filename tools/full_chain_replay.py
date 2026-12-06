"""整条能力层链路按现实顺序再跑一次（无硬件 / 无网络 / 无 GPU）。

刻意把所有外部依赖置为不可用，验证的是「真到现场、服务全掉线时」：
    页面识别 → 状态轮询 → 指物 → 语音问答 → 按需视频 → 多模态历史 → 资源视图
每一步记录状态码与耗时；5xx / 未捕获异常 / 超时都是待修的落地问题。

用法：
    python -m tools.full_chain_replay
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 注意：这些"全依赖挂掉"的环境变量**只在 main() 里设置**，不能在模块顶层
# setdefault——unittest discover 收集阶段会 import 本模块（test_video_notice_
# and_guard 引用 brief()），顶层改 os.environ 会污染整个测试进程，导致
# test_speech 的 GPU 路由用例在全量跑时被静默改成 CPU 引擎而失败
# （既有的 2 项顺序依赖失败即源于此）。
_OFFLINE_ENV = {
    "VLM_LOCAL_ENABLED": "0",
    "LLM_LOCAL_ENABLED": "0",
    "OLLAMA_BASE_URL": "http://127.0.0.1:1",
    "DEEPSEEK_API_KEY": "",
    "TTS_ENGINE": "cpu",
    "ASR_ENGINE": "cpu",
    "VIDEO_ROUTE": "cloud",
    "VIDEO_CLOUD_PROVIDER": "none",
    "VIDEO_COMFY_AUTOSTART": "0",
}

import cv2
import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

RESULTS: list[dict] = []


def _apply_offline_env() -> None:
    """必须在 import backend.* 之前设置：本地模型服务、云端、ComfyUI 全部不可用。"""
    for k, v in _OFFLINE_ENV.items():
        os.environ.setdefault(k, v)


def make_page_image() -> bytes:
    """合成一张"摊开的绘本页"：浅色纸面 + 插画色块 + 文字条。"""
    img = np.full((900, 1200, 3), 238, np.uint8)
    cv2.rectangle(img, (60, 60), (1140, 840), (215, 215, 215), 2)
    cv2.rectangle(img, (120, 120), (560, 520), (120, 180, 225), -1)
    cv2.circle(img, (850, 300), 110, (130, 200, 140), -1)
    for i in range(3):
        cv2.rectangle(img, (140, 600 + i * 60), (1000 - i * 120, 630 + i * 60),
                      (90, 90, 90), -1)
    ok, buf = cv2.imencode(".jpg", img)
    if not ok:
        raise RuntimeError("合成页图编码失败")
    return buf.tobytes()


def make_wav() -> bytes:
    """0.6 s 16 kHz 单声道："孩子提问"的占位音频（ASR 会回空或乱码，不崩即可）。"""
    sr = 16000
    t = np.linspace(0, 0.6, int(sr * 0.6), endpoint=False)
    wave = (0.12 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    bio = io.BytesIO()
    sf.write(bio, wave, sr, format="WAV", subtype="PCM_16")
    return bio.getvalue()


# 儿童 ASR 原文属于隐私，落盘报告里不得保留：query 永远脱敏。
_REDACT_KEYS = ("query", "asr", "transcript", "speech")


def _redact(body):
    if not isinstance(body, dict):
        return body
    for k in _REDACT_KEYS:
        if k in body and body[k]:
            body[k] = "[已脱敏-儿童语音原文不落盘]"
    return body


def brief(body) -> str:
    if isinstance(body, dict):
        keys = ["page_id", "answer", "query", "source", "degraded", "detail",
                "video_path", "url", "audio_path", "ok", "status", "error"]
        picked = {k: body[k] for k in keys if k in body}
        if "turns" in body:
            picked["turns"] = len(body["turns"])
        return json.dumps(_redact(picked), ensure_ascii=False)[:180]
    return str(body)[:180]


def main() -> int:
    # 先置离线环境再导入 backend（模块级不导入，避免污染 import 本文件的测试进程）
    _apply_offline_env()
    from backend.main import app

    page_bytes = make_page_image()
    wav_bytes = make_wav()
    page_id = ""
    print("=== PointAtlas_dev 全链路回放（外部服务全部不可用）===")
    with TestClient(app) as client:
        def call(name: str, method: str, url: str, **kw):
            nonlocal page_id
            t0 = time.perf_counter()
            try:
                r = client.request(method, url, **kw)
                dt = (time.perf_counter() - t0) * 1000
                try:
                    body = r.json()
                except Exception:
                    body = r.text[:120]
                if isinstance(body, dict) and body.get("page_id"):
                    page_id = str(body["page_id"])
                RESULTS.append({"step": name, "status": r.status_code,
                                "ms": round(dt), "body": brief(body)})
                print(f"[{r.status_code:3}] {name:<10} {dt:8.1f} ms  {brief(body)}")
            except Exception as exc:
                dt = (time.perf_counter() - t0) * 1000
                RESULTS.append({"step": name, "status": "EXC",
                                "ms": round(dt), "body": f"{type(exc).__name__}: {exc}"})
                print(f"[EXC] {name:<10} {dt:8.1f} ms  {type(exc).__name__}: {exc}")

        call("health", "GET", "/api/health")
        call("page", "POST", "/api/page",
             files={"image": ("replay_page.jpg", page_bytes, "image/jpeg")},
             data={"book_id": "replay:book", "session_id": "replay"})
        if not page_id:
            print("!! /api/page 没返回 page_id，后续步骤无法进行")
            return 1

        # 等后台 TTS（真实链路里前端也是轮询 /api/status）
        for i in range(8):
            r = client.get(f"/api/status/{page_id}")
            if r.json().get("audio_ready"):
                break
            time.sleep(0.5)
        call("status", "GET", f"/api/status/{page_id}")
        call("touch", "POST", "/api/touch",
             data={"page_id": page_id, "x": "0.5", "y": "0.5"})
        call("qa", "POST", "/api/qa",
             files={"audio": ("q.wav", wav_bytes, "audio/wav")},
             data={"page_id": page_id, "session_id": "replay"})
        call("video", "POST", f"/api/page/{page_id}/video")
        call("history", "GET", "/api/session/replay/history?limit=10")
        call("resources", "GET", "/api/resources")

    bad = [r for r in RESULTS if r["status"] == "EXC" or
           (isinstance(r["status"], int) and r["status"] >= 500)]
    slow = [r for r in RESULTS if isinstance(r["ms"], (int, float)) and r["ms"] > 5000]
    total_ms = sum(r["ms"] for r in RESULTS if isinstance(r["ms"], (int, float)))
    print(f"=== 汇总：{len(RESULTS)} 步，总耗时 {total_ms:.0f} ms，"
          f"异常/5xx {len(bad)} 步，慢步骤(>5s) {len(slow)} 步 ===")
    for r in bad:
        print(f"  BAD  {r['step']}: {r['status']} {r['body']}")
    out = ROOT / "data" / "reports" / "full_chain_replay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"results": RESULTS, "bad": len(bad),
                               "slow": len(slow)}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"报告已写入 {out}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
