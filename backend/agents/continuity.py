"""ContinuityAgent：页间连贯检查。

StoryAgent 只看这一页，容易把主角换称呼、把上一页已解决的冲突又写一遍。
本 Agent 拿到 BookMemory 的前文脉络后，只做“冲突处最小修订”，不重写全文；
修订结果仍会交给 SafetyAgent，不能绕过内容安全。

失败策略：连续性检查不可用时保留原文并标记 degraded，不能因为编辑器
掉线就让孩子没故事听。
"""
from __future__ import annotations

import json
import re

from backend.agents import vlm_story

SYSTEM_CONTINUITY = """你是儿童绘本的连续性编辑。给你这本书的前文脉络和这一页新写的故事。
只检查四件事：
1. 人名/称呼是否和本书固定角色一致（不能把“小和尚”写成“小和尚们”再变成另一个人）；
2. 角色关系、性格是否突然改变；
3. 场景、时间线是否跳变（上一页在河边，这一页不能无交代地到山顶）；
4. 是否重复上一页已经解决的冲突。
只改冲突处，保留原文语气、长度（不超过200字）和大部分句子；没有冲突就原样返回。
只返回 JSON：{"ok":true/false,"issues":["问题"],"revised":"修订后的故事"}"""

MAX_STORY = 260


def _clean_issues(raw) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x).strip()][:5]


async def review(story: str, book_context: str, page_info: dict | None = None) -> dict:
    """返回 {ok, issues, revised, changed, degraded, skipped}。"""
    story = (story or "").strip()
    if not story or not (book_context or "").strip():
        return {"ok": True, "issues": [], "revised": story,
                "changed": False, "skipped": True}

    payload = {
        "model": vlm_story.DEEPSEEK_LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_CONTINUITY},
            {"role": "user", "content": (
                f"前文脉络：\n{book_context}\n\n"
                f"这一页的页面信息：{json.dumps(page_info or {}, ensure_ascii=False)}\n\n"
                f"新故事：\n{story}")},
        ],
        "max_tokens": 500,
        "temperature": 0.2,
    }
    try:
        data = await vlm_story._call_llm(payload, parse_json=True)
    except Exception as exc:
        print(f"[Continuity] 检查失败，保留原文：{exc}")
        return {"ok": True, "issues": [], "revised": story,
                "changed": False, "degraded": True}

    if not isinstance(data, dict) or "revised" not in data:
        return {"ok": True, "issues": [], "revised": story,
                "changed": False, "degraded": True}

    issues = _clean_issues(data.get("issues"))
    revised = str(data.get("revised") or "").strip().strip("\"“”'")
    # 模型偶尔把 JSON 尾巴也塞进 revised；去掉残片再判断
    revised = re.sub(r"[\s,}]+$", "", revised)
    if not revised or len(revised) < 8 or len(revised) > MAX_STORY:
        return {"ok": bool(data.get("ok", True)), "issues": issues,
                "revised": story, "changed": False, "degraded": True}

    changed = revised != story
    return {"ok": bool(data.get("ok", not issues)), "issues": issues,
            "revised": revised, "changed": changed}
