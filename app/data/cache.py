from __future__ import annotations
import os
import json
import pandas as pd


def cache_path(cache_dir: str, key: str) -> str:
    safe = key.replace("/", "_").replace(" ", "_")
    return os.path.join(cache_dir, safe)


def load_parquet(path: str) -> pd.DataFrame | None:
    if os.path.exists(path):
        return pd.read_parquet(path)
    return None


def save_parquet(df: pd.DataFrame, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.to_parquet(path, index=True)


def load_json(path: str) -> dict | None:
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def save_json(obj: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
