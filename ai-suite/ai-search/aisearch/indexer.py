"""Incremental indexing: only new or changed files are embedded again."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from ailang import Messages

from . import gpu
from .config import Config
from .embedder import Embedder
from .extract import chunk_text, extract_text
from .store import Store

_ = Messages("aisearch")


@dataclass
class IndexStats:
    scanned: int = 0
    indexed: int = 0
    unchanged: int = 0
    removed: int = 0
    skipped: int = 0
    chunks: int = 0
    errors: list[str] = field(default_factory=list)


def announce(stats: IndexStats) -> None:
    """Tell ainotify about an index run that changed something or hit errors."""
    from .notify import notify
    if not (stats.indexed or stats.removed or stats.errors):
        return
    if stats.errors:
        body = _("{indexed} added or updated, {removed} removed, {errors} could not be read",
                 indexed=stats.indexed, removed=stats.removed, errors=len(stats.errors))
    else:
        body = _("{indexed} added or updated, {removed} removed", indexed=stats.indexed, removed=stats.removed)
    notify(_("Search index updated"), body, level="warning" if stats.errors else "success", source="aisearch")


def iter_files(config: Config):
    """Yield (path, mtime, size) for every file the config selects."""
    excluded = {d.lower() for d in config.exclude_dirs}
    extensions = set(config.extensions)
    limit = int(config.max_file_mb * 1024 * 1024)
    for root in config.roots:
        root_path = Path(root).expanduser()
        if not root_path.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root_path, onerror=lambda e: None):
            dirnames[:] = [d for d in dirnames if d.lower() not in excluded and not d.startswith("~$")]
            for name in filenames:
                if name.startswith("~$"):  # Office lock files
                    continue
                path = Path(dirpath) / name
                if path.suffix.lower() not in extensions:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_size == 0 or stat.st_size > limit:
                    continue
                yield str(path.resolve()), stat.st_mtime, stat.st_size


def wait_for_gpu(config: Config, embedder: Embedder, log: Callable[[str], None]) -> None:
    """Hold indexing while other AI work needs the GPU. The check runs only before
    our model loads: once it's loaded, the VRAM it holds would count against us."""
    if not config.wait_for_idle_gpu or embedder.loaded:
        return
    if config.model == "hash":
        return
    announced = None
    while True:
        reason = gpu.busy_reason(config.gpu_min_free_mib, config.gpu_heavy_process_mib)
        if reason is None:
            return
        if reason != announced:
            log(_("Waiting for the GPU: {reason}.", reason=reason))
            announced = reason
        time.sleep(config.gpu_poll_seconds)


def run_index(config: Config, store: Store, embedder: Embedder,
              log: Callable[[str], None] = print) -> IndexStats:
    stats = IndexStats()
    if store.ensure_model(embedder.name):
        log(_("The model changed to {model}: rebuilding the whole index.", model=embedder.name))

    known = store.file_states()
    seen: set[str] = set()
    for path, mtime, size in iter_files(config):
        stats.scanned += 1
        seen.add(path)
        if known.get(path) == (mtime, size):
            stats.unchanged += 1
            continue
        try:
            text = extract_text(Path(path))
        except Exception as error:  # unreadable, locked or malformed file
            stats.errors.append(f"{path}: {error}")
            continue
        if not text:
            stats.skipped += 1
            # Record it with no chunks, so an unchanged file isn't read again.
            store.replace_file(path, mtime, size, [], np.empty((0, 0), dtype=np.float32))
            continue
        chunks = chunk_text(text, config.chunk_chars, config.chunk_overlap)
        wait_for_gpu(config, embedder, log)
        try:
            vectors = embedder.encode([c[1] for c in chunks], kind="passage")
        except Exception as error:
            stats.errors.append(f"{path}: {error}")
            continue
        store.replace_file(path, mtime, size, chunks, vectors)
        stats.indexed += 1
        stats.chunks += len(chunks)
        if stats.indexed % 50 == 0:
            log(_("  {indexed} files indexed ({scanned} scanned)", indexed=stats.indexed, scanned=stats.scanned))

    # A root that isn't there now (an unplugged drive, an offline share) keeps its entries:
    # only files missing from a root that could be scanned are removed.
    offline = [os.path.normcase(os.path.join(str(Path(r).expanduser()), ""))
               for r in config.roots if not Path(r).expanduser().is_dir()]
    gone = [p for p in known if p not in seen
            and not any(os.path.normcase(p).startswith(root) for root in offline)]
    if offline:
        log(_("Not available now, kept as indexed: {roots}", roots=", ".join(offline)))
    store.remove_files(gone)
    stats.removed = len(gone)
    return stats
