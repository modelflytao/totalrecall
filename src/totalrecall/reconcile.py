from __future__ import annotations
import re
from datetime import datetime, timezone
from pathlib import Path
from . import ledger, queue, paths, config

RECENT_SECONDS = 120  # transcripts touched this recently are likely in-progress sessions


def claude_projects_dir() -> Path:
    return Path.home() / ".claude" / "projects"


def codex_sessions_dir() -> Path:
    return Path.home() / ".codex" / "sessions"


def opencode_cache_dir():
    return paths.opencode_cache_dir()


def _encoded_analysis_dir() -> str:
    # Claude Code encodes a cwd into a project dir name by replacing ':' '\\' '/'
    # AND '.' with '-' (e.g. C:\\Users\\u\\.totalrecall\\analysis ->
    # C--Users-u--totalrecall-analysis -- note '.totalrecall' -> '-totalrecall').
    return re.sub(r"[:/\\.]", "-", str(paths.analysis_cwd()))


def run(recent_seconds: int = RECENT_SECONDS, now: datetime | None = None) -> int:
    """Enqueue settled transcripts newer than the ledger, across enabled sources."""
    cfg = config.load()
    lg = ledger.Ledger.load()
    done = lg.done_paths()
    now = now or datetime.now(timezone.utc)
    now_s = now.timestamp()
    count = 0

    # Sweep pending entries whose transcript was pruned (Claude Code cleans old sessions):
    # rglob below only sees files that still exist, so nothing else would ever drop them.
    swept = False
    for _sid, ppath in lg.pending_items():
        if not Path(ppath).exists():
            swept = lg.drop_pending_path(ppath) or swept
    if swept:
        lg.save()

    sources = []
    if cfg.sources.get("claude_code"):
        sources.append((claude_projects_dir(), _encoded_analysis_dir()))
    if cfg.sources.get("codex"):
        sources.append((codex_sessions_dir(), None))   # codex sessions are never analysis sessions
    if cfg.sources.get("opencode"):
        sources.append((opencode_cache_dir(), None))   # exported cache; never analysis sessions

    for root, analysis_dir in sources:
        if not root.exists():
            continue
        for jsonl in root.rglob("*.jsonl"):
            if analysis_dir and jsonl.parent.name == analysis_dir:
                continue
            # Skip internal sub-agent / workflow transcripts: they are not
            # user-driven sessions, so analyzing them yields noise findings and
            # burns quota. Main sessions live directly under <project>/<uuid>.jsonl;
            # sub-agent runs live under a "subagents/" dir and are named agent-*.jsonl.
            if "subagents" in jsonl.parts or jsonl.name.startswith("agent-"):
                continue
            try:
                if now_s - jsonl.stat().st_mtime < recent_seconds:
                    continue   # in-progress; let it settle
            except OSError:
                continue
            if str(jsonl) in done:
                continue
            if not lg.retry_due(str(jsonl), now):
                continue   # analysis failed recently; respect the back-off window
            if not lg.is_new(jsonl):
                continue
            queue.enqueue(str(jsonl))
            count += 1
    return count
