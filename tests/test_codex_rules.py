"""Applied rules also go to Codex's AGENTS.md, and Codex sessions count in the verdict."""
import json
from datetime import datetime, timezone
import pytest
from totalrecall import applier, catalog, config, patterns_store, paths, proposals_store, proposer, render
from totalrecall.models import Evidence, Pattern
from totalrecall.proposals_store import Proposal
from totalrecall.strength import derive_status

NOW = datetime(2026, 6, 30, tzinfo=timezone.utc)
USER_TEXT = "# Mine\n\n\u3000\u3000keep me\n"


def _ev(sid, tool, ts="2026-06-14T00:00:00Z"):
    return Evidence(sid, tool, [1], ts, "h-" + sid)


def _pattern(pid="pwsh", evidence=(), **kw):
    return Pattern(pid, "T " + pid, "c", "llm", "d", "2026-06-01T00:00:00Z", "2026-06-29T00:00:00Z",
                   max(1, len(evidence)), 3, evidence=list(evidence), **kw)


@pytest.fixture
def cfg(home, tmp_path):
    paths.ensure_dirs()
    c = config.Config()
    c.sources = {**c.sources, "codex": True}
    c.rules_file, c.claude_md = str(tmp_path / "rules.md"), str(tmp_path / "CLAUDE.md")
    (tmp_path / "codex").mkdir()
    c.codex_agents_md = str(tmp_path / "codex" / "AGENTS.md")
    (tmp_path / "codex" / "AGENTS.md").write_bytes(USER_TEXT.encode())
    return c


def _apply(cfg, codex_rule_text=None, pid="pwsh"):
    if patterns_store.get(pid) is None:
        patterns_store.save(_pattern(pid))
    proposals_store.upsert(Proposal("p-" + pid, pid, "f", f"Rule {pid}.", "why", codex_rule_text=codex_rule_text))
    assert applier.apply(["p-" + pid], cfg, now=NOW) == 1
    return open(cfg.codex_agents_md, encoding="utf-8", newline="").read()


def test_apply_writes_the_rule_to_both_tools(cfg, tmp_path):
    text = _apply(cfg)
    assert text.startswith(USER_TEXT)
    assert "<!-- pattern: pwsh -->\n- Rule pwsh.\n" in text
    assert "Rule pwsh." in (tmp_path / "rules.md").read_text(encoding="utf-8")
    p = patterns_store.get("pwsh")
    assert p.applied_at == p.codex_applied_at == NOW.isoformat()
    assert (tmp_path / "codex" / "AGENTS.md.bak-totalrecall").read_bytes() == USER_TEXT.encode()


def test_later_rules_join_the_same_block_and_text_after_it_survives(cfg, tmp_path):
    f = tmp_path / "codex" / "AGENTS.md"
    f.write_bytes((_apply(cfg) + "\n## After\n").encode())
    text = _apply(cfg, pid="second")
    assert text.count("BEGIN TOTALRECALL-RULES") == text.count("END TOTALRECALL-RULES") == 1
    assert text.index("Rule pwsh.") < text.index("Rule second.") < text.index("END TOTALRECALL-RULES") < text.index("## After")


def test_crlf_file_stays_crlf(cfg, tmp_path):
    (tmp_path / "codex" / "AGENTS.md").write_bytes(b"# Mine\r\n")
    text = _apply(cfg)
    assert text.count("\n") == text.count("\r\n")


def test_codex_can_get_its_own_wording_or_none(cfg):
    assert "- Codex wording.\n" in _apply(cfg, codex_rule_text="Codex wording.")
    text = _apply(cfg, codex_rule_text="", pid="cc-only")
    assert "cc-only" not in text and patterns_store.get("cc-only").codex_applied_at is None


@pytest.mark.parametrize("off", ["source", "path", "no-codex"])
def test_codex_is_left_alone_when_not_in_use(cfg, tmp_path, off):
    if off == "source": cfg.sources["codex"] = False
    if off == "path": cfg.codex_agents_md = ""
    if off == "no-codex": cfg.codex_agents_md = str(tmp_path / "missing" / "AGENTS.md")
    patterns_store.save(_pattern()); proposals_store.upsert(Proposal("p-pwsh", "pwsh", "f", "R", "why"))
    assert applier.apply(["p-pwsh"], cfg, now=NOW) == 1
    assert patterns_store.get("pwsh").codex_applied_at is None
    assert (tmp_path / "codex" / "AGENTS.md").read_bytes() == USER_TEXT.encode() and not (tmp_path / "missing").exists()


def test_damaged_block_stops_apply_before_anything_is_written(cfg, tmp_path):
    (tmp_path / "codex" / "AGENTS.md").write_bytes(b"<!-- BEGIN TOTALRECALL-RULES -->\n")
    patterns_store.save(_pattern()); proposals_store.upsert(Proposal("p-pwsh", "pwsh", "f", "R", "why"))
    with pytest.raises(RuntimeError, match="TOTALRECALL-RULES"):
        applier.apply(["p-pwsh"], cfg, now=NOW)
    assert not (tmp_path / "rules.md").exists() and proposals_store.get("p-pwsh").status == "drafted"


