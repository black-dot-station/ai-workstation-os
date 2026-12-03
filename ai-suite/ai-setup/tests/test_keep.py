import json
import re
from pathlib import Path

import pytest

import ailang
from ailang import check_catalog
from aisetup import before, catalog, chat, keep, plan
from aisetup.keep import BY_ID, FEATURES

SUITE = Path(ailang.__file__).resolve().parents[2]
# The Atlas source: the repository the suite sits in, or atlas-src beside it.
_MISC = Path("package", "Executables", "AtlasModules", "Scripts", "Tweaks", "misc")
TWEAKS = next((root / _MISC for root in (SUITE.parent, SUITE.parent / "atlas-src") if (root / _MISC).is_dir()),
              SUITE.parent / _MISC)
needs_atlas = pytest.mark.skipif(not TWEAKS.is_dir(), reason="the Atlas source is not next to the suite")


def _names(psd1: str, key: str) -> set[str]:
    """Name = '...' entries inside the @( ... ) block of a key."""
    text = (TWEAKS / psd1).read_text(encoding="utf-8-sig")
    block = re.search(rf"^\s*{key}\s*=\s*@\((.*?)^\s*\)", text, re.S | re.M).group(1)
    return set(re.findall(r"Name\s*=\s*'([^']+)'", block))


def _disk_prefixes() -> set[str]:
    text = (TWEAKS / "apply-disk-reduction.ps1").read_text(encoding="utf-8-sig")
    block = re.search(r"\$capabilityPrefixes = @\((.*?)\)", text, re.S).group(1)
    return set(re.findall(r"'([^']+)'", block)) | {"Recall"}


@needs_atlas
def test_every_item_is_one_of_the_packages_cuts():
    toggles, services = _names("apply-memory-reduction.psd1", "Toggle"), _names("disable-ai-workstation-extras.psd1", "Services")
    for f in FEATURES:
        assert set(f.toggles) <= toggles, f.id
        assert set(f.services) <= services, f.id
        assert set(f.capabilities) <= _disk_prefixes(), f.id


@needs_atlas
def test_every_cut_can_be_kept():
    kept = lambda attr: {x for f in FEATURES for x in getattr(f, attr)}
    assert _names("apply-memory-reduction.psd1", "Toggle") == kept("toggles")
    assert _names("disable-ai-workstation-extras.psd1", "Services") - kept("services") == {"RetailDemo"}
    assert _disk_prefixes() == kept("capabilities")
    assert any(f.hypervisor for f in FEATURES)


def test_the_japanese_catalog_is_complete():
    extra = {f.label for f in FEATURES} | {f.ai for f in FEATURES if f.ai} | {before.HELP}
    extra |= {chat.HELP} | set(catalog.RISKY.values())      # passed to _() through a variable
    assert check_catalog(SUITE / "ai-setup" / "aisetup", SUITE / "ai-setup" / "aisetup" / "locales" / "ja.json", extra) == []


def test_plan_lists_what_to_keep(tmp_path):
    path = keep.write_plan(["bluetooth", "game-bar", "virtualization", "speech", "bluetooth"], tmp_path / "plan.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1 and data["features"] == ["bluetooth", "game-bar", "virtualization", "speech"]
    assert data["keep"]["toggles"] == ["Bluetooth", "FSOGameBar"]
    assert "XblAuthManager" in data["keep"]["services"] and data["keep"]["hypervisor"] is True
    assert data["keep"]["capabilities"] == ["Language.Speech~~~", "Language.TextToSpeech~~~"]
    assert keep.read_plan(path) == ["bluetooth", "game-bar", "virtualization", "speech"]
    with pytest.raises(KeyError):
        keep.make_plan(["defender"])


def test_parse_takes_known_ids_only():
    assert before.parse('{"reply": "OK", "keep": ["bluetooth", "defender"], "done": false}') == ("OK", ["bluetooth"], False)
    assert before.parse('text {"reply": "Done", "done": true} more') == ("Done", None, True)
    assert before.parse("just words") == ("just words", None, False)


def _talk(answers, replies, start=None):
    out, sent = [], []

    def llm(messages):
        sent.append(messages)
        return replies.pop(0)

    talk = before.Consultation(llm, start=start, ask=lambda prompt: answers.pop(0), out=out.append)
    return talk, talk.run(), out, sent


def test_the_conversation_keeps_what_the_ai_chose_and_asks_before_saving():
    talk, result, out, sent = _talk(
        ["Bluetoothのイヤホンを使います", "以上です", "y"],
        ['{"reply": "Bluetoothを残します。", "keep": ["bluetooth"], "done": false}',
         '{"reply": "では保存します。", "keep": ["bluetooth"], "done": true}'])
    assert result == ["bluetooth"]
    assert "Japanese" in sent[0][0]["content"] and "bluetooth:" in sent[0][0]["content"]
    assert "[Currently kept: bluetooth]" in sent[1][-1]["content"]
    assert any("Bluetooth（ワイヤレス" in line for line in out)


def test_commands_work_without_the_ai():
    talk, result, out, sent = _talk(["/keep printing", "/keep nope", "/drop printing", "/keep speech", "/done", "n",
                                     "/done", ""], [])
    assert result == ["speech"] and sent == []
    assert any("知らない" in line or "nope" in line for line in out)


def test_stopping_saves_nothing():
    def eof(prompt):
        raise EOFError

    talk = before.Consultation(lambda m: "", ask=eof, out=lambda s: None)
    assert talk.run() is None


def test_plan_command_with_keep_writes_the_plan(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ATLASAI_DIR", str(tmp_path))
    assert plan.main(["--keep", "bluetooth,printing"]) == 0
    assert json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))["features"] == ["bluetooth", "printing"]
    assert plan.main(["--keep", "bluetooth,defender"]) == 2
    assert plan.main(["--keep", ""]) == 0
    assert json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))["features"] == []
    assert "保存しました" in capsys.readouterr().out


def test_plan_command_needs_the_ai(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLASAI_DIR", str(tmp_path))
    monkeypatch.setattr(plan.llm, "detect", lambda config, explicit: None)
    assert plan.main([]) == 2
    assert not (tmp_path / "plan.json").exists()
