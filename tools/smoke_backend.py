"""后端 HTTP 冒烟：主链路 + 降级路径 + 安全 + 路径穿越。

用途：本地控制台 backend.main:app 启动后，用一个命令确认 60 条路由里孩子会用到的那几条
不是"能启动但一用就 500"。它**不启动**后端，也不启动投影端。

用法：
    python -m tools.smoke_backend
    python -m tools.smoke_backend --base http://127.0.0.1:8000 --out data/reports/smoke.json

证据报告默认写到 `data/reports/backend_smoke_<时间戳>.json`。
"""
from __future__ import annotations

import argparse
import io
import json
import time
import wave
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
rows: list[dict] = []
SKIP = "skip"


def rec(name: str, ok: bool | str, detail: str = "",
        ms: int | None = None) -> None:
    if ok == SKIP:
        status = "SKIP"
    else:
        status = "PASS" if ok else "FAIL"
    rows.append({"check": name, "status": status, "detail": str(detail)[:600],
                 "ms": ms})
    print(f"{status} {name}" + (f" | {detail}" if detail else ""))


def timed(name: str, fn, expect=(200,)) -> requests.Response | None:
    t0 = time.time()
    try:
        r = fn()
        ms = int((time.time() - t0) * 1000)
        ok = r.status_code in expect
        detail = f"HTTP {r.status_code}" if ok else f"HTTP {r.status_code} {r.text[:300]}"
        rec(name, ok, detail, ms)
        return r
    except Exception as exc:                    # noqa: BLE001
        rec(name, False, f"{type(exc).__name__}: {exc}",
            int((time.time() - t0) * 1000))
        return None


def wav_bytes(seconds: float = 0.6) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * int(16000 * seconds))
    return buf.getvalue()


