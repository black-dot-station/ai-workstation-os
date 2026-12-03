import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pytest
from ailang import Messages, check_catalog, extract

import aisearch
from aisearch import config as config_module
from aisearch.embedder import HashEmbedder
from aisearch.extract import chunk_text, extract_text
from aisearch.indexer import run_index
from aisearch.search import Searcher
from aisearch.server import SearchService, make_handler
from aisearch.store import Store


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("AISEARCH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AINOTIFY_PORT", "9")  # nothing listens: notifications are dropped
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "estimate.md").write_text("見積書\n\nサーバー更新の見積もり金額は合計120万円です。", encoding="utf-8")
    (docs / "recipe.txt").write_text("カレーの作り方: 玉ねぎを炒めてからスパイスを加える。", encoding="utf-8")
    (docs / "sjis.txt").write_bytes("会議の議事録。次回の打ち合わせは金曜日。".encode("cp932"))
    (docs / "notes.py").write_text("# GPU memory benchmark for the embedding model\n", encoding="utf-8")
    (docs / "image.bin").write_bytes(b"\x00\x01")  # not a selected extension
    (docs / "binary.txt").write_bytes(b"abc\x00def")  # NUL bytes: binary
    skipped = docs / "node_modules"
    skipped.mkdir()
    (skipped / "lib.js").write_text("見積もり", encoding="utf-8")
    config = config_module.Config(roots=[str(docs)], model="hash", wait_for_idle_gpu=False,
                                  chunk_chars=60, chunk_overlap=10, port=0)
    return config, docs


def test_chunking_covers_text_and_prefers_sentence_ends():
    text = "あ" * 50 + "。" + "い" * 50 + "。" + "う" * 50
    chunks = chunk_text(text, 60, 10)
    assert chunks[0][1].endswith("。")
    joined = "".join(c for _, c in chunks)
    for ch in "あいう":
        assert ch in joined
    assert chunk_text("", 60, 10) == []


def test_extract_decodes_shift_jis_and_skips_binary(env):
    _, docs = env
    assert "議事録" in extract_text(docs / "sjis.txt")
    assert extract_text(docs / "binary.txt") is None


def test_index_search_and_incremental_update(env):
    config, docs = env
    store = Store(config.db_path)
    embedder = HashEmbedder()

    stats = run_index(config, store, embedder, log=lambda m: None)
    assert stats.indexed == 4 and stats.skipped == 1 and not stats.errors
    paths = set(store.file_states())
    assert not any("node_modules" in p for p in paths)

    searcher = Searcher(store, embedder)
    hits = searcher.search("見積もり金額", limit=3)
    assert hits[0].path.endswith("estimate.md")
    assert len({h.path for h in hits}) == len(hits)
    assert searcher.search("議事録 金曜日")[0].path.endswith("sjis.txt")

    again = run_index(config, store, embedder, log=lambda m: None)
    assert again.indexed == 0 and again.unchanged == 5

    target = docs / "recipe.txt"
    target.write_text("ハンバーグのレシピ。ひき肉をこねて焼く。", encoding="utf-8")
    os.utime(target, (time.time() + 5, time.time() + 5))
    (docs / "estimate.md").unlink()
    third = run_index(config, store, embedder, log=lambda m: None)
    assert third.indexed == 1 and third.removed == 1
    assert searcher.search("ハンバーグ")[0].path.endswith("recipe.txt")
    assert all(not h.path.endswith("estimate.md") for h in searcher.search("見積もり金額"))
    store.close()


def test_offline_root_keeps_its_entries(env):
    config, docs = env
    store = Store(config.db_path)
    run_index(config, store, HashEmbedder(), log=lambda m: None)
    before = set(store.file_states())
    docs.rename(docs.with_name("unplugged"))       # like an unplugged drive
    stats = run_index(config, store, HashEmbedder(), log=lambda m: None)
    assert stats.removed == 0 and set(store.file_states()) == before
    config.roots = []                              # the folder was taken out of the config
    assert run_index(config, store, HashEmbedder(), log=lambda m: None).removed == len(before)
    store.close()


def test_changing_the_model_rebuilds(env):
    config, _ = env
    store = Store(config.db_path)
    run_index(config, store, HashEmbedder(), log=lambda m: None)
    assert store.ensure_model("another-model") is True
    assert store.counts() == (0, 0)
    store.close()


