"""全局配置"""
import os
from pathlib import Path

# 语音引导 V2 总开关（与 app/config.py 读同一环境变量，单一回滚开关）。
# =1（默认）：TTS **全程 CPU**（见 backend/agents/speech.py）；OCR 文字锚点只要有行
# 就与 VLM 物体合并供指物使用，但**故事提示词仍只用 VLM 物体**（见 orchestrator.py）。
# =0 退回旧行为（长文可能走 GPU CosyVoice，OCR 仅作空物体兜底）。
GUIDE_V2 = os.getenv("POINTATLAS_GUIDE_V2", "1") not in ("0", "false", "False")

# 角色活化（分角色配音）——与 app/config.py 读同一组环境变量。
# 后端只需要知道"要不要预热第二个音色模型"；开关本身由投影端决定是否用。
# 默认关：不预热、不改变任何既有启动路径。
CHARACTER_ALIVE = os.getenv(
    "POINTATLAS_CHARACTER_ALIVE", "0").strip().lower() not in (
        "0", "false", "off", "no", "")
CHARACTER_VOICE = CHARACTER_ALIVE and os.getenv(
    "POINTATLAS_CHARACTER_VOICE", "0").strip().lower() not in (
        "0", "false", "off", "no", "")
# 角色台词语速倍率（相对全局 TTS_SPEED）。取值依据：
#   - 6~8 岁适宜 125~140 wpm、9~12 岁 140~155 wpm；多数 TTS 默认 ~160~175 wpm
#   - K12 课堂实测（ACM 2023）把合成语音统一降到 0.7× 才"听得清、记得住"
#   - 睡前故事建议"默认语速的 75~80%"
# 角色是"对孩子说话"，比旁白更该慢一点；取 0.85 作为折中（旁白仍用全局语速）。
# 回滚：POINTATLAS_CHAR_SPEECH_RATE=1.0 与旁白同速。
CHARACTER_SPEECH_RATE = min(1.2, max(0.6, float(
    os.getenv("POINTATLAS_CHAR_SPEECH_RATE", "0.85") or "0.85")))
# 现实提醒（拟人化服务要求"身份标识 + 动态提醒"）：每 N 次角色回答补一句
# "我是故事里的角色，不是真人哦"。默认每 10 次——太频繁会破坏沉浸，
# 完全不提又不合规。只在角色活化开启时生效（关闭时链路与旧版一致）。
CHARACTER_REALITY_REMINDER = CHARACTER_ALIVE and os.getenv(
    "POINTATLAS_CHAR_REALITY_REMINDER", "1").strip().lower() not in (
        "0", "false", "off", "no", "")

# 等待语（filler）：后端启动时预合成一句极短的"让我看看哦"，投影端在
# "提交问答后还没回应"的窗口里播它。孩子判定"系统坏了"的阈值约 1 秒，
# 而问答平均要 1.5–3 s；把这句接上，等待就从"死寂"变成"正在处理"。
# 默认开：只在本地播一个 wav，不影响任何请求路径。
QA_FILLER = os.getenv("POINTATLAS_QA_FILLER", "1").strip().lower() not in (
    "0", "false", "off", "no", "")
CHARACTER_REMIND_EVERY = max(1, int(
    os.getenv("POINTATLAS_CHAR_REMIND_EVERY", "10") or "10"))

# ---- 回答的分段合成（首句先出声）------------------------------------------
# 依据（2026-11 调研 + 本机实测）：
#   * 句级流水线是语音延迟里杠杆最大的一项：串行等"整段",句级只等"首句"，
#     计算量不变，只是顺序变了（Ello / NEO / Shunya Labs 三家口径一致）。
#   * 本机 CPU TTS 实测：99 字整段合成 4387 ms；首段 19 字 665 ms
#     ——首声可提前约 3.7 s，且逐段累计还比整段快 1.1 s。
#   * 不能按词切：TTS 需要完整句子才有自然语调。最小缓冲 15 字避免"好。"
#     这种碎片段（每段一次调用有固定开销）。
# 默认关：这一步要投影端配合按段续播，先保证关闭时链路与旧版逐字节一致。
QA_SEGMENT_TTS = os.getenv(
    "POINTATLAS_QA_SEGMENT_TTS", "0").strip().lower() not in (
        "0", "false", "off", "no", "")
