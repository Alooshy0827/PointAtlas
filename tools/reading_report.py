"""阅读报告：把本地阅读轨迹汇总成家长可读的 MD + JSON（零 GPU / 零网络）。

用法：
  python -m tools.reading_report                 # 汇总 default 会话的全部轨迹
  python -m tools.reading_report --hours 24      # 只统计最近 24 小时
  python -m tools.reading_report --session s1    # 指定会话
  python -m tools.reading_report --out D:/tmp    # 指定输出目录

输出：data/reports/reading_report_<时间戳>.{json,md}
数据来源：BookMemory 阅读轨迹 + 会话问答历史 + 生词本（均为已落盘本地文件）。
"""
import argparse
import time
from pathlib import Path

from backend.agents import reading_report

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 PointAtlas 阅读报告")
    ap.add_argument("--session", default="default", help="会话 ID（默认 default）")
    ap.add_argument("--hours", type=float, default=None,
                    help="只统计最近 N 小时（默认全部）")
    ap.add_argument("--out", default=None, help="输出目录（默认 data/reports）")
    args = ap.parse_args(argv)

    since = (time.time() - args.hours * 3600.0) if args.hours else None
    result = reading_report.generate(session_id=args.session, since=since,
                                     out_dir=args.out)
    report = result["report"]
    t = report["totals"]
    print(f"阅读报告：{t['books']} 本书 / {t['pages']} 页 / "
          f"{t['qa']} 次问答 / {t['words']} 个生词 / "
          f"约 {t['duration_min']} 分钟")
    for key in ("json", "md"):
        path = Path(result[key])
        try:
            shown = path.relative_to(ROOT)
        except ValueError:
            shown = path
        print(f"已写入 {shown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())