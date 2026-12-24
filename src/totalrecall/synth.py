from __future__ import annotations
import json
from datetime import datetime, timezone
from pathlib import Path
from . import patterns_store, paths, config, render, orchestrator, ledger
from .models import distinct_sessions
from .strength import _parse


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ask_merges(patterns: list, model: str) -> list[list[str]]:
    """Ask the model which pattern ids are duplicates. Returns groups [keep, dup, dup...]."""
    catalog = [{"id": p.id, "title": p.title, "description": p.description} for p in patterns]
    prompt = (
        "You are consolidating a friction pattern library. Given these patterns, "
        "group ones that describe the SAME underlying friction. Output ONLY a JSON array "
        "of groups; each group is an array of ids where the FIRST id is the canonical "
        "survivor, e.g. [[\"keep-id\",\"dup-id\"]]. Only include groups with >1 id.\n\n"
        + json.dumps(catalog, ensure_ascii=False)
    )
    env = {}
    import os
    env.update(os.environ)
    env[config.load().analysis_marker_env] = "1"
    raw = orchestrator.default_runner(prompt, model, str(paths.analysis_cwd()), env)
    try:
        text = json.loads(raw).get("result", "")
    except json.JSONDecodeError:
        text = raw
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1:
        return []
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []


def _merge_into(keep_id: str, dup_id: str) -> None:
    keep = patterns_store.get(keep_id)
    dup = patterns_store.get(dup_id)
    if not keep or not dup:
        return
    # One evidence entry per session (as merger does), keeping the later one: counting
    # snippets instead inflated occurrences up to 6x for patterns merged many times.
    by_session = {e.session_id: i for i, e in enumerate(keep.evidence)}
    for e in dup.evidence:
        i = by_session.get(e.session_id)
        if i is None:
            by_session[e.session_id] = len(keep.evidence)
            keep.evidence.append(e)
        elif (e.ts or "") > (keep.evidence[i].ts or ""):
            keep.evidence[i] = e
    keep.occurrences = distinct_sessions(keep.evidence)
    keep.last_seen = max(keep.last_seen, dup.last_seen, key=_parse)
    keep.first_seen = min(keep.first_seen, dup.first_seen, key=_parse)
    keep.severity = max(keep.severity, dup.severity)
    keep.phase2_hint = keep.phase2_hint or dup.phase2_hint
    patterns_store.save(keep)
    patterns_store.archive(dup_id)


def run(cfg: config.Config) -> None:
    patterns = [p for p in patterns_store.all() if not p.applied_at]   # protect applied patterns
    if not patterns:
        return
    allowed = {p.id for p in patterns}      # the model may name applied or invented ids
    for group in _ask_merges(patterns, cfg.synth_model):
        if not isinstance(group, list):
            continue
        ids = [i for i in dict.fromkeys(x for x in group if isinstance(x, str)) if i in allowed]
        for dup in ids[1:]:
            _merge_into(ids[0], dup)
            allowed.discard(dup)
    lg = ledger.Ledger.load()
    n_projects = len({str(Path(p).parent) for p in lg.done_paths()})
    render.write(_now(), n_sessions=len(lg.done_paths()), n_projects=n_projects)