QA_SEG_MIN_CHARS = max(0, int(os.getenv("POINTATLAS_QA_SEG_MIN_CHARS", "15") or "15"))
QA_SEG_MAX_CHARS = max(0, int(os.getenv("POINTATLAS_QA_SEG_MAX_CHARS", "48") or "48"))
QA_SEG_MAX_COUNT = max(1, int(os.getenv("POINTATLAS_QA_SEG_MAX_COUNT", "6") or "6"))

# 工作副本根目录：所有可写产物只落在这里。
# POINTATLAS_DATA_DIR 可把整书导入/成片/缓存隔离到临时目录，用于冷启动演练，
# 避免污染现场演示缓存（不设时仍是项目内 data/）。
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("POINTATLAS_DATA_DIR", "") or (ROOT / "data"))
BOOKS_DIR = DATA_DIR / "books"
CACHE_DIR = DATA_DIR / "cache"
OUTPUT_DIR = DATA_DIR / "output"

# 整书流水线（C02–C04）：导入清单、持久化 job、成片目录。
# 产物只在 data/ 下，不随源码包分发。
BOOKS_IMPORT_DIR = DATA_DIR / "books" / "imported"
JOBS_DIR = DATA_DIR / "jobs"
BOOK_VIDEO_DIR = OUTPUT_DIR / "books"
BOOK_SCHEMA_VERSION = 1
BOOK_PDF_DPI = int(os.getenv("BOOK_PDF_DPI", "150"))
# 官方中文 PDF 的插图对白（如“我又不是故意的”）不在文字层；默认每页 OCR
# 一次并与文字层合并，否则“查找指定字”会漏掉图片里的字。
BOOK_IMPORT_OCR_ALL = os.getenv("BOOK_IMPORT_OCR_ALL", "1") not in (
    "0", "false", "off", "no")
# 整书成片 = 对外交付规格，必须满足官方 FAQ A26：100–200 秒 / ≥1280×720 / ≥24fps；
# 同时按 FAQ A39「绘本视频 ≤3 分钟」保守取交集，工程默认 100–180 秒。
# 依据：docs/官方资料/01_完整总结/03_FAQ_42条全量原文.md:106,148（定稿规则 PDF 未写分辨率）。
# 14B 单页生成的 330k 像素只是中间产物，不要拿这里的 720P 去抬采样尺寸：
# 16GB 卡实测 640×768(491k) 可用显存为 0，会直接 OOM（见 video_comfy_workflow.py）。
BOOK_VIDEO_MIN_S = float(os.getenv("BOOK_VIDEO_MIN_S", "100"))
BOOK_VIDEO_MAX_S = float(os.getenv("BOOK_VIDEO_MAX_S", "180"))
BOOK_VIDEO_W = int(os.getenv("BOOK_VIDEO_W", "1280"))
BOOK_VIDEO_H = int(os.getenv("BOOK_VIDEO_H", "720"))
# 机器检查的提交下限（官方 ≥720P）；测试/低配预览可用环境变量单独调。
BOOK_VIDEO_MIN_W = int(os.getenv("BOOK_VIDEO_MIN_W", "1280"))
BOOK_VIDEO_MIN_H = int(os.getenv("BOOK_VIDEO_MIN_H", "720"))
BOOK_VIDEO_FPS = int(os.getenv("BOOK_VIDEO_FPS", "24"))
# 整书模式（官方 Q26/Q32）：现场冷启动 ≤8 分钟，默认走“页图 + Ken Burns 静态镜头”
# 的快速路径；AI 页视频需要显式开启，不能默认把 12/28 页都送进 14B 视频模型。
BOOK_VIDEO_MODE = os.getenv("BOOK_VIDEO_MODE", "fast").strip().lower()
BOOK_AI_VIDEO = os.getenv("BOOK_AI_VIDEO", "0") not in ("0", "false", "off", "no")
# 出片专用模式：先把全部页的页理解与动作提示词算完并写进档案，再卸载 Ollama
# 逐页纯出视频。开启后视频阶段不再调用 LLM，ComfyUI 独占 GPU/内存、无模型装卸。
VIDEO_ONLY_MODE = os.getenv("VIDEO_ONLY_MODE", "0") not in ("0", "false", "off", "no")
BOOK_KEN_BURNS = os.getenv("BOOK_KEN_BURNS", "0") not in ("0", "false", "off", "no")
BOOK_PAGE_FAST = os.getenv("BOOK_PAGE_FAST", "1") not in ("0", "false", "off", "no")
BOOK_PAGE_VLM = os.getenv("BOOK_PAGE_VLM", "0") not in ("0", "false", "off", "no")
# 英文官方绘本是纯图 + 水印，OCR 只能读正文，读不到“电影海报/机器人”等
# 可点击物体；默认对英文书跑 VLM 取物体框（中文书文字框已够用）。
BOOK_PAGE_VLM_EN = os.getenv("BOOK_PAGE_VLM_EN", "1") not in (
    "0", "false", "off", "no")
