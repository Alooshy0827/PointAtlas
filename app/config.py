"""全局常量。所有几何、亮度、检测阈值与时序值以此为准，其他模块只引用不重定义。

取值来源：README.md（几何/交互/时序）与实机标定。
⚠️待定  只给定性判据、未给数值的项需 L0 实测后回填，禁止凭空填数。
"""

import os
from pathlib import Path

# 只读资产根：工作副本用 asset_root.txt 指向桌面原工程的 models/，不复制权重
_ASSET_MARKER = Path(__file__).resolve().parent.parent / "asset_root.txt"
ASSET_ROOT = (Path(_ASSET_MARKER.read_text(encoding="utf-8").strip())
              if _ASSET_MARKER.exists()
              else Path(__file__).resolve().parent.parent)

# ---------- 语音引导 V2 总开关（单一回滚开关） ----------
# =1（默认）：开场主动带读 / 书抖动去抖+探索冷却 / 离线指读引导 /
#             提示语轮换 / 故事走 GPU 音色。=0：整体退回旧行为。
# 后端 backend/config.py 读同一个环境变量，两端一起回滚。
GUIDE_V2 = os.getenv("POINTATLAS_GUIDE_V2", "1") not in ("0", "false", "False")

# ---------- 几何（米） ----------
FRAME_W = 0.60          # 投影幅面宽 [README §6.2]
FRAME_H = 0.3375        # 16:9
THROW_DIST = 0.48       # 镜头到桌面 = FRAME_W × 投射比 0.8
CARD_W = 0.60           # 灰面板尺寸 = 幅面
CARD_H = 0.3375
TABLE_W = 1.00
TABLE_D = 0.60

# 灰面板摆放：整体向右偏 5 cm，前沿距桌前沿 15 cm
# 右偏是为让"探索态"合上的书（宽 21 cm）在左侧有 25 cm 空地可放
PANEL_OFFSET_X = 0.05
PANEL_FRONT_MARGIN = 0.15

# 阅读态：摊开的书，在幅面内居中
# 两状态设计（阅读态 / 探索态）：书居中，不做「纸书在左 + 故事区在右」的三栏并排。
BOOK_W = 0.42           # 摊开
BOOK_H = 0.30
BOOK_OFFSET_X = 0.0
BOOK_OFFSET_Y = 0.0
# 四周余量：左右各 9 cm，前后各 1.87 cm
BOOK_MARGIN_X = (FRAME_W - BOOK_W) / 2      # 0.09
BOOK_MARGIN_Y = (FRAME_H - BOOK_H) / 2      # 0.01875

# 探索态：合上的书推到桌子左侧空地
BOOK_CLOSED_W = 0.21
BOOK_CLOSED_H = 0.30

# ---------- 像素 ----------
OUT_W, OUT_H = 1920, 1080
PX_PER_M = OUT_W / FRAME_W           # 3200 px/m = 3.2 px/mm（81 dpi）[README §6.2]
BOOK_PX_W = int(BOOK_W * PX_PER_M)   # 1344  阅读态画布
BOOK_PX_H = int(BOOK_H * PX_PER_M)   # 960
CARD_PX_W, CARD_PX_H = OUT_W, OUT_H  # 探索态画布 = 整块卡
SAFE_MARGIN_PX = 15                  # 四角安全边距，防过扫描切边

# 重要内容安全区：实测（tools/safe_area_probe）这台投影四角亮度只有中心的
# 0.38–0.42，边缘还有模糊，拼音卡/探索视频/关键警告收进中央安全区；
# 普通提示和字幕可使用顶部、底部的中央清晰带，只保留相同的左右边界。
# 四周暗角与模糊区仍可承载光效、粒子等不需要阅读的内容。
# 边距顺序：左、上、右、下（占幅面比例）。POINTATLAS_SAFE_AREA=0 一键退回全幅面。
PROJ_SAFE_AREA_ENABLED = os.getenv("POINTATLAS_SAFE_AREA", "1") == "1"
PROJ_SAFE_INSETS = (0.18, 0.10, 0.18, 0.06)

# 相机：新机按 3840×2160 @15fps YUY2 USB3.0 采集；工作帧仍降到 1920×1080，
# 这样书页检测/标定/面积换算的像素尺度与调好的阈值保持一致（4K 只负责采样更干净）。
CAM_W, CAM_H = 1920, 1080          # 工作分辨率（检测/标定/面积换算都用它）
CAM_FPS = 30                       # 工作帧率上限，实际由相机与主循环决定
CAM_CAPTURE_W = int(os.getenv("CAM_CAPTURE_W", "3840"))
CAM_CAPTURE_H = int(os.getenv("CAM_CAPTURE_H", "2160"))
CAM_CAPTURE_FPS = int(os.getenv("CAM_CAPTURE_FPS", "15"))
CAM_FOURCC = os.getenv("CAM_FOURCC", "YUY2").strip().upper()
# 图片帧源（彩排用）：给一个图片路径就代替摄像头，把这张图合成到"桌面"上
# 当作镜头画面。投影仪不可用、手上没有实体书时，靠它把 S0→S5 全链路跑通。
# 默认空 = 走真实摄像头，行为完全不变。
CAM_IMAGE = os.getenv("POINTATLAS_CAM_IMAGE", "").strip()
# 整帧图片源（彩排用）：这张图已经是 1920×1080 的完整相机画面，不再二次
# 合成“桌面+书页”。用于回放真机录屏/合成帧；与 CAM_IMAGE 二选一，优先本项。
CAM_FRAME = os.getenv("POINTATLAS_CAM_FRAME", "").strip()
# 合成帧里书页占画面宽度的比例（太小会让书页检测判成"没有书"）
CAM_IMAGE_COVER = float(os.getenv("POINTATLAS_CAM_IMAGE_COVER", "0.62"))
# 相机视场比幅面宽 8 cm（留余量），代价是书页少 12% 像素
CAM_COVER_W = 0.68
CAM_COVER_H = 0.40
CAM_PX_PER_M = CAM_W / CAM_COVER_W            # 2823 px/m = 2.82 px/mm
BOOK_PX_W_CAM = round(0.21 * CAM_PX_PER_M)    # 593 px，单页在相机里的宽度
CAM_OFFSET_X = 0.05                  # 相机在投影仪侧面 5 cm，同高
CAM_ALIVE_DIFF = 0.5                 # 活体检测下限：死帧为 0.00，正常噪声约 4.08
CAM_MIN_WIDTH = 1280                 # 设备筛选的最低分辨率

# ---------- 亮度等级（投影到纸面的照度，lx） ----------
LEVELS = {
    "L0": 0,        # 无投影 = 纸本身，即画面的"黑"
    "L1": 200,      # 极淡光晕
    "L2": 500,      # 辅助线、路径
    "L3": 900,      # 主体填充
    "L4": 1800,     # 关键点、选中
}
AMBIENT_LX = 300        # 设计基准环境照度


def level_intensity(level: str) -> float:
    """亮度等级 -> 0~1 加色权重，供预乘 RGB 贴图使用。

    这是唯一的亮度换算入口。取代旧的 level_alpha()：渲染一律走加色贴图
    （BLEND_RGB_ADD），亮度用五级表达，不做 0-255 灰度，见 [README §6]。
    """
    lx = LEVELS.get(level, 0)
    return min(1.0, lx / LEVELS["L4"]) if lx else 0.0


# ---------- 颜色（RGB） ----------
WARM_WHITE = (255, 246, 224)
AMBER = (255, 212, 137)
AMBER_DEEP = (255, 184, 77)
TEAL = (140, 226, 214)

