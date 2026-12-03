"""Local LLM client (Ollama, or an OpenAI-compatible server)."""

from __future__ import annotations

import json
import re
import os
import urllib.error
import urllib.request
from dataclasses import dataclass


# Thinking models may still put their reasoning in the answer.
_THINK = re.compile(r"<think>.*?</think>\s*", re.S)

@dataclass
class LlmConfig:
    url: str = "http://127.0.0.1:11434"
    model: str = "bonsai-2:27b"
    api: str = "ollama"            # ollama | openai (llama.cpp server, LM Studio, vLLM)
    keep_alive: str = "2m"         # Ollama frees the model this long after the last request
    num_ctx: int = 8192
    think: bool | None = False     # Ollama: skip the reasoning pass of thinking models (faster); None = model default
    timeout: float = 300.0

    @classmethod
    def from_env(cls, **overrides) -> "LlmConfig":
        env = os.environ.get   # tool-specific variables first, then the suite-wide ones
        config = cls(
            url=env("AITEXT_LLM_URL") or env("AISUITE_LLM_URL") or cls.url,
            model=env("AITEXT_MODEL") or env("AISUITE_MODEL") or cls.model,
            api=env("AITEXT_API") or env("AISUITE_API") or cls.api,
            keep_alive=os.environ.get("AITEXT_KEEP_ALIVE", cls.keep_alive),
        )
        for key, value in overrides.items():
            if value is not None:
                setattr(config, key, value)
        return config


def chat(config: LlmConfig, system: str, user: str) -> str:
    return chat_messages(config, [{"role": "system", "content": system}, {"role": "user", "content": user}])


def chat_messages(config: LlmConfig, messages: list[dict]) -> str:
    """A whole conversation. A message may carry "images": [base64 PNG, ...] for vision models."""
    if config.api == "openai":
        messages = [_openai_message(m) for m in messages]
    if config.api == "ollama":
        url = config.url.rstrip("/") + "/api/chat"
        body = {"model": config.model, "messages": messages, "stream": False,
                "keep_alive": config.keep_alive, "options": {"num_ctx": config.num_ctx, "temperature": 0.1}}
    elif config.api == "openai":
        url = config.url.rstrip("/") + "/v1/chat/completions"
        body = {"model": config.model, "messages": messages, "temperature": 0.1}
    else:
        raise ValueError(f"unknown api '{config.api}'")
    if config.api == "ollama" and config.think is not None:
        body["think"] = config.think
    for attempt in range(2):
        request = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=config.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            if attempt == 0 and "think" in body and "think" in detail.lower():
                del body["think"]   # a model without thinking support: ask again without the flag
                continue
            raise RuntimeError(f"LLM server answered {error.code}: {detail}")
        except urllib.error.URLError as error:
            raise RuntimeError(f"No LLM server at {config.url} ({error.reason}). Start Ollama, or set AISUITE_LLM_URL.")
    answer = data["message"]["content"] if config.api == "ollama" else data["choices"][0]["message"]["content"]
    return _THINK.sub("", answer or "").strip()


def _openai_message(message: dict) -> dict:
    images = message.get("images")
    if not images:
        return message
    parts = [{"type": "text", "text": message.get("content", "")}]
    parts += [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b}"}} for b in images]
    return {"role": message["role"], "content": parts}
