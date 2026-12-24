from __future__ import annotations
import os
import time
from datetime import datetime, timezone
from pathlib import Path


def state_dir() -> Path:
    override = os.environ.get("TOTALRECALL_HOME")
    return Path(override) if override else Path.home() / ".totalrecall"


def queue_dir() -> Path:
    return state_dir() / "queue"


def ledger_path() -> Path:
    return state_dir() / "ledger.json"


def patterns_dir() -> Path:
    return state_dir() / "patterns"


def patterns_index_path() -> Path:
    return patterns_dir() / "index.json"


def insights_path() -> Path:
    return state_dir() / "insights.md"


def proposals_path() -> Path:
    return state_dir() / "proposals.json"


def proposals_md_path() -> Path:
    return state_dir() / "proposals.md"


def config_path() -> Path:
    return state_dir() / "config.toml"


def log_path() -> Path:
    return state_dir() / "log"


def analysis_cwd() -> Path:
    """Dedicated cwd for headless analysis sessions (used for self-exclusion)."""
    return state_dir() / "analysis"


def opencode_cache_dir() -> Path:
    return state_dir() / "opencode-cache"


def opencode_sync_path() -> Path:
    return state_dir() / "opencode-sync.json"


def merged_dir() -> Path:
    """Patterns that synth folded into another one (kept so a bad merge can be undone)."""
    return state_dir() / "patterns-merged"


def write_atomic(path: Path, text: str, newline: str | None = None) -> None:
    """Replace `path` in one step, so a killed process never leaves half a file behind."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8", newline=newline)
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:          # Windows: a reader briefly holds the target open
            if attempt == 4:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


def log(message: str) -> None:
    """Append one timestamped line to the log. Never raises."""
    try:
        state_dir().mkdir(parents=True, exist_ok=True)
        with log_path().open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}\n")
    except Exception:
        pass


def ensure_dirs() -> None:
    for d in (state_dir(), queue_dir(), patterns_dir(), analysis_cwd()):
        d.mkdir(parents=True, exist_ok=True)
