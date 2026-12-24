from datetime import datetime, timezone
from totalrecall import proposer, patterns_store, proposals_store, paths
from totalrecall.models import Pattern
from totalrecall.proposals_store import Proposal

NOW = datetime(2026, 6, 15, tzinfo=timezone.utc)

def _p(pid, occ, applied_at=None, status="active"):
    return Pattern(pid, f"t-{pid}", "c", "llm", f"d-{pid}",
                   "2026-06-01T00:00:00Z", "2026-06-14T00:00:00Z", occ, 3,
                   status=status, applied_at=applied_at)

def test_selects_recurring_unaddressed_by_strength(home):
    paths.ensure_dirs()
    patterns_store.save(_p("hi", 9))                       # recurring, eligible
    patterns_store.save(_p("lo", 1))                       # below min_occ -> excluded
    patterns_store.save(_p("applied", 8, applied_at="2026-06-10T00:00:00Z"))  # already applied
    patterns_store.save(_p("mid", 4))                      # eligible
    cands = proposer.select_candidates(top_n=10, min_occ=3, now=NOW)
    ids = [p.id for p in cands]
    assert ids == ["hi", "mid"]                            # strength order, lo/applied excluded

def test_excludes_rejected(home):
    paths.ensure_dirs()
    patterns_store.save(_p("rej", 9))
    proposals_store.upsert(Proposal("p-rej", "rej", "f", "r", "why", status="rejected"))
    assert proposer.select_candidates(top_n=10, min_occ=3, now=NOW) == []

def _ev(sid, tool):
    from totalrecall.models import Evidence
    return Evidence(sid, tool, [1], "2026-06-14T00:00:00Z", "h-" + sid)

def test_excludes_patterns_whose_recurrence_is_unreachable_by_the_rule(home):
    # Rules land in ~/.claude/totalrecall-rules.md: only Claude Code main sessions read it.
    # A pattern seen only in Codex/OpenCode can't be fixed by such a rule -> don't draft.
    paths.ensure_dirs()
    codex_only = _p("codex-only", 9)
    codex_only.evidence = [_ev(f"c{i}", "codex") for i in range(9)]
    patterns_store.save(codex_only)
    mixed = _p("mixed", 5)
    mixed.evidence = [_ev("k1", "claude-code"), _ev("k2", "claude-code"),
                      _ev("k3", "claude-code"), _ev("c1", "codex"), _ev("o1", "opencode")]
    patterns_store.save(mixed)
    thin = _p("thin-reach", 6)              # 6 total but only 2 reachable sessions
    thin.evidence = [_ev("k1", "claude-code"), _ev("k2", "claude-code")] + \
                    [_ev(f"c{i}", "codex") for i in range(4)]
    patterns_store.save(thin)
    ids = [p.id for p in proposer.select_candidates(top_n=10, min_occ=3, now=NOW)]
    assert ids == ["mixed"]

def test_reachable_occurrences_counts_distinct_claude_code_sessions(home):
    p = _p("x", 4)
    p.evidence = [_ev("k1", "claude-code"), _ev("k1", "claude-code"), _ev("c1", "codex")]
    assert proposer.reachable_occurrences(p) == 1

def test_reachable_occurrences_falls_back_to_occurrences_without_evidence(home):
    assert proposer.reachable_occurrences(_p("legacy", 7)) == 7

def test_already_drafted_pattern_does_not_occupy_a_top_n_slot(home):
    paths.ensure_dirs()
    patterns_store.save(_p("drafted", 9))
    patterns_store.save(_p("fresh", 4))
    proposals_store.upsert(Proposal("p-drafted", "drafted", "f", "r", "why", status="drafted"))
    cands = proposer.select_candidates(top_n=1, min_occ=3, now=NOW)
    assert [p.id for p in cands] == ["fresh"]

def test_unreachable_recurrences_are_reported_not_silently_dropped(home):
    paths.ensure_dirs()
    codex_only = _p("codex-only", 9)
    codex_only.evidence = [_ev(f"c{i}", "codex") for i in range(9)]
    patterns_store.save(codex_only)
    patterns_store.save(_p("thin", 2))                 # below min_occ: not "unreachable", just rare
    skipped = proposer.unreachable_candidates(min_occ=3)
    assert [p.id for p in skipped] == ["codex-only"]

def test_respects_top_n(home):
    paths.ensure_dirs()
    for i, occ in enumerate([9, 8, 7]):
        patterns_store.save(_p(f"x{i}", occ))
    assert len(proposer.select_candidates(top_n=2, min_occ=3, now=NOW)) == 2
