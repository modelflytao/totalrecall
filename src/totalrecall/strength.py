from __future__ import annotations
import math
from datetime import datetime, timezone
from .models import Pattern

HALF_LIFE_DAYS = 14.0
FADING_DAYS = 30


def _parse(ts: str) -> datetime:
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _days_since(ts: str, now: datetime) -> float:
    return max(0.0, (now - _parse(ts)).total_seconds() / 86400.0)


def strength(p: Pattern, now: datetime) -> float:
    recency = math.exp(-_days_since(p.last_seen, now) / HALF_LIFE_DAYS)
    return p.occurrences * recency * (p.severity / 5.0)


# Applied rules live in ~/.claude/totalrecall-rules.md, which is read by Claude Code
# main sessions. Recurrences in Codex/OpenCode are structurally unreachable by the rule.
# Sub-agent transcripts ("claude-code-subagent") are excluded too: they are no longer
# analyzed (reconcile skips them) and the forensic review found rule adherence there
# near zero, so legacy sub-agent evidence must not drive a verdict either.
REACHABLE_TOOL = "claude-code"
MIN_INEFFECTIVE_RECURRENCES = 2   # need >=2 distinct reachable sessions before condemning


def reachable_sessions(p: Pattern, after: str | None = None) -> set[str]:
    """Distinct sessions in which a managed rule could have been read, optionally only
    those whose evidence timestamp is later than `after` (e.g. the rule's applied_at).
    Evidence without a timestamp is excluded when `after` is given: it cannot be
    proven post-apply."""
    at = _parse(after) if after else None
    out = set()
    for e in p.evidence:
        if e.tool != REACHABLE_TOOL:
            continue
        if at is not None and not (e.ts and _parse(e.ts) > at):
            continue
        out.add(e.session_id)
    return out


def reachable_count(p: Pattern) -> int:
    """Reachable distinct sessions; patterns without stored evidence (legacy) fall back
    to their raw occurrence count."""
    if not p.evidence:
        return p.occurrences
    return len(reachable_sessions(p))


def derive_status(p: Pattern, now: datetime, resolved_after_days: int = 14) -> str:
    if p.status == "resolved":
        return "resolved"                     # resolved stays sticky (manual/verified clean window)
    if p.applied_at:
        if p.verdict_override == "waived":
            return "waived"                   # forensic/human override of a machine misjudgment
        reachable = reachable_sessions(p, after=p.applied_at)
        if len(reachable) >= MIN_INEFFECTIVE_RECURRENCES:
            return "ineffective"              # re-derived each render; no longer permanently sticky
        if not reachable and _days_since(p.applied_at, now) >= resolved_after_days:
            return "resolved"
    return "fading" if _days_since(p.last_seen, now) > FADING_DAYS else "active"
