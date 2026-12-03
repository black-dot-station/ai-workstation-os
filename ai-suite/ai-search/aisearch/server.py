"""Local search server: keeps the model warm while in use, frees it when idle."""

from __future__ import annotations

import html
import json
import re
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ailang import Messages, system_language

from .config import Config
from .embedder import Embedder, make_embedder
from .indexer import announce, run_index
from .search import Searcher
from .store import Store

_ = Messages("aisearch")

# The search page. render_page() fills in __LANG__, __TITLE__, __PLACEHOLDER__ and
# __MESSAGES__ (the texts the script shows) in the user's language.
PAGE = """<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#fff;--fg:#1a1a1a;--muted:#666;--line:#ddd;--accent:#2563eb}
@media (prefers-color-scheme:dark){:root{--bg:#141414;--fg:#eee;--muted:#999;--line:#333;--accent:#60a5fa}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:24px 16px}
input{width:100%;box-sizing:border-box;padding:10px 12px;font-size:17px;border:1px solid var(--line);
border-radius:8px;background:var(--bg);color:var(--fg)}
li{list-style:none;padding:12px 0;border-bottom:1px solid var(--line)}
ul{padding:0}.p{color:var(--accent);word-break:break-all}.s{color:var(--muted);font-size:13px}
.st{color:var(--muted);font-size:13px;margin-top:8px}
</style></head><body><main>
<input id="q" placeholder="__PLACEHOLDER__" autofocus>
<div class="st" id="st"></div><ul id="r"></ul></main>
<script>
const M=__MESSAGES__;
function fmt(s,v){for(const k in v)s=s.split('{'+k+'}').join(v[k]);return s}
const q=document.getElementById('q'),r=document.getElementById('r'),st=document.getElementById('st');
let t;q.addEventListener('input',()=>{clearTimeout(t);t=setTimeout(go,350)});
async function go(){const v=q.value.trim();if(!v){r.innerHTML='';st.textContent='';return}
st.textContent=M.searching;const t0=performance.now();
try{const res=await fetch('/search?q='+encodeURIComponent(v));const d=await res.json();
if(!res.ok)throw new Error(d.error||res.status);
st.textContent=fmt(M.count,{n:d.hits.length,ms:Math.round(performance.now()-t0)});
r.innerHTML='';for(const h of d.hits){const li=document.createElement('li');
const p=document.createElement('div');p.className='p';p.textContent=h.path;
const s=document.createElement('div');s.className='s';s.textContent=h.score.toFixed(3)+' · '+h.snippet;
li.append(p,s);r.append(li)}}catch(e){st.textContent=fmt(M.error,{error:e.message})}}
</script></body></html>"""


def render_page() -> str:
    """The search page in the user's language."""
    script = {
        "searching": _("Searching…"),
        "count": _("{n} results · {ms} ms"),   # filled in by the script
        "error": _("Error: {error}"),
    }
    values = {
        "LANG": html.escape(system_language()),
        "TITLE": html.escape(_("AI search")),
        "PLACEHOLDER": html.escape(_("Describe what you're looking for in a sentence "
                                     "(e.g. the document with last year's quote amount)")),
        # \u003c: no "</script>" can end the script early.
        "MESSAGES": json.dumps(script, ensure_ascii=False).replace("<", "\\u003c"),
    }
    return re.sub(r"__([A-Z]+)__", lambda m: values[m.group(1)], PAGE)


class SearchService:
    def __init__(self, config: Config, embedder: Embedder | None = None) -> None:
        self.config = config
        self.embedder = embedder or make_embedder(config)
        self.store = Store(config.db_path)
        self.searcher = Searcher(self.store, self.embedder)
        self.indexing = threading.Event()
        self.last_index: dict | None = None
        self._stop = threading.Event()

    def status(self) -> dict:
        with self.searcher.lock:  # the searcher owns this connection
            files, chunks = self.store.counts()
        return {
            "model": self.embedder.name,
            "model_loaded": self.embedder.loaded,
            "vectors_loaded": self.searcher.vectors_loaded,
            "indexing": self.indexing.is_set(),
            "files": files,
            "chunks": chunks,
            "last_index": self.last_index,
        }

    def start_index(self) -> bool:
        if self.indexing.is_set():
            return False
        self.indexing.set()

        def work() -> None:
            store = Store(self.config.db_path)  # own connection; WAL lets searches read meanwhile
            try:
                stats = run_index(self.config, store, self.embedder, log=lambda m: None)
                self.last_index = asdict(stats) | {"finished": time.time()}
                announce(stats)
            finally:
                store.close()
                self.indexing.clear()

        threading.Thread(target=work, daemon=True).start()
        return True

    def unload(self) -> None:
        self.searcher.release()
        self.embedder.unload()

    def reap_idle(self) -> bool:
        """Free the model and vectors after the idle timeout. True when it freed them."""
        if self.indexing.is_set():
            return False
        if not (self.embedder.loaded or self.searcher.vectors_loaded):
            return False
        last = max(self.embedder.last_used, self.searcher.last_used)
        if time.monotonic() - last < self.config.idle_unload_seconds:
            return False
        self.unload()
        return True

    def run_reaper(self, interval: float = 10.0) -> None:
        while not self._stop.wait(interval):
            self.reap_idle()

    def stop(self) -> None:
        self._stop.set()


def make_handler(service: SearchService):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:  # quiet
            pass

        def _json(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if url.path == "/":
                data = render_page().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif url.path == "/search":
                params = parse_qs(url.query)
                query = params.get("q", [""])[0]
                try:
                    limit = max(1, min(100, int(params.get("limit", ["10"])[0])))
                    hits = service.searcher.search(query, limit)
                except Exception as error:
                    self._json(500, {"error": str(error)})
                    return
                self._json(200, {"hits": [asdict(h) for h in hits]})
            elif url.path == "/passages":
                params = parse_qs(url.query)
                try:
                    limit = max(1, min(20, int(params.get("limit", ["6"])[0])))
                    found = service.searcher.passages(params.get("q", [""])[0], limit)
                except Exception as error:
                    self._json(500, {"error": str(error)})
                    return
                self._json(200, {"passages": found})
            elif url.path == "/status":
                self._json(200, service.status())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            url = urlparse(self.path)
            if url.path == "/index":
                started = service.start_index()
                self._json(202 if started else 409, {"started": started})
            elif url.path == "/unload":
                service.unload()
                self._json(200, {"unloaded": True})
            else:
                self._json(404, {"error": "not found"})

    return Handler


def serve(config: Config, service: SearchService | None = None) -> None:
    service = service or SearchService(config)
    httpd = ThreadingHTTPServer((config.host, config.port), make_handler(service))
    threading.Thread(target=service.run_reaper, daemon=True).start()
    print(_("aisearch: {url}  (model frees after {seconds}s idle)",
            url=f"http://{config.host}:{config.port}/", seconds=config.idle_unload_seconds))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
        httpd.server_close()