def run(base: str, root: Path, timeout: float) -> int:
    # ---- 元信息 ----
    r = timed("health", lambda: requests.get(f"{base}/api/health", timeout=timeout))
    health = r.json() if r is not None and r.status_code == 200 else {}
    rec("health.ok", bool(health.get("ok")),
        str(health.get("video", {}).get("routes", "")))

    r = timed("openapi", lambda: requests.get(f"{base}/openapi.json", timeout=timeout))
    if r is not None and r.status_code == 200:
        paths = len(r.json().get("paths", {}))
        rec("openapi.routes>=50", paths >= 50, f"paths={paths}")

    timed("docs", lambda: requests.get(f"{base}/docs", timeout=timeout))
    timed("debug", lambda: requests.get(f"{base}/api/debug", timeout=timeout))

    # ---- 只读端点 ----
    for path in ("/api/models", "/api/providers", "/api/resources",
                 "/api/safety/rules", "/api/book/stats", "/api/knowledge/stats",
                 "/api/vocab", "/api/vocab/due", "/api/plan", "/api/report",
                 "/api/live"):
        timed("GET " + path,
              lambda p=path: requests.get(base + p, timeout=timeout))

    # ---- 内容安全 ----
    r = timed("safety.block",
              lambda: requests.post(f"{base}/api/safety/check",
                                    data={"text": "我们来打架，打死他",
                                          "stage": "output"},
                                    timeout=timeout))
    if r is not None and r.status_code == 200:
        j = r.json()
        rec("safety.block.action",
            j.get("action") in ("review", "block", "care", "privacy"),
            f"action={j.get('action')} cats={j.get('categories')}")

    # ---- 页理解 + 共读 + 指物 + 文字直问 ----
    img = root / "data" / "_e2e" / "book01_p2.png"
    page: dict = {}
    if not img.is_file():
        rec("POST /api/page", SKIP, f"缺夹具 {img}")
    else:
        t0 = time.time()
        try:
            with img.open("rb") as fh:
                r = requests.post(f"{base}/api/page",
                                  files={"image": ("book01_p2.png", fh, "image/png")},
                                  data={"session_id": "smoke"}, timeout=timeout)
            rec("POST /api/page", r.status_code == 200,
                f"HTTP {r.status_code} {r.text[:300]}",
                int((time.time() - t0) * 1000))
            page = r.json() if r.status_code == 200 else {}
        except Exception as exc:                # noqa: BLE001
            rec("POST /api/page", False, f"{type(exc).__name__}: {exc}",
                int((time.time() - t0) * 1000))
    page_id = str(page.get("page_id") or "")
    rec("page.page_id",
        len(page_id) == 16 and all(c in "0123456789abcdef" for c in page_id),
        page_id)
    rec("page.degraded_flag", isinstance(page.get("degraded"), bool),
        f"degraded={page.get('degraded')}")

    if page_id:
        timed("GET /api/status",
              lambda: requests.get(f"{base}/api/status/{page_id}", timeout=timeout))
        r = timed("co_read.prompt",
                  lambda: requests.post(f"{base}/api/co_read",
                                        data={"page_id": page_id, "turn": 0},
                                        timeout=timeout))
        if r is not None and r.status_code == 200:
            rec("co_read.prompt.text", bool(r.json().get("text")),
                r.json().get("label", ""))
        r = timed("co_read.reply",
                  lambda: requests.post(f"{base}/api/co_read",
                                        data={"page_id": page_id,
                                              "text": "小狗在叫", "turn": 0},
                                        timeout=timeout))
        if r is not None and r.status_code == 200:
            rec("co_read.reply.text", bool(r.json().get("text")),
                r.json().get("mode", ""))
        timed("POST /api/touch",
              lambda: requests.post(f"{base}/api/touch",
                                    data={"page_id": page_id, "x": 0.5, "y": 0.5},
                                    timeout=timeout))
        r = timed("POST /api/page/{id}/ask",
                  lambda: requests.post(f"{base}/api/page/{page_id}/ask",
                                        data={"text": "这是什么？"},
                                        timeout=timeout))
        if r is not None and r.status_code == 200:
            j = r.json()
            rec("ask.answer", bool(j.get("answer")),
                f"source={j.get('source')} degraded={j.get('degraded')}")

    # ---- 跟读（纯比较，不跑 ASR） ----
    pid = page_id or "aaaaaaaaaaaaaaaa"
    for name, heard in (("exact", "小狗在叫"), ("missing", "小狗叫")):
        r = timed("read_aloud." + name,
                  lambda h=heard: requests.post(f"{base}/api/read_aloud",
                                                data={"page_id": pid,
                                                      "target": "小狗在叫",
                                                      "heard": h},
                                                timeout=timeout))
        if r is not None and r.status_code == 200:
            j = r.json()
            ratio = j.get("ratio")
            want = 1.0 if name == "exact" else 0.999
            rec("read_aloud." + name + ".ratio",
                (ratio is not None and ratio <= want),
                f"ratio={ratio} missing={j.get('missing')}")

    # ---- TTS ----
    r = timed("POST /api/tts",
              lambda: requests.post(f"{base}/api/tts",
                                    data={"text": "你好，我是刘看山"},
                                    timeout=timeout))
    if r is not None and r.status_code == 200:
        j = r.json()
        p = Path(str(j.get("audio_path") or ""))
        rec("tts.file", p.is_file(), str(p))
        rec("tts.url", str(j.get("url", "")).startswith("/outputs/"), j.get("url"))

    # ---- 家长批注生命周期（临时页 id，测完删除） ----
    amid = "aaaaaaaaaaaaaaaa"
    try:
        r = requests.post(f"{base}/api/annotation",
                          files={"audio": ("a.wav", wav_bytes(), "audio/wav")},
                          data={"page_id": amid, "text": "smoke"}, timeout=timeout)
        rec("annotation.add", r.status_code == 200,
            f"HTTP {r.status_code} {r.text[:200]}")
        ann_id = str((r.json() or {}).get("annotation", {}).get("id", "")) \
            if r.status_code == 200 else ""
        r = requests.get(f"{base}/api/annotations/{amid}", timeout=timeout)
        rec("annotation.list",
            r.status_code == 200 and r.json().get("count", 0) >= 1,
            f"HTTP {r.status_code} count={(r.json() or {}).get('count')}")
        if ann_id:
            r = requests.get(f"{base}/api/annotation_audio/{amid}/{ann_id}",
                             timeout=timeout)
            rec("annotation.audio",
                r.status_code == 200 and len(r.content) > 1000,
                f"HTTP {r.status_code} bytes={len(r.content)}")
            r = requests.delete(f"{base}/api/annotation/{amid}/{ann_id}",
                                timeout=timeout)
            rec("annotation.delete",
                r.status_code == 200 and bool((r.json() or {}).get("ok")),
                f"HTTP {r.status_code}")
            r = requests.get(f"{base}/api/annotations/{amid}", timeout=timeout)
            rec("annotation.cleanup",
                r.status_code == 200 and r.json().get("count") == 0,
                f"count={(r.json() or {}).get('count')}")
    except Exception as exc:                    # noqa: BLE001
        rec("annotation.lifecycle", False, f"{type(exc).__name__}: {exc}")

    # ---- 负路径 / 安全 ----
    r = requests.post(f"{base}/api/page",
                      files={"image": ("bad.png", b"not an image", "image/png")},
                      timeout=timeout)
    rec("page.invalid_image=4xx", 400 <= r.status_code < 500,
        f"HTTP {r.status_code} {r.text[:200]}")

    r = requests.post(f"{base}/api/annotation",
                      files={"audio": ("x.txt", b"hello", "text/plain")},
                      data={"page_id": amid}, timeout=timeout)
    rec("annotation.bad_audio=4xx", 400 <= r.status_code < 500,
        f"HTTP {r.status_code}")

    r = requests.post(f"{base}/api/read_aloud",
                      data={"page_id": pid, "target": " "}, timeout=timeout)
    rec("read_aloud.empty_target=4xx", 400 <= r.status_code < 500,
        f"HTTP {r.status_code}")

    r = requests.post(f"{base}/api/qa", data={"page_id": pid, "text": ""},
                      timeout=timeout)
    rec("qa.no_audio=4xx", 400 <= r.status_code < 500, f"HTTP {r.status_code}")

    r = requests.get(f"{base}/api/status/zzzz", timeout=timeout)
    rec("status.unknown_id=200", r.status_code == 200,
        f"HTTP {r.status_code}（1-64 位 id 合法，未知页返回空状态）")
    r = requests.get(f"{base}/api/status/zzzz%21", timeout=timeout)
    rec("bad_page_id=4xx", 400 <= r.status_code < 500, f"HTTP {r.status_code}")

    for path in ("/outputs/../.env", "/outputs/%2e%2e/.env",
                 "/outputs/..%5c.env"):
        r = requests.get(base + path, timeout=timeout, allow_redirects=False)
        rec("traversal " + path, r.status_code in (400, 403, 404),
            f"HTTP {r.status_code} bytes={len(r.content)}")

    total = len(rows)
    bad = [x for x in rows if x["status"] == "FAIL"]
    skipped = [x for x in rows if x["status"] == "SKIP"]
    print(f"=== total={total} pass={total - len(bad) - len(skipped)} "
          f"fail={len(bad)} skip={len(skipped)} ===")
    return 0 if not bad else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="PointAtlas 后端 HTTP 冒烟")
    ap.add_argument("--base", default="http://127.0.0.1:8000",
                    help="后端地址（默认本机 8000）")
    ap.add_argument("--root", default=str(ROOT), help="仓库根（找测试夹具用）")
    ap.add_argument("--out", default="", help="证据 JSON 路径；空则自动命名")
    ap.add_argument("--timeout", type=float, default=60.0,
                    help="单请求超时秒数（页理解可能较慢）")
    a = ap.parse_args()
    root = Path(a.root)
    out = Path(a.out) if a.out else (
        root / "data" / "reports"
        / f"backend_smoke_{time.strftime('%Y%m%d_%H%M%S')}.json")

    code = run(a.base.rstrip("/"), root, a.timeout)
    payload = {
        "base": a.base,
        "total": len(rows),
        "pass": sum(1 for x in rows if x["status"] == "PASS"),
        "fail": sum(1 for x in rows if x["status"] == "FAIL"),
        "skip": sum(1 for x in rows if x["status"] == "SKIP"),
        "checks": rows,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(f"report -> {out}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
