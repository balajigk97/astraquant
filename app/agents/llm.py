"""Thin wrapper around Ollama for local LLM calls."""
from __future__ import annotations

import json
import urllib.request
import urllib.error


def _ollama_chat(base_url: str, model: str, messages: list[dict], timeout: int = 120) -> str:
    payload = json.dumps({"model": model, "messages": messages, "stream": False}).encode()
    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode())
            return data.get("message", {}).get("content", "").strip()
    except Exception as e:
        return f"[LLM unavailable: {e}]"


def call_llm(cfg: dict, system_prompt: str, user_prompt: str) -> str:
    llm_cfg = cfg.get("llm", {})
    if not llm_cfg.get("enabled", False):
        return "[LLM disabled in config]"
    provider = llm_cfg.get("provider", "ollama")
    if provider != "ollama":
        return f"[Unsupported LLM provider: {provider}]"
    return _ollama_chat(
        base_url=llm_cfg.get("base_url", "http://localhost:11434"),
        model=llm_cfg.get("model", "llama3"),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        timeout=int(llm_cfg.get("timeout", 120)),
    )
