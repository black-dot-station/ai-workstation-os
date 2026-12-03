import json
from pathlib import Path

import pytest

import ailang
from ailang import (Messages, candidates, check_catalog, extract, extract_powershell, is_english, language_name,
                    load_catalog)
from ailang import translate as tr

SUITE = Path(ailang.__file__).resolve().parents[2]


@pytest.fixture
def lang_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AISUITE_LANG_DIR", str(tmp_path))
    return tmp_path


def test_candidates_go_from_specific_to_general():
    assert candidates("pt-BR") == ["pt-BR", "pt"]
    assert candidates("zh-TW") == ["zh-TW", "zh-Hant", "zh"]
    assert candidates("zh_CN") == ["zh-CN", "zh-Hans", "zh"]
    assert candidates("ja") == ["ja"]
    assert candidates("") == []


def test_language_names_for_the_prompts():
    assert language_name("ja-JP") == "Japanese"
    assert language_name("zh-HK") == "Traditional Chinese"
    assert language_name("pt-BR") == "Brazilian Portuguese"
    assert is_english("en-GB") and not is_english("ja")


def test_messages_use_the_shipped_catalog_and_fall_back_to_english():
    ja = Messages("windows", "ja-JP")
    assert ja("Removed: {path}", path="C:\\x") == "削除しました: C:\\x"
    assert ja("not a message") == "not a message"
    assert Messages("windows", "en-US")("Removed: {path}", path="x") == "Removed: x"
    assert Messages("no-such-package", "ja")("Hello") == "Hello"


def test_generated_catalog_is_used_and_a_broken_one_falls_back(lang_dir):
    (lang_dir / "windows.fr.json").write_text(json.dumps({
        "Removed: {path}": "Supprimé : {path}", "Copied to {path}": "Copié vers {chemin}"}), encoding="utf-8")
    fr = Messages("windows", "fr-FR")
    assert fr("Removed: {path}", path="a") == "Supprimé : a"
    assert fr("Copied to {path}", path="b") == "Copied to b"       # wrong placeholder: English


def test_shipped_entries_win_over_generated(lang_dir):
    (lang_dir / "windows.ja.json").write_text(json.dumps({"Stopped": "X", "only generated": "Y"}), encoding="utf-8")
    catalog = load_catalog("windows", "ja")
    assert catalog["Stopped"] == "停止しました" and catalog["only generated"] == "Y"


def test_extractors_find_literal_messages(tmp_path):
    (tmp_path / "a.py").write_text('_ = M()\nprint(_("Hello {n}", n=1), _(name), f(_("Bye")))\n', encoding="utf-8")
    (tmp_path / "b.ps1").write_text("Write-Host (T 'It''s {x}' @{ x = 1 })\nswitch ($a) { 0 { T 'ok' } }\n"
                                    "$s = $T 'no'; Get-T 'no'\n", encoding="utf-8")
    assert extract(tmp_path) == {"Hello {n}", "Bye"}
    assert extract_powershell(tmp_path) == {"It's {x}", "ok"}
    (tmp_path / "ja.json").write_text(json.dumps({"Hello {n}": "こんにちは", "Bye": "さようなら"}), encoding="utf-8")
    problems = check_catalog(tmp_path, tmp_path / "ja.json")
    assert "missing: \"It's {x}\"" in problems and "missing: 'ok'" in problems
    assert any(p.startswith("placeholders differ: 'Hello {n}'") for p in problems)


def test_the_powershell_catalog_is_complete():
    assert check_catalog(SUITE / "windows", SUITE / "windows" / "locales" / "ja.json") == []


def test_every_shipped_package_is_found():
    assert {"aisetup", "windows"} <= set(tr.shipped_packages(SUITE))


def test_translation_keeps_placeholders_and_skips_bad_answers(lang_dir):
    calls = []

    def fake(texts, language):
        calls.append(len(texts))
        if len(texts) > 1:
            return ["only one"]                    # wrong length: retried one by one
        text = texts[0]
        if text == "Removed: {path}":
            return ["Supprimé : {chemin}"]         # placeholder lost: dropped
        return [f"[{language}] {text}"]

    path = tr.translate_package("windows", "fr-FR", fake, batch=5, progress=lambda _: None)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert path.name == "windows.fr.json"
    assert data["Stopped"] == "[French] Stopped"
    assert "Removed: {path}" not in data
    assert calls[0] == 5 and 1 in calls
    # A second run only asks for what is still missing.
    calls.clear()
    tr.translate_package("windows", "fr-FR", fake, batch=500, progress=lambda _: None)
    assert calls == [1]                        # only the message that was dropped


def test_a_shipped_language_is_not_translated(lang_dir):
    assert tr.translate_package("windows", "ja-JP", lambda t, l: t, progress=lambda _: None) is None
    assert tr.generate("en-US", lambda t, l: t, progress=lambda _: None) == []


def test_the_ai_being_down_stops_the_translation(lang_dir):
    def down(texts, language):
        raise ConnectionRefusedError("no")

    with pytest.raises(OSError):
        tr.translate_package("windows", "de", down, progress=lambda _: None)


def test_no_two_powershell_messages_differ_only_in_case():
    # Windows PowerShell's ConvertFrom-Json refuses such a catalog entirely; common.ps1 reads it
    # with a case-sensitive parser now, but older copies of the scripts may not.
    for catalog in [SUITE / "windows" / "locales" / "ja.json"]:
        keys = json.loads(catalog.read_text(encoding="utf-8"))
        folded = {}
        for key in keys:
            assert key.lower() not in folded, f"{catalog}: {key!r} and {folded[key.lower()]!r}"
            folded[key.lower()] = key
