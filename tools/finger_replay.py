"""离线回放 finger_probe --record 的逐帧轨迹，诊断停留触发与复位原因。

复现生产链路：chk 帧（书检出且~10Hz）跑手检测，mm 有值→update，mm=None→
漏帧宽限（宽限内 peek、否则 reset）；非 chk 帧→peek。位移用原始位置，
路程用 EMA 平滑+死带。可扫 grace/path/alpha，并统计每次复位的原因。

用法：python -m tools.finger_replay [--trace data/diag/finger_trace.json] [--sweep]
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def replay(trace, dwell=1.2, tol=8.0, path_max=19.0, alpha=0.35,
           deadband=1.0, grace=0.35, peek_fires=False):
    anchor = None
    smooth = None
    last = None
    path = 0.0
    t0 = None
    fired = False
    last_hand_t = 0.0
    triggers = 0
    resets = {"disp": 0, "path": 0, "miss": 0}
    events = []
    for fr in trace:
        now = fr["t"]
        chk = fr["chk"]
        mm = fr["mm"]
        pos = tuple(mm) if mm is not None else None

        def do_reset(reason):
            nonlocal anchor, t0, fired, path
            resets[reason] += 1
            events.append((round(now, 2), "reset:" + reason))
            anchor = None
            t0 = None
            fired = False
            path = 0.0

        if not chk:
            # peek：推进进度，不触发（除非 peek_fires 且位置新鲜）
            if anchor is not None and t0 is not None:
                elapsed = now - t0
                if peek_fires and elapsed >= dwell and not fired \
                        and (now - last_hand_t) <= grace:
                    fired = True
                    triggers += 1
                    events.append((round(now, 2), "FIRE(peek)"))
            continue

        if pos is None:
            recent = (now - last_hand_t) <= grace
            if recent and anchor is not None:
                if peek_fires and t0 is not None:
                    elapsed = now - t0
                    if elapsed >= dwell and not fired:
                        fired = True
                        triggers += 1
                        events.append((round(now, 2), "FIRE(miss-peek)"))
                continue
            do_reset("miss")
            smooth = None
            last = None
            continue

        last_hand_t = now
        raw = (float(pos[0]), float(pos[1]))
        if smooth is None:
            smooth = raw
        else:
            smooth = (alpha * raw[0] + (1 - alpha) * smooth[0],
                      alpha * raw[1] + (1 - alpha) * smooth[1])
        if anchor is None:
            anchor = raw
            t0 = now
            fired = False
            path = 0.0
            last = smooth
            continue
        if last is not None:
            step = math.dist(smooth, last)
            path += max(0.0, step - deadband)
        last = smooth
        disp = math.dist(raw, anchor)
        if disp > tol:
            events.append((round(now, 2), f"reset:disp({disp:.1f})"))
            resets["disp"] += 1
            anchor = raw
            t0 = now
            fired = False
            path = 0.0
            continue
        if path > path_max:
            events.append((round(now, 2), f"reset:path({path:.1f})"))
            resets["path"] += 1
            anchor = raw
            t0 = now
            fired = False
            path = 0.0
            continue
        elapsed = now - t0
        if elapsed >= dwell and not fired:
            fired = True
            triggers += 1
            events.append((round(now, 2), "FIRE"))
    return triggers, resets, events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", default="data/diag/finger_trace.json")
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--events", action="store_true")
    args = ap.parse_args()
    trace = json.loads(Path(args.trace).read_text(encoding="utf-8"))
    n_chk = sum(1 for f in trace if f["chk"])
    n_hand = sum(1 for f in trace if f["mm"] is not None)
    print(f"[trace] {len(trace)}帧 chk={n_chk} 手检出={n_hand} "
          f"时长={trace[-1]['t']:.1f}s")

    if args.sweep:
        print("[sweep] grace path alpha -> triggers (disp/path/miss resets)")
        for grace in (0.0, 0.35, 0.6, 1.0):
            for path_max in (19.0, 30.0, 50.0):
                for alpha in (0.35, 0.5):
                    tr, rs, _ = replay(trace, grace=grace, path_max=path_max,
                                       alpha=alpha)
                    print(f"  grace={grace:.2f} path={path_max:.0f} "
                          f"alpha={alpha:.2f} -> {tr} "
                          f"({rs['disp']}/{rs['path']}/{rs['miss']})")
        for pf in (False, True):
            tr, rs, _ = replay(trace, grace=0.6, peek_fires=pf)
            print(f"  peek_fires={pf} grace=0.6 -> {tr} "
                  f"({rs['disp']}/{rs['path']}/{rs['miss']})")
    else:
        tr, rs, ev = replay(trace)
        print(f"[base] triggers={tr} resets disp/path/miss = "
              f"{rs['disp']}/{rs['path']}/{rs['miss']}")
        if args.events:
            for t, e in ev:
                print(f"  {t:6.2f}  {e}")


if __name__ == "__main__":
    main()