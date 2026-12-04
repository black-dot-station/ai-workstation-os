import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from ailang import Messages, check_catalog, extract

import aidiag
from aidiag import _, cli
from aidiag.collect import collect, parse_services_backup, read_services_backup
from aidiag.knowledge import SERVICE_EFFECTS, template_name
from aidiag.llm import LlmConfig, ask, build_prompt
from aidiag.rules import START_NAMES, analyse

PKG_DIR = Path(aidiag.__file__).parent


def ev(provider, eid, data=(), level=2, time="2026-12-04T10:00:00+09:00", message="msg"):
    return {"time": time, "log": "System", "provider": provider, "id": eid, "level": level,
            "message": message, "data": list(data)}


def make_snapshot():
    services = [
        {"name": "WpnService", "display_name": "Windows プッシュ通知システム サービス", "type": 32, "start": 4,
         "status": "Stopped", "depends_on": ["rpcss"]},
        {"name": "WpnUserService", "display_name": "Windows プッシュ通知ユーザー サービス", "type": 96, "start": 4,
         "status": "Stopped", "depends_on": []},
        {"name": "WpnUserService_3b2c1", "display_name": "Windows プッシュ通知ユーザー サービス_3b2c1", "type": 224,
         "start": 2, "status": "Stopped", "depends_on": []},
        {"name": "NotifyHelper", "display_name": "Notify Helper", "type": 16, "start": 2, "status": "Stopped",
         "depends_on": ["WpnService", "+NetworkProvider"]},
        {"name": "ManualHelper", "display_name": "Manual Helper", "type": 16, "start": 3, "status": "Stopped",
         "depends_on": ["DPS"]},
        {"name": "DPS", "display_name": "Diagnostic Policy Service", "type": 32, "start": 4, "status": "Stopped",
         "depends_on": []},
        {"name": "rpcss", "display_name": "RPC", "type": 32, "start": 2, "status": "Running", "depends_on": []},
        {"name": "BTHUSB", "display_name": "Bluetooth USB", "type": 1, "start": 4, "status": None, "depends_on": []},
    ]
    events = [
        ev("Service Control Manager", 7001, ["Notify Helper", "Windows プッシュ通知システム サービス"]),
        ev("Service Control Manager", 7001, ["Notify Helper", "Windows プッシュ通知システム サービス"],
           time="2026-12-04T11:00:00+09:00"),
        ev("Service Control Manager", 7000, ["Windows プッシュ通知ユーザー サービス_3b2c1"]),
        ev("Display", 4101, ["nvlddmkm"], level=3),
        ev("Application Error", 1000, ["python.exe", "3.12", "x", "c10_cuda.dll"]),
        ev("Application Error", 1000, ["python.exe", "3.12", "x", "c10_cuda.dll"]),
        ev("Microsoft-Windows-DistributedCOM", 10016, []),
        ev("Some-Vendor-Service", 42, [], message="vendor thing failed"),
        ev("Some-Vendor-Service", 42, [], message="vendor thing failed"),
        ev("Some-Vendor-Service", 43, [], level=3),  # warning: not in the error tail
    ]
    return {
        "os": {"caption": "Windows 11 Pro", "build": "26200"},
        "services": services,
        "events": events,
        "defaults": {"WpnService": 2, "WpnUserService": 2, "DPS": 2, "rpcss": 2, "NotifyHelper": 2,
                     "ManualHelper": 3, "BTHUSB": 3},
        "atlas_toggles": {"Bluetooth": 0, "Printing": 0, "Location": 1},
        "hypervisor": "off",
        "tdr_delay": None,
        "defender_present": False,
        "gpu": {"name": "RTX", "driver": "1", "vram_total_mib": 16000, "vram_free_mib": 15000},
        "hours": 24,
    }


@pytest.fixture
def snapshot():
    return make_snapshot()


def by_kind(analysis, kind):
    return [f for f in analysis.findings if f.kind == kind]


def test_template_name():
    assert template_name("CDPUserSvc_3b2c1") == "CDPUserSvc"
    assert template_name("WSearch") == "WSearch"


def test_broken_dependency_auto_and_manual(snapshot):
    deps = by_kind(analyse(snapshot), "broken-dependency")
    auto = next(f for f in deps if "Notify Helper" in f.title)
    manual = next(f for f in deps if "Manual Helper" in f.title)
    assert auto.severity == "warning" and manual.severity == "info"
    # The fix restores the Windows default for the disabled dependency.
    assert auto.fixes == ['reg add "HKLM\\SYSTEM\\CurrentControlSet\\Services\\WpnService" /v Start /t REG_DWORD /d 2 /f']