# --- verdict: every tool is measured from the day ITS copy of the rule went live ---

RULED = dict(applied_at="2026-06-02T00:00:00Z", codex_applied_at="2026-06-20T00:00:00Z", applied_rule="r")


def test_codex_recurrences_count_only_after_the_codex_rule_went_live():
    old = [_ev("a", "codex", "2026-06-10T00:00:00Z"), _ev("b", "codex", "2026-06-11T00:00:00Z")]
    new = [_ev("c", "codex", "2026-06-25T00:00:00Z"), _ev("d", "codex", "2026-06-26T00:00:00Z")]
    assert derive_status(_pattern(evidence=old, **RULED), NOW) == "active"
    assert derive_status(_pattern(evidence=old + new, **RULED), NOW) == "ineffective"


def test_recurrences_add_up_across_tools():
    ev = [_ev("a", "claude-code", "2026-06-10T00:00:00Z"), _ev("b", "codex", "2026-06-25T00:00:00Z")]
    assert derive_status(_pattern(evidence=ev, **RULED), NOW) == "ineffective"


def test_clean_window_restarts_when_codex_gets_the_rule():
    assert derive_status(_pattern(**RULED), NOW) == "active"            # 10 days since Codex got it
    assert derive_status(_pattern(**{**RULED, "codex_applied_at": None}), NOW) == "resolved"


def test_insights_show_recurrences_per_tool(home):
    paths.ensure_dirs()
    patterns_store.save(_pattern(evidence=[_ev("a", "claude-code", "2026-06-10T00:00:00Z"), _ev("b", "claude-code", "2026-06-11T00:00:00Z")], **RULED))
    patterns_store.save(_pattern("cc", applied_at="2026-06-28T00:00:00Z", applied_rule="r"))
    render.write(NOW, 1, 1)
    text = paths.insights_path().read_text(encoding="utf-8")
    assert "应用后复发: claude-code×2 (自 2026-06-02) · codex×0 (自 2026-06-20)" in text
    assert "应用后复发: claude-code×0 (自 2026-06-28)\n" in text


def test_catalog_says_where_each_rule_is_readable(home):
    paths.ensure_dirs()
    patterns_store.save(_pattern("both", **RULED))
    patterns_store.save(_pattern("cc", applied_at="2026-06-28T00:00:00Z"))
    scope = {c["id"]: c["rule_scope"] for c in catalog.build(10, NOW)}
    assert scope == {"both": ["claude-code", "codex"], "cc": ["claude-code"]}


def test_codex_date_survives_a_round_trip(home):
    paths.ensure_dirs()
    patterns_store.save(_pattern(**RULED))
    assert patterns_store.get("pwsh").codex_applied_at == RULED["codex_applied_at"]


# --- proposals ---

@pytest.mark.parametrize("draft, shown", [({}, "Codex: 写入相同规则"), ({"codex_rule_text": "- Own wording."}, "Codex: 改写为 Own wording."),
                                          ({"codex_rule_text": ""}, "Codex: 不写入"), ({"codex_rule_text": "R"}, "Codex: 写入相同规则")])
def test_proposals_md_shows_what_codex_will_get(home, tmp_path, draft, shown):
    paths.ensure_dirs()
    paths.config_path().write_text(f"[sources]\ncodex = true\n[phase2]\ncodex_agents_md = '{tmp_path / 'AGENTS.md'}'\n", encoding="utf-8")
    patterns_store.save(_pattern(evidence=[_ev(f"s{i}", "claude-code") for i in range(3)]))
    reply = json.dumps({"result": json.dumps({"rule_text": "R", "rationale": "x", **draft})})
    assert proposer.propose(5, 3, NOW, "m", runner=lambda *a: reply) == 1
    assert shown in paths.proposals_md_path().read_text(encoding="utf-8")


def test_default_config_file_documents_the_codex_target(home):
    assert 'codex_agents_md = "~/.codex/AGENTS.md"' in config.default_toml()


# --- friction seen only in Codex ---

@pytest.fixture
def codex_on(cfg, tmp_path):
    f = {k: (tmp_path / v).as_posix() for k, v in dict(rules_file="rules.md", claude_md="CLAUDE.md", codex_agents_md="codex/AGENTS.md").items()}
    paths.config_path().write_text("[sources]\ncodex = true\n[phase2]\n" + "".join(f'{k} = "{v}"\n' for k, v in f.items()), encoding="utf-8")
    return cfg


def _codex_only(pid="cx", n=3):
    return _pattern(pid, evidence=[_ev(f"{pid}{i}", "codex") for i in range(n)])


def _propose(seen=None, **draft):
    def runner(prompt, *a):
        if seen is not None:
            seen.append(json.loads(prompt.split("```json\n", 1)[1].split("\n```", 1)[0]))
        return json.dumps({"result": json.dumps({"rationale": "x", **draft})})
    return proposer.propose(5, 3, NOW, "m", runner=runner)


