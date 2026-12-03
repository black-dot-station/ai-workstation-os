"""Ask a local LLM server. Ollama frees the model `keep_alive` after the answer."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from ailang import language_name

from . import _
from .rules import Analysis, start_name

# Thinking models may still put their reasoning in the answer.
_THINK = re.compile(r"<think>.*?</think>\s*", re.S)

# {language}: the user's display language, filled in when asking.
SYSTEM = """You are an expert at diagnosing Windows problems.
The PC runs Windows 11 with many services and features turned off by AtlasOS and custom changes, and is used to run local AI on an NVIDIA GPU.

Rules:
- Base everything only on the evidence given (the rule findings, the changed services, the event log). When you guess, say that it is a guess.
- Above all, answer which change is the cause. If the problem has nothing to do with the changes (hardware, a driver, a bug in the app itself), say so plainly.
- Take the fix commands from the revert commands in the evidence. When you write a new command, say whether it needs administrator rights and a restart.
- If the evidence isn't enough, say what to check next.
- Answer briefly, in {language}. Format: the headings Cause, Evidence, Fix and How to check, written in {language}."""


def system_prompt() -> str:
    return SYSTEM.format(language=language_name(_.lang))


def build_prompt(symptom: str, analysis: Analysis, snapshot: dict, max_changed: int = 60) -> str:
    """The evidence for the LLM, in the user's language (also what --show-prompt prints)."""
    lines = ["## " + _("Symptom (the user's description)"),
             (symptom.strip() or _("(No description. Check everything.)")) + "\n"]

    os_info = snapshot.get("os") or {}
    gpu = snapshot.get("gpu") or {}
    lines.append("## PC")
    lines.append(f"- OS: {os_info.get('caption', '?')} build {os_info.get('build', '?')}")
    if gpu:
        lines.append(f"- GPU: {gpu.get('name')} driver {gpu.get('driver')}, "
                     f"VRAM {gpu.get('vram_free_mib')}/{gpu.get('vram_total_mib')} MiB free")
    defender = _("present") if snapshot.get("defender_present") else _("none (removed)")
    lines.append("- " + _("Hypervisor: {hypervisor}, Defender: {defender}",
                          hypervisor=snapshot.get("hypervisor"), defender=defender))
    lines.append("- " + _("Period checked: the last {hours} hours", hours=snapshot.get("hours", "?")) + "\n")

    lines.append("## " + _("Rule findings"))
    if not analysis.findings:
        lines.append(_("(none)"))
    for f in analysis.findings:
        lines.append(f"- [{f.severity}] {f.title}" + (" " + _("last: {time}", time=f.last_seen) if f.last_seen else ""))
        if f.detail:
            lines.append(f"  {f.detail}")
        for fix in f.fixes:
            lines.append("  " + _("To revert: {command}", command=fix))
    lines.append("")

    lines.append("## " + _("Services changed from the Windows defaults (now ← default: role)"))
    for c in analysis.changed[:max_changed]:
        now = start_name(c["start"]) or c["start"]
        default = (start_name(c["default"]) or c["default"]) if c["default"] is not None else _("unknown")
        lines.append(f"- {c['name']}: {now} ← {default}" + (f": {c['effect']}" if c["effect"] else ""))
    if len(analysis.changed) > max_changed:
        lines.append("- " + _("{count} more", count=len(analysis.changed) - max_changed))
    lines.append("")

    lines.append("## " + _("Repeated errors the rules don't explain"))
    if not analysis.top_errors:
        lines.append(_("(none)"))
    for e in analysis.top_errors:
        lines.append("- " + _("{provider} ID {id} ×{count}, last {time}: {message}", provider=e["provider"],
                              id=e["id"], count=e["count"], time=e["last_seen"], message=e["message"]))
    return "\n".join(lines)


@dataclass
class LlmConfig:
    url: str = "http://127.0.0.1:11434"
    model: str = "bonsai-2:27b"
    api: str = "ollama"            # ollama | openai (llama.cpp server, LM Studio, vLLM)
    keep_alive: str = "30s"        # Ollama: unload the model this long after answering
    num_ctx: int = 8192
    think: bool | None = False     # Ollama: skip the reasoning pass of thinking models (faster); None = model default
    timeout: float = 600.0


def ask(config: LlmConfig, prompt: str) -> str:
    messages = [{"role": "system", "content": system_prompt()}, {"role": "user", "content": prompt}]
    if config.api == "ollama":
        url = config.url.rstrip("/") + "/api/chat"
        body = {"model": config.model, "messages": messages, "stream": False,
                "keep_alive": config.keep_alive, "options": {"num_ctx": config.num_ctx, "temperature": 0.2}}
    elif config.api == "openai":
        url = config.url.rstrip("/") + "/v1/chat/completions"
        body = {"model": config.model, "messages": messages, "temperature": 0.2}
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
            raise RuntimeError(_("LLM server answered {code}: {detail}", code=error.code, detail=detail))
        except urllib.error.URLError as error:
            raise RuntimeError(_("No LLM server at {url} ({reason}). Start Ollama, or pass --url.",
                                 url=config.url, reason=error.reason))
    answer = data["message"]["content"] if config.api == "ollama" else data["choices"][0]["message"]["content"]
    return _THINK.sub("", answer or "").strip()