# ---------- 交互时序（毫秒） ----------
# 判定窗口（交互设计决定，非计算耗时）
# 指物停留取 1200 ms：成人空中 dwell 通用 800 ms，但 5 岁儿童手势识别率仅 64%，
# 目标越小、手越抖，停留要更长。进度环是配套的可见证据（见 main.Renderer）。
T_POINT_DWELL = 1200      # 指物停留（儿童口径）
T_POINT_DWELL_ADULT = 800  # 成人对照值，仅调试用，不参与默认链路
# 识字卡点字：卡片铺满整屏、目标大，孩子通常是"指一下"而不是长按。
# 独立用更短的停留（不复用书页 1200 ms），否则卡片 12 s 内很难点中。
T_CARD_TAP_HOLD = 400
# 点字朗读：识字句式与字典解释之间留真实停顿。本机 TTS 对句内标点的停顿
# 不到 0.2 s（实测"布。布。布。"只有 0.85 s），必须按句排队、按时间隔。
CARD_REPEAT_GAP = float(os.getenv("POINTATLAS_CARD_REPEAT_GAP", "0.7") or 0.7)
T_PAGE_STABLE = 500       # 翻页稳定
# 手势是辅助通道：只保留"确认/否定"两类意图，保持时间比指物更长以压误触。
T_GESTURE_HOLD = 900      # 手势保持（辅助）
T_BOOK_GONE = 3000 if GUIDE_V2 else 1000   # 书离开画面后稳定 -> 入探索
# V2：书贴着面积门槛抖动时，"消失"窗口拉长到 3 s 滤掉瞬时丢失；
# 再叠加探索冷却（T_EXPLORE_COOLDOWN_S），斩断 flap→offer→超时→重发现 的循环。
T_BOOK_BACK = 500         # 书回来摊开稳定 -> 回阅读
T_BOOK_FOUND = 300        # 发现书稳定

# 超时与自动推进
# V2：本地模型建档（VLM+LLM+TTS）实测约 8 s，3 s 就喊"把书往中间放"会误导
# （书其实放好了，只是在生成）。放宽到 10 s，提示语也改成诚实的等待+摆放兼顾。
T_S1_TIMEOUT = 10000 if GUIDE_V2 else 3000   # 页档案未返回 -> 语音引导 + 光点慢闪
T_S4_IDLE = 20000         # 20 s 无交互 -> 旧版主动问一句（2026-11-18 已停用）
T_EXPLORE_CARD_MS = 8000  # 书推走后只显示不发声的关键词卡片
EXPLORE_KEYWORD_CARD = "讲吧 · 听故事\n点一点 · 认图案\n去想象的世界 · 进想象"
T_IDLE_SLEEP = 5 * 60 * 1000   # 5 min 无交互 -> 回 S0
T_SILENCE_REASK = 8000    # 孩子不回应，等 8 s 后换一种问法
T_EXPLORE_GEN_TIMEOUT = 6000   # 场景生成超 6 s -> 先播占位粒子流
T_EXPLORE_CONFIRM = 6000   # 仅回滚路径：书离开后问"要不要想象"，6 s 没回应回待机
# V2：自动探索邀请的冷却。问过且超时/拒绝后，这段时间内不再自动重问
# （孩子主动说"想"不受限），避免书抖动时每隔几秒重复同一句邀请。
T_EXPLORE_COOLDOWN_S = 30.0
# 想象模式入口（2026-11-18 用户拍板 A）：
#   1（默认）= 孩子主动说“去想象的世界/想象”才进入；书推走不再自动邀约，
#             开场第一次页就绪时只教一次关键词。
#   0 = 回滚旧行为：书稳定推走 -> “想去想象的世界吗？” -> 孩子说“想”才生成。
EXPLORE_CHILD_INITIATED = os.getenv(
    "POINTATLAS_EXPLORE_CHILD_INITIATED", "1").strip().lower() not in (
        "0", "false", "off", "no", "")
# 讲完故事后自动 CROWD 提问的轮数上限（默认 1：问一次，孩子不答就安静）。
# 回滚/加长可设 POINTATLAS_CROWD_MAX_TURNS=3；年龄档只会往下调，不会超过它。
LESSON_MAX_TURNS = max(1, int(os.getenv("POINTATLAS_CROWD_MAX_TURNS", "1")))
T_S9_RETURN = 8000        # 退出探索后等书回来；8 s 没回就回待机，别卡在收拢动画
# 识字卡不再自动收：卡片一直留着，等孩子主动说"退出拼音/不学了"。
# 旧值 12 s 会在孩子刚看清一行时收卡，点字也被打断（现场要求改为主动退出）。
# 护眼休息：连续阅读满此时长，在讲述空档柔光+轻声提醒一次（20-20-20 护眼口径）。
# 现场演示可用环境变量调短（如 T_EYE_REST_MS=120000 即 2 min）。
T_EYE_REST_MS = int(os.getenv("T_EYE_REST_MS", str(20 * 60 * 1000)))
EYE_REST_TEXT = "眼睛累了，看看远处吧"   # ≤15 字，平述不评价

# 动效时长（单次动效不超过 T_FEEDBACK_MAX）
T_CORNER_SEQ = 120        # 四角光点依次点亮间隔
T_READY_COLLAPSE = 600    # 光点收拢成光圈后消散
T_POINT_ANIM = 200        # 指认光圈 1.2 -> 1.0 收缩
T_EXPLORE_FADEIN = 800    # 整块卡从边缘向内点亮
T_BRANCH_PLAY = 1200      # 分支选定后 1.2 s 播放
BRANCH_MAX_DEPTH = 2      # 探索分支最多往下走几层（再深孩子会迷路）
T_RETURN_COLLAPSE = 600   # 卡上的光收拢回书的位置
T_FEEDBACK_MAX = 800      # 单次动效上限，避免孩子等待
EYE_REST_FLASH_MS = 800   # 护眼提醒柔光呼吸时长（≤ T_FEEDBACK_MAX）
T_ANSWER_WAIT = 8000      # 问答请求（ASR+LLM+TTS）最长等待；超时才退回 S4
T_BLINK_SLOW = 1000       # 识别中光点慢闪周期
T_BREATH = 3000           # 待机呼吸光点周期

