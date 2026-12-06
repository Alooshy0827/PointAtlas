"""相机接入。两个坑必须处理：索引不稳定、OBS 虚拟摄像头是死帧。"""

import threading
import time

import cv2
import numpy as np

from . import config as C


def _alive(cap, threshold=0.5):
    """连续两帧灰度差均值。正常噪声 ~4，死帧为 0。"""
    ok1, f1 = cap.read()
    ok2, f2 = cap.read()
    if not (ok1 and ok2) or f1 is None or f2 is None:
        return False, 0.0
    g1 = cv2.cvtColor(f1, cv2.COLOR_BGR2GRAY).astype(np.int16)
    g2 = cv2.cvtColor(f2, cv2.COLOR_BGR2GRAY).astype(np.int16)
    d = float(np.abs(g2 - g1).mean())
    return d > threshold, d


def _fourcc_text(value: float) -> str:
    """OpenCV 的 FOURCC 数值转回 4 字符串，日志里看得懂。"""
    try:
        v = int(value)
        return "".join(chr((v >> (8 * i)) & 0xFF) for i in range(4)).strip("\x00")
    except Exception:
        return "?"


def _configure(cap, width: int, height: int, fps: int, fourcc: str) -> None:
    """按目标格式协商：FOURCC → 分辨率 → 帧率，顺序不能反。

    部分 UVC 相机只认 MJPG；协商失败时保留相机默认值，读回后再降级。
    """
    try:
        if fourcc:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        if fps:
            cap.set(cv2.CAP_PROP_FPS, fps)
    except Exception as exc:
        print(f"[camera] 格式协商失败（{fourcc} {width}x{height}@{fps}）：{exc}")


