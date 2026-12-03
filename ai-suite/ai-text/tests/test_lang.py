"""Messages in the display language, and prompts that name it."""

import json
from pathlib import Path

import aitext
from ailang import Messages, check_catalog, extract, load_catalog
from aitext import assist, cliphistory
from aitext.llm import LlmConfig
from aitext.tasks import LANGUAGES, TRANSLATE_SYSTEM, detect_target, run, translate_instruction

PKG_DIR = Path(aitext.__file__).resolve().parent
CATALOG = PKG_DIR / "locales" / "ja.json"
VIA_VARIABLE = set(LANGUAGES.values())   # daemon.Popup: _(LANGUAGES[code])


def test_the_japanese_catalog_is_complete():
    assert check_catalog(PKG_DIR, CATALOG, extra=VIA_VARIABLE) == []
    # Its keys are what the AI translates at setup: nothing that the code no longer uses.
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    assert set(catalog) == extract(PKG_DIR) | VIA_VARIABLE
    assert load_catalog("aitext", "ja-JP") == catalog       # found inside the package


def test_messages_come_out_in_english_on_an_english_pc(monkeypatch):
    en = Messages("aitext", "en-US")
    assert en("Error: {error}", error="x") == "Error: x"
    assert Messages("aitext", "ja")("Error: {error}", error="x") == "エラー: x"
    monkeypatch.setattr(cliphistory, "_", en)
    assert cliphistory.ago(100, now=130) == "now" and cliphistory.ago(0, now=7200) == "2 h ago"


def test_translation_goes_into_the_display_language_or_back_to_english(monkeypatch):
    # Japanese: detected by kana, as before.
    assert detect_target("明日の会議は10時からです。", "ja-JP") == "en"
    assert detect_target("The meeting starts at 10.", "ja-JP") == "ja"
    # English display: always into English.
    assert detect_target("Le train part à 10 h.", "en-GB") == "en"
    # Other languages: the model applies the rule, told in the prompt.
    assert detect_target("The meeting starts at 10.", "fr-FR") is None
    monkeypatch.setenv("AISUITE_LANG", "fr-FR")
    rule = translate_instruction()
    assert rule == "Translate it into French; if it is already in French, translate it into English instead."
    seen = []
    run("translate", "Hello", LlmConfig(), ask=lambda c, s, u: seen.append(s) or "Bonjour")
    assert seen == [TRANSLATE_SYSTEM.format(instruction=rule)]
    assert rule in assist.image_prompt("translate") and "in French" in assist.image_prompt("explain")
    assert "Answer in French" in assist.chat_system()
    # --to still fixes the target.
    assert translate_instruction("de") == "Translate it into German."
    monkeypatch.setenv("AISUITE_LANG", "en-US")
    assert translate_instruction() == "Translate it into English."
