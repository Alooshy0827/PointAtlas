"""页型可动性判断：这一页值不值得送进 I2V。

为什么需要
----------
实测下来 I2V 的适用面比"单角色"窄得多，失败模式还很贵（每页 400 s 显卡）：

| 页面 | 主体占比 | 版式 | 结果 |
|---|---|---|---|
| sangeshang p011 | 大（~1/4） | 单幅 | ✅ 动作完整、造型稳定 |
| sangeshang p010 | — | 一页三格 | ❌ 三格布局被推成"和尚占满画面" |
| nihaochi p007 | 小（~1/10） | 单幅 | ❌ 角色被重画成另一只恐龙 |
| nihaochi p008 | 很小 | 单幅 | ❌ 同上，末段整体崩坏 |

所以生成前先问一句"这页能不能动"，不能就老实走 Ken Burns 轻动效——
省 400 s 显卡，也避免给孩子看到一只长错模样的角色。

判断依据
--------
用本地 Qwen2.5-VL 看三个特征：主要角色个数、最大角色的占画幅等级、是否多格。
用等级词（large/medium/small）而不是让它估百分比——3B 模型报数字不可靠，
但"这个角色占画面大不大"它是能看出来的，相对判断稳定得多。

VLM 不可用（Ollama 没起、超时、输出不成 JSON）时**保守放行**：宁可多生成一次
再人工看，也不要因为判断器本身故障把整本书的动效都关掉。
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from backend import resource
from backend.config import OLLAMA_BASE_URL, OLLAMA_VLM_MODEL, VLM_TIMEOUT_S

SYSTEM = (
    "你是绘本版式分析器。看这张儿童绘本页，判断它适不适合做逐帧动画。"
    "只输出一个 JSON 对象，不要任何解释文字，字段如下：\n"
    '{"characters": 画面中主要角色的个数（整数，没有角色就写 0）,\n'
    ' "subject_size": 最大角色占画面面积的大小，只能取 "large"/"medium"/"small" 之一,\n'
    ' "layout": 画面是 "single"（一整幅场景）还是 "multi"（被分割成多个格子或多个场景）\n'
    "}"
)

# 主体占画幅的等级门槛：medium 及以上才有足够像素供模型锁定造型。
# p011（合格）目测属 large；p007/p008（失败）属 small。
_OK_SIZES = {"large", "medium"}


def enabled() -> bool:
    """默认关闭。实测 3B VLM 判四页错两页（拦掉合格的 p011、放行多格的 p010），
    不能当门禁用；真正的把关交给生成后的 video_qa（可测的 drift）。
    PAGE_MOTION_CHECK=1 时仅作参考记录。"""
    return os.getenv("PAGE_MOTION_CHECK", "0").strip().lower() in (
        "1", "true", "on", "yes")


def _encode_image(path: str | Path) -> str:
    import base64
    return base64.b64encode(Path(path).read_bytes()).decode()


def _parse_json(raw: str) -> dict | None:
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group())
    except json.JSONDecodeError:
        # 常见脏输出：单引号、尾逗号
        s = m.group().replace("'", '"')
        s = re.sub(r",\s*([}\]])", r"\1", s)
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            return None


async def assess(image_path: str | Path) -> dict:
    """评估一页能否走 I2V。返回 ok/reason/source/特征字段。"""
    path = Path(image_path)
    if not path.exists():
        return {"ok": True, "reason": "页图不存在，跳过判断", "source": "fallback"}
    if resource.comfy_busy():
        # 视频正在生成：此时把 VLM 搬回显存会和 14B 抢 16 GB
        return {"ok": True, "reason": "视频生成中，跳过页型判断",
                "source": "fallback"}

    try:
        import httpx
        body = {
            "model": OLLAMA_VLM_MODEL,
            "messages": [{"role": "user", "content": SYSTEM,
                          "images": [_encode_image(path)]}],
            "stream": False,
            "options": {"temperature": 0, "num_predict": 220},
        }
        timeout = max(15.0, VLM_TIMEOUT_S * 2)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{OLLAMA_BASE_URL}/api/chat", json=body)
            resp.raise_for_status()
            content = (resp.json().get("message") or {}).get("content", "")
    except Exception as exc:
        return {"ok": True, "reason": f"页型判断不可用（{type(exc).__name__}），放行",
                "source": "fallback"}

    data = _parse_json(content)
    if not data:
        return {"ok": True, "reason": "页型判断输出无法解析，放行",
                "source": "fallback"}

    try:
        chars = int(data.get("characters") or 0)
    except (TypeError, ValueError):
        chars = 0
    size = str(data.get("subject_size") or "").strip().lower()
    layout = str(data.get("layout") or "").strip().lower()

    if layout == "multi":
        return {"ok": False, "characters": chars, "subject_size": size,
                "layout": layout, "source": "vlm",
                "reason": "一页多格版式，生成会把格子布局推平，改用轻动效"}
    if chars == 0:
        return {"ok": False, "characters": 0, "subject_size": size,
                "layout": layout, "source": "vlm",
                "reason": "画面里没有明确角色，改用具名轻动效"}
    if size not in _OK_SIZES:
        return {"ok": False, "characters": chars, "subject_size": size,
                "layout": layout, "source": "vlm",
                "reason": f"主体偏小（{size or '未识别'}），模型会把它重画放大，改用轻动效"}
    return {"ok": True, "characters": chars, "subject_size": size,
            "layout": layout, "source": "vlm", "reason": "页型适合逐帧动画"}


async def assess_cached(image_path: str | Path, timeout_s: float = 20.0) -> dict:
    """带超时的包装：判断器卡住也不能拖住翻页主链路。"""
    import asyncio
    t0 = time.time()
    try:
        res = await asyncio.wait_for(assess(image_path), timeout=timeout_s)
    except asyncio.TimeoutError:
        res = {"ok": True, "reason": "页型判断超时，放行", "source": "fallback"}
    res["elapsed_s"] = round(time.time() - t0, 2)
    return res
