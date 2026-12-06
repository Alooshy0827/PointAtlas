"""功能包注册表与用户开关（本地 JSON，原子写）。

设计目标：
- 功能包是**产品级开关**，不是散落的 env：家长在网页“功能包”页一键启用/停用；
- 只保存 enabled 状态，包描述/能力清单在代码里版本化；
- 未识别的包、核心包、规划中的包不允许被前端误改；
- 与 `/api/live` 一样是进程内读 + 文件持久化，单 worker 下自洽。
"""
from __future__ import annotations

import json
import os
import threading

from backend.config import ROOT

STORE = ROOT / "data" / "feature_packs.json"
_lock = threading.Lock()

# status: core=始终开启；available=可开关；planned=规划中（只展示，不落开关）
PACKS = [
    {
        "id": "core",
        "name": "亲子伴读核心",
        "icon": "book",
        "status": "core",
        "summary": "页理解、讲故事、指物、语音问答。关闭任何一个都会让伴读不完整，因此锁定。",
        "features": ["页理解", "讲故事", "指物", "语音问答", "角色配音"],
        "default": True,
    },
    {
        "id": "quiet_bedtime",
        "name": "睡前安静包",
        "icon": "moon",
        "status": "available",
        "summary": "降低视觉刺激、保留护眼休息，并减少主动打扰，适合睡前和安静时段。",
        "features": ["柔光界面", "护眼休息", "安静模式"],
        "default": False,
    },
    {
        "id": "lit_learning",
        "name": "识字复习包",
        "icon": "letters",
        "status": "available",
        "summary": "生字本、到期复习和跟读练习；关闭后家长中心只保留批注与计划。",
        "features": ["生字本", "间隔复习", "跟读"],
        "default": True,
    },
    {
        "id": "imagine_studio",
        "name": "想象创作包",
        "icon": "sparkles",
        "status": "available",
        "summary": "孩子主动进入想象世界、生成页动画和整书视频；关闭后只保留静态书页与讲述。",
        "features": ["想象世界", "页动画", "整书视频"],
        "default": True,
    },
    {
        "id": "family_report",
        "name": "亲子报告包",
        "icon": "chart",
        "status": "available",
        "summary": "保留阅读记录与家长端报告入口，帮助家长回看这一周读了什么。",
        "features": ["阅读记录", "家长报告", "亲子小贴士"],
        "default": True,
    },
    {
        "id": "bilingual",
        "name": "双语启蒙包",
        "icon": "globe",
        "status": "planned",
        "summary": "中英双语讲述、重点词翻译和英文跟读；需要额外的双语内容管线，暂未开放。",
        "features": ["双语讲述", "点词翻译", "英文跟读"],
        "default": False,
    },
    {
        "id": "offline",
        "name": "离线续读包",
        "icon": "download",
        "status": "planned",
        "summary": "把当前绘本的页图、故事和固定语音缓存到本机，断网也能继续读。",
        "features": ["整书缓存", "断网续读", "缓存清理"],
        "default": False,
    },
    {
        "id": "family_voice",
        "name": "家庭声音包",
        "icon": "mic",
        "status": "planned",
        "summary": "家长录一句晚安或故事，按页绑定给孩子听；声音复刻涉及未成年人隐私与授权，暂不开放。",
        "features": ["家长录音", "按页绑定", "声音复刻"],
        "default": False,
    },
    {
        "id": "rewards",
        "name": "阅读激励包",
        "icon": "medal",
        "status": "planned",
        "summary": "阅读星星、连续打卡和勋章；先保证不打断阅读，再接入激励。",
        "features": ["阅读星星", "连续打卡", "勋章"],
        "default": False,
    },
    {
        "id": "parent_controls",
        "name": "家长管控包",
        "icon": "shield",
        "status": "planned",
        "summary": "每日时长、禁用时段和内容白名单；需要家长身份与设备级控制，暂未开放。",
        "features": ["每日时长", "禁用时段", "内容白名单"],
        "default": False,
    },
]
_BY_ID = {p["id"]: p for p in PACKS}
_DEFAULT = {p["id"]: bool(p["default"]) for p in PACKS}


def _read() -> dict:
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
        enabled = data.get("enabled") if isinstance(data, dict) else None
        if not isinstance(enabled, dict):
            return dict(_DEFAULT)
    except (OSError, json.JSONDecodeError):
        return dict(_DEFAULT)
    result = dict(_DEFAULT)
    for pid, value in enabled.items():
        if pid in _BY_ID:
            result[pid] = bool(value)
    result["core"] = True
    return result


def _write(enabled: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "enabled": {pid: bool(enabled.get(pid, _DEFAULT[pid]))
                    for pid in _BY_ID},
    }
    tmp = STORE.with_name(f".{STORE.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, STORE)
    finally:
        tmp.unlink(missing_ok=True)


def snapshot() -> dict:
    enabled = _read()
    packs = []
    for p in PACKS:
        packs.append({**p, "enabled": bool(enabled.get(p["id"]))})
    return {
        "ok": True,
        "packs": packs,
        "enabled": enabled,
        "store": str(STORE),
        "available_count": sum(1 for p in PACKS
                               if p["status"] == "available"),
        "enabled_available_count": sum(
            1 for p in PACKS
            if p["status"] == "available" and enabled.get(p["id"])),
    }


def set_enabled(pack_id: str, enabled: bool) -> dict:
    """切换一个可用包；核心/规划中/未知包拒绝。"""
    pack = _BY_ID.get(str(pack_id or ""))
    if pack is None:
        raise KeyError(f"未知功能包：{pack_id}")
    if pack.get("status") == "core":
        raise ValueError("亲子伴读核心是锁定包，不能关闭")
    if pack.get("status") == "planned":
        raise ValueError("该功能包还在规划中，暂不能开关")
    with _lock:
        current = _read()
        current[str(pack_id)] = bool(enabled)
        _write(current)
    return snapshot()


def is_enabled(pack_id: str) -> bool:
    """给后端/投影端读单个开关；未知包按关闭处理。"""
    return bool(_read().get(str(pack_id), False))