def test_service_failures_link_to_disabled_dependency(snapshot):
    failures = by_kind(analyse(snapshot), "service-failure")
    notify = next(f for f in failures if "Notify Helper" in f.title)
    assert notify.severity == "error" and notify.count == 2
    assert "WpnService" in notify.services and notify.last_seen.startswith("2026-12-04T11")
    instance = next(f for f in failures if "3b2c1" in f.title)
    # The instance's template is what was disabled, so that's what to put back.
    assert instance.severity == "error" and instance.services[0] == "WpnUserService"
    assert "プッシュ通知" in instance.detail
    assert instance.fixes == ['reg add "HKLM\\SYSTEM\\CurrentControlSet\\Services\\WpnUserService" /v Start /t REG_DWORD /d 2 /f']


def test_failures_from_before_atlas_disabled_the_service_are_not_problems(snapshot):
    # Atlas finished at 10:30 (+09:00): the failure at 10:00 came while it was disabling things.
    snapshot["atlas_changed"] = "2026-12-04T01:30:00+00:00"
    failures = by_kind(analyse(snapshot), "service-failure")
    assert not any("3b2c1" in f.title for f in failures)
    notify = next(f for f in failures if "Notify Helper" in f.title)
    assert notify.count == 1 and notify.last_seen.startswith("2026-12-04T11")   # this one came after
    # Without a readable time the failures stay, as before.
    snapshot["atlas_changed"] = "not a time"
    assert any("3b2c1" in f.title for f in by_kind(analyse(snapshot), "service-failure"))


def test_atlas_changed_is_the_newest_install_log(tmp_path):
    import os
    from aidiag.collect import atlas_changed_at
    assert atlas_changed_at(tmp_path) is None
    logs = tmp_path / "AtlasModules" / "Logs" / "install"
    logs.mkdir(parents=True)
    (logs / "a.log").write_text("x")
    os.utime(logs / "a.log", (1_796_400_000, 1_796_400_000))
    assert atlas_changed_at(tmp_path).startswith("2026-12-04T16:00:00")


def test_tdr_crash_noise_and_tail(snapshot):
    analysis = analyse(snapshot)
    tdr = by_kind(analysis, "gpu-tdr")[0]
    assert "TdrDelay" in tdr.fixes[0]
    crash = by_kind(analysis, "app-crash")[0]
    assert crash.count == 2 and "c10_cuda.dll" in crash.title
    tail = {(e["provider"], e["id"]) for e in analysis.top_errors}
    assert tail == {("Some-Vendor-Service", 42)}  # DCOM noise, warnings and explained events left out
    snapshot["tdr_delay"] = 60
    assert by_kind(analyse(snapshot), "gpu-tdr")[0].fixes == []


def test_changed_services_and_info(snapshot):
    analysis = analyse(snapshot)
    names = {c["name"] for c in analysis.changed}
    assert names == {"WpnService", "WpnUserService", "DPS", "BTHUSB"}
    toggles = by_kind(analysis, "atlas-toggles")[0]
    assert "Bluetooth" in toggles.title and "Location" not in toggles.title
    assert by_kind(analysis, "hypervisor")[0].fixes == ["bcdedit /set hypervisorlaunchtype auto"]
    assert analysis.findings[0].severity == "error"


def test_without_backup_reports_disabled_services_only(snapshot):
    snapshot["defaults"] = None
    names = {c["name"] for c in analyse(snapshot).changed}
    assert names == {"WpnService", "WpnUserService", "DPS"}  # drivers need the backup


def test_services_backup_parsing(tmp_path):
    text = ("Windows Registry Editor Version 5.00\n\n"
            "[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\WpnService]\n\"Start\"=dword:00000002\n\n"
            "[HKEY_LOCAL_MACHINE\\SYSTEM\\CurrentControlSet\\Services\\BTHUSB]\n\"Start\"=dword:00000003\n")
    assert parse_services_backup(text) == {"WpnService": 2, "BTHUSB": 3}
    path = tmp_path / "win.reg"
    path.write_bytes(text.encode("utf-16"))
    assert read_services_backup(path) == {"WpnService": 2, "BTHUSB": 3}
    assert read_services_backup(tmp_path / "missing.reg") is None


def test_prompt_contains_evidence(snapshot):
    analysis = analyse(snapshot)
    prompt = build_prompt("通知が来ない", analysis, snapshot)
    assert "通知が来ない" in prompt and "WpnService: 無効 ← 自動" in prompt
    assert "戻し方: reg add" in prompt and "Some-Vendor-Service ID 42 ×2" in prompt


