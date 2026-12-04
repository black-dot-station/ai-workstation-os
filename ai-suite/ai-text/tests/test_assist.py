import base64
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
from PIL import Image

from aitext import assist
from aitext.cliphistory import ClipHistory, ago
from aitext.llm import LlmConfig, _openai_message


@pytest.fixture
def server():
    """A fake Ollama /api/chat and aisearch /passages on one port; records every request."""
    seen: list[dict] = []
    state = {"answer": "答え", "passages": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body: dict) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            seen.append({"path": self.path})
            self._send({"passages": state["passages"]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "body": body})
            self._send({"message": {"content": state["answer"]}})

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield url, seen, state
    httpd.shutdown()


def test_png_base64_shrinks_big_images():
    data = assist.png_base64(Image.new("RGB", (4000, 1000), "white"), max_side=1600)
    image = Image.open(io.BytesIO(base64.b64decode(data)))
    assert image.size == (1600, 400) and image.format == "PNG"


def test_png_base64_enlarges_a_line_of_text():
    def size(width, height):
        data = assist.png_base64(Image.new("RGB", (width, height), "white"))
        return Image.open(io.BytesIO(base64.b64decode(data))).size
    assert size(1055, 66) == (3165, 198)      # one line on a 4K screen
    assert size(500, 40) == (1500, 120)       # at most 3 times
    assert size(4000, 200) == (3200, 160)     # a long one, to twice max_side
    assert size(1000, 750) == (1000, 750)     # a picture stays as it is


def test_plain_text_drops_markdown():
    assert assist.plain_text("**概要**: x\n* a\n  - b\n## 見出し\nGet-ChildItem *.txt") == \
        "概要: x\n• a\n  • b\n見出し\nGet-ChildItem *.txt"


def test_read_image_sends_the_image(server):
    url, seen, state = server
    state["answer"] = "<think>x</think>エラー 0x80070005"
    out = assist.read_image(LlmConfig(url=url), "QUJD", "ocr")
    assert out == "エラー 0x80070005"
    message = seen[-1]["body"]["messages"][0]
    assert message["images"] == ["QUJD"] and message["content"] == assist.IMAGE_PROMPTS["ocr"]


def test_openai_message_carries_images():
    m = _openai_message({"role": "user", "content": "見て", "images": ["QUJD"]})
    assert m["content"][0] == {"type": "text", "text": "見て"}
    assert m["content"][1]["image_url"]["url"] == "data:image/png;base64,QUJD"
    assert _openai_message({"role": "user", "content": "x"}) == {"role": "user", "content": "x"}


def test_files_prompt_numbers_by_file():
    passages = [{"path": "a.txt", "text": "A1"}, {"path": "b.txt", "text": "B1"}, {"path": "a.txt", "text": "A2"}]
    prompt, sources = assist.files_prompt("質問", passages)
    assert sources == ["a.txt", "b.txt"]
    assert prompt.index("[1] a.txt\nA1") < prompt.index("[1] a.txt\nA2") < prompt.index("[2] b.txt\nB1")
    assert prompt.endswith("Question: 質問")


def test_ask_files_cites_only_what_the_answer_uses(server):
    url, seen, state = server
    state["passages"] = [{"path": "見積書.txt", "text": "金額 120万円", "start": 0, "score": 0.9},
                         {"path": "メモ.txt", "text": "棚の青いファイル", "start": 0, "score": 0.5}]
    state["answer"] = "120万円です [1]。"
    answer, sources = assist.ask_files(LlmConfig(url=url), "見積もりはいくら？", url=url)
    assert answer == "120万円です [1]。" and sources == [(1, "見積書.txt")]
    assert seen[0]["path"].startswith("/passages?q=")
    system = seen[1]["body"]["messages"][0]["content"]
    assert system == assist.files_system()
    assert "in Japanese" in system and '"見つかりませんでした"' in system
    assert assist.cited("[2] と [9] と [1]", ["a", "b"]) == [(1, "a"), (2, "b")]


def test_ask_files_without_an_index(server):
    url, seen, state = server
    answer, sources = assist.ask_files(LlmConfig(url=url), "何か", url=url)
    assert "索引" in answer and sources == [] and len(seen) == 1   # the LLM isn't asked


def test_conversation_keeps_history_but_only_the_newest_screenshot(server):
    url, seen, state = server
    chat = assist.Conversation(LlmConfig(url=url))
    state["answer"] = "一つ目"
    chat.ask("画面のエラーは？", image_b64="SU1H", selection=None)
    state["answer"] = "二つ目"
    chat.ask("どう直す？", selection="選んだ文")
    messages = seen[-1]["body"]["messages"]
    assert messages[0]["role"] == "system" and "Answer in Japanese" in messages[0]["content"]
    assert [m["role"] for m in messages[1:]] == ["user", "assistant", "user"]
    assert "images" not in messages[1]                       # the old screenshot isn't sent again
    assert messages[3]["content"].startswith("Selected text:\n選んだ文")
    assert chat.messages[0]["images"] == ["SU1H"]           # but the history still has it


def test_clip_history_dedupes_limits_and_searches():
    history = ClipHistory(max_items=3)
    for n, text in enumerate(["見積書の金額", "https://example.com/a", "  ", "議事録", "見積書の金額"]):
        history.add(text, app="chrome.exe" if "http" in text else "notepad.exe", when=1000 + n)
    assert [c.text for c in history.items] == ["見積書の金額", "議事録", "https://example.com/a"]
    assert [c.text for c in history.search("金額")] == ["見積書の金額"]
    assert [c.text for c in history.search("CHROME")] == ["https://example.com/a"]
    assert history.add("x" * 200_000) is False


def test_clip_semantic_search_embeds_once():
    calls = []
    vocab = {"会議": [1, 0, 0], "打ち合わせ": [1, 0, 0], "請求": [0, 1, 0], "猫": [0, 0, 1]}

    def embed(texts, kind):
        calls.append((len(texts), kind))
        out = []
        for t in texts:
            v = np.array(next((v for k, v in vocab.items() if k in t), [0.3, 0.3, 0.3]), dtype=np.float32)
            out.append(v / np.linalg.norm(v))
        return np.stack(out)

    history = ClipHistory()
    for text in ["猫の写真", "請求書の番号", "次の会議の時間"]:
        history.add(text)
    assert history.semantic_search("打ち合わせ", embed)[0].text == "次の会議の時間"
    assert history.semantic_search("請求", embed)[0].text == "請求書の番号"
    assert calls.count((3, "passage")) == 1   # the history is embedded only once


def test_ago():
    assert ago(100, now=130) == "今" and ago(0, now=7200) == "2時間前" and ago(0, now=3 * 86400) == "3日前"


def test_windows_fit_on_a_small_screen():
    from aitext.assist_ui import place_box

    # 1280x800 with a 48 px taskbar, pointer in the middle: the 560 px chat window must not run off the bottom.
    w, h, x, y = place_box((640, 400), (720, 560), (0, 0, 1280, 752))
    assert (w, h) == (720, 560) and y + h + 48 <= 752 and x + w + 16 <= 1280
    # A tiny screen shrinks the window; a second monitor on the left keeps it there.
    w, h, x, y = place_box((100, 100), (720, 560), (0, 0, 640, 480))
    assert w <= 624 and h <= 432 and x >= 0 and y >= 0
    w, h, x, y = place_box((-1000, 300), (720, 560), (-1920, 0, 0, 1040))
    assert -1920 <= x and x + w <= 0
