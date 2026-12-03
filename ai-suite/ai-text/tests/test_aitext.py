import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aitext import cli
from aitext.llm import LlmConfig, chat
from aitext.tasks import (PROOF_SYSTEM, clean_output, detect_target, diff_segments, render_diff,
                          run, split_chunks)


def test_detect_target():
    assert detect_target("明日の会議は10時からです。") == "en"
    assert detect_target("The meeting starts at 10.") == "ja"
    assert detect_target("Run `pip install torch` で入れる") == "en"  # mixed, but Japanese enough
    assert detect_target("12345") == "en"
    assert detect_target("The word 'すし' means sushi.") == "ja"  # English quoting Japanese
    assert detect_target("我们明天开会。") == "ja"                 # Chinese: kanji, no kana
    assert detect_target("東京、大阪へ") == "en"                    # short, mostly kanji, one kana


@pytest.mark.parametrize("raw, original, expected", [
    ("<think>考え中</think>\n修正後の文", "修正前の文", "修正後の文"),
    ("<text>\n直した文\n</text>", "元の文", "直した文"),
    ("```\n直した文\n```", "元の文", "直した文"),
    ("```python\nprint(1)\n```", "```python\nprint(1 )\n```", "```python\nprint(1)\n```"),
    ("校正後：直した文", "元の文", "直した文"),
    ("「直した文」", "元の文", "直した文"),
    ("「引用」", "「引用」", "「引用」"),
    ("Fixed.", "  fixed.\n", "  Fixed.\n"),
])
def test_clean_output(raw, original, expected):
    assert clean_output(raw, original) == expected


def test_split_chunks_round_trips():
    text = "\n\n".join(f"段落{i}。" + "あ" * 40 for i in range(10)) + "\n"
    chunks = split_chunks(text, 120)
    assert "".join(chunks) == text
    assert len(chunks) > 3 and all(len(c) <= 120 + 50 for c in chunks)
    assert split_chunks("短い", 100) == ["短い"]


def test_run_chunks_and_keeps_separators():
    calls = []

    def fake(config, system, user):
        calls.append((system, user))
        body = user.removeprefix("<text>\n").removesuffix("\n</text>")
        return body.replace("誤字", "誤り")

    text = "一段落目の誤字。\n\n二段落目の誤字。\n"
    out = run("proof", text, LlmConfig(), max_chars=10, ask=fake)
    assert out == "一段落目の誤り。\n\n二段落目の誤り。\n"
    assert len(calls) == 2 and calls[0][0] == PROOF_SYSTEM
    assert run("proof", "  \n", LlmConfig(), ask=fake) == "  \n"


def test_run_translate_picks_target():
    seen = []
    run("translate", "こんにちは", LlmConfig(), ask=lambda c, s, u: seen.append(s) or "Hello")
    run("translate", "Hello", LlmConfig(), ask=lambda c, s, u: seen.append(s) or "こんにちは")
    run("translate", "Hello", LlmConfig(), target="de", ask=lambda c, s, u: seen.append(s) or "Hallo")
    assert "into English." in seen[0] and "into Japanese." in seen[1] and "into German." in seen[2]
    assert not any("instead" in s for s in seen)   # Japanese is detected, so the target is fixed


def test_diff():
    segments = diff_segments("今日は晴天なりです", "今日は晴天です")
    assert ("-", "なり") in segments
    assert render_diff(segments, color=False) == "今日は晴天[-なり-]です"
    assert render_diff(diff_segments("ab", "aXb"), color=False) == "a{+X+}b"


class FakeLlm(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLlm.seen.append((self.path, body))
        user = body["messages"][-1]["content"]
        text = user.removeprefix("<text>\n").removesuffix("\n</text>")
        answer = ("<think>hmm</think>" + text.replace("会義", "会議")) \
            if "proofread" in body["messages"][0]["content"].lower() \
            else "Translated: " + text
        out = ({"message": {"content": answer}} if self.path == "/api/chat"
               else {"choices": [{"message": {"content": answer}}]})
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


def test_chat_both_apis(llm_url):
    FakeLlm.seen.clear()
    assert chat(LlmConfig(url=llm_url), "Proofread", "<text>\n会義\n</text>") == "会議"
    assert FakeLlm.seen[-1][1]["keep_alive"] == "2m"
    assert chat(LlmConfig(url=llm_url, api="openai"), "Translate", "<text>\nx\n</text>") == "Translated: x"
    assert FakeLlm.seen[-1][0] == "/v1/chat/completions"


def test_chat_unreachable():
    with pytest.raises(RuntimeError, match="No LLM server"):
        chat(LlmConfig(url="http://127.0.0.1:9", timeout=2), "s", "u")


def test_env_config(monkeypatch):
    monkeypatch.setenv("AITEXT_MODEL", "gemma")
    monkeypatch.setenv("AITEXT_KEEP_ALIVE", "0")
    config = LlmConfig.from_env(url="http://x", model=None)
    assert config.model == "gemma" and config.keep_alive == "0" and config.url == "http://x"


def test_cli(llm_url, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("AITEXT_LLM_URL", llm_url)
    assert cli.main(["proof", "明日の会義は中止です。"]) == 0
    assert capsys.readouterr().out == "明日の会議は中止です。\n"

    assert cli.main(["proof", "--diff", "--plain", "会義"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "会[-義-]{+議+}\n" and "変更 2 箇所" in captured.err

    path = tmp_path / "in.txt"
    path.write_text("hello\n", encoding="utf-8")
    assert cli.main(["tr", "-f", str(path)]) == 0
    assert capsys.readouterr().out == "Translated: hello\n"

    monkeypatch.setenv("AITEXT_LLM_URL", "http://127.0.0.1:9")
    assert cli.main(["proof", "x"]) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows guard")
def test_hotkeys_need_windows(capsys):
    assert cli.main(["hotkeys"]) == 2
    assert "Windows" in capsys.readouterr().err