# ---------- 检测阈值 ----------
# 发现书：浅色矩形区域面积下限。
# 名义摊开书 = 0.42 × 0.30 = 0.126 m²。旧默认按 80%（0.1008 m²）判定，
# 但实测桌上一本摊开的计算机书仅 ≈0.085 m²（约 980×690 px），低于旧门槛
# -> 书页检出=False -> found↔gone 抖动。用户授权下调以识别小一点的书。
# 2026-11-15 真机 A/B：当前《父与子》摊开页轮廓约 470k px，0.063 连续
# 139 帧不检出，0.055 则 139/139 检出；默认降到 0.055。灰垫/低内容页由
# 面积上限、宽高比与书页内容清晰度共同兜底，不能只靠抬高面积阈值。
BOOK_MIN_AREA_M2 = float(os.getenv("POINTATLAS_BOOK_MIN_AREA_M2", "0.055"))
# 书面积上限：名义摊开面积 0.126 m²，透视/书页弯曲最多放大到 1.4 倍。
# 再大就是灰色垫板（0.60 × 0.3375 = 0.2025 m²，1.6 倍）或整幅画面，不是书。
# 不加这条，梯度掩膜会把垫板的外框当成书选走（实测偏 92 mm）。
BOOK_MAX_AREA_M2 = BOOK_W * BOOK_H * 1.4
# 书的宽高比范围（摊开 42/30=1.40，合上 21/30=0.70）。⚠️待实测：透视会压缩比例
BOOK_ASPECT_MIN = 0.55
BOOK_ASPECT_MAX = 2.20
# 抓帧质量：拉普拉斯方差低于此值判为模糊帧丢弃。
# 实测低清相机（720p/1080p 软镜头）全幅 lapvar 仅 7~46、书页区域约 59，
# 旧默认 100 会把每一帧都判模糊 -> 永不更新页签名 -> 永不建档。20 为实测
# 安全下限（真实对焦帧 >=26，死帧/失焦 <10）；清晰相机可用环境变量调高。
BLUR_LAPVAR_MIN = float(os.getenv("POINTATLAS_BLUR_LAPVAR_MIN", "20"))
# 书页内容闸：几何上像矩形不代表是可读页面。真机灰垫矫正图
# gray_std=6.26 / edge=0，真实《父与子》为 39.98 / 0.0375。
# 两项同时满足才建档；设为 0 可分别关闭对应检查。
# 边缘密度只算页心 70%：实拍真页≈0.041，灰垫/投影 UI≈0.0005~0.0021，
# 0.006 既挡得住投影自激，又给插画稀疏的页面留足余量。
BOOK_CONTENT_STD_MIN = float(os.getenv("POINTATLAS_BOOK_CONTENT_STD_MIN", "12"))
BOOK_CONTENT_EDGE_MIN = float(os.getenv("POINTATLAS_BOOK_CONTENT_EDGE_MIN", "0.006"))
# 遮挡判定：只统计**书外**的皮肤面积——书外的暖色只可能是手，插画再红也在书页里。
# 实测「手从下缘伸入」为 0.019~0.020，「静置的暖色插画」为 0.000。
# 残留盲区：手完全落在书页内部时不判遮挡，靠翻页"稳定 500 ms"兜底（手走了会自愈）。
OCCLUSION_OUTSIDE_RATIO = 0.008
# 单帧检测失败时沿用上一帧四角的时长上限。相机 30 fps 下约 9 帧，
# 书在这段时间里不会移动，超时仍未检出才判"书不见了"。
T_QUAD_HOLD = 0.30
# 四角时域稳定（EMA + 离群保持）。静置绘本实测：逐帧四角位移 mean 25px、
# p95 87px、max 227px，书中心全程漂移 107×48px——单帧轮廓检测受相机自动
# 曝光/掩膜阈值抖动影响很大。warp 与指读命中（camera_to_page）都吃这份四角，
# 抖动会让"指住的字"在命中半径边缘忽进忽出、高亮圈乱跳。书静置或缓慢移动，
# 故对四角做 EMA 融合：α=0.25 时抖动降到 mean 3px/p95 11px（约 8×），仅 3% 帧
# 被判离群。离群帧（角位移 > OUTLIER_PX）先保持上一稳定值；连续 REACQUIRE 帧
# 都离群才认定书真被挪动、重新播种，避免永久锁死在旧位置。
# 单一回滚开关：POINTATLAS_QUAD_STAB_ALPHA=1.0 完全旁路（回到原始逐帧四角）。
QUAD_STAB_ALPHA = float(os.getenv("POINTATLAS_QUAD_STAB_ALPHA", "0.25"))
# 离群保持阈值（1080p 基准像素，按帧宽缩放）。<=0 关闭离群保持。
QUAD_STAB_OUTLIER_PX = float(os.getenv("POINTATLAS_QUAD_STAB_OUTLIER_PX", "90"))
# 连续离群多少帧后重新播种（书被真正挪动）。26Hz 下 8 帧≈0.3s。
QUAD_STAB_REACQUIRE = int(os.getenv("POINTATLAS_QUAD_STAB_REACQUIRE", "8"))
BOOK_GONE_DROP = 0.80         # 书面积骤减 80% 以上 -> 进入探索态
# 指物热区：**整页**。原先「只认幅面下缘 1/3」在物理上不成立——
# 手影位移 ≈ d·h/(H−h)，d 是离光轴的水平距离，是**径向**量，
# 与"上缘/下缘"无关：书中心 d≈0 偏移≈0，书角 d=258 mm 抬 20 mm 才偏 11 mm。
# 真正影响命中精度的是相机装在镜头侧面 5 cm 带来的指尖视差，同样径向。
# 所以改为全页可交互，并按 POINT_HEIGHT_MM 做视差补偿（见 calib.finger_to_mm）。
POINT_HIT_RADIUS_MM = 15.0    # 锚点命中测试半径（直径 30 mm = 5~7 岁下限）
# 缓存未命中时提交真实触点，由后端做局部 VLM；0 恢复旧行为（含单锚点全页兜底）。
TOUCH_LOCAL_VLM = os.getenv(
    "POINTATLAS_TOUCH_LOCAL_VLM", "1").strip().lower() not in ("0", "false", "off", "no")
# 停留窗口内指尖位移容差。8 mm 对"纹丝不动"够用，但 5~7 岁孩子指住时指尖
# 会晃 ±5 mm 以上，逐帧位移频繁超 8 mm 把计时清零→指不中。放宽到 12 mm 更宽容
# （命中半径仍 15 mm，精度损失很小）；离线轨迹扫参确认不引入误触发。
# 单一回滚开关：POINTATLAS_POINT_TOL_MM=8 回到旧的紧容差。
POINT_DWELL_TOL_MM = float(os.getenv("POINTATLAS_POINT_TOL_MM", "12.0"))
# 停留窗口内的累计路程上限。只看"离锚点多远"时，孩子指尖慢慢画圈，
# 位移始终小于 8 mm，计时照样攒满——这就是"划了很久也判成点击"的来源。
# 加一条"手一直在动"的判据：从锚点起累计走过 19 mm 就重来。
POINT_DWELL_PATH_MM = 19.0
# 指尖 EMA 平滑系数（0<α<=1）。ONNX 指尖逐帧抖动 ~1-3mm，15Hz 下累计路程
# 会在 ~0.4s 内撞满 19mm 上限，导致"手指停住也永远指不中"。先平滑再判停留。
# 单一回滚开关：POINTATLAS_POINT_SMOOTH_ALPHA=1.0 关闭平滑（回到原始逐帧判定）。
POINT_DWELL_SMOOTH_ALPHA = float(os.getenv("POINTATLAS_POINT_SMOOTH_ALPHA", "0.35"))
# 手检测漏帧宽限（秒）。ONNX 分数逐帧抖动，手指明明停着却偶尔检不出；
# 生产里手检测只在"书检出 且 ~10Hz"的帧跑，一旦那帧 hand=None 就 update(None)
# 清零停留，攒满的进度永远兑不成触发（实测门控下 3 次停住只触发 1 次）。
# 与相机单帧丢帧同理念：短暂漏检按 peek 推进、不清零，持续漏检才当真没手。
# 单一回滚开关：POINTATLAS_HAND_MISS_GRACE_S=0 关闭宽限（回到漏帧即清零）。
HAND_MISS_GRACE_S = float(os.getenv("POINTATLAS_HAND_MISS_GRACE_S", "0.35"))
# 指物时指尖离纸面的典型高度。用于把相机测到的指尖位置拉回纸面：
# 落点 = 光轴点 + (测量点 − 光轴点) × (1 − h/H)，H = CAM_HEIGHT_MM。
# 取 20 mm 是 5~12 岁儿童"食指自然伸出"的粗估；波动 ±10 mm 只带来约 ±5 mm 残差。
POINT_HEIGHT_MM = 20.0
CAM_HEIGHT_MM = THROW_DIST * 1000.0   # 480 mm，相机与镜头同高


# ---------- 角色活化（分角色配音 + 投影程序动画） ----------
# 三个开关默认**全关**：关掉时链路与加入本功能前逐字节一致，不改变任何
# 既有验收口径。彩排/演示时显式打开（写在启动命令或 .env，不写死默认值）。
# 必须与 .env.example 双落地——tests/test_env_example.py 只做"代码读了必须
# 登记"的单向校验，幽灵配置（登记了没人读）测不出来，故两端同步人工维护。
def _env_switch(name: str, default: str = "0") -> bool:
    """布尔开关：0/false/off/no/空 为关，其余为开。"""
    return os.getenv(name, default).strip().lower() not in (
        "0", "false", "off", "no", "")


CHARACTER_ALIVE = _env_switch("POINTATLAS_CHARACTER_ALIVE")
# 子开关依赖总开关：总开关关掉时，子开关即使写成 1 也不生效。
CHARACTER_ANIM = CHARACTER_ALIVE and _env_switch("POINTATLAS_CHARACTER_ANIM")
CHARACTER_VOICE = CHARACTER_ALIVE and _env_switch("POINTATLAS_CHARACTER_VOICE")
# 角色光效在书页上呼吸，可能顶过翻页签名阈值：开启时给翻页检测开吸收窗。
# 默认 1（安全）；真机确认不误判后可关掉以减少窗口抖动。
CHAR_ANIM_ABSORB = _env_switch("POINTATLAS_CHAR_ANIM_ABSORB", "1")
# 纯指物主动招呼（P0 增强项）：会新增一次 LLM 调用，默认关，由用户拍板开启。
CHARACTER_GREETING = CHARACTER_ALIVE and _env_switch(
    "POINTATLAS_CHARACTER_GREETING")
