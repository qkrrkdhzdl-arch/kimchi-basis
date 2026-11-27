"""Optional language layer.

The agent's decisions are arithmetic. This module only writes the desk note that
sits next to a decision, using the numbers the engine already computed, and it is
called after the decision exists. If no model endpoint is configured, or the call
fails, the deterministic narration from `policy.narrate` is used instead. There is
no path from this module back into sizing.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

SYSTEM = (
    "You write a three sentence desk note for an automated crypto basis trading agent. "
    "Use only the numbers in the payload. Never add a price, a percentage or a claim that is not in it. "
    "State what the gap is, what it costs to trade, and what the agent did. Plain sentences, no advice, "
    "no exclamation marks, no rhetorical questions."
)


class Narrator:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: float = 8.0):
        self.base_url = (base_url or os.environ.get("BASIS_LLM_BASE") or "").rstrip("/")
        self.api_key = api_key or os.environ.get("BASIS_LLM_KEY") or ""
        self.model = model or os.environ.get("BASIS_LLM_MODEL") or ""
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    def explain(self, payload: dict) -> str | None:
        if not self.enabled:
            return None
        body = json.dumps({
            "model": self.model,
            "temperature": 0.2,
            "max_tokens": 180,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
        }).encode()
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                parsed = json.loads(response.read().decode())
            text = parsed["choices"][0]["message"]["content"].strip()
            return text[:600] or None
        except (urllib.error.URLError, TimeoutError, OSError, KeyError, IndexError,
                json.JSONDecodeError):
            return None
