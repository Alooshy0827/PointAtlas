"""画风圣经（style bible）：把绘本的画风约束固定成可复用的提示词片段。

为什么需要：Wan2.2 TI2V-5B 没有 IP-Adapter 这类图像风格注入接口（IP-Adapter
只适配 SD/SDXL/Flux 图像模型）。在 16 GB 卡上可行的等价做法是：
  1. 首帧仍用绘本原图（构图与配色天然来自原画）；
  2. 提示词统一附加本文件的画风描述与负向词；
  3. seed 由页图 + 提示词哈希固定（见 video_comfy.stable_seed）；
  4. 出片后再做一次调色对齐（见 style_transfer.py）。

提示词里带版本标记，重复调用不会叠加。
"""
from __future__ import annotations

STYLE_VERSION = "paperpal-style-v1"
_MARK = f"[{STYLE_VERSION}]"

STYLE = {
    "medium": "儿童绘本插画，水彩与彩铅混合",
    "palette": "低饱和暖色，米白底，朱红与靛蓝点缀",
    "line": "柔和墨线勾边，边缘轻微晕染",
    "light": "柔和漫射光，无强阴影",
    "motion": "动作自然流畅、幅度清晰可见、节奏轻快，角色造型保持不变形",
    "camera": "固定机位，轻微推近",
}

# Wan 的负向提示词在 video_comfy 里单独给，这里只补画风相关的排除项
NEGATIVE_EXTRA = ("photorealistic, 3d render, plastic, neon, high contrast, "
                  "text, watermark, extra limbs, deformed")


def style_suffix(with_comma: bool = True) -> str:
    """画风描述 + 版本标记，可直接拼在用户提示词后面。"""
    body = "，".join(STYLE[k] for k in
                     ("medium", "palette", "line", "light", "motion", "camera"))
    head = "，画风：" if with_comma else "画风："
    return f"{head}{body}。{_MARK}"


def apply(prompt: str) -> str:
    """给提示词补画风约束；已带标记则原样返回（幂等）。"""
    text = (prompt or "").strip().rstrip("。")
    if _MARK in text:
        return text
    if not text:
        return style_suffix(with_comma=False)
    return f"{text}{style_suffix()}"


def negative() -> str:
    return NEGATIVE_EXTRA
