"""一键自检：单测 → 固定语音包覆盖 → 标定对比 → 延迟基准 → 状态机干跑。

吊装设备现场排障最怕"看起来正常"：投影亮、界面动，但标定早偏了、
翻页阈值在新光照下失效。这个脚本把四件事串成一条命令，给出可复现的
通过/失败清单，交付前和换场地后各跑一次。

用法：
    python -m tools.preflight              # 全量
    python -m tools.preflight --quick      # 延迟基准只跑 1 次/项
    python -m tools.preflight --skip latency,dryrun
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def _run(args: list[str], timeout: float = 900.0,
         env_extra: dict[str, str] | None = None) -> tuple[int, str, float]:
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    t0 = time.perf_counter()
    try:
        p = subprocess.run(args, cwd=str(ROOT), capture_output=True,
                           text=True, timeout=timeout, env=env,
                           encoding="utf-8", errors="replace")
        out = (p.stdout or "") + (p.stderr or "")
        code = p.returncode
    except subprocess.TimeoutExpired as exc:
        out = f"超时 {timeout:.0f} s\n{exc}"
        code = -1
    return code, out, time.perf_counter() - t0


def _tail(text: str, n: int = 3) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return " / ".join(lines[-n:]) if lines else "（无输出）"


def step_tests(quick: bool) -> tuple[str, bool, float, str]:
    """逐个文件跑测试，不能用 `unittest discover -s tests`。

    `tests/` 不是 package：discover 会把 `tests/` 当成顶层目录，`from app
    import ...` 解析失败，轻则整批报错、重则静默少跑（AGENTS.md §9）。
    这里与手工回归同口径：每个文件独立进程 + PYTHONPATH 指向仓库根。
    """
    files = sorted((ROOT / "tests").glob("test_*.py"))
    failed: list[str] = []
    cases = 0
    t0 = time.perf_counter()
    for f in files:
        code, out, _ = _run([PY, str(f)], timeout=300.0,
                            env_extra={"PYTHONPATH": str(ROOT)})
        m = re.search(r"Ran (\d+) tests?", out)
        if m:
            cases += int(m.group(1))
        else:
            failed.append(f"{f.name}（无用例输出）")
            continue
        if code != 0 or "FAILED (" in out:
            failed.append(f.name)
    dt = time.perf_counter() - t0
    ok = bool(files) and not failed
    if failed:
        summary = (f"{len(files)} 个文件 / {cases} 个用例，失败 {len(failed)}："
                   + ", ".join(failed[:5]))
    else:
        summary = f"{len(files)} 个文件 / {cases} 个用例，全部通过"
    return "单元测试", ok, dt, summary


def step_calib(quick: bool) -> tuple[str, bool, float, str]:
    args = [PY, "-m", "tools.compare_calib"]
    if quick:
        args += ["--reps", "1"]
    code, out, dt = _run(args)
    ok = code == 0
    lines = [ln for ln in out.splitlines() if "通过" in ln or "全部未通过" in ln]
    summary = "；".join(ln.strip() for ln in lines) or _tail(out)
    if any("全部未通过" in ln for ln in lines):
        ok = False
    return "标定对比", ok, dt, summary


def step_latency(quick: bool) -> tuple[str, bool, float, str]:
    args = [PY, "-m", "tools.bench_latency", "--no-gpu",
            "--runs", "1" if quick else "3"]
    code, out, dt = _run(args, timeout=1200.0)
    if code == 1 and "权重缺失" in out:
        return "延迟基准", True, dt, "跳过：CPU 语音权重未下载（tools/fetch_cpu_voices.py）"
    ok = code == 0
    summary = "；".join(ln.strip() for ln in out.splitlines()
                       if ln.strip().startswith(("== ", "   加载", "   识别")))
    return "延迟基准", ok, dt, summary or _tail(out)


def step_dryrun(quick: bool) -> tuple[str, bool, float, str]:
    code, out, dt = _run([PY, "-m", "app.main", "--dry-run"], timeout=180.0)
    ok = code == 0 and "状态序列正确" in out
    summary = next((ln.strip() for ln in out.splitlines() if "共 " in ln), "")
    return "状态机干跑", ok, dt, summary or _tail(out)


def step_voice_pack(quick: bool) -> tuple[str, bool, float, str]:
    """固定话术语音包覆盖检查：文案改了但没重跑构建，这里会直接报缺。"""
    script = (
        "from tools.build_voice_pack import collect_texts\n"
        "from backend.agents import voice_pack as V\n"
        "t = collect_texts()\n"
        "m = V.missing_all(t, speeds=(0.8, 1.0, 1.2))\n"
        "print(f'固定句 {len(t)} 条；音色 {list(V.voices())}；缺包 {len(m)} 条')\n"
        "if m:\n"
        "    print('缺包示例：' + ' / '.join(m[:3]))\n"
        "raise SystemExit(1 if m else 0)\n"
    )
    code, out, dt = _run([PY, "-c", script], timeout=90.0,
                         env_extra={"PYTHONPATH": str(ROOT)})
    ok = code == 0
    summary = next((ln.strip() for ln in out.splitlines()
                    if ln.strip().startswith("固定句")), _tail(out))
    return "固定语音包", ok, dt, summary


STEPS = {
    "tests": step_tests,
    "voicepack": step_voice_pack,
    "calib": step_calib,
    "latency": step_latency,
    "dryrun": step_dryrun,
}


def main() -> int:
    ap = argparse.ArgumentParser(description="PointAtlas 一键自检")
    ap.add_argument("--quick", action="store_true", help="缩短基准耗时")
    ap.add_argument("--skip", default="", help="跳过步骤，逗号分隔：tests,voicepack,calib,latency,dryrun")
    a = ap.parse_args()
    skip = {s.strip() for s in a.skip.split(",") if s.strip()}
    unknown = skip - set(STEPS)
    if unknown:
        print(f"未知步骤：{', '.join(sorted(unknown))}")
        return 2

    print(f"== PointAtlas 自检（{time.strftime('%Y-%m-%d %H:%M:%S')}）")
    results = []
    for name, fn in STEPS.items():
        if name in skip:
            print(f"  {name:8s} 跳过")
            continue
        title, ok, dt, summary = fn(a.quick)
        results.append((title, ok, dt, summary))
        print(f"  {title} {'✅' if ok else '❌'} {dt:5.1f} s  {summary}")

    print("\n== 汇总")
    for title, ok, dt, summary in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {title}")
    failed = [t for t, ok, _dt, _s in results if not ok]
    if failed:
        print(f"\n❌ {len(failed)} 项未通过：{', '.join(failed)}")
        return 1
    print("\n✅ 全部通过")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
