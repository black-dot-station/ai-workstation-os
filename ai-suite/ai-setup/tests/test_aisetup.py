import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from aisetup import catalog, llm
from aisetup.chat import Session
from aisetup.run import Context, execute, make_plan, set_search_roots

# The Atlas source: the repository the suite sits in, or atlas-src beside it.
_SUITE = Path(__file__).resolve().parents[2]
ATLAS = next((r / "package" / "Executables" / "AtlasDesktop" for r in (_SUITE.parent, _SUITE.parent / "atlas-src")
              if (r / "package" / "Executables" / "AtlasDesktop").is_dir()),
             _SUITE.parent / "package" / "Executables" / "AtlasDesktop")


def fake_atlas(tmp_path: Path) -> Path:
    root = tmp_path / "AtlasDesktop"
    for rel, name, state in [
        ("6. Advanced Configuration/Services/Bluetooth/Enable Bluetooth (default).cmd", "Bluetooth", "Enable"),
        ("6. Advanced Configuration/Services/Bluetooth/Disable Bluetooth.cmd", "Bluetooth", "Disable"),
        ("7. Security/Mitigations/Disable All Mitigations.cmd", "Mitigations", "Disable"),
    ]:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('@echo off\ncall "%__APPDIR__%..\\AtlasModules\\Scripts\\Entry\\Invoke-AtlasToggleLauncher.cmd" '
                        f'{name} {state} "%~f0" %*\n', encoding="utf-8")
    return root


def make_session(actions, replies=(), answers=(), ctx=None):
    replies, answers, out = list(replies), list(answers), []
    seen = []

    def model(messages):
        seen.append(messages)
        return replies.pop(0)

    session = Session(actions, "state", ctx or Context(is_dir=lambda p: True), llm=model if replies else None,
                      ask=lambda prompt: answers.pop(0), out=out.append, dry_run=True)
    return session, out, seen


@pytest.mark.skipif(not ATLAS.is_dir(), reason="atlas-src not checked out")
def test_scan_real_atlas_desktop():
    actions = catalog.scan_atlas(ATLAS)
    assert len(actions) > 100
    bt = [a for a in actions if a.label == "Enable Bluetooth (default)"][0]
    assert bt.toggle == "Bluetooth" and bt.default and bt.group.endswith("Services/Bluetooth")
    mitigations = [a for a in actions if "Mitigations" in a.label][0]
    assert mitigations.warning
    text = catalog.catalog_text(actions + catalog.service_actions() + catalog.suite_actions())
    assert "Enable Bluetooth（Atlas既定）" in text and "WpnService" in text and "search-roots" in text


def test_ids_are_unique_and_services_described(tmp_path):
    actions = catalog.build(fake_atlas(tmp_path))
    ids = [a.id for a in actions]
    assert len(ids) == len(set(ids))
    wpn = catalog.search(actions, "wpnservice")[0]
    assert wpn.kind == "service" and "通知" in wpn.note
    assert f"{wpn.id}=WpnService［今: 無効］" in catalog.catalog_text(actions, {"services": {"WpnService": 4}})


def test_parse_reply_variants():
    assert llm.parse_reply('{"reply": "はい", "actions": [{"id": "a1"}]}') == ("はい", [{"id": "a1", "args": []}])
    assert llm.parse_reply('```json\n{"reply": "x", "actions": ["s2"]}\n```')[1] == [{"id": "s2", "args": []}]
    reply, actions = llm.parse_reply('{"reply": "r", "actions": [{"id": "search-roots", "args": "D:\\\\docs"}]}')
    assert actions == [{"id": "search-roots", "args": ["D:\\docs"]}]
    assert llm.parse_reply("ただの文章です") == ("ただの文章です", [])
    assert llm.parse_reply('{"reply": "壊れた", "actions": [') [1] == []


def test_ai_proposal_runs_only_after_yes(tmp_path):
    actions = catalog.build(fake_atlas(tmp_path))
    enable = [a for a in actions if a.label == "Enable Bluetooth (default)"][0]
    reply = json.dumps({"reply": "Bluetoothを戻します", "actions": [{"id": enable.id}]})
    session, out, _ = make_session(actions, replies=[reply], answers=["y"])
    session.handle("イヤホンを使いたい")
    assert any("Bluetoothを戻します" in line for line in out)
    assert any("完了" in line for line in out)
    assert "[実行結果]" in session.history[-1]["content"] and "成功" in session.history[-1]["content"]


