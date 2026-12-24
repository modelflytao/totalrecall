from datetime import datetime, timezone
import pytest
from totalrecall.models import Pattern, Evidence
from totalrecall.strength import strength, derive_status

NOW = datetime(2026, 6, 15, tzinfo=timezone.utc)

def _p(occ, last, sev=3, status="active"):
    return Pattern("x", "T", "c", "llm", "d", "2026-06-01T00:00:00Z", last, occ, sev,
                   status=status)

def test_more_occurrences_more_strength():
    a = strength(_p(1, "2026-06-15T00:00:00Z"), NOW)
    b = strength(_p(5, "2026-06-15T00:00:00Z"), NOW)
    assert b > a

def test_recency_decay():
    fresh = strength(_p(3, "2026-06-15T00:00:00Z"), NOW)
    stale = strength(_p(3, "2026-05-01T00:00:00Z"), NOW)
    assert fresh > stale

def test_strength_halves_after_one_half_life():
    fresh = strength(_p(4, "2026-06-15T00:00:00Z"), NOW)
    assert strength(_p(4, "2026-06-01T00:00:00Z"), NOW) == pytest.approx(fresh / 2)   # 14 days

def test_status_fading_when_old():
    assert derive_status(_p(3, "2026-06-14T00:00:00Z"), NOW) == "active"
    assert derive_status(_p(3, "2026-04-01T00:00:00Z"), NOW) == "fading"

def test_resolved_status_sticky():
    assert derive_status(_p(3, "2026-06-14T00:00:00Z", status="resolved"), NOW) == "resolved"


# --- Phase-2 verdict: reachability-filtered, >=2-distinct, waiver-aware ---

def _applied(evidence, status="active", override=None, applied="2026-06-01T00:00:00Z"):
    return Pattern("x", "T", "c", "llm", "d", "2026-05-01T00:00:00Z", "2026-06-14T00:00:00Z",
                   5, 3, evidence=evidence, status=status,
                   applied_at=applied, applied_rule="rule", verdict_override=override)

def _ev(sid, tool, ts):
    return Evidence(sid, tool, [1], ts, "h-" + sid)

def test_cross_tool_recurrence_not_ineffective():
    # rule lives in ~/.claude/totalrecall-rules.md; Codex/OpenCode can't read it -> unreachable
    p = _applied([_ev("c1", "codex", "2026-06-14T12:00:00Z"),
                  _ev("o1", "opencode", "2026-06-14T13:00:00Z")], applied="2026-06-14T00:00:00Z")
    assert derive_status(p, NOW) == "active"

def test_single_cc_recurrence_not_ineffective():
    p = _applied([_ev("s1", "claude-code", "2026-06-10T00:00:00Z")], applied="2026-06-08T00:00:00Z")
    assert derive_status(p, NOW) != "ineffective"

def test_two_distinct_cc_recurrences_ineffective():
    p = _applied([_ev("s1", "claude-code", "2026-06-10T00:00:00Z"),
                  _ev("s2", "claude-code", "2026-06-11T00:00:00Z")])
    assert derive_status(p, NOW) == "ineffective"

def test_same_session_repeats_count_once():
    p = _applied([_ev("s1", "claude-code", "2026-06-10T00:00:00Z"),
                  _ev("s1", "claude-code", "2026-06-11T00:00:00Z")])  # same session twice
    assert derive_status(p, NOW) != "ineffective"

def test_stored_ineffective_not_sticky_rederived():
    # stored 'ineffective' but only unreachable recurrence -> re-derived, no longer condemned
    p = _applied([_ev("c1", "codex", "2026-06-14T12:00:00Z")],
                 status="ineffective", applied="2026-06-14T00:00:00Z")
    assert derive_status(p, NOW) != "ineffective"

def test_verdict_override_waived_beats_recurrence():
    # explicit forensic waiver overrides even >=2 reachable recurrences
    p = _applied([_ev("s1", "claude-code", "2026-06-10T00:00:00Z"),
                  _ev("s2", "claude-code", "2026-06-11T00:00:00Z")], override="waived")
    assert derive_status(p, NOW) == "waived"

def test_reachable_sessions_helper_excludes_other_tools_and_subagents():
    from totalrecall.strength import reachable_sessions
    p = _applied([_ev("s1", "claude-code", "2026-06-10T00:00:00Z"),
                  _ev("s1", "claude-code", "2026-06-11T00:00:00Z"),     # same session twice
                  _ev("s2", "claude-code", "2026-05-20T00:00:00Z"),     # before `after`
                  _ev("a1", "claude-code-subagent", "2026-06-12T00:00:00Z"),
                  _ev("c1", "codex", "2026-06-12T00:00:00Z")])
    assert reachable_sessions(p) == {"s1", "s2"}
    assert reachable_sessions(p, after="2026-06-01T00:00:00Z") == {"s1"}

def test_subagent_recurrences_do_not_condemn_a_rule():
    p = _applied([_ev("a1", "claude-code-subagent", "2026-06-10T00:00:00Z"),
                  _ev("a2", "claude-code-subagent", "2026-06-11T00:00:00Z")])
    assert derive_status(p, NOW) != "ineffective"

def test_resolved_when_only_unreachable_recurrence_after_window():
    # 14+ days since apply, zero reachable (CC) recurrence -> resolved
    p = _applied([_ev("c1", "codex", "2026-06-10T00:00:00Z")], applied="2026-06-01T00:00:00Z")
    assert derive_status(p, NOW) == "resolved"
