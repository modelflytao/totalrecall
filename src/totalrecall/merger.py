from __future__ import annotations
import re
from difflib import SequenceMatcher
from .models import Finding, Pattern
from . import patterns_store

SIM_THRESHOLD = 0.82


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s or "pattern")[:60]


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _find_target(f: Finding, existing: list[Pattern]) -> Pattern | None:
    if f.pattern_id:
        for p in existing:
            if p.id == f.pattern_id:
                return p
    slug = f.slug or _slugify(f.description)
    for p in existing:
        if p.id == slug:
            return p
    for p in existing:
        if _similar(p.description, f.description) >= SIM_THRESHOLD:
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
    p.last_seen = now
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
    for f in findings:
        existing = patterns_store.all()
        target = _find_target(f, existing)
        if target is None:
            pid = f.slug or _slugify(f.description)
            target = Pattern(
                id=pid, title=f.description[:80], category=f.category, source="llm",
                description=f.description, first_seen=now, last_seen=now,
                occurrences=0, severity=f.severity, evidence=[], phase2_hint=f.phase2_hint,
            )
        _apply(target, f, now)
        patterns_store.save(target)
