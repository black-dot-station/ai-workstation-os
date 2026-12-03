"""Local LLM: Ollama, or any OpenAI-compatible server (Strata, llama.cpp server, LM Studio)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from ailang import Messages

_ = Messages("aisetup")

OLLAMA_URL = "http://127.0.0.1:11434"
STRATA_URL = "http://127.0.0.1:8080"   # Strata's default; its OpenAI API is under /v1


# Thinking models may still put their reasoning in the answer.
_THINK = re.compile(r"<think>.*?</think>\s*", re.S)

@dataclass
class LlmConfig:
    url: str = OLLAMA_URL
    model: str = "bonsai-2:27b"
    api: str = "ollama"            # ollama | openai
    keep_alive: str = "5m"         # Ollama keeps the model while you chat; unload() frees it at the end
    num_ctx: int = 16384           # the action list is long
    think: bool | None = False     # Ollama: skip the reasoning pass of thinking models (faster); None = model default
    timeout: float = 600.0

    @classmethod
    def from_env(cls, **overrides) -> "LlmConfig":
        env = os.environ.get   # tool-specific variables first, then the suite-wide ones
        config = cls(
            url=env("AISETUP_LLM_URL") or env("AISUITE_LLM_URL") or cls.url,
            model=env("AISETUP_MODEL") or env("AISUITE_MODEL") or cls.model,
            api=env("AISETUP_API") or env("AISUITE_API") or cls.api,
        )
        for key, value in overrides.items():
            if value is not None:
                setattr(config, key, value)
        return config


def _request(url: str, body: dict | None = None, timeout: float = 5.0) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"},
                                     method="POST" if body is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def detect(config: LlmConfig, explicit: bool) -> LlmConfig | None:
    """The configured server if it answers; without --url/--api, Ollama then Strata."""
    candidates = [config] if explicit else [
        config, LlmConfig(url=STRATA_URL, api="openai", model="", num_ctx=config.num_ctx)]
    for candidate in candidates:
        try:
            if candidate.api == "ollama":
                tags = _request(candidate.url.rstrip("/") + "/api/tags")
                names = [m.get("name", "") for m in tags.get("models", [])]
                if not names:
                    continue          # Ollama runs but has no model yet
                have = candidate.model in names or f"{candidate.model}:latest" in names
                if not have and not explicit:
                    candidate.model = names[0]
                return candidate
            models = _request(candidate.url.rstrip("/") + "/v1/models")
            if not candidate.model:
                ids = [m.get("id") for m in models.get("data", []) if m.get("id")]
                candidate.model = ids[0] if ids else "local"
            return candidate
        except (urllib.error.URLError, OSError, ValueError):
            continue
    return None


def chat(config: LlmConfig, messages: list[dict]) -> str:
    if config.api == "ollama":
        url = config.url.rstrip("/") + "/api/chat"
        body = {"model": config.model, "messages": messages, "stream": False, "format": "json",
                "keep_alive": config.keep_alive, "options": {"num_ctx": config.num_ctx, "temperature": 0.1}}
    elif config.api == "openai":
        url = config.url.rstrip("/") + "/v1/chat/completions"
        body = {"model": config.model, "messages": messages, "temperature": 0.1}
    else:
        raise ValueError(f"unknown api '{config.api}'")
    if config.api == "ollama" and config.think is not None:
        body["think"] = config.think
    for attempt in range(2):
        try:
            data = _request(url, body, timeout=config.timeout)
            break
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:300]
            if attempt == 0 and "think" in body and "think" in detail.lower():
                del body["think"]   # a model without thinking support: ask again without the flag
                continue
            raise RuntimeError(_("LLM server error {code}: {detail}", code=error.code, detail=detail))
        except urllib.error.URLError as error:
            raise RuntimeError(_("Can't reach the LLM server ({url}): {reason}", url=config.url, reason=error.reason))
    answer = data["message"]["content"] if config.api == "ollama" else data["choices"][0]["message"]["content"]
    return _THINK.sub("", answer or "").strip()


def unload(config: LlmConfig) -> None:
    """Free the model's VRAM now instead of after keep_alive (Ollama only)."""
    if config.api != "ollama":
        return
    try:
        _request(config.url.rstrip("/") + "/api/generate", {"model": config.model, "keep_alive": 0}, timeout=10)
    except (urllib.error.URLError, OSError, ValueError):
        pass


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def parse_reply(text: str) -> tuple[str, list[dict]]:
    """{"reply": ..., "actions": [{"id": ..., "args": [...]}]} -> (reply, actions).

    Anything that isn't that JSON is shown as the reply, with no actions."""
    cleaned = _FENCE.sub("", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return text.strip(), []
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        return text.strip(), []
    if not isinstance(data, dict):
        return text.strip(), []
    reply = str(data.get("reply") or "").strip()
    actions = []
    for item in data.get("actions") or []:
        if isinstance(item, str):
            item = {"id": item}
        if isinstance(item, dict) and item.get("id"):
            args = item.get("args") or []
            if isinstance(args, str):
                args = [args]
            actions.append({"id": str(item["id"]).strip(), "args": [str(a) for a in args if str(a).strip()]})
    return reply, actions