def test_declined_and_unknown_actions_do_not_run(tmp_path):
    actions = catalog.build(fake_atlas(tmp_path))
    reply = json.dumps({"reply": "ok", "actions": [{"id": "a1"}, {"id": "rm-rf"}]})
    session, out, _ = make_session(actions, replies=[reply], answers=["n"])
    session.handle("何か")
    result = session.history[-1]["content"]
    assert "取りやめました" in result and "一覧にない操作" in result
    assert not any("完了" in line for line in out)


def test_readonly_result_goes_back_to_the_model(tmp_path, monkeypatch):
    import aisetup.run as run
    monkeypatch.setattr(run, "run_diagnosis", lambda: "[error] 印刷スプーラーが無効")
    actions = catalog.build(fake_atlas(tmp_path))
    replies = [json.dumps({"reply": "調べます", "actions": [{"id": "diag"}]}),
               json.dumps({"reply": "印刷が止まっています", "actions": []})]
    session, out, seen = make_session(actions, replies=replies)
    session.dry_run = False
    session.handle("印刷できない")
    assert len(seen) == 2
    assert "印刷スプーラーが無効" in seen[1][-1]["content"]
    assert any("印刷が止まっています" in line for line in out)


def test_plans_build_fixed_commands(tmp_path):
    actions = catalog.by_id(catalog.build(fake_atlas(tmp_path)))
    ctx = Context(is_dir=lambda p: p == r"D:\docs", service_defaults={"wpnservice": 2})
    atlas = make_plan(actions["a1"], ["&", "del", "x"], ctx)
    assert atlas.argv[1:3] == ["/c", "call"] and atlas.argv[3].endswith(".cmd") and atlas.args == []
    wpn = next(a for a in actions.values() if a.target == "WpnService")
    service = make_plan(wpn, [], ctx)
    assert "RunAs" in service.argv[-1] and "'/d','2'" in service.argv[-1]
    clipboard = next(a for a in actions.values() if a.target == "cbdhsvc")
    assert "'/d','3'" in make_plan(clipboard, [], ctx).argv[-1]
    with pytest.raises(ValueError):
        make_plan(actions["search-roots"], [r"D:\missing"], ctx)
    with pytest.raises(ValueError):
        make_plan(actions["llm-model"], ["qwen'; rm -rf /"], ctx)
    assert "gemma4:12b" in make_plan(actions["llm-model"], ["gemma4:12b"], ctx).argv[-1]


def test_set_search_roots_rewrites_config(tmp_path):
    from aisearch.config import load, write_default
    path = write_default(tmp_path / "config.toml")
    set_search_roots(path, [r"D:\docs", r"E:\work's"])
    assert load(path).roots == [r"D:\docs", r"E:\work's"]
    set_search_roots(path, [r"F:\x"])
    assert load(path).roots == [r"F:\x"]
    fresh = tmp_path / "new" / "config.toml"
    set_search_roots(fresh, [r"G:\y"])
    assert load(fresh).roots == [r"G:\y"]


def test_search_roots_plan_applies(tmp_path):
    actions = catalog.by_id(catalog.suite_actions())
    ctx = Context(is_dir=lambda p: True, search_config=tmp_path / "c.toml")
    ok, detail = execute(make_plan(actions["search-roots"], [r"D:\docs"], ctx))
    assert ok and "1 個" in detail


def test_commands_without_ai(tmp_path):
    actions = catalog.build(fake_atlas(tmp_path))
    session, out, _ = make_session(actions, answers=["y"])
    session.handle("Bluetooth戻して")
    assert "AIにつながっていません" in out[-1]
    session.handle("/list mitigations")
    assert any("Mitigations" in line and "※" in line for line in out)
    session.handle("/run a1")
    assert any("完了" in line for line in out)
    assert session.handle("/quit") is False


class _Ollama(BaseHTTPRequestHandler):
    calls: list = []

    def log_message(self, *args):
        pass

    def _send(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"models": [{"name": "bonsai-2:27b"}]})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Ollama.calls.append((self.path, payload))
        self._send({"message": {"content": '{"reply": "hi", "actions": []}'}})


def test_ollama_detect_chat_and_unload():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ollama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        config = llm.detect(llm.LlmConfig(url=url), explicit=True)
        assert config is not None and config.model == "bonsai-2:27b"
        assert llm.parse_reply(llm.chat(config, [{"role": "user", "content": "x"}]))[0] == "hi"
        llm.unload(config)
        (chat_path, chat_body), (unload_path, unload_body) = _Ollama.calls[-2:]
        assert chat_path == "/api/chat" and chat_body["format"] == "json" and chat_body["keep_alive"] == "5m"
        assert chat_body["think"] is False
        assert unload_path == "/api/generate" and unload_body["keep_alive"] == 0
    finally:
        server.shutdown()


