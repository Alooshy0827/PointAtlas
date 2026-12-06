import cv2, numpy as np, time

def probe(backend, name, idx):
    try:
        cap = cv2.VideoCapture(idx, backend)
    except Exception:
        return
    if not cap.isOpened():
        cap.release(); return
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    ok, f = cap.read()
    if not ok or f is None:
        cap.release(); return
    h, w = f.shape[:2]
    fc = int(cap.get(cv2.CAP_PROP_FOURCC))
    fourcc = "".join([chr((fc >> (8 * i)) & 0xFF) for i in range(4)]) if fc > 0 else "?"
    prev, diffs, ts = None, [], []
    for _ in range(90):
        ok2, fr = cap.read()
        if not ok2:
            break
        ts.append(time.perf_counter())
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        if prev is not None:
            diffs.append(float(np.abs(g.astype(np.int16) - prev.astype(np.int16)).mean()))
        prev = g
    cap.release()
    if len(ts) < 10:
        print("%-6s idx %d : %dx%d  too few frames" % (name, idx, w, h)); return
    d = np.diff(np.array(ts))
    zero = sum(1 for x in diffs if x == 0.0)
    content = (len(diffs) - zero) / (ts[-1] - ts[0])
    print("%-6s idx %d : %dx%d  %s  deliver=%.2ffps  content=%.2ffps  dup=%d  std=%.1fms  maxgap=%.1fms" % (
        name, idx, w, h, fourcc, 1/np.mean(d), content, zero, d.std()*1000, d.max()*1000))

print("---- 后端枚举 ----")
for i in range(4):
    probe(cv2.CAP_MSMF, "MSMF", i)
for i in range(4):
    probe(cv2.CAP_DSHOW, "DSHOW", i)
