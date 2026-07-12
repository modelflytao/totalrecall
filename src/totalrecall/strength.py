from __future__ import annotations
import math
from datetime import datetime, timezone
from .models import Pattern

HALF_LIFE_DAYS = 14.0
FADING_DAYS = 30


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _days_since(ts: str, now: datetime) -> float:
    return max(0.0, (now - _parse(ts)).total_seconds() / 86400.0)


def strength(p: Pattern, now: datetime) -> float:
    recency = math.exp(-_days_since(p.last_seen, now) / HALF_LIFE_DAYS)
    return p.occurrences * recency * (p.severity / 5.0)


# Applied rules live in ~/.claude/totalrecall-rules.md, which only Claude Code main
# sessions read. Recurrences in Codex/OpenCode (or any other tool) are structurally
# unreachable by the rule, so they must not count toward an "ineffective" verdict.
REACHABLE_TOOL = "claude-code"
MIN_INEFFECTIVE_RECURRENCES = 2   # need >=2 distinct reachable sessions before condemning


def derive_status(p: Pattern, now: datetime, resolved_after_days: int = 14) -> str:
    if p.status == "resolved":
        return "resolved"                     # resolved stays sticky (manual/verified clean window)
    if p.applied_at:
        if p.verdict_override == "waived":
            return "waived"                   # forensic/human override of a machine misjudgment
        at = _parse(p.applied_at)
        reachable = {e.session_id for e in p.evidence
                     if e.tool == REACHABLE_TOOL and e.ts and _parse(e.ts) > at}
        if len(reachable) >= MIN_INEFFECTIVE_RECURRENCES:
            return "ineffective"              # re-derived each render; no longer permanently sticky
        if not reachable and _days_since(p.applied_at, now) >= resolved_after_days:
            return "resolved"
    return "fading" if _days_since(p.last_seen, now) > FADING_DAYS else "active"
