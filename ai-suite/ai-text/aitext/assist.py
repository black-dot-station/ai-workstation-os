"""Chat, questions about your own files, and reading images: the parts that don't need Windows."""

from __future__ import annotations

import base64
import io
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from ailang import Messages, language_name

from .llm import LlmConfig, chat_messages
from .tasks import translate_instruction

_ = Messages("aitext")

SEARCH_URL = "http://127.0.0.1:8765"   # aisearch's server

# The prompts are filled in when they are sent ({language}: the display language).
CHAT_SYSTEM = (
    "You are an assistant running on the user's Windows PC. Answer in {language}, briefly and concretely. "
    "If an image is attached, it is the user's screen right now: base your answer on what it shows. "
    "If you don't know something, say that you don't know."
)

FILES_SYSTEM = (
    "Answer the question in {language}, using only the passages taken from files on the user's PC. "
    "After each sentence, add the number of the passage it is based on, like [1]. "
    "If the passages don't contain the answer, reply \"{not_found}\" and don't fill the gap with guesses."
)

IMAGE_PROMPTS = {
    "ocr": "Write out the text in the image exactly as it is, character for character. Don't correct spelling, "
           "grammar or wording, even where the text looks wrong. Keep the line breaks and layout as close to "
           "the original as you can, and don't add any explanation or preamble.",
    "translate": "Read the text in the image. {translation} Write only the translation.",
    "explain": "Briefly describe in {language} what the image shows. If there is an error or a warning, "
               "say what it means and what to do next.",
}


_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+", re.M)
_BULLET = re.compile(r"^([ \t]*)[*-][ \t]+", re.M)


def plain_text(answer: str) -> str:
    """A model's answer for a plain text box, where Markdown shows as is: ** and # go, and * or -
    bullets become •."""
    text = _BOLD.sub(lambda m: m.group(1) or m.group(2), answer)
    text = _HEADING.sub("", text)
    return _BULLET.sub(lambda m: m.group(1) + "• ", text)


def chat_system() -> str:
    return CHAT_SYSTEM.format(language=language_name())


def files_system() -> str:
    return FILES_SYSTEM.format(language=language_name(), not_found=_("Not found"))


def image_prompt(mode: str) -> str:
    return IMAGE_PROMPTS[mode].format(language=language_name(), translation=translate_instruction())


def png_base64(image, max_side: int = 1600, strip: int = 300) -> str:
    """A Pillow image as base64 PNG, shrunk so the longest side is at most max_side. A thin one (a line
    or two dragged around on the screen: shorter side under strip) is instead enlarged up to 3 times,
    to at most twice max_side, because the model misreads small text, digits above all ("3時" as "2時"
    on a 4K screen); it stays small in pixels all the same."""
    longest = max(image.size)
    if min(image.size) < strip:
        scale = min(3.0, 2 * max_side / longest)
    else:
        scale = min(1.0, max_side / longest)
    if abs(scale - 1.0) > 0.05:
        from PIL import Image
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                             Image.LANCZOS if scale > 1 else Image.BICUBIC)
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG", optimize=False)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def read_image(config: LlmConfig, image_b64: str, mode: str = "ocr") -> str:
    prompt = image_prompt(mode)
    return chat_messages(config, [{"role": "user", "content": prompt, "images": [image_b64]}])


def search_url() -> str:
    return (os.environ.get("AITEXT_SEARCH_URL") or SEARCH_URL).rstrip("/")


def find_passages(question: str, limit: int = 6, url: str | None = None) -> list[dict]:
    query = urllib.parse.urlencode({"q": question, "limit": limit})
    try:
        with urllib.request.urlopen(f"{url or search_url()}/passages?{query}", timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise RuntimeError(_("Search server error {code}: {detail}",
                             code=error.code, detail=error.read().decode("utf-8", "replace")[:200]))
    except urllib.error.URLError as error:
        raise RuntimeError(_("Can't reach the search server ({url}): {reason}. "
                             "Check with aisuite.ps1 status that search is running.",
                             url=url or search_url(), reason=error.reason))
    return data.get("passages", [])


def files_prompt(question: str, passages: list[dict], max_chars: int = 1500) -> tuple[str, list[str]]:
    """The question with its passages, numbered by file so [1] always means the same file."""
    sources: list[str] = []
    for p in passages:
        if p["path"] not in sources:
            sources.append(p["path"])
    ordered = sorted(passages, key=lambda p: sources.index(p["path"]))
    blocks = [f"[{sources.index(p['path']) + 1}] {p['path']}\n{p['text'][:max_chars]}" for p in ordered]
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}", sources


def ask_files(config: LlmConfig, question: str, url: str | None = None) -> tuple[str, list[tuple[int, str]]]:
    """Answer from the semantic-search index. Returns (answer, [(number, path)] it cites)."""
    passages = find_passages(question, url=url)
    if not passages:
        return _("The index has no documents. Build it first with aisearch index."), []
    prompt, sources = files_prompt(question, passages)
    answer = chat_messages(config, [{"role": "system", "content": files_system()}, {"role": "user", "content": prompt}])
    return answer, cited(answer, sources)


def cited(answer: str, sources: list[str]) -> list[tuple[int, str]]:
    """Only the sources the answer refers to, as (number, path)."""
    numbers = sorted({int(n) for n in re.findall(r"\[(\d{1,2})\]", answer)})
    return [(n, sources[n - 1]) for n in numbers if 1 <= n <= len(sources)]


class Conversation:
    """One chat: the history goes back to the model each turn, so it remembers the conversation."""

    def __init__(self, config: LlmConfig, max_turns: int = 12) -> None:
        self.config = config
        self.max_turns = max_turns
        self.messages: list[dict] = []

    def ask(self, text: str, image_b64: str | None = None, selection: str | None = None) -> str:
        content = text
        if selection:
            content = f"Selected text:\n{selection}\n\n{text}"
        message: dict = {"role": "user", "content": content}
        if image_b64:
            message["images"] = [image_b64]
        history = self.messages[-(self.max_turns * 2):]
        # Only the newest screenshot is sent again: older ones cost time and memory for little.
        history = [{k: v for k, v in m.items() if k != "images"} for m in history]
        answer = chat_messages(self.config, [{"role": "system", "content": chat_system()}, *history, message])
        self.messages += [message, {"role": "assistant", "content": answer}]
        return answer

    def ask_files(self, question: str) -> tuple[str, list[tuple[int, str]]]:
        answer, sources = ask_files(self.config, question)
        self.messages += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        return answer, sources
