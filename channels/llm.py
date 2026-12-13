"""One small OpenRouter JSON call shared by the channel steps."""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict

from pipeline import http_client

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def available() -> bool:
    return bool(os.getenv("OPENROUTER_API_KEY"))


def ask_json(
    system: str, user: str, temperature: float = 0.7, timeout: int = 120
) -> Dict[str, Any]:
    """Send one chat request and return the JSON object in the answer."""
    api_key = os.getenv("OPENROUTER_API_KEY", "")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not set")
    model = os.getenv("CHANNEL_MODEL") or os.getenv("OPENROUTER_MODEL") or "openai/gpt-4o"
    resp = http_client.post(
        OPENROUTER_URL,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "response_format": {"type": "json_object"},
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    match = re.search(r"\{.*\}", content, re.DOTALL)
    if not match:
        raise ValueError("the model returned no JSON")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("the model returned JSON that is not an object")
    return data
