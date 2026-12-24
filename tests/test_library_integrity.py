"""Counts mean distinct sessions, dates never move backwards, files are never half-written."""
import json
import pytest
from datetime import datetime, timezone
from totalrecall import (merger, patterns_store, paths, synth, config, render, hookinstall,
                         ledger, catalog)
from totalrecall.models import Pattern, Evidence, Finding


def _ev(sid, h, ts="2026-06-10T00:00:00Z", tool="claude-code"):
    return Evidence(sid, tool, [1], ts, h)


def _p(pid, evidence, occ=None, **kw):
    return Pattern(pid, pid, "c", "llm", f"desc {pid}", kw.pop("first", "2026-06-05T00:00:00Z"),
                   kw.pop("last", "2026-06-10T00:00:00Z"), len(evidence) if occ is None else occ, 3,
                   evidence=evidence, **kw)


def _f(slug=None, desc="something", sid="s9", h="h9", pattern_id=None):
    return Finding("c", desc, 3, _ev(sid, h), pattern_id=pattern_id, slug=slug)


# --- occurrences -----------------------------------------------------------------------

def test_synth_merge_counts_distinct_sessions(home):
    paths.ensure_dirs()
    patterns_store.save(_p("keep", [_ev("s1", "a"), _ev("s2", "b")]))
    patterns_store.save(_p("dup", [_ev("s1", "c", ts="2026-06-20T00:00:00Z"), _ev("s3", "d")],
                           first="2026-06-01T00:00:00Z"))
    synth._merge_into("keep", "dup")
    k = patterns_store.get("keep")
    assert k.occurrences == 3 and len(k.evidence) == 3
    assert next(e.ts for e in k.evidence if e.session_id == "s1") == "2026-06-20T00:00:00Z"
    assert k.first_seen == "2026-06-01T00:00:00Z"


def test_inflated_stored_count_is_corrected_on_load(home):
    # libraries written before the synth fix hold one count per snippet, not per session
    paths.ensure_dirs()
    patterns_store.save(_p("x", [_ev("s1", "a"), _ev("s1", "b"), _ev("s2", "c")], occ=3))
    assert patterns_store.get("x").occurrences == 2
    merger.merge([_f(pattern_id="x")], now="2026-06-11T00:00:00Z")
    assert patterns_store.get("x").occurrences == 3      # one genuinely new session


def test_legacy_count_without_evidence_is_preserved(home):
    paths.ensure_dirs()
    patterns_store.save(_p("x", [], occ=7))
    assert patterns_store.get("x").occurrences == 7


# --- synth safety ----------------------------------------------------------------------

def test_synth_ignores_groups_naming_unknown_or_applied_ids(home, monkeypatch):
    paths.ensure_dirs()
    patterns_store.save(_p("a", [_ev("s1", "a")]))
    patterns_store.save(_p("ruled", [_ev("s2", "b")], applied_at="2026-06-02T00:00:00Z"))
    monkeypatch.setattr(synth, "_ask_merges", lambda ps, m: [["a", "ruled"], ["a", "a"], "junk", ["a", None]])
    synth.run(config.load())
    assert {p.id for p in patterns_store.all()} == {"a", "ruled"}


def test_synth_archives_merged_patterns_instead_of_destroying_them(home):
    paths.ensure_dirs()
    patterns_store.save(_p("keep", [_ev("s1", "a")]))
    patterns_store.save(_p("dup", [_ev("s2", "b")]))
    synth._merge_into("keep", "dup")
    assert json.loads((paths.merged_dir() / "dup.json").read_text(encoding="utf-8"))["id"] == "dup"
    assert patterns_store.index_ids() == ["keep"]


# --- merger ----------------------------------------------------------------------------

def test_analyzing_an_older_session_does_not_move_last_seen_back(home):
    paths.ensure_dirs()
    patterns_store.save(_p("x", [_ev("s1", "a")], last="2026-06-20T00:00:00Z"))
    merger.merge([_f(pattern_id="x")], now="2026-06-01T00:00:00Z")
    p = patterns_store.get("x")
    assert p.last_seen == "2026-06-20T00:00:00Z" and p.first_seen == "2026-06-01T00:00:00Z"


def test_unrelated_chinese_findings_without_slug_stay_separate(home):
    paths.ensure_dirs()
    merger.merge([_f(desc="助手改写了用户的原文", h="1"), _f(desc="命令行参数写错导致报错", h="2")],
                 now="2026-06-10T00:00:00Z")
    assert len(patterns_store.all()) == 2


