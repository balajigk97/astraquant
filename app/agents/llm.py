"""LLM wrapper supporting local Ollama and Google Gemini (google-genai Interactions API)."""
from __future__ import annotations

import json
import os
import urllib.request
import urllib.error

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"


def _ollama_chat(
    base_url: str,
    model: str,
    messages: list[dict],
    timeout: int = 120,
    json_mode: bool = False,
) -> str:
    body: dict = {"model": model, "messages": messages, "stream": False}
    if json_mode:
        body["format"] = "json"
    payload = json.dumps(body).encode()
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


def _gemini_interact(
    model: str,
    system_prompt: str,
    user_prompt: str,
    json_schema: dict | None = None,
) -> str:
    """Call Google Gemini via the current google-genai Interactions API."""
    try:
        from google import genai
    except ImportError:
        return "[LLM unavailable: google-genai not installed (pip install -U google-genai)]"

    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        return "[LLM unavailable: GEMINI_API_KEY not set]"

    try:
        client = genai.Client(api_key=api_key)
        if not hasattr(client, "interactions"):
            return "[LLM unavailable: Gemini Interactions API requires Python 3.10+ and google-genai>=3.8.0]"
        kwargs: dict = {
            "model": model or DEFAULT_GEMINI_MODEL,
            "system_instruction": system_prompt,
            "input": user_prompt,
            "store": False,
        }
        if json_schema is not None:
            kwargs["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": json_schema,
            }
        interaction = client.interactions.create(**kwargs)
        return (interaction.output_text or "").strip()
    except Exception as e:
        return f"[LLM unavailable: {e}]"


def call_llm(cfg: dict, system_prompt: str, user_prompt: str) -> str:
    llm_cfg = cfg.get("llm", {})
    if not llm_cfg.get("enabled", False):
        return "[LLM disabled in config]"
    provider = str(llm_cfg.get("provider", "ollama")).lower().strip()
    if provider == "ollama":
        return _ollama_chat(
            base_url=llm_cfg.get("base_url", "http://localhost:11434"),
            model=llm_cfg.get("model", "llama3"),
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            timeout=int(llm_cfg.get("timeout", 120)),
        )
    if provider == "gemini":
        model = llm_cfg.get("gemini_model") or llm_cfg.get("model") or DEFAULT_GEMINI_MODEL
        if model == "llama3":
            model = DEFAULT_GEMINI_MODEL
        return _gemini_interact(
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
    return f"[Unsupported LLM provider: {provider}]"


def call_llm_json(
    cfg: dict,
    system_prompt: str,
    user_prompt: str,
    json_schema: dict,
) -> dict | None:
    """Request structured JSON output from the configured LLM provider."""
    llm_cfg = cfg.get("llm", {})
    if not llm_cfg.get("enabled", False):
        return None
    provider = str(llm_cfg.get("provider", "ollama")).lower().strip()
    if provider == "gemini":
        model = llm_cfg.get("gemini_model") or llm_cfg.get("model") or DEFAULT_GEMINI_MODEL
        if model == "llama3":
            model = DEFAULT_GEMINI_MODEL
        raw = _gemini_interact(
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            json_schema=json_schema,
        )
    elif provider == "ollama":
        raw = _ollama_chat(
            base_url=llm_cfg.get("base_url", "http://localhost:11434"),
            model=llm_cfg.get("model", "llama3"),
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            timeout=int(llm_cfg.get("timeout", 120)),
            json_mode=True,
        )
    else:
        return None

    if not raw or raw.startswith("[LLM") or raw.startswith("[Unsupported"):
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
