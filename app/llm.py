"""Provider-agnostic JSON LLM client (OpenAI-compatible or Anthropic). Every call's cost is recorded."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, Optional

import httpx

from .db import DB, utcnow
from .settings import Settings


class LLMError(RuntimeError):
    pass


def extract_json(text: str) -> Dict[str, Any]:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError(f"no JSON in model output: {text[:200]}")
        return json.loads(m.group(0))


class LLM:
    def __init__(self, s: Settings, db: DB, client: Optional[httpx.Client] = None):
        self.s, self.db = s, db
        self.c = client or httpx.Client(timeout=60)

    def json(self, system: str, user: str, kind: str, max_tokens: int = 8000) -> Dict[str, Any]:
        s = self.s
        if not s.llm_api_key:
            raise LLMError("LLM_API_KEY is not set")
        last = None
        models = [s.llm_model] + [m for m in os.environ.get("LLM_FALLBACK_MODELS", "").split(",") if m.strip()]
        for i in range(3 * len(models)):
            model = models[i % len(models)]
            try:
                if s.llm_provider == "anthropic":
                    r = self.c.post("https://api.anthropic.com/v1/messages",
                                    headers={"x-api-key": s.llm_api_key, "anthropic-version": "2023-06-01"},
                                    json={"model": model, "max_tokens": max_tokens, "system": system,
                                          "messages": [{"role": "user", "content": user}]})
                else:
                    r = self.c.post(s.llm_base_url.rstrip("/") + "/chat/completions",
                                    headers={"Authorization": f"Bearer {s.llm_api_key}"},
                                    json={"model": model, "temperature": 0, "max_tokens": max_tokens,
                                          "response_format": {"type": "json_object"},
                                          "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
                if r.status_code in (429, 500, 502, 503, 529):
                    last = f"{r.status_code}"
                    time.sleep(2 + i)
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:300]}")
                d = r.json()
                if s.llm_provider == "anthropic":
                    text = "".join(b.get("text", "") for b in d["content"])
                    ti, to = d["usage"]["input_tokens"], d["usage"]["output_tokens"]
                else:
                    text = d["choices"][0]["message"]["content"]
                    ti, to = d["usage"]["prompt_tokens"], d["usage"]["completion_tokens"]
                usd = (ti * s.llm_price_in + to * s.llm_price_out) / 1e6
                self.db.x("INSERT INTO costs(ts,day,kind,tokens_in,tokens_out,usd) VALUES(?,?,?,?,?,?)",
                          (utcnow(), utcnow()[:10], kind, ti, to, usd))
                try:
                    return extract_json(text)
                except (ValueError, LLMError) as e:
                    last = f"bad JSON: {e}"
                    continue
            except httpx.TransportError as e:
                last = str(e)
                time.sleep(2 + i)
        raise LLMError(f"LLM failed after retries: {last}")
