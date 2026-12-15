"""投影端启动器：先加载 .env，再按 README 的参数启动 app.main。

run_web.py 会自己 load_dotenv，但 app.main 不会；直接 `python -m app.main`
会把 POINTATLAS_AUDIO_SR 等真机参数丢回默认值（本机 16 kHz 麦克风会静音）。
"""
import os
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

sys.argv = ["app.main", "--display", "1", "--camera", "1",
            "--backend", "http", "--debug"]
runpy.run_module("app.main", run_name="__main__")
