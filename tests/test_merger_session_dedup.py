from totalrecall import merger, patterns_store, paths
from totalrecall.models import Finding, Evidence

def _f(sid, h, slug="pwsh"):
    return Finding("repeated-correction", "use pwsh", 3,
                   Evidence(sid, "opencode", [1], "2026-06-10T00:00:00Z", h), slug=slug)

def test_same_session_not_double_counted(home):
    paths.ensure_dirs()
    merger.merge([_f("ses_a", "h1")], now="2026-06-10T00:00:00Z")
    merger.merge([_f("ses_a", "h2")], now="2026-06-11T00:00:00Z")  # same session, new hash
    p = patterns_store.get("pwsh")
    assert p.occurrences == 1 and len(p.evidence) == 1   # deduped by session_id

def test_different_sessions_counted(home):
    paths.ensure_dirs()
    merger.merge([_f("ses_a", "h1")], now="2026-06-10T00:00:00Z")
    merger.merge([_f("ses_b", "h2")], now="2026-06-11T00:00:00Z")
    p = patterns_store.get("pwsh")
    assert p.occurrences == 2 and len(p.evidence) == 2

def test_resumed_session_refreshes_evidence_timestamp(home):
    # A session analysed before apply and resumed after it keeps ONE evidence entry
    # (occurrences unchanged) but that entry must carry the later friction's ts,
    # otherwise the post-apply recurrence is invisible to derive_status.
    paths.ensure_dirs()
    merger.merge([_f("ses_a", "h1")], now="2026-06-10T00:00:00Z")           # ts 2026-06-10
    later = Finding("repeated-correction", "use pwsh", 3,
                    Evidence("ses_a", "opencode", [7], "2026-06-20T00:00:00Z", "h2"), slug="pwsh")
    merger.merge([later], now="2026-06-20T00:00:00Z")
    p = patterns_store.get("pwsh")
    assert p.occurrences == 1 and len(p.evidence) == 1
    assert p.evidence[0].ts == "2026-06-20T00:00:00Z"
    assert p.evidence[0].turn_refs == [7] and p.evidence[0].snippet_hash == "h2"

def test_older_reanalysis_does_not_roll_evidence_timestamp_back(home):
    paths.ensure_dirs()
    merger.merge([Finding("repeated-correction", "use pwsh", 3,
                          Evidence("ses_a", "opencode", [7], "2026-06-20T00:00:00Z", "h2"),
                          slug="pwsh")], now="2026-06-20T00:00:00Z")
    merger.merge([_f("ses_a", "h1")], now="2026-06-10T00:00:00Z")           # older ts
    assert patterns_store.get("pwsh").evidence[0].ts == "2026-06-20T00:00:00Z"

def test_two_resumed_sessions_after_apply_derive_ineffective(home):
    from totalrecall.models import Pattern
    from totalrecall.strength import derive_status
    from datetime import datetime, timezone
    paths.ensure_dirs()
    patterns_store.save(Pattern(
        "pwsh", "T", "repeated-correction", "llm", "use pwsh",
        "2026-06-01T00:00:00Z", "2026-06-05T00:00:00Z", 2, 3,
        evidence=[Evidence("s1", "claude-code", [1], "2026-06-05T00:00:00Z", "h1"),
                  Evidence("s2", "claude-code", [1], "2026-06-05T00:00:00Z", "h2")],
        applied_at="2026-06-10T00:00:00Z"))
    for sid, h in (("s1", "h3"), ("s2", "h4")):
        merger.merge([Finding("repeated-correction", "use pwsh", 3,
                              Evidence(sid, "claude-code", [2], "2026-06-15T00:00:00Z", h),
                              slug="pwsh")], now="2026-06-15T00:00:00Z")
    p = patterns_store.get("pwsh")
    assert p.occurrences == 2
    assert derive_status(p, datetime(2026, 6, 20, tzinfo=timezone.utc)) == "ineffective"

def test_same_session_recurrence_after_apply_not_ineffective(home):
    # FIX: a single re-analyzed session recurring after apply must NOT flip ineffective.
    # (Same-session inflation was a documented false-positive source; a verdict now
    #  needs >=2 DISTINCT reachable sessions.) Uses claude-code to isolate "same session"
    #  as the reason (not cross-tool reachability).
    from totalrecall.models import Pattern
    from totalrecall.strength import derive_status
    from datetime import datetime, timezone
    paths.ensure_dirs()
    patterns_store.save(Pattern(
        "pwsh", "T", "repeated-correction", "llm", "use pwsh",
        "2026-06-01T00:00:00Z", "2026-06-05T00:00:00Z", 1, 3,
        evidence=[Evidence("ses_a", "claude-code", [1], "2026-06-05T00:00:00Z", "h1")],
        applied_at="2026-06-10T00:00:00Z"))
    recur = Finding("repeated-correction", "use pwsh", 3,
                    Evidence("ses_a", "claude-code", [2], "2026-06-15T00:00:00Z", "h2"), slug="pwsh")
    merger.merge([recur], now="2026-06-15T00:00:00Z")    # same session, ts > applied_at
    p = patterns_store.get("pwsh")
    assert p.occurrences == 1                            # not double-counted (I1 preserved)
    assert derive_status(p, datetime(2026, 6, 20, tzinfo=timezone.utc)) != "ineffective"