# 角色光效的静默上限（秒）：说话结束后最多再亮这么久就收光。
# 为什么必须有时限：光一直打在书页上会持续改变相机看到的页签名，
# 虽然有吸收窗兜底，但长亮会让翻页判定长期处于"被干扰"状态。
CHAR_ANIM_HOLD_S = float(os.getenv("POINTATLAS_CHAR_ANIM_HOLD_S", "8.0"))
# 讲述态也点亮页内角色（只呼吸/眨眼，不动口型）：零 LLM、零延迟，
# 但会把光长时间打在书页上，真机若出现假翻页可单独关掉这一项。
CHARACTER_STORY_GLOW = _env_switch("POINTATLAS_CHAR_STORY_GLOW", "1")

# ---------- 回答分段续播（首句先出声） ----------
# 后端把回答切成若干段合成，只同步合成首段就返回；本端先播首段，后段合成
# 好一个播一个。依据见 backend/config.py（实测首声可提前约 3.7 s）。
# 默认关：必须与后端 POINTATLAS_QA_SEGMENT_TTS 同时开才生效，回滚只需关一侧。
QA_SEG_PLAY = _env_switch("POINTATLAS_QA_SEG_PLAY")
# 等下一段的最长时间（秒）。超时就当本轮回答讲完了——后台任务可能已作废，
# 不能让孩子对着无声的书页干等。
T_SEG_WAIT = float(os.getenv("POINTATLAS_T_SEG_WAIT", "8.0"))

# ---------- 等待语（filler）：把静默换成有回应 ----------
# 实测问答要 1.5–3 s。这段静默里系统什么都不说，孩子的判定是"它坏了"
# （Ello 的实证：超过 1 秒孩子就认为坏了）。filler 在等待窗口里先说一句
# 极短的话，让"正在处理"可被听见——语音交互研究里这被明确称为
# "turn-taking 信号，不是延迟"。
# 用独立短声道播放，不会打断/抢占随后到达的回答。
QA_FILLER = _env_switch("POINTATLAS_QA_FILLER", "1")
QA_FILLER_DELAY_MS = int(os.getenv("POINTATLAS_QA_FILLER_DELAY_MS", "450"))

# ---------- 打断（barge-in）：孩子开口就停下来听 ----------
# 常开 VAD 模式下，播放期间检测到的语音**原实现整句丢弃**（怕自打断）。
# 后果是孩子说"等一下"完全没反应。开启后：够长的一句（≥BARGE_IN_MIN_S）
# 在回声保护窗之外开口，就暂停播放并把它当新一轮；"嗯/啊"这类短反馈仍丢弃
# （backchannel 不该打断）。
# 默认关：真机回声环境未验证，误触发会不停打断自己。现场确认后再开。
BARGE_IN = _env_switch("POINTATLAS_BARGE_IN", "0")
BARGE_IN_MIN_S = float(os.getenv("POINTATLAS_BARGE_IN_MIN_S", "0.6"))

# ---------- 指读高亮：讲到哪一行，光就落在哪一行 ----------
# 投影"只能加光"的限制反过来成了优势：光能落在纸面任何位置，而平板/点读笔
# 必须先遮住纸。孩子听声音时不用在整页画面里找位置。
# 依赖页档案的 text_spans（OCR 行框）；没有坐标的页自动不启用。
READ_ALONG = _env_switch("POINTATLAS_READ_ALONG", "1")
# 行内亮度上限（0-255 的加光量）。太高会洗白正文，取一个"看得见但不刺眼"的值。
READ_ALONG_ALPHA = int(os.getenv("POINTATLAS_READ_ALONG_ALPHA", "26"))

# ---------- 触控精度（2026-11-14 下午班次，三条独立回滚） ----------
# 1) One Euro 指尖滤波：EMA 是固定权衡（平滑强则拖尾、弱则抖），One Euro 按速度
#    自适应——指住不动时强平滑压抖动，快速移动时低延迟跟上。作用于"报告给
#    命中判定/进度环"的指尖，不改 DwellTracker 内部判据。
#    min_cutoff 越低越平滑；beta 越高快速移动越灵。
#    单一回滚开关：POINTATLAS_TIP_FILTER=0 回到未滤波的原始指尖。
TIP_FILTER = os.getenv(
    "POINTATLAS_TIP_FILTER", "1").strip().lower() not in ("0", "false", "off", "no")
# 默认值经离线扫参（σ=3px 白噪声 @30Hz）：噪声残留 38%、300px 阶跃 1 帧跟上 90%。
# beta 单位是 px/(px/s)：像素坐标下取值远小于经典文献的归一化坐标值。
TIP_FILTER_MIN_CUTOFF_HZ = float(os.getenv("POINTATLAS_TIP_MIN_CUTOFF", "0.8"))
TIP_FILTER_BETA = float(os.getenv("POINTATLAS_TIP_BETA", "0.02"))
TIP_FILTER_DCUTOFF_HZ = 1.0     # 导数截止频率，常规取 1.0 即可
# 2) 停留窗口中位数投票：触发时的触点不再用"当帧瞬时指尖"（抖动 ±几 mm 全吃），
#    改取停留窗口内全部样本的逐轴中位数（~10+ 样本，离群帧自动被丢）。
#    单一回滚开关：POINTATLAS_POINT_MEDIAN=0 回到当帧瞬时值。
POINT_DWELL_MEDIAN = os.getenv(
    "POINTATLAS_POINT_MEDIAN", "1").strip().lower() not in ("0", "false", "off", "no")
# 3) 检测 ROI 跟踪：上一帧手 bbox 扩边作为本帧 ONNX 输入区域，替代"肤色轮廓 ROI /
#    下方大区域兜底"。crop 越小，224×224 输入的有效分辨率越高，关键点越稳。
#    跟踪失败（连续 HAND_TRACK_MAX_MISS 次检不出）自动回退原有 ROI 逻辑。
#    单一回滚开关：POINTATLAS_HAND_TRACK_ROI=0 关闭跟踪。
HAND_TRACK_ROI = os.getenv(
    "POINTATLAS_HAND_TRACK_ROI", "1").strip().lower() not in ("0", "false", "off", "no")
HAND_TRACK_PAD_RATIO = 0.45     # 跟踪 ROI 在 bbox 基础上各向扩 45%（手会动）
HAND_TRACK_MAX_MISS = 2         # 连续 2 帧跟踪 ROI 检不出就丢轨，回全局检测

# ---------- 过渡态（系统没在正常推进时，孩子必须看得见） ----------
T_STALL_HINT = 800        # 异步请求超过 0.8 s 才出"在处理"光效（<0.8 s 不打扰）
T_OCCLUDE_HINT = 300      # 遮挡持续 0.3 s 才出"看不见"光效，避免手一晃就闪
T_FAIL_HINT = 1500        # "失败"光效保留 1.5 s 后自然熄灭

# 翻页阈值：None = 自适应（默认）；给数值 = 固定阈值（L0 对照实测用）。
# 状态机不依赖此常量——它接收上游给出的 page_changed 布尔信号。
# 也可用环境变量 POINTATLAS_PAGE_DIFF_THRESHOLD 临时覆盖，不必改代码。
def _env_float(name: str, default=None):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        print(f"[config] {name}={raw!r} 不是数字，忽略")
        return default


PAGE_DIFF_THRESHOLD = _env_float("POINTATLAS_PAGE_DIFF_THRESHOLD")

# 页内容 dHash 至少差这么多位才算“真的换了页”。自动曝光、投影光效、手在
# 页边挪动只会让帧差短暂越阈值，但页图哈希几乎不变（现场误报 5 bit）。
# 真翻页通常 ≥10 bit；设 0 可回滚这条护栏。
PAGE_HASH_MIN_DIFF = int(_env_float("POINTATLAS_PAGE_HASH_MIN_DIFF", 6) or 0)