class _ImageCap:
    """把一张绘本图合成成"桌面上摊开的书页"，代替真实摄像头。

    用途：投影仪不可用、手上没有实体书时，靠它把 S0→S5 整条链路跑通
    （投影彩排）。接口按 cv2.VideoCapture 的最小面实现，调用方无感。

    两个必须处理的细节：
      - **书页要有边界**。整帧铺满书页会让 `detect_book_page` 找不到四边形，
        所以合成到深色"桌面"上、居中留白。
      - **帧间必须有噪声**。`Camera._dead_frame` 连续 6 次抽样画面不变就判死帧
        并锁存故障，静止图片会被误判为摄像头冻结。这里预生成几帧带噪声版本
        轮播：既满足"活体"判定，又不占每帧计算。
    """

    def __init__(self, path: str, w: int, h: int, synthetic: bool = True):
        self.w, self.h = int(w), int(h)
        self._frames: list[np.ndarray] = []
        self._i = 0
        self._ok = False
        self.synthetic = bool(synthetic)
        try:
            book = cv2.imread(str(path), cv2.IMREAD_COLOR)
        except Exception:
            book = None
        if book is None or book.size == 0:
            return

        if not self.synthetic:
            # 整帧模式：图片本身就是相机画面（例如真机录屏的一帧），
            # 不再缩放/合成到桌面，避免把“书页图”二次套进另一个桌面。
            base = cv2.resize(book, (self.w, self.h), interpolation=cv2.INTER_AREA)
        else:
            base = self._synthetic_desk(book)
        # 预生成 6 帧带噪版本：帧间平均差 ≈1.6（阈值 0.25），不会被判死帧
        rng = np.random.default_rng(20261117)
        for _ in range(6):
            noise = rng.normal(0.0, 2.0, (self.h, self.w, 1)).astype(np.float32)
            self._frames.append(
                np.clip(base.astype(np.float32) + noise, 0, 255).astype(np.uint8))
        self._ok = True

    def _synthetic_desk(self, book: np.ndarray) -> np.ndarray:
        """把一张书页图合成成“深色桌面上的摊开书页”。"""
        # 1) 桌面背景：暗灰底 + 细颗粒，保证书页四边有明确对比
        bg = np.full((self.h, self.w, 3), 52, np.uint8)
        grad = np.linspace(-8, 8, self.w, dtype=np.float32)[None, :, None]
        bg = np.clip(bg.astype(np.float32) + grad, 0, 255).astype(np.uint8)

        # 2) 书页缩放到画面宽度的 cover 比例，避免超出画面
        cover = max(0.2, min(0.95, float(C.CAM_IMAGE_COVER)))
        book_w = int(self.w * cover)
        ratio = book.shape[0] / max(1, book.shape[1])
        book_h = int(book_w * ratio)
        max_h = int(self.h * 0.86)
        if book_h > max_h:
            book_h = max_h
            book_w = int(book_h / max(1.0, ratio))
        book = cv2.resize(book, (book_w, book_h), interpolation=cv2.INTER_AREA)

        # 3) 轻微梯形（俯拍透视）+ 一点旋转，让单应标定有真实感
        src = np.float32([[0, 0], [book_w, 0],
                          [book_w, book_h], [0, book_h]])
        d = max(2, int(book_h * 0.015))
        dst = np.float32([[d, 0], [book_w - d, 0],
                          [book_w, book_h], [0, book_h]])
        warped = cv2.warpPerspective(
            book, cv2.getPerspectiveTransform(src, dst), (book_w, book_h),
            borderMode=cv2.BORDER_REPLICATE)

        x0 = (self.w - book_w) // 2
        y0 = (self.h - book_h) // 2
        base = bg.copy()
        base[y0:y0 + book_h, x0:x0 + book_w] = warped
        return base

    # ---- cv2.VideoCapture 最小接口 ----
    def isOpened(self) -> bool:                     # noqa: N802
        return self._ok

    def read(self):
        if not self._ok:
            return False, None
        frame = self._frames[self._i % len(self._frames)]
        self._i += 1
        return True, frame.copy()

    def get(self, prop) -> float:
        table = {
            cv2.CAP_PROP_FRAME_WIDTH: float(self.w),
            cv2.CAP_PROP_FRAME_HEIGHT: float(self.h),
            cv2.CAP_PROP_FPS: float(C.CAM_CAPTURE_FPS or 15),
        }
        return table.get(int(prop), 0.0)

    def set(self, prop, value) -> bool:             # noqa: A003
        return False

    def release(self) -> None:
        self._ok = False


