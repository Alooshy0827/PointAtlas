"""视频生成种子库 + 试镜候选选择。

为什么需要
----------
扩散生成对 seed 敏感：同一张图同一组参数，seed A 得 drift 8.4（合格），
seed B 得 24.0（角色重绘崩掉）。单次成功率实测约五成，靠换 seed 重试兜底，
最坏一页烧 3×200 s ≈ 10~20 分钟。

两条不增加总耗时的杠杆：

1. **种子库**：每次生成的 seed 与质量门禁结果都落盘。历史上出过合格片的
   seed（同配置签名下）优先复用——同一模型/帧数/分辨率下，seed 的"稳定性"
   有一定的跨页迁移性（失败多源于模型对特定噪声种的构图漂移倾向）。
2. **候选排序**：`pick_candidates` 给出有序候选——历史合格 seed 在前，
   其后是 stable_seed 及其确定性偏移，保证可复现、不重复。

使用方（scheduler._page_video_run）：试镜筛选阶段按候选顺序低成本试拍，
通过的 seed 再全量出片；每次 QA 结果都 record 回库，库随使用越攒越准。

回滚：VIDEO_SCREENING=0 时调度层不调用本模块，行为与引入前完全一致。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from backend.config import OUTPUT_DIR

_LOCK = threading.Lock()
# 库容量上限：单本书几十页 × 每页数次尝试，500 条足够覆盖且文件保持可读
_MAX_RECORDS = 500


def _path() -> Path:
    return OUTPUT_DIR / "_seed_bank.json"


def config_sig(frames: int, size: tuple[int, int] | None, lora: bool) -> str:
    """配置签名：seed 只在同一模型/帧数/分辨率/LoRA 组合下有复用意义。"""
    w, h = size if size else (0, 0)
    return f"wan14|f{frames}|{w}x{h}|lora={int(lora)}"


def _load() -> list[dict]:
    p = _path()
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        recs = data.get("records", [])
        return recs if isinstance(recs, list) else []
    except Exception as exc:
        print(f"[seedbank] 库文件损坏，按空库处理：{exc}")
        return []


def _save(records: list[dict]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps({"records": records}, ensure_ascii=False,
                                  indent=1), encoding="utf-8")
        os.replace(tmp, p)          # 原子替换：半截写不会坏库
    except Exception as exc:
        print(f"[seedbank] 写入失败（不影响生成）：{exc}")
        tmp.unlink(missing_ok=True)


def record(seed: int, page_id: str, ok: bool, sig: str,
           drift: float | None = None, motion: float | None = None,
           stage: str = "full") -> None:
    """记录一次生成的 seed 与门禁结果。stage: screen（试镜）/ full（全量）。"""
    with _LOCK:
        recs = _load()
        recs.append({
            "seed": int(seed), "page_id": page_id, "ok": bool(ok),
            "sig": sig, "drift": drift, "motion": motion,
            "stage": stage, "ts": round(time.time(), 1),
        })
        if len(recs) > _MAX_RECORDS:
            recs = recs[-_MAX_RECORDS:]
        _save(recs)


def good_seeds(sig: str, limit: int = 5) -> list[int]:
    """同配置签名下历史合格的 seed，按最近优先去重返回。"""
    out: list[int] = []
    for r in reversed(_load()):
        if r.get("sig") != sig or not r.get("ok"):
            continue
        s = r.get("seed")
        if isinstance(s, int) and s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def pick_candidates(image, prompt: str, sig: str, count: int) -> list[int]:
    """有序候选 seed：历史合格在前，其后 stable_seed 及确定性偏移，不重复。

    候选总数 = count；顺序即试镜顺序。完全确定性（同图同词同库同序），
    满足结果可复现的要求。
    """
    from backend.agents.video_comfy import stable_seed

    cands = good_seeds(sig, limit=count)
    base = stable_seed(image, prompt)
    for n in range(count * 2):          # 偏移序列足够长，去重后补齐
        cand = (base + n * 7919) % (2 ** 32)
        if cand not in cands:
            cands.append(cand)
        if len(cands) >= count:
            break
    return cands[:count]


def stats() -> dict:
    """一行诊断：库规模与各配置签名的合格率。"""
    recs = _load()
    by_sig: dict[str, list[int]] = {}
    for r in recs:
        s = by_sig.setdefault(r.get("sig", "?"), [0, 0])
        s[0] += 1
        s[1] += 1 if r.get("ok") else 0
    return {"records": len(recs),
            "by_sig": {k: {"n": v[0], "ok": v[1]} for k, v in by_sig.items()}}