# 翻页决策的 ORB 内容复核：diff/dHash 只是预筛，真判「换没换页」看内容结构。
# 2026-11-15 真人闭环实证：同一物理页在自动曝光/失焦/手影/微位移下，ORB
# 单应性内点仍有 286-495 个，不同页只有 0-14 个——dHash 则完全重叠
# （同页 5-16 bit vs 异页 10-22 bit），单靠哈希挡不住光影漂移。
# 复核只在「连续 500ms 超阈值、即将判翻页」的决策点跑一次，代价可忽略。
# 判同页则否决翻页并刷新基准（吸收当前光照），设 0 回滚为旧判定。
PAGE_FEATURE_GUARD = _env_float("POINTATLAS_PAGE_FEATURE_GUARD", 1)
# ORB 单应性内点 ≥ 该值判「同一物理页」。
PAGE_FEATURE_MIN_INLIERS = int(_env_float("POINTATLAS_PAGE_FEATURE_MIN_INLIERS", 40) or 40)

# 自适应翻页判定：滑动窗口里同时存在"同页噪声"和"翻页跳变"两簇时，
# 用 Otsu 把两簇分开；单峰分布（一直同页 / 一直在缓慢变化）不判翻页。
# 阈值仍要连续 T_PAGE_STABLE 满足才触发，双保险压住"手入画"这类瞬时跳变。
PAGE_DIFF_ADAPTIVE = True
PAGE_DIFF_WINDOW = 240        # 滑动窗口帧数（30 fps 约 8 s）
PAGE_DIFF_FLOOR = 0.012       # 阈值的绝对下限：低于它就是投影闪烁/自动曝光噪声
PAGE_DIFF_MIN_HI = 6          # 高方差簇至少这么多帧，才算真的发生过翻页
PAGE_DIFF_MAX_HI_RATIO = 0.35  # 高簇占比上限：翻页是短暂事件，不该占满窗口
PAGE_DIFF_BIMODAL = 0.72      # 类间方差 / 总方差 的下限，单峰分布过不了这一关
# 投影变化吸收窗：实测投影到相机可延迟约 0.7 s，再留曝光稳定余量。
# 2026-11-13 三轮真机 A/B（见 AGENTS.md §11）：1.0 s 时卡片光恰在窗口结束后
# 0.04 s 才进入相机帧差，基准停在"无卡片"画面，diff 长期高于阈值，开卡
# 5.739 s 后误报翻页；2.0 s 连续两轮（三种卡片排版）把所有高帧差脉冲
# 都覆盖在吸收窗内，changed=0，卡片保持 6 s 后正常收卡。故默认调到 2.0。
# 这是参数级缓解，不是根因修复：窗口内 _remember() 逐帧刷新基准，恰在窗口
# 内发生的真实翻页会被吞，必须由真人翻页复测（needs-device）。
# 回滚：POINTATLAS_PAGE_ABSORB_S=1；长期方案见 AGENTS.md §5 第五步投影感知。
# 不要靠提高 PAGE_DIFF_FLOOR 掩盖自身投影。
PAGE_ABSORB_S = _env_float("POINTATLAS_PAGE_ABSORB_S", 2.0)
if PAGE_ABSORB_S is None or PAGE_ABSORB_S < 0:
    PAGE_ABSORB_S = 2.0
# 分层吸收（2026-11-13 下午完整仿真 23/27 回归后引入）：
# 只有"识字卡开/收"这类整屏大幅加光才需要 2.0 s（真机 A/B 的晚脉冲到 +1.9 s）。
# 提示文字、淡出、状态切换等小幅投影变化一律用短窗口，否则答问结束后
# 1.5 s 的正常翻页会落在 2 s 窗口里被逐帧 _remember() 吞掉（sim_camera full
# 的"翻页→S2 重新建档"确定性复现）。短窗口也避免同状态 transition 每帧续期。
PAGE_ABSORB_LIGHT_S = _env_float("POINTATLAS_PAGE_ABSORB_LIGHT_S", 0.7)
if PAGE_ABSORB_LIGHT_S is None or PAGE_ABSORB_LIGHT_S < 0:
    PAGE_ABSORB_LIGHT_S = 0.7
# 淡出专用时长；None = 沿用上面的短窗口。保留独立开关便于真机 A/B。
PROJ_FADE_ABSORB_S = _env_float("POINTATLAS_FADE_ABSORB_S", None)

# ---------- 标定 ----------
CALIB_FILE = "calib.json"
CALIB_INSET = 0.10            # 四个白点投在输出画面四角内缩 10% 处
REPROJ_TOL_MM = 2.0           # 重投影残差上限；超出则检查遮挡、光照、标记是否被移动
HALO_POS_TOL_MM = 10.0        # 光圈定位误差上限
WARP_GRID = 4                 # 书页弯曲补偿 4×4 网格形变

# 现场一键标定（K 键）：投图案 → 倒计时抓帧 → 自动标定 → 显示残差 → 择优保存
CALIB_COUNTDOWN_S = 3.0       # 图案停留时间，留出手移出光路/相机自动曝光收敛
CALIB_RESULT_S = 2.5          # 残差结果的停留时间
CALIB_RETRY = 2               # 棋盘格失败重试次数，仍失败回落四点白点
CALIB_CAPTURE_TRIES = 12      # 相机断流时最多再抓几帧

# 运行时漂移监控：定时投四个白点反查残差，超限暂停指物并提示重标
CALIB_DRIFT_PERIOD_S = 600.0  # 每 10 min 自检一次
CALIB_DRIFT_HOLD_S = 0.10     # 白点先投 0.1 s 再抓帧，避开显示缓冲/曝光延迟
CALIB_DRIFT_TRIES = 6         # 抓帧/找点失败时最多重试几帧
CALIB_DOT_WIN_PX = 90         # 在预期位置附近开窗找白点的窗口边长
CALIB_DOT_R_PX = 26           # 投影白点半径（相机里要足够亮、足够大）

# ---------- 自动标定图案（主：投影棋盘格；备选：ArUco 四标记） ----------
# 棋盘格的内角点阵在镜像/旋转下自对称：把角点对应关系整体翻转，单应照样能把
# 点阵映到点阵，残差仍≈0，所以"哪个角是左上"无法靠拟合判断，只能靠吊装先验
# （相机画面里 x+y 最小的角 = 棋盘左上，见 calib_auto._pick_checker_order）。
# 这也是 ArUco 值得留作备选的原因：标记带 id，方向天然无歧义。
CHECKER_SQUARES = (8, 6)      # 方格数（列×行），内角点 7×5 = 35 个
CHECKER_SQ_PX = 120           # 单格边长；8×120=960 px < 1920，画布中置后仍有余量
ARUCO_DICT = "DICT_4X4_50"    # 4 cm 孔径下 4×4 字典足够；不用装 opencv-contrib
ARUCO_IDS = (0, 1, 2, 3)      # 左上 / 右上 / 右下 / 左下
ARUCO_MARKER_PX = 160         # 标记边长（画布像素）
ARUCO_INSET = 0.10            # 标记中心所在四角的内缩比例
ARUCO_MIN_MARKERS = 2         # 少于 2 个标记（8 点）不够解单应，回落手动四点

# ---------- 内容规范（81 dpi 下） ----------
MIN_LINE_PX = 6           # 最小线宽 1.9 mm
REC_LINE_PX = 8           # 推荐线宽 2.5 mm
MIN_GLYPH_PX = 24         # 最小图形单元 7.5 mm
MIN_CHAR_H_PX = 96        # 角色最小高度 30 mm
SUPERSAMPLE = 2           # 2× 超采样下采样
EDGE_SOFTEN_PX = 2        # 边缘柔化

# ---------- 文字字号层级（画布 px，3.2 px/mm） ----------
# 5~12 岁儿童在 0.5~1 m 外看投影，字号按"信息对孩子的重要度"分级：
#   TITLE  识字卡标题等学习关键时刻（64px ≈ 20 mm 字高）
#   HINT   语音提示/分支旁白等主要交互反馈（40px ≈ 12.5 mm）——孩子必须看清
#   BODY   用法引导/说明性文字（30px ≈ 9.4 mm）
#   SMALL  面向成人的辅助信息（debug/角标/标定告警，24px = MIN_GLYPH_PX 下限）
# 单一回滚：POINTATLAS_FONT_V2=0 全部回到旧值 34/26/26/26。
_FONT_V2 = os.getenv("POINTATLAS_FONT_V2", "1").strip().lower() not in (
    "0", "false", "off", "no")