BOOK_PAGE_VLM_TIMEOUT_S = float(os.getenv("BOOK_PAGE_VLM_TIMEOUT_S", "45"))
BOOK_GENERATION_TIMEOUT_S = float(os.getenv("BOOK_GENERATION_TIMEOUT_S", "480"))
BOOK_PAGE_VIDEO_TIMEOUT_S = float(os.getenv("BOOK_PAGE_VIDEO_TIMEOUT_S", "420"))
# AI 页视频/移动目标需要最终帧复检；静态快速成片默认关闭（页坐标已准）。
BOOK_FRAME_DETECT = os.getenv("BOOK_FRAME_DETECT", "0") not in (
    "0", "false", "off", "no")
BOOK_FRAME_SAMPLES = int(os.getenv("BOOK_FRAME_SAMPLES", "2"))
# 交互回答必须短：官方要求 1–2 句，长回答会同时拖慢首音和 5 分钟交互视频。
INTERACT_MAX_ANSWER_CHARS = int(os.getenv("INTERACT_MAX_ANSWER_CHARS", "56"))
INTERACT_SESSION_MAX_S = float(os.getenv("INTERACT_SESSION_MAX_S", "300"))
# 置信度排序/澄清：候选最高分低于该值且前两名接近时，先问“你是指 A 还是 B”。
# legacy = 完全回滚旧的一把梭匹配。
INTERACT_GROUNDING = os.getenv("INTERACT_GROUNDING", "ranked").strip().lower()
INTERACT_CLARIFY_MIN = float(os.getenv("INTERACT_CLARIFY_MIN", "0.62"))
# 双语（C07）：auto 由 SenseVoice 自动判定；TTS 按回答语言选音色。
ASR_LANGUAGE = os.getenv("ASR_LANGUAGE", "auto")
TTS_LANGUAGE = os.getenv("TTS_LANGUAGE", "auto")

# 只读资产根：由副本根的 asset_root.txt 指向桌面原工程。
# 18GB 权重、知识库等大文件仍连着原来的地方，不在副本里复制；
# 删掉 asset_root.txt 就退回「全部使用副本自身目录」的独立模式。
_marker = ROOT / "asset_root.txt"
ASSET_ROOT = Path(_marker.read_text(encoding="utf-8").strip()) if _marker.exists() else ROOT
ASSET_DATA_DIR = ASSET_ROOT / "data"
MODELS_DIR = ASSET_ROOT / "models"