def test_detect_returns_none_without_server():
    assert llm.detect(llm.LlmConfig(url="http://127.0.0.1:9"), explicit=True) is None


class _OpenAI(_Ollama):
    def do_GET(self):
        self._send({"data": [{"id": "strata-model"}]})

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Ollama.calls.append((self.path, payload))
        self._send({"choices": [{"message": {"content": '{"reply": "strata", "actions": []}'}}]})


def test_falls_back_to_openai_compatible_server(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAI)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(llm, "STRATA_URL", f"http://127.0.0.1:{server.server_port}")
        config = llm.detect(llm.LlmConfig(url="http://127.0.0.1:9"), explicit=False)
        assert config.api == "openai" and config.model == "strata-model"
        assert llm.parse_reply(llm.chat(config, [{"role": "user", "content": "x"}]))[0] == "strata"
        assert _Ollama.calls[-1][0] == "/v1/chat/completions"
        llm.unload(config)   # nothing to unload on an OpenAI-compatible server
    finally:
        server.shutdown()


def test_suite_wide_model_setting(monkeypatch):
    from aidiag import cli as diag_cli
    from aitext.llm import LlmConfig as TextConfig
    monkeypatch.setenv("AISUITE_MODEL", "suite-model")
    monkeypatch.delenv("AITEXT_MODEL", raising=False)
    monkeypatch.delenv("AISETUP_MODEL", raising=False)
    assert TextConfig.from_env().model == "suite-model"
    assert llm.LlmConfig.from_env().model == "suite-model"
    monkeypatch.setenv("AITEXT_MODEL", "text-only")
    assert TextConfig.from_env().model == "text-only"       # a tool's own variable still wins
    assert llm.LlmConfig.from_env(model="flag").model == "flag"
    assert "AISUITE_MODEL" in open(diag_cli.__file__, encoding="utf-8").read()


class _NoThink(_Ollama):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Ollama.calls.append((self.path, payload))
        if "think" in payload:
            body = b'{"error": "\\"old-model\\" does not support thinking"}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        self._send({"message": {"content": '<think>hmm</think>{"reply": "ok", "actions": []}'}})


def test_retries_without_think_and_strips_reasoning():
    from aidiag.llm import LlmConfig as DiagConfig, ask
    from aitext.llm import LlmConfig as TextConfig, chat as text_chat
    server = ThreadingHTTPServer(("127.0.0.1", 0), _NoThink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        assert llm.chat(llm.LlmConfig(url=url, model="old-model"), [{"role": "user", "content": "x"}]) \
            == '{"reply": "ok", "actions": []}'
        assert "think" in _Ollama.calls[-2][1] and "think" not in _Ollama.calls[-1][1]
        assert "<think>" not in ask(DiagConfig(url=url, model="old-model"), "x")
        assert "<think>" not in text_chat(TextConfig(url=url, model="old-model"), "s", "u")
    finally:
        server.shutdown()


def test_messages_follow_the_display_language(tmp_path, monkeypatch):
    from ailang import Messages

    from aisetup import chat, run
    assert "Reply in Japanese" in make_session([])[0].system      # conftest: AISUITE_LANG=ja
    monkeypatch.setenv("AISUITE_LANG", "en")
    english = Messages("aisetup", "en")
    for module in (catalog, chat, run, llm):
        monkeypatch.setattr(module, "_", english)
    actions = catalog.build(fake_atlas(tmp_path))
    session, out, _seen = make_session(actions, answers=["y"])
    assert "Reply in English" in session.system and '"[Results]"' in session.system
    session.handle("use my earphones")
    assert out[-1] == "Not connected to the AI. You can use /list and /run (/help)."
    session.handle("/run a1")
    assert "\nAction to run [a1]: Atlas's \"Disable Bluetooth\" (6. Advanced Configuration/Services/Bluetooth)" in out
    assert any(line.startswith("  Done: (dry run: nothing was actually run) ") for line in out)
    assert "s1=WpnService [now: Disabled]" in catalog.catalog_text(actions, {"services": {"WpnService": 4}})
    assert any(a.label == "Turn WpnService back on" for a in actions)
    with pytest.raises(RuntimeError, match="^Can't reach the LLM server"):
        llm.chat(llm.LlmConfig(url="http://127.0.0.1:9"), [{"role": "user", "content": "x"}])