FONT_SIZE_TITLE = int(os.getenv("POINTATLAS_FONT_TITLE", "64" if _FONT_V2 else "34"))
FONT_SIZE_HINT = int(os.getenv("POINTATLAS_FONT_HINT", "40" if _FONT_V2 else "26"))
FONT_SIZE_BODY = int(os.getenv("POINTATLAS_FONT_BODY", "30" if _FONT_V2 else "26"))
FONT_SIZE_SMALL = int(os.getenv("POINTATLAS_FONT_SMALL", "24" if _FONT_V2 else "26"))

# ---------- 视觉层动画（开机/待机/加载，POINTATLAS_UI_ANIM=0 整体回滚） ----------
UI_ANIM = os.getenv("POINTATLAS_UI_ANIM", "1").strip().lower() not in (
    "0", "false", "no", "off")
UI_BOOT_S = float(os.getenv("POINTATLAS_UI_BOOT_S", "2.4"))
# 开机询问是否进入 Max 试用模式（云端 dpsk 页理解 + 1 条 ≤5 s wan2.6 场景视频）。
# 回答方式：手指停在屏幕按钮 / 说“要/不要” / 键盘 Y/N；超时按“跳过”，
# 绝不挡住正常阅读。POINTATLAS_MAX_TRIAL_ASK=0 可整体关掉这个询问。
MAX_TRIAL_ASK = os.getenv("POINTATLAS_MAX_TRIAL_ASK", "1").strip().lower() not in (
    "0", "false", "no", "off")
MAX_TRIAL_ASK_S = float(os.getenv("POINTATLAS_MAX_TRIAL_ASK_S", "20"))
# 问句要短：这句 TTS 播放期间麦克风会听到自己，句子越长误触发窗口越大。
VOICE_MAX_ASK = "要进入 Max 试用模式吗？想进入就说“要”，不想就说“不要”"
VOICE_MAX_ACK = "Max 试用模式开启啦，我们一起读吧"
MAX_GATE_MIN_SPEECH_S = float(
    os.getenv("POINTATLAS_MAX_GATE_MIN_SPEECH_S", "0.2"))
# 首次开机自动进入投影端交互教程；force=每次开机都进；off=关闭；按 T 可随时重学
TUTORIAL_MODE = os.getenv("POINTATLAS_TUTORIAL", "auto").strip().lower()
# 投影端手指偏移校准：force=每次开机都跑（默认）；auto=没有校准文件时跑一次；
# off=关闭。按 F 可随时重跑。校准结果写 data/finger_calib.json，不改 calib.json。
FINGER_CALIB_MODE = os.getenv("POINTATLAS_FINGER_CALIB", "force").strip().lower()

# ---------- 粒子光效（温暖陪伴视觉，无游戏机制） ----------
# 只在非阅读态发射：S0 摆放汇聚 / S4A 指读引导离子 / S6/S7 环境漂浮。
# S3/S4/S5 阅读态不发射，不打扰已经开始的阅读。
# 单一回滚开关：POINTATLAS_PARTICLES=0 完全旁路（回到无粒子画面）。
PARTICLES_ENABLED = os.getenv("POINTATLAS_PARTICLES", "1").strip().lower() not in ("0", "false", "no", "off")
PARTICLE_MAX = int(os.getenv("POINTATLAS_PARTICLE_MAX", "140"))  # 同屏粒子上界，帧预算护栏

# ---------- 背景乐（温暖陪伴听觉，低资源，阅读态不打扰） ----------
# 程序化生成的五声音阶轻垫乐，无缝循环、零外部素材、零版权风险；一次性合成
# 落盘后由独立 pygame 声道循环播放，绝不占用故事/回答的 mixer.music 通道
# （主循环靠 music.get_busy() 判"讲完没"，挤占会误判故事提前结束）。
# 只在非阅读氛围态（S0 摆放/S1 加载/S6/S7 探索）播放；进入阅读/讲述/答问/
# 识字即停，TTS 出声或家长静音时也停。合成峰值 0.12 × 音量 0.22 ≈ 0.026 RMS，
# 远低于麦克风本底（≈0.09 RMS）与 VAD 阈值（本底×3），不会触发常开 VAD，
# 始终保留"一直捕捉"。CPU 开销可忽略（播放走 pygame 混音，无逐帧合成）。
# 单一回滚开关：POINTATLAS_MUSIC=0 完全旁路，回到无背景乐（默认开）。
MUSIC_ENABLED = os.getenv("POINTATLAS_MUSIC", "1").strip().lower() not in ("0", "false", "no", "off")
MUSIC_VOLUME = float(os.getenv("POINTATLAS_MUSIC_VOLUME", "0.22"))  # 相对播放总闸
MUSIC_LOOP_S = float(os.getenv("POINTATLAS_MUSIC_LOOP_S", "16.0"))  # 无缝循环时长（秒）

# ---------- 交互音效（Kenney UI Audio，CC0） ----------
# TTS 出声时按 SFX_DUCK 压低音量，绝不抢故事/回答；POINTATLAS_SFX=0 整体回滚。
SFX_ENABLED = os.getenv("POINTATLAS_SFX", "1").strip().lower() not in (
    "0", "false", "no", "off")
SFX_VOLUME = float(os.getenv("POINTATLAS_SFX_VOLUME", "0.45"))
SFX_DUCK = float(os.getenv("POINTATLAS_SFX_DUCK", "0.35"))

# ---------- 页档案与模型 ----------
PAGE_CACHE_N = 5          # 保留最近 5 页档案，支持翻回去恢复上下文
PAGE_CACHE_BOOKS = 2      # 同时容纳 2 本书的页档案（换书不互相挤掉最近页）
VLM_TIMEOUT_S = 5.0       # VLM 超 5 s 无返回 -> 先讲预设文案，档案到达后不重讲
LLM_FIRST_TOKEN_S = 1.5   # 语音首响应上限
MODELS_DIR = str(ASSET_ROOT / "models")  # 手部 21 关键点 ONNX 模型目录 [README §2]

# ---------- 时延预算（ms） ----------
# 相机曝光+读出 33 / USB 传输 10 / 页配准 30 / 指尖检测 25 / 渲染合成 16 / 光机显示 16-33
BUDGET_RENDER_MS = 16       # 渲染合成预算，超出需优化 glow 的 blit 次数
BUDGET_POINT_LOOP_MS = 130  # 指物高亮闭环，不含 800 ms 刻意停留

# ---------- 落地鲁棒性（现场设备状态变化） ----------
CAM_DEAD_CHECK_STRIDE = 3   # 每 3 帧抽一次帧差，摊薄全幅灰度+absdiff 的开销
CAM_DEAD_FRAME_N = 6        # 连续 6 次抽样画面不变 -> 判运行期死帧，交主循环重连
CAM_DEAD_DIFF = 0.25        # 全幅灰度平均绝对差下限：冻结帧=0，真实静止场景噪声底≈0.4~2（缩略图会把噪声平均到 0.1 以下，故必须全幅）
ASR_TIMEOUT_S = 8.0         # 按键说话松手后 ASR 超时，别共用 120 s 页面超时
# 时间戳必须用 time.perf_counter() 实测，不得假设固定 33.3 ms：
# 相机有 1.5% 的帧会晚到 15 ms

# ---------- 手部 / 音频（L0 待实测项已标 ⚠️） ----------
# 手部 21 关键点 ONNX 模型（OpenCV DNN 加载；不要装 mediapipe，见 README §4.4）
HAND_MODEL = "hand_landmark.onnx"
HAND_INPUT_SIZE = 224          # 模型输入边长，需与导出的 ONNX 一致
HAND_MIN_AREA_RATIO = 0.005    # ⚠️待实测：皮肤区域小于画面 0.5% 视为无手
HAND_POINT_MARGIN_PX = 12      # 指尖点从轮廓顶点向内收，避免取到噪点
HAND_ONNX_MIN_SCORE = 0.6      # 无肤色 ROI 时，ONNX 置信度低于此值不采信

# ---------- 摄像头多帧清晰度（2026-11-15 六修） ----------
# off = 旧行为（只用当帧）；select = 书页稳定后从最近 5 帧挑最清晰；
# median = 对齐后中值融合（去噪更强，但运动/反光可能糊字，默认不推荐）。
CAPTURE_FUSION = os.getenv("POINTATLAS_CAPTURE_FUSION", "smart").strip().lower()
CAPTURE_RECENT_N = int(os.getenv("POINTATLAS_CAPTURE_RECENT_N", "5"))