# 只创建副本内的可写目录；资产目录只读，绝不 mkdir / 写入
for d in [BOOKS_DIR, CACHE_DIR, OUTPUT_DIR, BOOKS_IMPORT_DIR, JOBS_DIR,
          BOOK_VIDEO_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# DeepSeek API（同时是 VLM/LLM 的云端备用网关）
# 走 OpenAI chat/completions 兼容协议。云端 VLM 模型必须带视觉能力
# （填你网关上的视觉模型名，如 dpsk1017flash / doubao-vision / qwen-vl-max）；
# 不配 DEEPSEEK_API_KEY 时云端路径关闭，本地失败即抛错。
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_VLM_MODEL = os.getenv("DEEPSEEK_VLM_MODEL", "deepseek-flash")
DEEPSEEK_LLM_MODEL = os.getenv("DEEPSEEK_LLM_MODEL", "deepseek-flash")
# 页理解质量门：本地 VLM 结果没有角色时，自动用云端 VLM 重试一次取更优（0 关闭）。
VLM_CLOUD_QUALITY_RETRY = os.getenv("VLM_CLOUD_QUALITY_RETRY", "1") not in (
    "0", "false", "off", "no")
# 动效提示词占位词（"画面里的小主角"等兜底模板特征）命中时阻断写缓存并告警；
# 0 = 只告警不阻断。
MOTION_TEMPLATE_BLOCK = os.getenv("MOTION_TEMPLATE_BLOCK", "1") not in (
    "0", "false", "off", "no")

# 本地 VLM（Ollama）——页理解优先走本地；清晰帧优先 7B，低清晰度回退 3B。
# 2026-11-15 真机否决 qwen3-vl:8b：它是 thinking 版，忽略 think:false、上下文仅 4096，
# 透视矫正页图实测 39.8s / 2782 token 全在 <think>、content 为空；完整 /api/page 86s degraded。
# 证据见 data/diag/hw_precheck_20261115/model_ab_8b_vs_3b7b.json，勿改回。
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
# 低清晰度兜底 VLM：实拍模糊帧先保稳定与速度。
OLLAMA_VLM_MODEL = os.getenv("OLLAMA_VLM_MODEL", "qwen25vl3b")
# 清晰度门控：清晰帧优先 7B；Laplacian 方差低于阈值时回退 OLLAMA_VLM_MODEL。
# 2026-11-15 样本：实拍整页 24.94 / 局部 19.3~45.9，官方高清整页 1302.26 /
# 局部最低 187.7；50 在这组样本上能分开。阈值设 0 关闭门控，始终用优先模型。
OLLAMA_PREFERRED_VLM_MODEL = os.getenv("OLLAMA_PREFERRED_VLM_MODEL", "qwen2.5vl:7b")
OLLAMA_TOUCH_VLM_MODEL = os.getenv("OLLAMA_TOUCH_VLM_MODEL", OLLAMA_PREFERRED_VLM_MODEL)
OLLAMA_TOUCH_FALLBACK_MODEL = os.getenv("OLLAMA_TOUCH_FALLBACK_MODEL", OLLAMA_VLM_MODEL)
VLM_7B_SHARP_MIN = float(os.getenv("POINTATLAS_VLM_7B_SHARP_MIN", "50"))
VLM_LOCAL_ENABLED = os.getenv("VLM_LOCAL_ENABLED", "1") not in ("0", "false", "False")
VLM_TIMEOUT_S = float(os.getenv("VLM_TIMEOUT_S", "5.0"))

# 本地 LLM：写故事/答问/安全复核。默认 qwen25-7b（纯文本、非 thinking，300 token 内稳定出 JSON）。
# qwen25-7b:latest 无 vision 能力，不能用于页理解；与 3B VLM 分工在 16G 显存里共存。
# 本地失败时 _call_llm 会自动回落到 OLLAMA_VLM_MODEL。
OLLAMA_LLM_MODEL = os.getenv("OLLAMA_LLM_MODEL", "qwen25-7b")
LLM_LOCAL_ENABLED = os.getenv("LLM_LOCAL_ENABLED", "1") not in ("0", "false", "False")
# 3B/7B 实测 1–4 s/次，60s 足够（8B thinking 档曾需 120s，已弃用）。
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "60.0"))
# 模型常驻时长：视频生成前会主动卸载，这里只控制空闲回收
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
# bbox 过滤：太小没意义，太大基本是整页/背景，压到文字区的一律丢
VLM_BOX_MIN_AREA = float(os.getenv("VLM_BOX_MIN_AREA", "0.0015"))
VLM_BOX_MAX_AREA = float(os.getenv("VLM_BOX_MAX_AREA", "0.45"))
VLM_TEXT_COVER_MAX = float(os.getenv("VLM_TEXT_COVER_MAX", "0.6"))
VLM_OCR_CHECK_AREA = float(os.getenv("VLM_OCR_CHECK_AREA", "0.12"))
# bbox 去重：两框 IoU 超过该值视为同一区域被重复标注（真机页实测「桌子/
# 门」IoU 0.67 双双放行，指物命中五五开）。保留更紧的小框（与投影端
# _object_near 同距取小框一致）。2026-11-15 由硬编码 0.85 降为 0.55；
# 设 0.85 恢复旧行为，设 1.0 等价关闭去重。
VLM_DEDUP_IOU = float(os.getenv("VLM_DEDUP_IOU", "0.55"))
# 缓存未命中时按指尖裁局部做 VLM，避免稀疏锚点页把远处对象强行当答案。
# 成功后由 scheduler 回写局部锚点；0 精确回滚到只查缓存。
TOUCH_LOCAL_VLM = os.getenv(
    "POINTATLAS_TOUCH_LOCAL_VLM", "1").strip().lower() not in ("0", "false", "off", "no")