def test_chinese_findings_mentioning_the_same_turn_number_stay_separate(home):
    paths.ensure_dirs()
    merger.merge([_f(desc="用户在 turn 44 中途停止了生成流程", h="1"),
                  _f(desc="助手于 turn 44 写错了命令行参数", h="2", sid="s8")], now="2026-06-10T00:00:00Z")
    assert len(patterns_store.all()) == 2


def test_unknown_pattern_id_is_used_as_the_slug(home):
    paths.ensure_dirs()
    merger.merge([_f(pattern_id="merged-away-id", desc="某个问题")], now="2026-06-10T00:00:00Z")
    assert patterns_store.index_ids() == ["merged-away-id"]

def test_model_supplied_slug_cannot_leave_the_patterns_dir(home):
    paths.ensure_dirs()
    merger.merge([_f(slug="../../evil/x:y")], now="2026-06-10T00:00:00Z")
    assert patterns_store.index_ids() == ["evil-x-y"]


def test_merge_reads_the_library_once_per_batch(home, monkeypatch):
    paths.ensure_dirs()
    calls = {"n": 0}
    real = patterns_store.all
    def counting():
        calls["n"] += 1
        return real()
    monkeypatch.setattr(patterns_store, "all", counting)
    merger.merge([_f(slug=f"slug-{i}", desc=f"{i}" * 30, h=str(i)) for i in range(5)],
                 now="2026-06-10T00:00:00Z")
    assert calls["n"] == 1 and len(patterns_store.index_ids()) == 5


# --- render / catalog ------------------------------------------------------------------

def test_render_honours_configured_resolved_window(home):
    paths.ensure_dirs()
    paths.config_path().write_text("[phase2]\nresolved_after_days = 3\n", encoding="utf-8")
    patterns_store.save(_p("x", [_ev("s1", "a", ts="2026-06-01T00:00:00Z")],
                           applied_at="2026-06-10T00:00:00Z", applied_rule="r"))
    render.write(datetime(2026, 6, 15, tzinfo=timezone.utc), 1, 1)     # 5 days later
    assert "✅ 已解决 (1)" in paths.insights_path().read_text(encoding="utf-8")


def test_catalog_does_not_send_the_title_twice(home):
    # title is description[:80]; sending both only cost tokens
    paths.ensure_dirs()
    patterns_store.save(_p("x", [_ev("s1", "a")]))
    assert "title" not in catalog.build(5, datetime(2026, 6, 15, tzinfo=timezone.utc))[0]


# --- files -----------------------------------------------------------------------------

def test_interrupted_write_leaves_previous_ledger_intact(home, monkeypatch):
    paths.ensure_dirs()
    ledger.Ledger({"s1": {"hash": "h", "path": "p"}}, {}).save()
    def killed(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(paths.os, "replace", killed)
    with pytest.raises(KeyboardInterrupt):
        ledger.Ledger({}, {}).save()
    assert ledger.Ledger.load().done_paths() == {"p"}


def test_init_backs_up_settings_before_changing_them(home, tmp_path, monkeypatch):
    s = tmp_path / "settings.json"
    s.write_text('{"model": "opus"}', encoding="utf-8")
    monkeypatch.setattr(hookinstall, "claude_settings_path", lambda: s)
    hookinstall.install_hook()
    assert (tmp_path / "settings.json.bak-totalrecall").read_text(encoding="utf-8") == '{"model": "opus"}'
    assert json.loads(s.read_text(encoding="utf-8"))["model"] == "opus"


def test_init_refuses_to_overwrite_unparseable_settings(home, tmp_path, monkeypatch):
    s = tmp_path / "settings.json"
    s.write_text('{"model": "opus", // comment\n}', encoding="utf-8")
    monkeypatch.setattr(hookinstall, "claude_settings_path", lambda: s)
    with pytest.raises(RuntimeError):
        hookinstall.install_hook()
    assert "// comment" in s.read_text(encoding="utf-8")


def test_init_accepts_settings_with_bom(home, tmp_path, monkeypatch):
    s = tmp_path / "settings.json"
    s.write_text('{"model": "opus"}', encoding="utf-8-sig")
    monkeypatch.setattr(hookinstall, "claude_settings_path", lambda: s)
    hookinstall.install_hook()
    assert json.loads(s.read_text(encoding="utf-8"))["model"] == "opus"
