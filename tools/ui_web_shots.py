"""用 Playwright 截图：儿童教程 + Web 控制台（开机/待机/加载）。"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "reports" / "ui_preview"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page2 = browser.new_page(viewport={"width": 1440, "height": 900})
        page2.goto("http://127.0.0.1:8765/index.html",
                   wait_until="domcontentloaded")
        time.sleep(1.1)
        page2.screenshot(path=str(OUT / "web_boot.png"))
        time.sleep(1.8)
        page2.screenshot(path=str(OUT / "web_idle.png"))
        try:
            page2.evaluate("setStatus('正在翻开新的一页', true)")
            time.sleep(0.5)
            page2.screenshot(path=str(OUT / "web_loading.png"))
        except Exception as exc:                     # noqa: BLE001
            print(f"[ui] loading 截图跳过：{exc}")
        browser.close()
    print(f"[ui] 截图 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