def test_scores_match_float32_product():
    from aisearch.search import _scores
    rng = np.random.default_rng(0)
    matrix = rng.standard_normal((40000, 32)).astype(np.float16)
    q = rng.standard_normal(32).astype(np.float32)
    expected = matrix.astype(np.float32) @ q
    assert np.allclose(_scores(matrix, q, block=7000), expected, atol=1e-3)


def test_config_roundtrip_and_unknown_keys(tmp_path):
    path = config_module.write_default(tmp_path / "c.toml")
    loaded = config_module.load(path)
    assert loaded.model == "bge-m3" and loaded.port == 8765
    path.write_text("model = 'bge-m3'\ndevice = 'cuda'\nmodel_in_subprocess = true\n", encoding="utf-8")
    assert config_module.load(path).model == "bge-m3"   # old PyTorch settings are ignored
    path.write_text("\ufeffmodel = 'qwen3-embedding:4b'\n", encoding="utf-8")
    assert config_module.load(path).model == "qwen3-embedding:4b"   # BOM from Notepad
    path.write_text("modle = 'x'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="modle"):
        config_module.load(path)


class CountingEmbedder(HashEmbedder):
    """Pretends to load and unload like a real model."""

    def __init__(self):
        super().__init__()
        self._loaded = False
        self.unloads = 0

    @property
    def loaded(self):
        return self._loaded

    def encode(self, texts, kind):
        self._loaded = True
        return super().encode(texts, kind)

    def unload(self):
        self._loaded = False
        self.unloads += 1


def test_server_search_index_and_idle_unload(env):
    from http.server import ThreadingHTTPServer

    config, _ = env
    config.idle_unload_seconds = 0
    embedder = CountingEmbedder()
    service = SearchService(config, embedder)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def get(path, method="GET"):
        req = urllib.request.Request(base + path, method=method)
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read())

    try:
        status, body = get("/index", "POST")
        assert status == 202 and body["started"]
        for _ in range(100):
            if not service.indexing.is_set():
                break
            time.sleep(0.05)
        _, state = get("/status")
        assert state["files"] == 5 and state["last_index"]["indexed"] == 4

        q = urllib.parse.quote("見積もり金額")
        _, result = get(f"/search?q={q}&limit=2")
        assert result["hits"][0]["path"].endswith("estimate.md")
        assert embedder.loaded and service.searcher.vectors_loaded

        assert service.reap_idle() is True
        assert not embedder.loaded and not service.searcher.vectors_loaded
        assert service.reap_idle() is False

        with urllib.request.urlopen(base + "/", timeout=10) as response:
            page = response.read().decode("utf-8")
        assert "AI検索" in page and re.search(r'<html lang="ja(-JP)?">', page)   # ja-JP on Windows
        assert 'placeholder="探したい内容を文章で入力（例：去年の見積もりの金額が書いてある資料）"' in page
        assert '"検索中…"' in page and '"{n}件 · {ms} ms"' in page and '"エラー: {error}"' in page
        assert "__" not in page   # every slot filled
    finally:
        httpd.shutdown()
        httpd.server_close()



def test_gpu_busy_ignores_browsers_and_handles_windows_na(monkeypatch):
    from aisearch import gpu

    answers = {}
    monkeypatch.setattr(gpu, "_smi", lambda args: answers[args[0].split("=")[0]])

    # Browsers holding a few hundred MiB don't count; plenty of VRAM free.
    answers.update({"--query-gpu": ["14000"], "--query-compute-apps": ["111, 554", "222, 185"]})
    assert gpu.busy_reason(4096, 2048) is None
    # Another AI job holding 9 GiB.
    answers["--query-compute-apps"] = ["333, 9216"]
    assert "333" in gpu.busy_reason(4096, 2048)
    # Windows WDDM: per-process memory is N/A, so free VRAM decides.
    answers.update({"--query-gpu": ["1500"], "--query-compute-apps": ["444, [N/A]"]})
    assert "1500" in gpu.busy_reason(4096, 2048)
    answers.update({"--query-gpu": ["9000"]})
    assert gpu.busy_reason(4096, 2048) is None


