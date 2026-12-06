"""软件虚拟投影屏：无投影仪时，用窗口画面替代 HDMI 第二屏供摄像头拍摄。

定位（与现有工具的分工）
------------------------
* tools/sim_camera.py    = 全合成帧喂给 App（无头、确定性、测逻辑链路），
                          相机帧也是假的，走不到真实相机/单应标定。
* tools/safe_area_probe.py / tools/hardware_walkthrough.py
                        = 走 pygame 真显示器（open_on_monitor），必须有投影屏。
* 本脚本                = **只替代"投影显示"这一环**：开一个 OpenCV 窗口，
                          渲染与生产投影端一致的 16:9 幅面（测试图 / 书页 /
                          发光锚点圈）。摄像头对准这个窗口拍，于是
                          app.camera 采集、calib 单应、page 检测、B1 指物判定
                          全部走真实代码路径——只是屏幕是软件窗口而非投影仪。

典型用途（无投影仪时彩排）
--------------------------------
1) 终端 A 开本脚本投"标定测试图"：
     python -m tools.virtual_display --mode testpattern
2) 摄像头对准该窗口，用现有标定流程生成 calib.json（四角标记位置与生产一致，
   由 calib.projected_corners() 给出，见 --print-geometry）。
3) 终端 A 切到书页模式（或自动轮播）：
     python -m tools.virtual_display --mode anchors \
         --image tools/sim_pages/三个和尚_008.jpg
4) 终端 B 正常启动投影端，但把相机指向本窗口：
     python -m app.main --camera <真实摄像头索引> --calib <第2步的calib.json> \
         --display 0 --backend off --debug
   （--display 0 只是主循环占位；真正给孩子看的画面在本窗口。若只有一个物理
   显示器，投影端窗口与本窗口会叠在同一屏——彩排时以本窗口为"投影面"。）

交互：空格切换模式，n 翻到下一张仿真书页，s 保存当前帧，q 退出。
所有坐标来自 app.config / app.calib，本脚本不新增物理常量。

注意：本脚本不采集、不标定、不改数据；它只画画面。真实相机链路的验证由
app.main 与 tools/hardware_walkthrough.py 承担。本轮不实跑摄像头。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from app import calib as calib_mod  # noqa: E402
from app import config as C  # noqa: E402

SIM_PAGES = ROOT / "tools" / "sim_pages"
WINDOW = "pointatlas-virtual-display"


def _page_paths() -> list[Path]:
    return sorted(SIM_PAGES.glob("*.jpg"))


def _fit_image(img: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """等比缩放并居中，返回与画布同尺寸的图片。"""
    h, w = img.shape[:2]
    ow, oh = size
    scale = min(ow / w, oh / h)
    nw, nh = int(w * scale), int(h * scale)
    small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((oh, ow, 3), dtype=np.uint8)
    x0, y0 = (ow - nw) // 2, (oh - nh) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = small
    return canvas


def draw_testpattern(size: tuple[int, int]) -> np.ndarray:
    """标定/安全区测试图：四角标记 + 网格 + 灰阶 + 中心十字。

    四角标记用 calib.projected_corners()（与生产标定同一个函数），因此相机
    拍到的四角几何与真机标定假设一致——这是虚拟屏能替代投影仪的关键。
    """
    w, h = size
    img = np.zeros((h, w, 3), dtype=np.uint8)
    # 细网格（与安全区探针同款间距语义，便于复用 edge sharpness 判读）
    for x in range(0, w, 48):
        cv2.line(img, (x, 0), (x, h), (60, 60, 60), 1)
    for y in range(0, h, 48):
        cv2.line(img, (0, y), (w, y), (60, 60, 60), 1)
    # 四角标记：实心方块 + 白边，角点即 projected_corners 的四个坐标
    corners = calib_mod.projected_corners().astype(int)
    for (x, y) in corners:
        cv2.rectangle(img, (x - 18, y - 18), (x + 18, y + 18),
                      (255, 255, 255), -1)
        cv2.rectangle(img, (x - 18, y - 18), (x + 18, y + 18),
                      (0, 0, 0), 2)
    # 灰阶条（左→右 8 级），用于亮度比检查
    for i in range(8):
        v = int(30 + i * 32)
        cv2.rectangle(img, (40 + i * 70, h - 90),
                      (40 + (i + 1) * 70, h - 30), (v, v, v), -1)
    # 中心十字
    cx, cy = w // 2, h // 2
    cv2.line(img, (cx - 60, cy), (cx + 60, cy), (255, 255, 255), 2)
    cv2.line(img, (cx, cy - 60), (cx, cy + 60), (255, 255, 255), 2)
    cv2.putText(img, "VIRTUAL PROJECTION - TEST PATTERN", (40, 60),
                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2, cv2.LINE_AA)
    return img


def draw_page(image_path: Path, size: tuple[int, int]) -> np.ndarray:
    img = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8),
                       cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError(f"无法读取书页图：{image_path}")
    return _fit_image(img, size)


def draw_anchors(image_path: Path, anchors: list[dict],
                 size: tuple[int, int]) -> np.ndarray:
    """书页底图 + 发光锚点圈（模拟生产投影端叠加的锚点）。

    anchors 为 [{"name", "bbox":[x,y,w,h]}]，bbox 是页归一化坐标。
    页在投影幅面内的位置用与 sim_camera 相同的 BOOK 几何，保证指物坐标
    camera_to_page 变换后仍落在正确锚点上。
    """
    canvas = draw_page(image_path, size)
    ow, oh = size
    # 书页在 fit_image 后的实际占位（等比缩放居中）
    src = cv2.imdecode(np.fromfile(str(image_path), dtype=np.uint8),
                       cv2.IMREAD_COLOR)
    hs, ws = src.shape[:2]
    scale = min(ow / ws, oh / hs)
    pw, ph = int(ws * scale), int(hs * scale)
    px0, py0 = (ow - pw) // 2, (oh - ph) // 2
    for obj in anchors:
        bbox = obj.get("bbox") or []
        if len(bbox) < 4:
            continue
        x, y, bw, bh = [float(v) for v in bbox[:4]]
        # bbox 归一化到整张书页图片 → 再映射到画布占位
        x0 = int(px0 + x * pw)
        y0 = int(py0 + y * ph)
        x1 = int(px0 + (x + bw) * pw)
        y1 = int(py0 + (y + bh) * ph)
        cv2.rectangle(canvas, (x0, y0), (x1, y1), (0, 200, 255), 3)
        cv2.circle(canvas, ((x0 + x1) // 2, (y0 + y1) // 2), 18,
                   (0, 200, 255), 2)
        cv2.putText(canvas, str(obj.get("name", "")), (x0, max(24, y0 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 220, 255), 2, cv2.LINE_AA)
    return canvas


def _default_anchors(image_path: Path) -> list[dict]:
    """给仿真书页配一组演示锚点；仅用于画面占位，不写回任何缓存。"""
    return [
        {"name": "小和尚", "bbox": [0.18, 0.28, 0.18, 0.24]},
        {"name": "水缸", "bbox": [0.60, 0.50, 0.22, 0.28]},
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="软件虚拟投影屏（无投影仪彩排）")
    ap.add_argument("--mode", default="testpattern",
                    choices=("testpattern", "page", "anchors"),
                    help="画面模式：测试图 / 书页 / 书页+锚点圈")
    ap.add_argument("--image", default="",
                    help="书页图路径（page/anchors 模式）；留空则取仿真书页第一张")
    ap.add_argument("--anchors", default="",
                    help="锚点 JSON [{\"name\",\"bbox\":[x,y,w,h]}]；留空用演示锚点")
    ap.add_argument("--width", type=int, default=C.OUT_W)
    ap.add_argument("--height", type=int, default=C.OUT_H)
    ap.add_argument("--scale", type=float, default=0.5,
                    help="窗口显示缩放（默认 0.5，即 960x540）")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--save-dir", default="",
                    help="按 s 保存帧的目录（默认 data/diag/virtual_display）")
    ap.add_argument("--print-geometry", action="store_true",
                    help="只打印四角/幅面几何后退出，不开窗口")
    args = ap.parse_args(argv)

    size = (args.width, args.height)
    corners = calib_mod.projected_corners()
    if args.print_geometry:
        info = {
            "canvas": [args.width, args.height],
            "px_per_m": C.PX_PER_M,
            "calib_inset": C.CALIB_INSET,
            "projected_corners_px": corners.round(2).tolist(),
            "book_mm": [C.BOOK_W * 1000.0, C.BOOK_H * 1000.0],
            "note": "四角坐标与生产 calib.projected_corners() 同源，可直接标定",
        }
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    pages = _page_paths()
    page_i = 0
    mode = args.mode

    def current_image() -> Path:
        if args.image:
            return Path(args.image)
        if not pages:
            raise RuntimeError(f"仿真书页目录为空：{SIM_PAGES}（先跑 tools.export_sim_pages）")
        return pages[page_i % len(pages)]

    def render() -> np.ndarray:
        if mode == "testpattern":
            return draw_testpattern(size)
        img = current_image()
        if mode == "page":
            return draw_page(img, size)
        anchors_file = Path(args.anchors) if args.anchors else None
        anchors = (json.loads(anchors_file.read_text(encoding="utf-8"))
                   if anchors_file and anchors_file.is_file()
                   else _default_anchors(img))
        if isinstance(anchors, dict):
            anchors = anchors.get("objects") or anchors.get("anchors") or []
        return draw_anchors(img, anchors, size)

    save_dir = Path(args.save_dir) if args.save_dir else (
        ROOT / "data" / "diag" / "virtual_display")
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
    win_size = (int(args.width * args.scale), int(args.height * args.scale))
    cv2.resizeWindow(WINDOW, *win_size)
    print(f"[virtual-display] 模式={mode} 画布={size} 窗口={win_size}")
    print("[virtual-display] 空格切换模式 / n 翻页 / s 保存帧 / q 退出")
    delay = max(1, int(1000 / max(1, args.fps)))
    while True:
        frame = render()
        cv2.imshow(WINDOW, frame)
        key = cv2.waitKey(delay) & 0xFF
        if key == ord("q") or key == 27:
            break
        if key == ord(" "):
            mode = {"testpattern": "page", "page": "anchors",
                    "anchors": "testpattern"}[mode]
            print(f"[virtual-display] 切到 {mode}")
        if key == ord("n"):
            page_i += 1
            print(f"[virtual-display] 书页 {current_image().name}")
        if key == ord("s"):
            save_dir.mkdir(parents=True, exist_ok=True)
            out = save_dir / f"frame_{mode}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            cv2.imwrite(str(out), frame)
            print(f"[virtual-display] 已保存 {out}")
    cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
