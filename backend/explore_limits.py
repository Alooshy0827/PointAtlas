"""Bounded deployment settings, read after the launcher loads its environment."""
import os


def capacity(name: str, default: int, maximum: int, *, minimum: int = 1) -> int:
    try:
        value = int(os.getenv(name, ""))
    except ValueError:
        return default
    return value if minimum <= value <= maximum else default
