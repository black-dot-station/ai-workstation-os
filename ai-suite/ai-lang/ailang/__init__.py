"""Messages in the user's language.

Every tool writes its messages in English and looks them up through Messages:

    from ailang import Messages
    _ = Messages("aitext")                 # aitext/locales/<language>.json
    print(_("Indexed {n} files", n=3))

The language is the Windows display language; AISUITE_LANG overrides it (e.g. "fr",
"pt-BR", "en"). A package ships hand-written catalogs (Japanese); any other language
is translated once by the local AI during setup (`python -m ailang generate`) and saved
as <suite>/lang/<package>.<language>.json. A message with no translation is shown in
English, so a missing entry never breaks a tool.

A catalog is a JSON object from the English text to the translation. Placeholders such
as {n} stay as they are in every language.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path

SUITE_ROOT = Path(__file__).resolve().parents[2]
PLACEHOLDER = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")

# English names for the prompts ("Answer in Japanese."). Windows can name the rest.
NAMES = {
    "ar": "Arabic", "bg": "Bulgarian", "ca": "Catalan", "cs": "Czech", "da": "Danish", "de": "German",
    "el": "Greek", "en": "English", "es": "Spanish", "et": "Estonian", "fa": "Persian", "fi": "Finnish",
    "fr": "French", "he": "Hebrew", "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian", "id": "Indonesian",
    "it": "Italian", "ja": "Japanese", "ko": "Korean", "lt": "Lithuanian", "lv": "Latvian", "ms": "Malay",
    "nb": "Norwegian Bokmål", "nl": "Dutch", "pl": "Polish", "pt": "Portuguese", "pt-BR": "Brazilian Portuguese",
    "pt-PT": "European Portuguese", "ro": "Romanian", "ru": "Russian", "sk": "Slovak", "sl": "Slovenian",
    "sr": "Serbian", "sv": "Swedish", "th": "Thai", "tr": "Turkish", "uk": "Ukrainian", "vi": "Vietnamese",
    "zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese",
}
# Windows region tags whose script isn't in the tag.
CHINESE = {"zh-tw": "zh-Hant", "zh-hk": "zh-Hant", "zh-mo": "zh-Hant", "zh-cn": "zh-Hans", "zh-sg": "zh-Hans"}


def _windows_language() -> str | None:
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    buffer = ctypes.create_unicode_buffer(85)
    lcid = kernel32.GetUserDefaultUILanguage()
    if kernel32.LCIDToLocaleName(lcid, buffer, len(buffer), 0):
        return buffer.value
    return None


def system_language() -> str:
    """BCP 47 tag of the display language, e.g. "ja-JP"; "en" when unknown."""
    override = os.environ.get("AISUITE_LANG", "").strip()
    if override:
        return override
    if sys.platform == "win32":
        try:
            found = _windows_language()
            if found:
                return found
        except (OSError, AttributeError):
            pass
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "").split(".")[0].replace("_", "-")
        if value and value not in ("C", "POSIX"):
            return value
    return "en"


def candidates(tag: str) -> list[str]:
    """Catalog names to try, most specific first: zh-Hant-TW -> zh-Hant-TW, zh-Hant, zh."""
    tag = tag.strip().replace("_", "-")
    if not tag:
        return []
    out = []
    script = CHINESE.get(tag.lower())
    parts = tag.split("-")
    for n in range(len(parts), 0, -1):
        name = "-".join(parts[:n])
        if n == 1 and script:
            out.append(script)
        out.append(name)
    return list(dict.fromkeys(out))


def is_english(tag: str) -> bool:
    return tag.lower().split("-")[0] == "en"


def language_name(tag: str | None = None) -> str:
    """English name of the language, for telling the AI which language to answer in."""
    tag = tag or system_language()
    for name in candidates(tag):
        if name in NAMES:
            return NAMES[name]
    if sys.platform == "win32":
        try:
            import ctypes

            buffer = ctypes.create_unicode_buffer(128)
            if ctypes.WinDLL("kernel32").GetLocaleInfoEx(tag, 0x00001001, buffer, len(buffer)):
                return buffer.value
        except (OSError, AttributeError):
            pass
    return tag


def generated_dir() -> Path:
    return Path(os.environ.get("AISUITE_LANG_DIR") or SUITE_ROOT / "lang")


def _read(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}


def package_dir(package: str) -> Path:
    """Folder that holds <package>/locales; "windows" is the suite's PowerShell folder."""
    if package == "windows":
        return SUITE_ROOT / "windows"
    import importlib.util

    spec = importlib.util.find_spec(package)
    if spec is None or not spec.submodule_search_locations:
        raise ModuleNotFoundError(package)
    return Path(list(spec.submodule_search_locations)[0])


def load_catalog(package: str, tag: str) -> dict[str, str]:
    """Shipped entries first, then the ones the AI translated, for the closest language."""
    if is_english(tag):
        return {}
    shipped_root = package_dir(package) / "locales"
    for name in candidates(tag):
        shipped = _read(shipped_root / f"{name}.json")
        generated = _read(generated_dir() / f"{package}.{name}.json")
        if shipped or generated:
            return {**generated, **shipped}
    return {}


def source_messages(package: str) -> list[str]:
    """The English messages of a package: the keys of its complete Japanese catalog."""
    return list(_read(package_dir(package) / "locales" / "ja.json"))


class Messages:
    """_("English text", name=value) -> the text in the user's language, formatted."""

    def __init__(self, package: str, lang: str | None = None) -> None:
        self.package, self._lang, self._catalog = package, lang, None

    @property
    def lang(self) -> str:
        return self._lang or system_language()

    def _load(self) -> dict[str, str]:
        if self._catalog is None:
            try:
                self._catalog = load_catalog(self.package, self.lang)
            except ModuleNotFoundError:
                self._catalog = {}
        return self._catalog

    def reload(self, lang: str | None = None) -> None:
        self._lang, self._catalog = lang, None

    def __call__(self, text: str, /, **values) -> str:
        translated = self._load().get(text, text)
        if not values:
            return translated
        try:
            return translated.format(**values)
        except (KeyError, IndexError, ValueError):   # a broken translation: fall back to English
            return text.format(**values)


def extract(source_dir: Path, name: str = "_") -> set[str]:
    """English messages used in the .py files under source_dir: _("...") with a literal string."""
    found: set[str] = set()
    for path in sorted(Path(source_dir).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.add(node.args[0].value)
    return found


POWERSHELL_T = re.compile(r"(?<![\w$-])T '((?:[^']|'')*)'")


def extract_powershell(source_dir: Path) -> set[str]:
    """English messages used in the .ps1 files under source_dir: T 'literal'."""
    found: set[str] = set()
    for path in sorted(Path(source_dir).rglob("*.ps1")):
        text = path.read_text(encoding="utf-8-sig")
        found.update(m.replace("''", "'") for m in POWERSHELL_T.findall(text))
    return found


def check_catalog(source_dir: Path, catalog_path: Path, extra: set[str] = frozenset()) -> list[str]:
    """Problems with a shipped catalog: messages without a translation, placeholders that differ.

    extra: messages passed through a variable, which extract() can't see.
    """
    catalog = _read(catalog_path)
    used = extract(source_dir) | extract_powershell(source_dir) | set(extra)
    problems = [f"missing: {m!r}" for m in sorted(used - set(catalog))]
    for english, translated in catalog.items():
        if sorted(PLACEHOLDER.findall(english)) != sorted(PLACEHOLDER.findall(translated)):
            problems.append(f"placeholders differ: {english!r} -> {translated!r}")
    return problems
