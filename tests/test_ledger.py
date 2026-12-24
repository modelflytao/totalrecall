from datetime import datetime, timedelta, timezone
from totalrecall import ledger, paths

def test_unseen_then_seen(home):
    paths.ensure_dirs()
    p = home / "t.jsonl"
    p.write_text("hello", encoding="utf-8")
    lg = ledger.Ledger.load()
    assert lg.is_new(p) is True
    lg.mark_done("s1", p)
    lg.save()
    lg2 = ledger.Ledger.load()
    assert lg2.is_new(p) is False           # same content -> not new

def test_changed_content_is_new_again(home):
    paths.ensure_dirs()
    p = home / "t.jsonl"
    p.write_text("hello", encoding="utf-8")
    lg = ledger.Ledger.load()
    lg.mark_done("s1", p); lg.save()
    p.write_text("hello world", encoding="utf-8")   # grew
    assert ledger.Ledger.load().is_new(p) is True

def test_pending_roundtrip(home):
    paths.ensure_dirs()
    lg = ledger.Ledger.load()
    lg.mark_pending("s9", "/path/x.jsonl"); lg.save()
    assert ("s9", "/path/x.jsonl") in ledger.Ledger.load().pending_items()


# --- pending hygiene: drop entries whose transcript vanished; back off retries ---

T0 = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)

def test_drop_pending_path_removes_entry(home):
    paths.ensure_dirs()
    lg = ledger.Ledger.load()
    lg.mark_pending("s9", "/path/x.jsonl"); lg.save()
    lg = ledger.Ledger.load()
    assert lg.drop_pending_path("/path/x.jsonl") is True
    lg.save()
    assert ledger.Ledger.load().pending_items() == []

def test_retry_not_due_right_after_failure(home):
    lg = ledger.Ledger.load()
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=5)) is False

def test_retry_due_after_first_backoff_window(home):
    lg = ledger.Ledger.load()
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=31)) is True

def test_backoff_doubles_with_each_failed_attempt(home):
    lg = ledger.Ledger.load()
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)          # second failure -> 60 min window
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=31)) is False
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=61)) is True

def test_backoff_survives_save_and_load(home):
    paths.ensure_dirs()
    lg = ledger.Ledger.load()
    lg.mark_pending("s1", "/p/a.jsonl", now=T0); lg.save()
    lg2 = ledger.Ledger.load()
    assert lg2.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=5)) is False
    assert ("s1", "/p/a.jsonl") in lg2.pending_items()   # (sid, path) API unchanged

def test_legacy_string_pending_entry_is_due_and_upgradable(home):
    # ledgers written before backoff existed store pending as sid -> path (a bare string)
    paths.ensure_dirs()
    paths.ledger_path().write_text('{"done": {}, "pending": {"s1": "/p/a.jsonl"}}', encoding="utf-8")
    lg = ledger.Ledger.load()
    assert ("s1", "/p/a.jsonl") in lg.pending_items()
    assert lg.retry_due("/p/a.jsonl", now=T0) is True
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=5)) is False

def test_unknown_path_is_due(home):
    assert ledger.Ledger.load().retry_due("/never/seen.jsonl", now=T0) is True

def test_backoff_caps_at_twelve_hours(home):
    lg = ledger.Ledger.load()
    for _ in range(10):
        lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(hours=11)) is False
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(hours=12)) is True

def test_two_records_for_one_path_use_the_latest_attempt(home):
    # worker keys pending by `session.session_id or path`: a half-written transcript with
    # no id yet, then the real id, leaves two records for one path. The stale legacy one
    # must not defeat the back-off.
    paths.ensure_dirs()
    paths.ledger_path().write_text('{"done": {}, "pending": {"/p/a.jsonl": "/p/a.jsonl"}}',
                                   encoding="utf-8")
    lg = ledger.Ledger.load()
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    assert lg.retry_due("/p/a.jsonl", now=T0 + timedelta(minutes=5)) is False

def test_mark_done_clears_every_pending_record_for_that_path(home):
    paths.ensure_dirs()
    p = home / "a.jsonl"; p.write_text("x", encoding="utf-8")
    lg = ledger.Ledger.load()
    lg.mark_pending(str(p), str(p), now=T0)        # id-less first attempt
    lg.mark_pending("s1", str(p), now=T0)
    lg.mark_done("s1", p)
    assert lg.pending_items() == []

def test_naive_now_and_malformed_timestamp_do_not_crash(home):
    lg = ledger.Ledger.load()
    lg.mark_pending("s1", "/p/a.jsonl", now=T0)
    assert lg.retry_due("/p/a.jsonl", now=datetime(2026, 8, 1, 12, 5)) is False   # naive = UTC
    paths.ensure_dirs()
    paths.ledger_path().write_text(
        '{"done": {}, "pending": {"s2": {"path": "/p/b.jsonl", "attempts": 3, "last_attempt": "junk"}}}',
        encoding="utf-8")
    assert ledger.Ledger.load().retry_due("/p/b.jsonl", now=T0) is True        # unparseable -> due
