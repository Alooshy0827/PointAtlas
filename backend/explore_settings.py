"""Public exploration settings, independent of desktop video and book imports."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.getenv("POINTATLAS_DATA_DIR", "").strip() or ROOT / "data")


def child_age() -> int:
    try:
        age = int(os.getenv("CHILD_AGE", "8"))
    except ValueError:
        age = 8
    return age if 1 <= age <= 18 else 8