def open_camera(prefer=1, min_width=1280, match: dict | None = None):
    # 彩排模式：整帧图片源优先（图片本身就是完整镜头画面，不再二次合成）
    if C.CAM_FRAME:
        cap = _ImageCap(C.CAM_FRAME, C.CAM_W, C.CAM_H, synthetic=False)
        if cap.isOpened():
            print(f"[camera] 整帧图片源（彩排）：{C.CAM_FRAME} -> "
                  f"{C.CAM_W}x{C.CAM_H}，不合成桌面")
            return cap, -1
        print(f"[camera] 整帧图片源打开失败：{C.CAM_FRAME}，尝试书页图片源")
    # 书页图片源：图片是一页书，合成到深色桌面上
    if C.CAM_IMAGE:
        cap = _ImageCap(C.CAM_IMAGE, C.CAM_W, C.CAM_H, synthetic=True)
        if cap.isOpened():
            print(f"[camera] 图片帧源（彩排）：{C.CAM_IMAGE} -> "
                  f"{C.CAM_W}x{C.CAM_H}，书页占宽 {C.CAM_IMAGE_COVER:.0%}")
            return cap, -1
        print(f"[camera] 图片帧源打开失败：{C.CAM_IMAGE}，回落到真实摄像头")
    tried = []
    order = [prefer] + [i for i in range(5) if i != prefer]
    for idx in order:
        cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            continue
        _configure(cap, C.CAM_CAPTURE_W, C.CAM_CAPTURE_H,
                   C.CAM_CAPTURE_FPS, C.CAM_FOURCC)
        alive, diff = _alive(cap)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        got_fps = cap.get(cv2.CAP_PROP_FPS)
        got_cc = _fourcc_text(cap.get(cv2.CAP_PROP_FOURCC))
        tried.append((idx, w, h, round(diff, 2), alive, got_cc, round(got_fps, 1)))
        if alive and w >= min_width:
            # 重连时强制指纹一致：USB 重插后索引会漂移，open_camera 可能抓到
            # 另一台相机（内置 webcam/采集卡）。分辨率/编码不同意味着标定失效，
            # 宁可拒绝继续找，也不能静默换设备。索引本身允许变（重枚举）。
            if match is not None and (w, h, got_cc) != (
                    match.get("w"), match.get("h"), match.get("fourcc")):
                print(f"[camera] index={idx} 指纹不符 {(w, h, got_cc)}，"
                      f"期望 {(match.get('w'), match.get('h'), match.get('fourcc'))}，跳过")
                cap.release()
                continue
            if (w, h) != (C.CAM_CAPTURE_W, C.CAM_CAPTURE_H):
                print(f"[camera] 目标 {C.CAM_CAPTURE_W}x{C.CAM_CAPTURE_H} "
                      f"未协商成功，实际 {w}x{h}")
            print(f"[camera] 选用 index={idx} 采集 {w}x{h}@{got_fps:.1f} "
                  f"fourcc={got_cc} 活体检测={diff:.2f} "
                  f"-> 工作帧 {C.CAM_W}x{C.CAM_H}")
            return cap, idx
        cap.release()

    print("[camera] 未找到可用相机，候选：")
    for t in tried:
        print("   idx=%d %dx%d diff=%.2f alive=%s fourcc=%s fps=%.1f" % t)
    return None, None


