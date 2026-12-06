"""家长语音批注：爸妈录一句话绑在某页，孩子翻到这一页就听见。

## 为什么做这个

咿啦看书的差异化功能之一就是"家长语音批注"——家长录一段讲解绑到某页，
孩子下次独立阅读时自动播放。它解决的是一个很硬的需求：**孩子想听的不是
合成音，是妈妈的声音**。TTS 再自然也替代不了这一层情感连接，而这件事
平板 App 能做、纸书做不到，恰恰是"纸书 + 投影"最该补的一块。

## 为什么不做成"云端录音 + 账号体系"

- 这是儿童家庭最私密的一类数据（家长对自己孩子说话）。默认**只存本机**，
  不出设备、不上云、不进任何日志。
- 现场断网也要能用。
- 存储就是 `data/annotations/<page_id>/<id>.{json,wav}`，拷走整个目录即迁移。

## 边界与约束

- **单页最多 MAX_PER_PAGE 条**：多了会变成"每翻一页先听三分钟妈妈说话"，
  反而打断阅读。
- **单条最长 MAX_SECONDS 秒**：批注是"一句话提醒"，不是有声书。
- **只接受 wav**：soundfile 能可靠读的格式。浏览器侧用 Web Audio 解码后
  自己编码成 16-bit PCM WAV 再上传（见 frontend 的 recorder），
  这样后端不需要 ffmpeg，现场少一个依赖。
- **不做内容审查**：说话的是监护人，不是 AI 生成内容。但仍做时长/大小限制，
  防止误传整段音频把存储打爆。
"""

from __future__ import annotations

import json
import re
import shutil
import time
import uuid
from itertools import count
from pathlib import Path

from backend.config import DATA_DIR

ANNOT_DIR = DATA_DIR / "annotations"

# 进程内单调序号：Windows 上 time.time() 的分辨率可能只有 1–15 ms，家长连录
# 两条会拿到同一个时间戳，导致"最新一条"变成随机一条（实测过）。序号只在
# 同一进程内递增，跨进程靠 created_at 已经能分开（重启至少隔几秒）。
_SEQ = count(1)

# 单页最多几条、单条最长几秒、最长文案几字（文案只用于调试台列表展示）
MAX_PER_PAGE = 5
MAX_SECONDS = 30.0
MAX_TEXT = 60


def _page_dir(page_id: str) -> Path:
    """页目录。page_id 已在 API 层用 PAGE_ID_PATTERN 校验，这里再收窄一次。"""
    safe = re.sub(r"[^0-9A-Za-z_-]", "_", str(page_id or ""))[:64] or "page"
    return ANNOT_DIR / safe


def _read_meta(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def list_for(page_id: str) -> list[dict]:
    """这一页的所有批注（新的在前）。缺失/损坏的条目直接跳过。

    排序按记录里的 `created_at`，**不能按文件 mtime**：家长连录两条时
    两个文件常落在同一秒内，mtime 精度不够会让"最新一条"变成随机一条
    （实测 test_primary_is_latest 就是这么挂的）。
    """
    d = _page_dir(page_id)
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("*.json"):
        meta = _read_meta(p)
        if not meta:
            continue
        wav = d / f"{meta.get('id')}.wav"
        if not wav.is_file() or wav.stat().st_size <= 0:
            continue
        meta["wav"] = str(wav)
        out.append(meta)
    out.sort(key=lambda m: (float(m.get("created_at") or 0.0),
                            int(m.get("seq") or 0),
                            str(m.get("id") or "")), reverse=True)
    return out[:MAX_PER_PAGE]


def primary(page_id: str) -> dict | None:
    """投影端要播的那一条：最新一条（家长刚录的通常就是想让孩子听的）。"""
    items = list_for(page_id)
    return items[0] if items else None


def duration_of(path: str | Path) -> float:
    """读音频时长（秒）。读不出来返回 0。"""
    try:
        import soundfile as sf
        info = sf.info(str(path))
        return float(info.frames) / float(info.samplerate or 1)
    except Exception:                           # noqa: BLE001
        return 0.0


def add(page_id: str, audio_src: str | Path, text: str = "",
        title: str = "") -> dict:
    """把一段已落盘的音频收编成这一页的批注。返回元数据。

    抛 ValueError 表示不接收（超时长/超数量/音频坏了），调用方转 400。
    """
    src = Path(audio_src)
    if not src.is_file() or src.stat().st_size <= 0:
        raise ValueError("音频为空")
    dur = duration_of(src)
    if dur <= 0:
        raise ValueError("读不出音频时长，请用 wav 格式")
    if dur > MAX_SECONDS:
        raise ValueError(f"太长了，一条最多 {int(MAX_SECONDS)} 秒")

    existing = list_for(page_id)
    if len(existing) >= MAX_PER_PAGE:
        # 不自动删旧的：家长可能只是手滑多录了一条，删掉别人的话是破坏性操作。
        raise ValueError(f"这一页已经有 {MAX_PER_PAGE} 条批注了，"
                         f"先删一条再录")

    d = _page_dir(page_id)
    d.mkdir(parents=True, exist_ok=True)
    ann_id = uuid.uuid4().hex[:12]
    wav = d / f"{ann_id}.wav"
    # 统一转成单声道 16k 之外不做任何处理：家长的嗓音细节要留着，
    # 只保证能被 soundfile 读出（src 已经是 wav 时直接拷）。
    shutil.copyfile(src, wav)
    meta = {
        "id": ann_id,
        "page_id": page_id,
        "created_at": round(time.time(), 3),
        # 同进程内单调递增，解决同一毫秒内连录两条时"谁更新"分不出来的问题
        "seq": next(_SEQ),
        "duration_s": round(dur, 2),
        "text": str(text or "").strip()[:MAX_TEXT],
        "title": str(title or "").strip()[:MAX_TEXT] or "家长的话",
    }
    (d / f"{ann_id}.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    meta["wav"] = str(wav)
    return meta


def remove(page_id: str, ann_id: str) -> bool:
    """删一条批注。返回是否真的删掉。"""
    d = _page_dir(page_id)
    safe = re.sub(r"[^0-9A-Za-z_-]", "_", str(ann_id or ""))[:32]
    if not safe:
        return False
    meta = d / f"{safe}.json"
    wav = d / f"{safe}.wav"
    hit = False
    for p in (meta, wav):
        if p.is_file():
            try:
                p.unlink()
                hit = True
            except OSError:
                pass
    return hit


def clear(page_id: str) -> int:
    """清空整页批注（调试台"重录"用）。返回删除的条数。"""
    items = list_for(page_id)
    for it in items:
        remove(page_id, str(it.get("id") or ""))
    return len(items)
