from datetime import datetime, timezone
from totalrecall import merger, patterns_store, paths
from totalrecall.models import Pattern, Finding, Evidence
from totalrecall.strength import derive_status

NOW = datetime(2026, 6, 30, tzinfo=timezone.utc)

def _applied_pattern(applied_at, status="active"):
    return Pattern("pwsh", "T", "repeated-correction", "llm", "use pwsh",
                   "2026-06-01T00:00:00Z", "2026-06-05T00:00:00Z", 2, 3,
                   evidence=[Evidence("s0", "claude-code", [1], "2026-06-05T00:00:00Z", "h0")],
                   status=status, applied_at=applied_at)

def _finding(ts, h, sid="s9"):
    return Finding("repeated-correction", "use pwsh again", 3,
                   Evidence(sid, "claude-code", [2], ts, h), pattern_id="pwsh")

def test_two_distinct_cc_recurrences_derive_ineffective(home):
    # NEW contract: >=2 distinct reachable (claude-code) post-apply recurrences -> ineffective.
    paths.ensure_dirs()
    patterns_store.save(_applied_pattern("2026-06-10T00:00:00Z"))
    merger.merge([_finding("2026-06-15T00:00:00Z", "h1", sid="s1")], now="2026-06-15T00:00:00Z")
    merger.merge([_finding("2026-06-16T00:00:00Z", "h2", sid="s2")], now="2026-06-16T00:00:00Z")
    assert derive_status(patterns_store.get("pwsh"), NOW) == "ineffective"

def test_single_recurrence_not_ineffective(home):
    # one post-apply recurrence no longer condemns (was the main false-positive source)
    paths.ensure_dirs()
    patterns_store.save(_applied_pattern("2026-06-10T00:00:00Z"))
    merger.merge([_finding("2026-06-15T00:00:00Z", "h1", sid="s1")], now="2026-06-15T00:00:00Z")
    assert derive_status(patterns_store.get("pwsh"), NOW) != "ineffective"
    assert patterns_store.get("pwsh").status != "ineffective"   # merger stores no sticky verdict

def test_no_change_if_recurrence_before_apply(home):
    paths.ensure_dirs()
    patterns_store.save(_applied_pattern("2026-06-30T00:00:00Z"))
    merger.merge([_finding("2026-06-15T00:00:00Z", "h3")], now="2026-06-15T00:00:00Z")
    assert patterns_store.get("pwsh").status == "active"

def test_ts_missing_recurrence_not_counted(home):
    # forensics rec #3: evidence with no timestamp can't be proven post-apply -> excluded,
    # never falls back to `now` to manufacture an ineffective verdict.
    paths.ensure_dirs()
    patterns_store.save(_applied_pattern("2026-06-10T00:00:00Z"))
    f = Finding("repeated-correction", "again", 3,
                Evidence("s9", "claude-code", [2], None, "hX"), pattern_id="pwsh")
    merger.merge([f], now="2026-06-20T00:00:00Z")
    assert derive_status(patterns_store.get("pwsh"), NOW) != "ineffective"