def test_announce_posts_to_ainotify(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from aisearch.indexer import IndexStats, announce

    got = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            got.append((self.headers["Content-Type"], json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("AINOTIFY_PORT", str(httpd.server_address[1]))
    try:
        announce(IndexStats())                       # nothing changed: stays quiet
        announce(IndexStats(indexed=3, removed=1))
        announce(IndexStats(indexed=1, errors=["x"]))
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert [g[1]["level"] for g in got] == ["success", "warning"]
    assert got[0][0] == "application/json" and "3件" in got[0][1]["body"] and got[0][1]["source"] == "aisearch"


def test_ollama_embedder_batches_normalizes_and_unloads():
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from aisearch.embedder import OllamaEmbedder

    calls = []

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, body))
            if body["model"] == "missing":
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"error": "model not found"}')
                return
            vectors = [[3.0, 4.0] for _ in body.get("input", [])]
            data = json.dumps({"embeddings": vectors}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        config = config_module.Config(model="bge-m3", ollama_url=url, batch_size=2,
                                      query_prefix="q: ", idle_unload_seconds=120)
        embedder = OllamaEmbedder(config)
        assert not embedder.loaded
        got = embedder.encode(["a", "b", "c"], "query")
        assert got.shape == (3, 2) and np.allclose(got[0], [0.6, 0.8])
        assert [len(c[1]["input"]) for c in calls] == [2, 1]          # batched
        assert calls[0][1]["input"][0] == "q: a" and calls[0][1]["keep_alive"] == "120s"
        assert embedder.loaded
        embedder.unload()
        assert not embedder.loaded and calls[-1][1]["keep_alive"] == 0
        with pytest.raises(RuntimeError, match="ollama pull missing"):
            OllamaEmbedder(config_module.Config(model="missing", ollama_url=url)).encode(["x"], "passage")
    finally:
        server.shutdown()
    with pytest.raises(RuntimeError, match="Ollama を起動してください"):
        OllamaEmbedder(config_module.Config(ollama_url="http://127.0.0.1:9")).encode(["x"], "passage")


def test_passages_give_whole_chunks_capped_per_file(env):
    config, docs = env
    (docs / "long.md").write_text("見積もり。" * 60, encoding="utf-8")
    store = Store(config.db_path)
    run_index(config, store, HashEmbedder(), log=lambda m: None)
    found = Searcher(store, HashEmbedder()).passages("見積もり金額", limit=5, per_file=2)
    assert found and all({"path", "start", "text", "score"} <= set(p) for p in found)
    per_file = {}
    for p in found:
        per_file[p["path"]] = per_file.get(p["path"], 0) + 1
    assert max(per_file.values()) <= 2
    assert any(p["path"].endswith("long.md") and len(p["text"]) > 40 for p in found)
    store.close()


def test_ollama_address_follows_the_suite_setting(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("ollama_url = 'http://127.0.0.1:11434'\n", encoding="utf-8")
    for name in ("AISEARCH_OLLAMA_URL", "AISUITE_LLM_URL", "AISUITE_API"):
        monkeypatch.delenv(name, raising=False)
    assert config_module.load(path).ollama_url == "http://127.0.0.1:11434"
    monkeypatch.setenv("AISUITE_LLM_URL", "http://10.0.2.2:11434")
    assert config_module.load(path).ollama_url == "http://10.0.2.2:11434"
    monkeypatch.setenv("AISUITE_API", "openai")            # Strata: embeddings stay on Ollama
    assert config_module.load(path).ollama_url == "http://127.0.0.1:11434"
    monkeypatch.setenv("AISEARCH_OLLAMA_URL", "http://pc2:11434")
    assert config_module.load(path).ollama_url == "http://pc2:11434"


PKG = Path(aisearch.__file__).parent
JAPANESE = re.compile("[\u3040-\u30ff\u4e00-\u9fff\uff00-\uffef]")


def test_japanese_catalog_is_complete():
    catalog = PKG / "locales" / "ja.json"
    assert check_catalog(PKG, catalog) == []
    assert set(json.loads(catalog.read_text(encoding="utf-8"))) == extract(PKG)   # no stale entries


def test_messages_in_english(monkeypatch):
    from aisearch import gpu, indexer, server

    english = Messages("aisearch", "en")
    for module in (gpu, indexer, server):
        monkeypatch.setattr(module, "_", english)
    states = iter([gpu.GpuState(free_mib=1500, heavy_pids=[]), gpu.GpuState(free_mib=9000, heavy_pids=[])])
    monkeypatch.setattr(gpu, "read_state", lambda heavy_mib: next(states))
    logged = []
    indexer.wait_for_gpu(config_module.Config(model="bge-m3", gpu_poll_seconds=0), HashEmbedder(), logged.append)
    assert logged == ["Waiting for the GPU: only 1500 MiB of VRAM free (need 4096)."]

    monkeypatch.setenv("AISUITE_LANG", "en")
    page = server.render_page()
    assert '<html lang="en">' in page and "<title>AI search</title>" in page and '"Searching…"' in page
    assert not JAPANESE.search(page)