def test_codex_sessions_make_a_pattern_eligible_only_while_codex_gets_rules(codex_on):
    patterns_store.save(_codex_only())
    patterns_store.save(_pattern("mix", evidence=[_ev("k", "claude-code"), _ev("m1", "codex"), _ev("m2", "codex")]))
    patterns_store.save(_pattern("oc", evidence=[_ev(f"o{i}", "opencode") for i in range(5)]))
    assert {p.id for p in proposer.select_candidates(9, 3, NOW)} == {"cx", "mix"}
    assert [p.id for p in proposer.unreachable_candidates(3)] == ["oc"]
    paths.config_path().unlink()
    assert proposer.select_candidates(9, 3, NOW) == []


def test_codex_only_rule_never_reaches_claude_code(codex_on, tmp_path):
    patterns_store.save(_codex_only())
    seen = []
    assert _propose(seen, rule_text="For CC.", codex_rule_text="For Codex.") == 1
    assert seen[0]["pattern"]["write_to"] == ["codex"] and "keep me" in seen[0]["codex_rules"]
    prop = proposals_store.get("p-cx")
    assert (prop.rule_text, prop.codex_rule_text) == ("", "For Codex.")
    md = paths.proposals_md_path().read_text(encoding="utf-8")
    assert "```\nFor Codex.\n```" in md and "仅写入 Codex" in md
    assert applier.apply(["p-cx"], config.load(), now=NOW) == 1
    assert "- For Codex.\n" in (tmp_path / "codex/AGENTS.md").read_text(encoding="utf-8")
    assert not (tmp_path / "rules.md").exists() and not (tmp_path / "CLAUDE.md").exists()
    p = patterns_store.get("cx")
    assert p.applied_at is None and p.codex_applied_at == NOW.isoformat() and p.applied_rule == "For Codex."


def test_codex_only_rule_put_in_the_wrong_field_is_still_used(codex_on):
    patterns_store.save(_codex_only())
    assert _propose(rule_text="Rule.") == 1
    assert (proposals_store.get("p-cx").rule_text, proposals_store.get("p-cx").codex_rule_text) == ("", "Rule.")


def test_no_rule_for_either_tool_means_no_proposal(codex_on):
    patterns_store.save(_codex_only())
    assert _propose(rule_text="", codex_rule_text="") == 0


def test_codex_only_proposal_waits_while_codex_is_off(codex_on):
    patterns_store.save(_codex_only())
    _propose(codex_rule_text="R")
    codex_on.codex_agents_md = ""
    assert applier.apply(["p-cx"], codex_on, now=NOW) == 0
    assert proposals_store.get("p-cx").status == "drafted"


def test_codex_only_rule_is_treated_as_applied_everywhere(home, monkeypatch):
    from totalrecall import synth
    paths.ensure_dirs()
    ev = [_ev("a", "codex", "2026-06-25T00:00:00Z"), _ev("b", "codex", "2026-06-26T00:00:00Z")]
    patterns_store.save(_pattern("cx", evidence=ev, codex_applied_at="2026-06-20T00:00:00Z", applied_rule="r"))
    assert derive_status(patterns_store.get("cx"), NOW) == "ineffective"
    entry = catalog.build(0, NOW)[0]                                  # pinned although top_k is 0
    assert entry["applied"] is True and entry["rule_scope"] == ["codex"]
    monkeypatch.setattr(synth, "_ask_merges", lambda *a: pytest.fail("applied patterns must not be merged"))
    synth.run(config.Config())
    render.write(NOW, 1, 1)
    assert "应用后复发: codex×2 (自 2026-06-20)" in paths.insights_path().read_text(encoding="utf-8")



def test_propose_works_with_the_codex_target_switched_off(home):
    paths.ensure_dirs()
    paths.config_path().write_text("[sources]\ncodex = true\n[phase2]\ncodex_agents_md = ''\n", encoding="utf-8")
    patterns_store.save(_pattern(evidence=[_ev(f"s{i}", "claude-code") for i in range(3)]))
    seen = []
    assert _propose(seen, rule_text="R") == 1 and "codex_rules" not in seen[0]


def test_a_pattern_that_needs_no_rule_is_asked_about_once(codex_on):
    patterns_store.save(_codex_only())
    assert _propose(rule_text="", codex_rule_text="") == 0
    assert proposals_store.get("p-cx").status == "declined"
    assert "- cx: x" in paths.proposals_md_path().read_text(encoding="utf-8")
    assert proposer.select_candidates(9, 3, NOW) == []


def test_an_unusable_reply_is_not_a_decision(codex_on):
    patterns_store.save(_codex_only())
    assert proposer.propose(5, 3, NOW, "m", runner=lambda *a: json.dumps({"result": "sorry"})) == 0
    assert _propose() == 0                                         # neither text was given
    assert [p.id for p in proposer.select_candidates(9, 3, NOW)] == ["cx"]
