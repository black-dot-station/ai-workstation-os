"""Translate the shipped catalogs into a language the suite doesn't ship, with the local AI.

The English messages of a package are the keys of its Japanese catalog (which must be
complete). They go to Ollama in small batches; a translation that loses or adds a
placeholder ({n}) is dropped, so that message stays English.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Callable

from . import (NAMES, PLACEHOLDER, SUITE_ROOT, _read, candidates, generated_dir, is_english, language_name,
               package_dir)

Translator = Callable[[list[str], str], list[str]]
THINK = re.compile(r"<think>.*?</think>", re.S)

PROMPT = """You translate the user interface of a Windows app into {language}.
Translate every string of the JSON array the user sends, in order.
- Keep placeholders such as {{name}} exactly as they are.
- Keep keyboard shortcuts (Ctrl+Alt+P), commands, file paths, URLs, option names (--keep)
  and product names (Windows, Ollama, Atlas, Bluetooth, NVIDIA) unchanged.
- Keep leading spaces, line breaks and the punctuation style of each string.
- Use the words Windows itself uses in {language}, short and plain.
Reply with JSON only: {{"translations": ["...", "..."]}} with exactly as many strings."""


def shipped_packages(root: Path = SUITE_ROOT) -> list[str]:
    """Packages with a shipped Japanese catalog, plus "windows" for the PowerShell scripts."""
    names = sorted(p.parent.parent.name for p in root.glob("*/*/locales/ja.json"))
    if (root / "windows" / "locales" / "ja.json").exists():
        names.append("windows")
    return names


def catalog_name(tag: str) -> str:
    """File name for a language: the closest one with a known name (fr-FR -> fr, pt-BR -> pt-BR)."""
    names = candidates(tag)
    return next((n for n in names if n in NAMES), names[-1] if names else tag)


def ollama_translator(url: str | None = None, model: str | None = None, timeout: float = 600) -> Translator:
    url = (url or os.environ.get("AISUITE_LLM_URL") or "http://127.0.0.1:11434").rstrip("/")
    model = model or os.environ.get("AISUITE_MODEL") or "bonsai-2:27b"

    def translate(texts: list[str], language: str) -> list[str]:
        body = {
            "model": model, "stream": False, "format": "json", "options": {"temperature": 0.2},
            "messages": [{"role": "system", "content": PROMPT.format(language=language)},
                         {"role": "user", "content": json.dumps(texts, ensure_ascii=False)}],
        }
        request = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            content = json.loads(response.read().decode("utf-8"))["message"]["content"]
        data = json.loads(THINK.sub("", content).strip())
        out = data.get("translations") if isinstance(data, dict) else data
        return [str(t) for t in out] if isinstance(out, list) else []

    return translate


def _usable(english: str, translated: str) -> bool:
    return bool(translated.strip()) and sorted(PLACEHOLDER.findall(english)) == sorted(PLACEHOLDER.findall(translated))


def has_shipped(package: str, tag: str) -> bool:
    """A hand-written catalog for this language comes with the package."""
    shipped = package_dir(package) / "locales"
    return any((shipped / f"{n}.json").exists() for n in candidates(tag))


def translate_package(package: str, tag: str, translate: Translator, batch: int = 20,
                      progress: Callable[[str], None] = print) -> Path | None:
    """Writes <lang dir>/<package>.<language>.json with the messages still missing; None if nothing to do."""
    if has_shipped(package, tag):
        return None
    shipped = package_dir(package) / "locales"
    source = list(_read(shipped / "ja.json"))
    path = generated_dir() / f"{package}.{catalog_name(tag)}.json"
    done = _read(path)
    todo = [m for m in source if m not in done]
    language = language_name(tag)
    for start in range(0, len(todo), batch):
        chunk = todo[start:start + batch]
        progress(f"  {package}: {start + len(chunk)}/{len(todo)}")
        # A bad answer (not the JSON asked for) is retried one message at a time; the AI not
        # answering at all (OSError) stops the translation, and what is done so far stays.
        try:
            result = translate(chunk, language)
        except (ValueError, KeyError, TypeError):
            result = []
        if len(result) != len(chunk):
            result = []
            for text in chunk:
                try:
                    one = translate([text], language)
                except (ValueError, KeyError, TypeError):
                    one = []
                result.append(one[0] if len(one) == 1 else "")
        for english, translated in zip(chunk, result):
            if _usable(english, translated):
                done[english] = translated
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(done, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return path


def generate(tag: str, translate: Translator, progress: Callable[[str], None] = print) -> list[Path]:
    if is_english(tag):
        return []
    written = []
    for package in shipped_packages():
        path = translate_package(package, tag, translate, progress=progress)
        if path is not None:
            written.append(path)
    return written