# 设备：优先GPU，自动回退CPU（lazy检测，避免强依赖torch）
def _detect_device():
    try:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"

DEVICE = _detect_device()
TORCH_DTYPE = "float16" if DEVICE == "cuda" else "float32"

# ASR (FunASR-ONNX)
ASR_MODEL = "paraformer-zh"          # 中文语音识别
ASR_VAD_MODEL = "fsmn-vad"           # 语音活动检测
ASR_PUNC_MODEL = "ct-punc"           # 标点恢复

# TTS (CosyVoice 2, 0.5B) —— 实际实现见 agents/tts.py
TTS_MODEL_DIR = MODELS_DIR / "CosyVoice2-0.5B"
TTS_SAMPLE_RATE = 24000

# 视频生成
VIDEO_FPS = 24
# 模型输出的**播放帧率**：Wan 原生 16 fps，65 帧应播 4.06 s。之前工作流按
# 24 fps 封装，同一段动作被压成 2.7 s（1.5 倍速），孩子看着"动得太快"。
VIDEO_PLAY_FPS = int(os.getenv("VIDEO_PLAY_FPS", "16"))
VIDEO_DURATION = 6.0          # 每页视频时长（秒）
# Wan 工作流帧数（4k+1 约束，原生 16fps）：81 帧≈5.1s/页，4 页拼接>15s。
# 旧值 49 帧≈3.1s，拼 4 页也不到 15s。显存紧张可回退 POINTATLAS_VIDEO_FRAMES=49。
VIDEO_FRAMES = int(os.getenv("POINTATLAS_VIDEO_FRAMES", "81"))
HUNYUAN_ENABLED = False       # 生成式路径（可选，显存大时开启）
# 视频内容索引：按需视频生成后抽几帧做 caption，供“视频里…”问答检索
VIDEO_INDEX_FRAMES = int(os.getenv("VIDEO_INDEX_FRAMES", "4"))

# 儿童年龄口径：5–12 岁（见 README §1）
CHILD_AGE_RANGE = "5-12 岁"
# 当前主要使用者年龄：只影响"建议淡化"提示，不影响硬红线判定
CHILD_AGE = int(os.getenv("CHILD_AGE", "8"))

# 延迟目标
LATENCY_TARGET_MS = 5000

# 页间连贯 / 多 Agent：每本书一份共享记忆，故事生成带上前文
BOOK_CONTEXT_PAGES = int(os.getenv("BOOK_CONTEXT_PAGES", "2"))
BOOK_MEMORY_MAX_PAGES = int(os.getenv("BOOK_MEMORY_MAX_PAGES", "30"))
BOOK_SESSION_GAP_S = float(os.getenv("BOOK_SESSION_GAP_S", "1800"))
CONTINUITY_ENABLED = os.getenv("CONTINUITY_ENABLED", "1") not in ("0", "false", "False")

# 内容安全：词表/分级口径统一在 backend/agents/content_safety.py，
# 这里不再维护第二份 SAFETY_KEYWORDS，避免两处漂移。
