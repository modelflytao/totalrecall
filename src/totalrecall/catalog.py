from __future__ import annotations
from datetime import datetime
from . import patterns_store
from .strength import strength, rule_targets


def build(top_k: int, now: datetime) -> list[dict]:
    pats = patterns_store.all()
    ranked = sorted(pats, key=lambda p: strength(p, now), reverse=True)
    chosen = list(ranked[:top_k])
    seen = {p.id for p in chosen}
    for p in pats:                       # always pin applied patterns so recurrence re-attributes
        if p.applied_at and p.id not in seen:
            chosen.append(p)
            seen.add(p.id)
    # applied/rule_scope tell the analyzer which entries are live rules and in which
    # tools those rules are readable, so it can avoid judging e.g. an OpenCode session
    # (which cannot see ~/.claude/totalrecall-rules.md) against a Claude Code rule.
    return [
        {"id": p.id, "category": p.category,       # title is just description[:80]
         "description": p.description[:160],
         "applied": bool(p.applied_at),
         "rule_scope": list(rule_targets(p)) or None}
        for p in chosen
    ]
