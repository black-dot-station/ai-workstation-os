"""Command line: aisearch init | index | search | serve | status."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict

from ailang import Messages

from . import config as config_module
from .embedder import make_embedder
from .indexer import announce, run_index
from .search import Searcher
from .store import Hit, Store

_ = Messages("aisearch")


def _server_url(config, path: str) -> str:
    return f"http://{config.host}:{config.port}{path}"


def _try_server(config, path: str, method: str = "GET", timeout: float = 120.0):
    """The server's JSON answer, or None when no server is running."""
    request = urllib.request.Request(_server_url(config, path), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return json.loads(error.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, ConnectionError, TimeoutError):
        return None


def _print_hits(hits: list[Hit], as_json: bool) -> None:
    if as_json:
        print(json.dumps([asdict(h) for h in hits], ensure_ascii=False, indent=2))
        return
    if not hits:
        print(_("Nothing found."))
        return
    for rank, hit in enumerate(hits, 1):
        print(f"{rank:>2}. [{hit.score:.3f}] {hit.path}")
        print(f"     {hit.snippet}")


def cmd_init(args, config) -> int:
    path = config.config_path
    if path.exists() and not args.force:
        print(_("Already exists: {path}  (--force overwrites it)", path=path))
        return 1
    print(_("Wrote {path}", path=config_module.write_default(path)))
    return 0


def cmd_index(args, config) -> int:
    if args.no_wait:
        config.wait_for_idle_gpu = False
    if not args.local:
        answer = _try_server(config, "/index", method="POST", timeout=5)
        if answer is not None:
            print(_("Indexing started in the running server.") if answer.get("started")
                  else _("The server is already indexing."))
            return 0
    store = Store(config.db_path)
    embedder = make_embedder(config)
    started = time.monotonic()
    try:
        stats = run_index(config, store, embedder)
    finally:
        embedder.unload()
        store.close()
    print(_("Done in {seconds}s: {indexed} indexed, {unchanged} unchanged, {removed} removed, "
            "{skipped} without text, {chunks} chunks.",
            seconds=f"{time.monotonic() - started:.1f}", indexed=stats.indexed, unchanged=stats.unchanged,
            removed=stats.removed, skipped=stats.skipped, chunks=stats.chunks))
    for error in stats.errors[:20]:
        print(_("  error: {error}", error=error), file=sys.stderr)
    if len(stats.errors) > 20:
        print(_("  ... and {n} more errors", n=len(stats.errors) - 20), file=sys.stderr)
    announce(stats)
    return 0


def cmd_search(args, config) -> int:
    query = " ".join(args.query)
    if not args.local:
        params = urllib.parse.urlencode({"q": query, "limit": args.limit})
        answer = _try_server(config, f"/search?{params}")
        if answer is not None:
            if "error" in answer:
                print(_("error: {error}", error=answer["error"]), file=sys.stderr)
                return 1
            _print_hits([Hit(**h) for h in answer["hits"]], args.json)
            return 0
    store = Store(config.db_path)
    embedder = make_embedder(config)
    try:
        _print_hits(Searcher(store, embedder).search(query, args.limit), args.json)
    finally:
        embedder.unload()
        store.close()
    return 0


def cmd_serve(args, config) -> int:
    from .server import serve
    serve(config)
    return 0


def cmd_status(args, config) -> int:
    answer = _try_server(config, "/status", timeout=5)
    if answer is None:
        store = Store(config.db_path)
        files, chunks = store.counts()
        answer = {"server": "not running", "model": store.get_meta("model"),
                  "files": files, "chunks": chunks}
        store.close()
    answer["config"] = str(config.config_path)
    answer["index"] = str(config.db_path)
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aisearch", description=_("Semantic search on the local GPU"))
    parser.add_argument("--config", help=_("config file (default: the app folder's config.toml)"))
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help=_("write a default config.toml"))
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("index", help=_("index new and changed files"))
    p.add_argument("--no-wait", action="store_true", help=_("don't wait for other GPU work"))
    p.add_argument("--local", action="store_true", help=_("index in this process, not the server"))
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("search", help=_("search by meaning"))
    p.add_argument("query", nargs="+")
    p.add_argument("-n", "--limit", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p.add_argument("--local", action="store_true", help=_("search in this process, not the server"))
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("serve", help=_("run the local search server"))
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("status", help=_("show the index and server state"))
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    from pathlib import Path
    config = config_module.load(Path(args.config) if args.config else None)
    return args.func(args, config)


if __name__ == "__main__":
    sys.exit(main())
