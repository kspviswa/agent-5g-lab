"""Optional explanation calls. Skills stay deterministic if this is unset or fails."""

from typing import Any

import httpx

from shared.lab5g.settings_store import load_llm_settings


def explain(system: str, user: str, timeout: float = 8.0) -> str | None:
    settings = load_llm_settings()
    if not settings.configured or not settings.api_key:
        return None
    base = settings.base_url.rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": settings.model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {"Authorization": f"Bearer {settings.api_key}"}
    try:
        response = httpx.post(url, json=payload, headers=headers, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        return str(data["choices"][0]["message"]["content"]).strip()
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        return None
