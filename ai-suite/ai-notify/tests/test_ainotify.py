import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from ailang import Messages, check_catalog, extract

import ainotify
from ainotify import cli, gpuwatch
from ainotify.core import History, Notification, make_server
from ainotify.gpuwatch import GpuWatcher, Reading
from ainotify.ui import safe_target, ui_font


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AINOTIFY_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def daemon(home):
    shown = []
    history = History(home / "history.jsonl")
    server = make_server(0, history, shown.append)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], shown, history
    server.shutdown()
    server.server_close()


def post_raw(port, body, headers):
    request = urllib.request.Request(f"http://127.0.0.1:{port}/notify", data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_notification_validation():
    note = Notification.from_dict({"title": " 完了 ", "level": "success", "timeout": 0})
    assert note.title == "完了" and note.timeout == 0
    with pytest.raises(ValueError):
        Notification.from_dict({"title": ""})
    with pytest.raises(ValueError):
        Notification.from_dict({"title": "x", "level": "loud"})


def test_history_trims(tmp_path):
    history = History(tmp_path / "h.jsonl", keep=5)
    for i in range(12):
        history.add(Notification(title=f"n{i}"))
    recent = history.recent(50)
    assert recent[0]["title"] == "n11" and len(recent) <= 10
    assert len((tmp_path / "h.jsonl").read_text().splitlines()) <= 10


def test_server_accepts_local_json_and_refuses_browsers(daemon):
    port, shown, history = daemon
    status, body = post_raw(port, json.dumps({"title": "学習完了"}).encode(), {"Content-Type": "application/json"})
    assert status == 200 and shown[-1].title == "学習完了" and history.recent()[0]["title"] == "学習完了"
    # A web page: Origin header, or a form content type.
    status, _ = post_raw(port, b'{"title":"x"}', {"Content-Type": "application/json", "Origin": "https://evil.example"})
    assert status == 403
    status, _ = post_raw(port, b'{"title":"x"}', {"Content-Type": "text/plain"})
    assert status == 403
    status, body = post_raw(port, b'{"title":""}', {"Content-Type": "application/json"})
    assert status == 400 and "title" in body["error"]
    assert len(shown) == 1


def test_cli_send_wrap_and_history(daemon, capsys):
    port, shown, _ = daemon
    assert cli.main(["--port", str(port), "send", "索引完了", "120件", "--level", "success", "--source", "aisearch"]) == 0
    assert shown[-1].body == "120件" and shown[-1].source == "aisearch"

    assert cli.main(["--port", str(port), "wrap", "--name", "学習", "--", sys.executable, "-c", "pass"]) == 0
    assert shown[-1].title == "完了: 学習" and shown[-1].level == "success"
    assert cli.main(["--port", str(port), "wrap", "--", sys.executable, "-c", "raise SystemExit(3)"]) == 3
    assert shown[-1].title.startswith("失敗: ") and "終了コード 3" in shown[-1].body
    assert shown[-1].timeout == 0  # failures stay until clicked

    assert cli.main(["--port", str(port), "history", "-n", "5"]) == 0
    out = capsys.readouterr().out
    assert "索引完了" in out and "完了: 学習" in out


def test_send_without_daemon_keeps_history(capsys):
    assert cli.main(["--port", "9", "send", "誰も聞いていない"]) == 1
    assert "通知は履歴にだけ保存しました" in capsys.readouterr().err
    cli.main(["history"])
    assert "誰も聞いていない" in capsys.readouterr().out


def reading(used, **procs):
    return Reading(used_mib=used, processes={int(k[1:]): v for k, v in procs.items()})


def test_gpu_watcher_reports_finished_jobs_only():
    w = GpuWatcher(drop_mib=2048, min_runtime=60)
    t = 0
    # A browser and a training job; the job runs for 10 minutes using 9 GiB.
    assert w.step(reading(1500, p1="chrome.exe"), t) is None
    for t in range(10, 600, 10):
        assert w.step(reading(10700, p1="chrome.exe", p2="python.exe"), t) is None
    note = w.step(reading(1500, p1="chrome.exe"), 610)
    assert note and "python.exe" in note.body and "9,200 MiB" in note.body and "10分" in note.body
    # The browser closing frees little VRAM: no notification.
    assert w.step(reading(1300), 700) is None


def test_gpu_watcher_ignores_short_processes_and_small_drops():
    w = GpuWatcher(drop_mib=2048, min_runtime=60)
    w.step(reading(1000), 0)
    w.step(reading(9000, p5="python.exe"), 10)
    assert w.step(reading(1000), 30) is None          # lived only 20 s
    w = GpuWatcher(drop_mib=2048, min_runtime=60)
    for t in range(0, 200, 10):
        w.step(reading(2000, p7="game.exe"), t)
    assert w.step(reading(1500), 210) is None         # freed only 500 MiB


def test_safe_target(tmp_path):
    doc = tmp_path / "result.txt"
    doc.write_text("x")
    exe = tmp_path / "evil.exe"
    exe.write_text("x")
    assert safe_target("https://example.com/x") == "https://example.com/x"
    assert safe_target(str(doc)) == str(doc)
    assert safe_target(str(exe)) == str(tmp_path)    # never runs a program
    assert safe_target(str(tmp_path / "missing.txt")) is None
    assert safe_target("file:///C:/x") is None
    assert safe_target(None) is None


PKG = Path(ainotify.__file__).parent


def test_japanese_catalog_is_complete():
    catalog = PKG / "locales" / "ja.json"
    assert check_catalog(PKG, catalog) == []
    assert set(json.loads(catalog.read_text(encoding="utf-8"))) == extract(PKG)   # no stale entries


def test_messages_in_english(monkeypatch, capsys):
    english = Messages("ainotify", "en")
    monkeypatch.setattr(gpuwatch, "_", english)
    monkeypatch.setattr(cli, "_", english)
    w = GpuWatcher(drop_mib=2048, min_runtime=60)
    for t in range(0, 4000, 10):
        w.step(reading(10700, p2="python.exe"), t)
    note = w.step(reading(1500), 4000)
    assert note.title == "GPU job finished"
    assert note.body == "python.exe ended after about 1 h 6 min and freed 9,200 MiB of VRAM."
    assert cli.main(["--port", "9", "send", "nobody listens"]) == 1
    assert "only saved" in capsys.readouterr().err


def test_toast_font_follows_the_display_language():
    assert ui_font("ja-JP") == "Yu Gothic UI"
    assert ui_font("zh-TW") == "Microsoft JhengHei UI" and ui_font("zh-CN") == "Microsoft YaHei UI"
    assert ui_font("ko-KR") == "Malgun Gothic" and ui_font("fr-FR") == "Segoe UI"