# ---------- 手指检测后端（2026-11-15 五修） ----------
# auto = 有 MediaPipe 权重就用 MediaPipe，失败自动回退现有 ONNX/肤色；
# mediapipe = 强制 MediaPipe（失败回退）；onnx = 保持旧链路。
HAND_BACKEND = os.getenv("POINTATLAS_HAND_BACKEND", "auto").strip().lower()
HAND_MP_MODEL = os.getenv(
    "POINTATLAS_HAND_MP_MODEL",
    str(ASSET_ROOT / "models" / "hand" / "hand_landmarker.task"))
HAND_MP_MAX_HANDS = int(os.getenv("POINTATLAS_HAND_MP_MAX_HANDS", "2"))
HAND_MP_MIN_HAND_CONF = float(os.getenv("POINTATLAS_HAND_MP_MIN_HAND_CONF", "0.5"))
HAND_MP_MIN_PRESENCE = float(os.getenv("POINTATLAS_HAND_MP_MIN_PRESENCE", "0.5"))
HAND_MP_MIN_TRACKING = float(os.getenv("POINTATLAS_HAND_MP_MIN_TRACKING", "0.5"))

# ---------- 点击确认：停留 + 捏合/轻点混合 ----------
# hybrid（默认）= 捏合立即触发 + 1.2s 停留兜底；dwell = 只停留（旧行为）；
# pinch = 只捏合，不等待停留。
POINT_CONFIRM = os.getenv("POINTATLAS_POINT_CONFIRM", "hybrid").strip().lower()
# 拇指-食指距离 / 掌心尺度：小于 ON 视为捏合，大于 OFF 视为松开（滞回）。
PINCH_ON_RATIO = float(os.getenv("POINTATLAS_PINCH_ON_RATIO", "0.30"))
PINCH_OFF_RATIO = float(os.getenv("POINTATLAS_PINCH_OFF_RATIO", "0.48"))
PINCH_HOLD_FRAMES = int(os.getenv("POINTATLAS_PINCH_HOLD_FRAMES", "2"))
PINCH_COOLDOWN_S = float(os.getenv("POINTATLAS_PINCH_COOLDOWN_S", "0.45"))
# 快速捏合-松开（<= 该秒数）额外标成 tap，便于控制台/日志区分。
PINCH_TAP_MAX_S = float(os.getenv("POINTATLAS_PINCH_TAP_MAX_S", "0.35"))

# 肤色分割（HSV，OpenCV 口径 H∈[0,179]）。⚠️待实测：不同肤色/灯光需重标
SKIN_HSV_LOWER = (0, 35, 60)
SKIN_HSV_UPPER = (25, 255, 255)
SKIN_HSV_LOWER2 = (160, 35, 60)   # 红色在 HSV 里跨 0 点，需要第二段
SKIN_HSV_UPPER2 = (179, 255, 255)

# 音频输入：录音默认 16 kHz 单声道，读文件一律 soundfile。
# 部分 USB 麦克风只支持 44.1/48 kHz，按 16k 打开会返回静音（实测本机 USB 麦克风）；
# 此时设 POINTATLAS_AUDIO_SR=44100 按设备原生采样率采集，后端 ASR 会自动重采样回 16k。
AUDIO_SR = int(os.getenv("POINTATLAS_AUDIO_SR", "16000"))   # 录音采样率
# 混音器采样率：TTS wav 实测 22050Hz（data/output/say_*.wav），与 24000 不一致，
# pygame/SDL 自动重采样，实测 3.82s 文件播 3.88s、无变调（2026-11-15 HW-02 排查）；
# 背景乐 24000Hz 原生。两侧各有一路要重采样，保持现状即可，勿据此改动。
PLAYBACK_SR = 24000
AUDIO_CHANNELS = 1
VAD_RMS_FACTOR = 3.0           # ⚠️待实测：语音 RMS 超过本底噪声的倍数
VAD_CALIBRATE_S = 0.5          # 开机后用于估计本底噪声的静音段

# 采集链路谱门降噪（实测本底为平稳嗡声+宽频噪声，RMS≈0.09 淹没人声）。
# 谱减对平稳噪声最有效；零新依赖（numpy FFT）、CPU、流式 overlap-add。
# 单一回滚开关：POINTATLAS_VOICE_DENOISE=0 完全旁路，回到原始采集。
VOICE_DENOISE = os.getenv("POINTATLAS_VOICE_DENOISE", "1").strip().lower() not in ("0", "false", "no", "off")
DENOISE_SUBTRACT = float(os.getenv("POINTATLAS_DENOISE_SUBTRACT", "1.5"))  # 谱减强度 α
DENOISE_FLOOR = float(os.getenv("POINTATLAS_DENOISE_FLOOR", "0.15"))       # 增益下限，防音乐噪声
DENOISE_NOISE_WIN_S = float(os.getenv("POINTATLAS_DENOISE_NOISE_WIN_S", "1.0"))  # 最小统计噪声窗

# ---------- 语音识别：唤醒词 / 常开 VAD ----------
# 三种输入模式：
#   ptt    —— 空格键按住说话（默认，最省心）
#   wake   —— 常开麦克风，先听到唤醒词才开始响应
#   always —— 常开麦克风，听到话就分类（指令走规则，提问走 VLM）
VOICE_WAKE_WORDS = ("小灯", "小伴", "小书灯")
VOICE_WAKE_AWAKE_S = 6.0       # 唤醒后 6 s 内可直接说指令，不必重复唤醒词
VOICE_ASR_COOLDOWN_S = 0.25    # 同一句识别完成后至少隔这么久再收下一句
VOICE_ECHO_GUARD_S = 0.3       # TTS 停下后 0.3 s 内才开口的句子按扬声器余音丢弃
VOICE_UNCLEAR_TEXT = "我没听清，再说一次好吗？"
VOICE_AMBIGUOUS_TEXT = "你是想翻页，还是想问我问题？"
# 连续"没听清"的递进引导（BBC 儿童语音原则：不让孩子卡在错误循环里，
# 每次失败都要给出更具体的下一步，最终提供语音之外的替代路径）。
# 池第 0 条 == 旧固定文案；POINTATLAS_VOICE_RETRY=0 回到"永远只说第 0 条"。
VOICE_RETRY_ESCALATE = os.getenv(
    "POINTATLAS_VOICE_RETRY", "1").strip().lower() not in ("0", "false", "off", "no")
VOICE_UNCLEAR_POOL = (
    VOICE_UNCLEAR_TEXT,
    "还是没听清哦，慢慢说，一个字一个字说",
    "我们换个玩法：用手指点一点书上的画，或者说“下一页”",
)
# 讲故事不再默认开始：先问一次，孩子同意才讲
VOICE_STORY_OFFER = "要我讲这一页吗？想听就说“讲吧”"
VOICE_PAGE_READY = "新一页准备好了。想听故事就说“讲吧”，想认识图案就用手指点一点"
VOICE_PAGE_READY_SILENT = "新一页准备好了，想认识图案就用手指点一点"
VOICE_STORY_DECLINED = "好，那你自己看，想知道什么就问我"
VOICE_STORY_ACCEPTED = "好呀，我们开始"
# 书推走后先问，不默认进入想象模式
VOICE_EXPLORE_OFFER = "书放好啦，想去想象的世界看看吗？想的话就说“想”"
VOICE_EXPLORE_DECLINED = "好，把书放回来我们就继续"
VOICE_EXPLORE_TIMEOUT = "想玩的时候，把书轻轻推远一点就好"
VOICE_PARENT_PREFIXES = ("家长", "管理员")
# 点字朗读的拼读方式：letters = "zh，u，ang，zhuang"；hanzi = "知，乌，昂，zhuang"
PINYIN_SPELL_MODE = os.getenv("PINYIN_SPELL_MODE", "hanzi").strip().lower()
VOICE_PARENT_UNCLEAR = "家长指令我没听清，请说“家长暂停/继续/重标定/退出”"
PARENT_CONFIRM_S = 8.0         # 危险家长指令的二次确认窗口
PARENT_CONFIRM_TEXT = "这条家长指令要确认，请再说一次"

