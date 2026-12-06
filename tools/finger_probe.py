"""测试 B（仅手指，不碰投影/语音）：复现指读链路并逐段打印，定位断点。

链路：camera → PageTracker(书是否检出) → HandTracker(手/指尖) →
      calib.finger_to_mm(相机→幅面毫米) → DwellTracker(停留) →
      page.camera_to_page(指尖→书页 uv)。
生产里手检测门控在「书检出 或 探索态」且 ~10Hz；本探针每帧都跑以便观察，
同时打印 obs.found 以判断是否被门控挡住。

用法：python -m tools.finger_probe [--secs 15] [--camera 1]
请把书放在相机视野内，用手指指一个词并**停住约 1 秒**，重复几次。
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from app import config as C
from app import hand, page
from app import calib as calib_mod
from app import voice
from app.camera import Camera
from app._console import harden_stdio


def main():
    harden_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--secs", type=float, default=15.0)
    ap.add_argument("--camera", type=int, default=1)
    ap.add_argument("--gate", action="store_true",
                    help="复现生产门控：手检测仅在书检出且~10Hz跑，跳帧用peek推进")
    ap.add_argument("--record", action="store_true",
                    help="把逐帧 (t,found,chk,mm) 落到 data/diag/finger_trace.json 供离线回放")
    args = ap.parse_args()

    calib = calib_mod.Calibration.load(Path(C.CALIB_FILE))
    print(f"[calib] loaded={calib is not None} file={C.CALIB_FILE}")
    cam = Camera(prefer=args.camera)
    pt = page.PageTracker()
    ht = hand.HandTracker()
    dw = hand.DwellTracker()
    print(f"[cfg] T_POINT_DWELL={C.T_POINT_DWELL}ms tol={C.POINT_DWELL_TOL_MM}mm "
          f"hit_radius={C.POINT_HIT_RADIUS_MM}mm path={C.POINT_DWELL_PATH_MM}mm "
          f"smooth_alpha={C.POINT_DWELL_SMOOTH_ALPHA}")
    print(f"[run] {args.secs:.0f}s … 书放好，指一个词并停住约1秒，重复几次")
    print("[cue] 低叮=准备，高叮=开始指")
    voice.start_cue()

    n = n_hand = n_found = n_dwell = n_check = 0
    t0 = time.perf_counter()
    last_print = 0.0
    last_hand_t = 0.0
    trace = []
    while time.perf_counter() - t0 < args.secs:
        now = time.perf_counter()
        ok, frame, _ = cam.read()
        if not ok or frame is None:
            continue
        n += 1
        obs = pt.update(frame, now)
        found = bool(obs and obs.found)
        n_found += int(found)
        # 生产门控（S4A 非探索态）：书检出 且 ~10Hz 才跑手检测；否则 peek 推进
        run_hand = ((found or False) and int(now * 30) % 3 == 0) if args.gate else True
        if run_hand:
            n_check += 1
            hr = ht.detect(frame)
        else:
            hr = None
        if args.record:
            rec_mm = None
            if hr is not None and calib is not None:
                p = calib.finger_to_mm([hr.tip])[0]
                rec_mm = [float(p[0]), float(p[1])]
            trace.append({"t": now - t0, "found": found, "chk": run_hand, "mm": rec_mm})
        line = f"found={int(found)} chk={int(run_hand)} hand={int(hr is not None)}"
        if run_hand:
            if hr is not None:
                n_hand += 1
                last_hand_t = now
                tip = hr.tip
                mm = calib.finger_to_mm([tip])[0] if calib is not None else None
                d = dw.update((float(mm[0]), float(mm[1])) if mm is not None else None, now)
                n_dwell += int(bool(d and d.triggered))
                line += f" tip=({tip[0]:.0f},{tip[1]:.0f})"
                if mm is not None:
                    line += f" mm=({mm[0]:.0f},{mm[1]:.0f})"
                line += f" dwell={d.progress:.2f}/{int(bool(d.triggered))}"
                if obs is not None and obs.quad is not None:
                    uv = page.camera_to_page(obs.quad, [tip])[0]
                    line += f" uv=({uv[0]:.2f},{uv[1]:.2f})"
                line += f" gest={hr.gesture}"
            else:
                # 复现生产漏帧宽限：宽限内 peek 推进、不清零；持续漏检才复位
                recent = (now - last_hand_t) <= C.HAND_MISS_GRACE_S
                if recent and dw.anchor is not None:
                    d = dw.peek(now)
                    line += f" miss_peek={d.progress:.2f}"
                else:
                    d = dw.update(None, now)
                    line += " miss_reset"
        else:
            d = dw.peek(now)
            line += f" peek={d.progress:.2f}"
        if now - last_print >= 0.5:
            last_print = now
            print(f"[finger] {line}")
    print(f"[sum] frames={n} 书检出={n_found}({n_found/max(n,1):.0%}) "
          f"手检测帧={n_check} 手检出={n_hand}({n_hand/max(n,1):.0%}) 停留触发={n_dwell}")
    print("[sum] 手检出=0 → 手检测问题；书检出=0 → 被门控挡住；停留=0 → 停留判定问题")
    if args.record:
        import json
        out = Path("data/diag/finger_trace.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(trace), encoding="utf-8")
        print(f"[rec] 逐帧轨迹 {len(trace)} 帧 -> {out}")


if __name__ == "__main__":
    main()