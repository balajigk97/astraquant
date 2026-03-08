import os
import yaml
from datetime import datetime, timezone


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def ensure_dirs(*paths: str) -> None:
    for p in paths:
        os.makedirs(p, exist_ok=True)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def fmt_pct(v) -> str:
    try:
        return f"{v:.2%}"
    except Exception:
        return "N/A"


def fmt_f(v, decimals: int = 3) -> str:
    try:
        return f"{v:.{decimals}f}"
    except Exception:
        return "N/A"