class FakeLlm(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLlm.seen.append((self.path, body))
        if self.path == "/api/chat":
            out = {"message": {"role": "assistant", "content": "原因: WpnService"}}
        else:
            out = {"choices": [{"message": {"role": "assistant", "content": "原因: DPS"}}]}
        data = json.dumps(out, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def llm_url():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeLlm)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_llm_ollama_and_openai(llm_url):
    FakeLlm.seen.clear()
    assert ask(LlmConfig(url=llm_url, model="m"), "p") == "原因: WpnService"
    path, body = FakeLlm.seen[-1]
    assert path == "/api/chat" and body["keep_alive"] == "30s" and body["stream"] is False
    assert body["messages"][0]["role"] == "system"
    assert ask(LlmConfig(url=llm_url, model="m", api="openai"), "p") == "原因: DPS"
    assert FakeLlm.seen[-1][0] == "/v1/chat/completions"


def test_llm_unreachable_message():
    with pytest.raises(RuntimeError, match="No LLM server"):
        ask(LlmConfig(url="http://127.0.0.1:9", timeout=2), "p")


def test_cli_check_and_ask(tmp_path, snapshot, llm_url, capsys):
    path = tmp_path / "snap.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    assert cli.main(["check", "--snapshot", str(path)]) == 1  # errors found
    out = capsys.readouterr().out
    assert "TDR" in out and "戻し方" in out and "参考情報" in out

    assert cli.main(["ask", "--snapshot", str(path), "--show-prompt", "画面が", "固まる"]) == 0
    assert "画面が 固まる" in capsys.readouterr().out

    assert cli.main(["ask", "--snapshot", str(path), "--url", llm_url, "通知"]) == 0
    assert "原因: WpnService" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows guard")
def test_collect_needs_windows():
    with pytest.raises(RuntimeError, match="Windows"):
        collect()


def test_check_notify_posts_errors(tmp_path, snapshot, monkeypatch):
    got = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("AINOTIFY_PORT", str(httpd.server_address[1]))
    path = tmp_path / "snap.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    try:
        assert cli.main(["check", "--snapshot", str(path)]) == 1
        assert got == []                                  # only with --notify
        assert cli.main(["check", "--snapshot", str(path), "--notify"]) == 1
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert got[0]["level"] == "error" and got[0]["timeout"] == 60 and "TDR" in got[0]["body"]


def test_powershell_gets_the_whole_script_encoded():
    import base64

    from aidiag.collect import PS_SCRIPT, powershell_argv

    argv = powershell_argv(PS_SCRIPT)
    assert "-Command" not in argv and argv[-2] == "-EncodedCommand"
    assert base64.b64decode(argv[-1]).decode("utf-16-le") == PS_SCRIPT
    assert len(" ".join(argv)) < 32000   # Windows command-line limit


def test_japanese_catalog_is_complete():
    # Messages kept in data and translated when shown, which the extractor can't see.
    extra = set(SERVICE_EFFECTS.values()) | set(START_NAMES.values())
    catalog = PKG_DIR / "locales" / "ja.json"
    assert check_catalog(PKG_DIR, catalog, extra=extra) == []
    # Its keys are what setup translates into other languages: nothing stale either.
    assert set(json.loads(catalog.read_text(encoding="utf-8"))) == extract(PKG_DIR) | extra


def test_messages_follow_the_display_language(snapshot, llm_url):
    assert Messages("aidiag", "en")("The rules found no problems.") == "The rules found no problems."
    assert Messages("aidiag", "ja")("The rules found no problems.") == "ルールで検出された問題はありません。"
    FakeLlm.seen.clear()
    _.reload("en")
    try:
        analysis = analyse(snapshot)
        assert by_kind(analysis, "gpu-tdr")[0].title == "The GPU driver is being reset after timeouts (TDR, ×1)"
        prompt = build_prompt("", analysis, snapshot)
        assert "(No description. Check everything.)" in prompt and "To revert: reg add" in prompt
        assert "WpnService: Disabled ← Automatic: Push notifications." in prompt
        ask(LlmConfig(url=llm_url, model="m"), "p")
        assert "in English" in FakeLlm.seen[-1][1]["messages"][0]["content"]
    finally:
        _.reload()
    # Back to the test run's Japanese; the model is told to answer in it.
    assert by_kind(analyse(snapshot), "hypervisor")[0].title == "ハイパーバイザーは起動しない設定です"
    ask(LlmConfig(url=llm_url, model="m"), "p")
    assert "in Japanese" in FakeLlm.seen[-1][1]["messages"][0]["content"]
