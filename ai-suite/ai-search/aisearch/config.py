"""Settings, read from a TOML file in the user's config folder."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from ailang import Messages

_ = Messages("aisearch")

TEXT_EXTENSIONS = [
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".log", ".tex",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".xml",
    ".html", ".htm", ".css",
    ".py", ".ipynb", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".c", ".cc", ".cpp",
    ".h", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".lua", ".sql",
    ".sh", ".ps1", ".psm1", ".psd1", ".bat", ".cmd",
    ".pdf", ".docx",
]

EXCLUDE_DIRS = [
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox",
    ".mypy_cache", ".pytest_cache", "$Recycle.Bin", "System Volume Information",
    "AppData", ".cache", "site-packages", "dist", "build", "target",
]


# Settings from before embeddings moved to Ollama; ignored when an old file has them.
OBSOLETE = {"device", "max_seq_length", "model_in_subprocess"}


def app_dir() -> Path:
    """Folder for the config and the index: %APPDATA%\\aisearch on Windows."""
    override = os.environ.get("AISEARCH_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "aisearch"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "aisearch"


def _default_roots() -> list[str]:
    home = Path.home()
    return [str(home / name) for name in ("Documents", "Desktop", "Downloads")]


@dataclass
class Config:
    # Folders to index.
    roots: list[str] = field(default_factory=_default_roots)
    extensions: list[str] = field(default_factory=lambda: list(TEXT_EXTENSIONS))
    exclude_dirs: list[str] = field(default_factory=lambda: list(EXCLUDE_DIRS))
    max_file_mb: float = 20.0

    # Chunking: characters per chunk and the overlap between neighbours.
    chunk_chars: int = 800
    chunk_overlap: int = 120

    # Embedding model, served by Ollama ("ollama pull bge-m3"). "hash" is a tiny
    # built-in stand-in for tests. bge-m3 handles Japanese and English well.
    model: str = "bge-m3"
    ollama_url: str = "http://127.0.0.1:11434"
    batch_size: int = 32            # chunks per request to Ollama
    query_prefix: str = ""          # e.g. "query: " for the e5 models
    passage_prefix: str = ""        # e.g. "passage: " for the e5 models

    # Ollama frees the model this many seconds after the last request; the server
    # also drops the index vectors from memory then.
    idle_unload_seconds: int = 300

    # Indexing waits while other AI work holds the GPU: when less than
    # gpu_min_free_mib of VRAM is free, or another process holds at least
    # gpu_heavy_process_mib (browsers use a few hundred MiB, so they don't count).
    wait_for_idle_gpu: bool = True
    gpu_min_free_mib: int = 4096
    gpu_heavy_process_mib: int = 2048
    gpu_poll_seconds: int = 30

    # Local search server.
    host: str = "127.0.0.1"
    port: int = 8765

    @property
    def db_path(self) -> Path:
        return app_dir() / "index.sqlite3"

    @property
    def config_path(self) -> Path:
        return app_dir() / "config.toml"


def load(path: Path | None = None) -> Config:
    config = Config()
    path = path or config.config_path
    if path.exists():
        # utf-8-sig: Notepad and PowerShell 5.1 may save the file with a BOM.
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        known = {f.name for f in fields(Config)}
        for key in OBSOLETE & set(data):   # settings of the old PyTorch embedder
            del data[key]
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(_("{path}: unknown settings {names}", path=path, names=", ".join(unknown)))
        for key, value in data.items():
            setattr(config, key, value)
    config.extensions = [e.lower() if e.startswith(".") else "." + e.lower() for e in config.extensions]
    # The suite-wide Ollama address (setup's AISUITE_LLM_URL) wins over the file, so one
    # setting moves every tool, e.g. to Ollama on another PC. Not when the suite's LLM is
    # an OpenAI-style server such as Strata: embeddings still come from Ollama then.
    env = os.environ.get
    suite_url = env("AISUITE_LLM_URL") if (env("AISUITE_API") or "ollama") == "ollama" else None
    config.ollama_url = env("AISEARCH_OLLAMA_URL") or suite_url or config.ollama_url
    return config


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return "'" + value + "'" if "'" not in value else '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[\n" + "".join(f"    {_toml_value(v)},\n" for v in value) + "]"
    raise TypeError(type(value))


def write_default(path: Path | None = None) -> Path:
    config = Config()
    path = path or config.config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# aisearch settings. Delete a line to use the default.\n"]
    for f in fields(Config):
        lines.append(f"{f.name} = {_toml_value(getattr(config, f.name))}\n")
    path.write_text("".join(lines), encoding="utf-8")
    return path
