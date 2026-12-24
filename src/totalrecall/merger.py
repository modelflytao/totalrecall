from __future__ import annotations
import hashlib
import re
from difflib import SequenceMatcher
from .models import Finding, Pattern
from . import patterns_store
from .strength import _parse

SIM_THRESHOLD = 0.82


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if text.isascii():
        return s[:60] or "pattern"
    # Chinese text leaves only fragments such as "turn-44"; without a hash, unrelated
    # findings would share an id and be merged.
    return f"{s[:48] or 'pattern'}-{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}"


def _similar(a: str, b: str) -> bool:
    m = SequenceMatcher(None, a.lower(), b.lower())
    # the quick ratios are cheap upper bounds of ratio(): same answer, far less work
    return (m.real_quick_ratio() >= SIM_THRESHOLD and m.quick_ratio() >= SIM_THRESHOLD
            and m.ratio() >= SIM_THRESHOLD)


def _slug_for(f: Finding) -> str:
    # model output becomes a file name; a pattern_id we do not know is as good as a slug
    return _slugify(f.slug or f.pattern_id or f.description)


def _find_target(f: Finding, existing: list[Pattern]) -> Pattern | None:
    if f.pattern_id:
        for p in existing:
            if p.id == f.pattern_id:
                return p
    slugs = {f.slug, _slug_for(f)}
    for p in existing:
        if p.id in slugs:
            return p
    for p in existing:
        if _similar(p.description, f.description):
            return p
    return None


def _apply(p: Pattern, f: Finding, now: str) -> None:
    # Dedup occurrences by snippet OR session (occurrences = distinct sessions, I1).
    # But do NOT early-return: recency and the post-apply recurrence check must still
    # run even when the same session is re-analyzed (HOLE A — keeps the Phase-2 loop honest).
    same = [e for e in p.evidence
            if e.snippet_hash == f.evidence.snippet_hash or e.session_id == f.evidence.session_id]
    if not same:
        p.occurrences += 1
        p.evidence.append(f.evidence)
    else:
        # A resumed session (same id, later friction) keeps ONE evidence entry but that
        # entry must carry the LATER timestamp, or a post-apply recurrence in a resumed
        # session stays invisible to the Phase-2 verdict.
        for i, e in enumerate(p.evidence):
            if e in same and (f.evidence.ts or "") > (e.ts or ""):
                p.evidence[i] = f.evidence
                break
    p.last_seen = max(p.last_seen, now, key=_parse)     # backfills analyze old sessions late
    p.first_seen = min(p.first_seen, now, key=_parse)
    p.severity = max(p.severity, f.severity)
    if f.phase2_hint and not p.phase2_hint:
        p.phase2_hint = f.phase2_hint
    if p.source != f_source(f):
        p.source = "both"
    # NOTE: the "ineffective" verdict is intentionally NOT set here. It is derived at
    # render time (strength.derive_status) with reachability + distinct-session filtering,
    # so a single or cross-tool (Codex/OpenCode) recurrence can no longer permanently
    # condemn a rule the way a stored sticky status once did.


def f_source(f: Finding) -> str:
    return "llm"


def merge(findings: list[Finding], now: str) -> None:
    if not findings:
        return
    existing = patterns_store.all()
    for f in findings:
        target = _find_target(f, existing)
        if target is None:
            pid = _slug_for(f)
            target = Pattern(
                id=pid, title=f.description[:80], category=f.category, source="llm",
                description=f.description, first_seen=now, last_seen=now,
                occurrences=0, severity=f.severity, evidence=[], phase2_hint=f.phase2_hint,
            )
            existing.append(target)
        _apply(target, f, now)
        patterns_store.save(target)