class Camera:
    def __init__(self, prefer=1):
        self.cap, self.index = open_camera(prefer)
        if self.cap is None:
            raise RuntimeError("相机不可用")
        self.t_last = time.perf_counter()
        self.fps = 0.0
        self._dead_n = 0
        self._last_gray = None
        self._frame_n = 0
        # 冻结故障锁存（R03）：确认死帧后 read() 持续失败，直到重连真正成功。
        # 只把当次读取标失败、下一帧又交旧画面，会让主循环的"连续 15 帧失败"
        # 永远攒不满，USB/驱动冻结后无法触发重连。
        self._frozen = False
        # 设备指纹：抑制 USB 重插后索引漂移、选到另一台相机
        self.fingerprint = self._device_fingerprint()
        # 非阻塞重连状态：DSHOW 打开可能阻塞数秒，不能冻住渲染主循环
        self._reopen_thread: threading.Thread | None = None
        self._reopen_ok: bool | None = None

    def _device_fingerprint(self) -> dict:
        if self.cap is None:
            return {}
        try:
            return {
                "index": self.index,
                "w": int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                "h": int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                "fourcc": _fourcc_text(self.cap.get(cv2.CAP_PROP_FOURCC)),
                "fps": round(float(self.cap.get(cv2.CAP_PROP_FPS)), 1),
            }
        except Exception:
            return {"index": self.index}

    def _dead_frame(self, frame) -> bool:
        """运行期死帧：全幅灰度帧差连续 N 次过小即判定，交由主循环重连。

        启动期的 _alive 只在 open_camera 里跑一次；OBS 虚拟摄像头、驱动
        卡住或 USB 挂起会让 ok=True 但画面永不变化，必须运行期再判一次。
        帧差必须在**全幅**上算：缩略图把传感器噪声平均掉了（实测静止真实
        场景缩略 diff≈0.1、全幅≈1.1），用缩略图会把"安静看书"误判成死帧、
        每 0.6 s 重连一次。冻结画面全幅 diff 恒为 0，远低于噪声底，能干净分开。
        """
        try:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if self._last_gray is not None and self._last_gray.shape == gray.shape:
                diff = float(cv2.absdiff(gray, self._last_gray).mean())
                self._dead_n = self._dead_n + 1 if diff < C.CAM_DEAD_DIFF else 0
            self._last_gray = gray
            return self._dead_n >= C.CAM_DEAD_FRAME_N
        except Exception:
            return False

    def read(self):
        now = time.perf_counter()
        if self.cap is None:
            return False, None, now
        # 已确认冻结：不再把冻结期旧画面当成功帧上交，直到重连成功。
        if self._frozen:
            return False, None, now
        try:
            ok, frame = self.cap.read()
        except Exception as exc:
            # 拔线 / 驱动异常：转成掉线信号，让主循环既有的重连链路接管
            print(f"[camera] 读取异常，按掉线处理：{exc}")
            return False, None, now
        if not ok or frame is None:
            return False, None, now

        # 4K 采集、1080p 工作：保留降采样的抗噪收益，又不动检测阈值。
        if frame.shape[1] != C.CAM_W or frame.shape[0] != C.CAM_H:
            frame = cv2.resize(frame, (C.CAM_W, C.CAM_H),
                               interpolation=cv2.INTER_AREA)
        self._frame_n = getattr(self, "_frame_n", 0) + 1
        if (self._frame_n % C.CAM_DEAD_CHECK_STRIDE == 0
                and self._dead_frame(frame)):
            print("[camera] 运行期死帧（连续画面无变化），锁存故障并交主循环重连")
            self._frozen = True
            self._dead_n = 0
            return False, None, now

        dt = now - self.t_last
        self.t_last = now
        if dt > 0:
            self.fps = 0.9 * self.fps + 0.1 * (1.0 / dt)
        return True, frame, now

    def _reopen_sync(self) -> bool:
        """阻塞式重连核心：释放旧句柄，按指纹强制匹配重新打开。

        只在后台线程或测试里直接调；主循环用 reopen_async + poll_reopen。
        """
        old = getattr(self, "fingerprint", None)
        try:
            if self.cap is not None:
                self.cap.release()
        except Exception:
            pass
        self.cap = None
        cap, idx = open_camera(self.index if self.index is not None else 1,
                               match=old)
        if cap is None:
            return False
        self.cap, self.index = cap, idx
        self.t_last = time.perf_counter()
        self.fps = 0.0
        self._dead_n = 0
        self._last_gray = None
        self._frame_n = 0
        # 只有真正打开并确认有效设备后才解除冻结；失败继续维持故障状态。
        self._frozen = False
        self.fingerprint = self._device_fingerprint()
        return True

    def reopen(self) -> bool:
        """同步重连（兼容旧调用/测试）。主循环请走非阻塞的 reopen_async。"""
        return self._reopen_sync()

    def reopen_async(self) -> None:
        """非阻塞重连：把可能阻塞数秒的 open_camera 放后台线程。

        已有重连在跑就直接返回，不叠加线程；结果由 poll_reopen 取。
        """
        if self._reopen_thread is not None and self._reopen_thread.is_alive():
            return
        self._reopen_ok = None

        def worker():
            try:
                self._reopen_ok = self._reopen_sync()
            except Exception as exc:
                print(f"[camera] 重连异常：{exc}")
                self._reopen_ok = False

        self._reopen_thread = threading.Thread(
            target=worker, daemon=True, name="camera-reopen")
        self._reopen_thread.start()

    def poll_reopen(self) -> tuple[bool, bool]:
        """取重连结果：(done, ok)。done=False 表示仍在重连或从未发起。"""
        if self._reopen_thread is None or self._reopen_thread.is_alive():
            return False, False
        self._reopen_thread = None
        ok = bool(self._reopen_ok)
        self._reopen_ok = None
        return True, ok

    def release(self):
        # 若后台重连线程还在跑（reopen_async），先把它的 DSHOW 句柄收尾再释放，
        # 否则 release 把 cap 置空后线程仍可能写入 cap，句柄滞留（§12.2）。
        t = self._reopen_thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        if self.cap is not None:
            self.cap.release()
        self.cap = None
        self._reopen_thread = None