# 语音调节：孩子说"慢一点/快一点/大声一点/小声一点"。
# 语速在能力层 TTS 合成时生效（sherpa speed：越大越快），有界防止过快/过慢；
# 音量是投影端播放总闸，立即作用于正在播的声音。下限不为 0：全静音是家长指令。
VOICE_SPEED_MIN = float(os.getenv("VOICE_SPEED_MIN", "0.6"))
VOICE_SPEED_MAX = float(os.getenv("VOICE_SPEED_MAX", "1.6"))
VOICE_SPEED_STEP = 0.2
VOICE_VOL_MIN = 0.2
VOICE_VOL_MAX = 1.0
VOICE_VOL_STEP = 0.2
VOICE_SLOWER_TEXT = "好，我说慢一点"
VOICE_FASTER_TEXT = "好，我说快一点"
VOICE_LOUDER_TEXT = "好，大声一点"
VOICE_QUIETER_TEXT = "好，小声一点"

# 常开 VAD 切句：纯能量口径，先快筛，真正的断句仍由能力层 FSMN-VAD 完成
ALWAYS_ON_FRAME_MS = 30        # 每帧长度
ALWAYS_ON_PREROLL_S = 0.30     # 判到开口后向前多留一点，别吃掉第一个字
ALWAYS_ON_MIN_SPEECH_S = 0.20  # 短于这个时长当咳嗽/碰撞丢掉；儿童“要/嗯”约 0.2 s
# 收句静音 700→900 ms：儿童组织语言时会在句中停顿（文献：学龄前儿童常出现
# 非自然断句，端点检测等待过短会把一句话切成两句）。代价是响应慢 0.2 s，
# 换取"话没说完不被切"。POINTATLAS_ALWAYS_ON_SILENCE_MS 可调/回滚。
ALWAYS_ON_SILENCE_MS = int(os.getenv("POINTATLAS_ALWAYS_ON_SILENCE_MS", "900"))
ALWAYS_ON_MAX_UTTERANCE_S = 12.0   # 单句上限，防止一直说导致延迟无限增长
ALWAYS_ON_QUEUE_MAX = 4        # 待识别队列上限，积压时丢最旧的

# ---------- 投影端语音反馈 ----------
VOICE_HINT_MS = 4000           # 文字提示停留时长
VOICE_ONBOARD_S = 20.0         # 开机后 20 s 内显示一次语音用法引导
# 两段淡出：期间 alpha 逐帧变化，等于每帧都在改变书页上的光。渲染与
# PageTracker 吸收必须用同一组常量，否则淡出末段会漏吸收（假 page.changed）。
VOICE_HINT_FADE_S = 0.6
VOICE_ONBOARD_FADE_S = 3.0

# ---------- 语音引导 V2：提示语轮换池 ----------
# 每类提示备多种说法，轮换不连续重复（见 state.PromptRotator）。
# 每池第 0 条 == 旧固定文案：GUIDE_V2=0 或首次取用时与旧行为完全一致。
# 全部面向 5-12 岁、口语化、无品牌/无危险动作，过 content_safety 同口径。
VOICE_WELCOME = "你好呀，我是你的绘本朗读伙伴！把书放到桌上，我们就开始一起读"
VOICE_ONBOARD = "把书放好，我们一起读！用手指点一点画面里的东西，我会告诉你它是谁"
PROMPT_POOLS = {
    # 第一次页就绪：把三种玩法一次说清，其中“想象世界”只教这一次。
    # 之后孩子想进想象，直接说“去想象的世界”；系统不再周期性劝。
    # 2026-11-18：按用户拍板缩短成两句，第一次不再一口气说四种玩法。
    "page_ready_explore": [
        "这一页可以读啦。想听故事说“讲吧”；想认识图案就点一点。"
        "想去想象的世界，说“去想象的世界”。",
        "说“讲吧”听故事，点一点认图案；想去想象的世界，"
        "就说“去想象的世界”。",
    ],
    "page_ready": [
        VOICE_PAGE_READY,
        "这一页可以读啦。说“讲吧”听故事，或者用手指点一点想认识的图案",
    ],
    "page_ready_silent": [
        VOICE_PAGE_READY_SILENT,
        "这一页可以读啦，用手指点一点你想认识的图案",
    ],
    "story_offer": [
        VOICE_STORY_OFFER,
        "这一页藏着一个小故事，想听我讲讲吗？说“讲吧”就行",
        "要不要我把这一页讲给你听？想听就说“讲吧”",
    ],
    "explore_offer": [
        VOICE_EXPLORE_OFFER,
        "书先休息啦，要不要去想象的世界玩一会儿？想去就说“想”",
        "把书放一边，我们去想象里冒险好吗？想去就说“想”",
    ],
    "explore_timeout": [
        VOICE_EXPLORE_TIMEOUT,
        "没关系，想玩的时候把书轻轻推远就好",
        "我先陪你看看书，想想象了再把书推远一点",
    ],
    "idle": [
        "你想知道什么？",
        "这一页里，你最好奇的是什么呀？",
        "用手指点一点，或者问我一个问题吧",
        "我在这儿陪着你呢",
    ],
    "point_miss": [
        "点一点画面里的东西，我会告诉你它是谁",
        "试试点一点那个小角色，它在等你呢",
        "用手指点一点你想认识的地方",
        "用手指点一点，或者问我一个问题吧",
    ],
    "onboard": [
        VOICE_ONBOARD,
        "书放好啦！想听故事就说“讲吧”，想认识什么就用手指点一点",
    ],
    "welcome": [
        VOICE_WELCOME,
        "你好！把书放好，我会陪你读故事、认字，还能回答你的问题",
        VOICE_ONBOARD,
    ],
    "greet": [
        "你好呀，我们一起看书吧",
        "嘿嘿，我在呢！今天想读哪一本呀？",
        "我在呢，想听哪一页？",
    ],
    "praise": [
        "谢谢你陪我一起读书，真开心！",
        "你也很棒呀！我们继续看看书里有什么好玩的",
        "嘿嘿，被你夸得有点不好意思啦，我们一起继续读吧",
    ],
    "eye_rest": [
        EYE_REST_TEXT,
        "看看窗外最远的地方，慢慢数到二十",
        "眨眨眼睛，让眼睛歇一歇",
        "抬起头看看远处，眼睛会舒服很多哦",
    ],
    "eye_exercise": [
        "我们一起给眼睛做做操吧：先轻轻眨眨眼，再看看远处，最后闭眼休息一小会儿。好啦，眼睛舒服多了",
        "来，眼睛休息一下：闭眼数到五，睁开看看最远的地方，再转转小眼珠。真棒，眼睛放松啦",
        "护眼时间到：先眨眨眼，再抬头看看天花板，最后看看窗外。做完眼睛亮亮的",
    ],
    "page_wait": [
        # 这一句只在"页理解还在算"时出现（真机热态 7.5 s，冷态更久）。
        # 别引导孩子挪书：他一动手，书页框就变了，反而把正在跑的识别打断。
        "我正在看这一页，稍等一下哦，书不用动",
        "这一页马上就好，再等我一下下",
    ],
}

# 能力层地址（投影端也可直接 import backend，见 README §4.2）
BACKEND_URL = "http://127.0.0.1:8000"
BACKEND_TIMEOUT_S = 120.0
# 场景视频是"等模型出片"的长请求：Max 试用 wan2.6（5 s / 720P）实测约 140 s，
# 云端路线更慢，单独给足超时，避免请求先断、钱白花。
SCENE_VIDEO_TIMEOUT_S = float(os.getenv("POINTATLAS_SCENE_TIMEOUT_S", "600"))

# ---------- 投影对相机的干扰 ----------
# 黑帧插入暂不实现：按 60 Hz 输出折算会产生
# 约 12 Hz 的可见闪烁，并损失 20% 亮度。
# 列为 L0 待实测项——先测相机受投影干扰的真实程度，再决定是否启用及比例。
# None = 关闭；启用时填 (亮帧数, 黑帧数)，例如 (4, 1)。
BLACK_FRAME_INSERT = None
