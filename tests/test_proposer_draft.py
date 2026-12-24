import json
from datetime import datetime, timezone
from totalrecall import proposer, patterns_store, proposals_store, paths
from totalrecall.models import Pattern

NOW = datetime(2026, 6, 15, tzinfo=timezone.utc)

def _p(pid, occ):
    return Pattern(pid, f"title {pid}", "repeated-correction", "llm", f"desc {pid}",
                   "2026-06-01T00:00:00Z", "2026-06-14T00:00:00Z", occ, 3)

def _runner_returns(obj):
    envelope = {"type": "result", "result": json.dumps(obj)}
    return lambda prompt, model, cwd, env: json.dumps(envelope)

def test_propose_creates_proposal_and_md(home):
    paths.ensure_dirs()
    patterns_store.save(_p("pwsh", 9))
    runner = _runner_returns({"rule_text": "Use PowerShell on Windows.",
                              "rationale": "recurs often",
                              "target_file": "~/.claude/totalrecall-rules.md"})
    n = proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    assert n == 1
    props = proposals_store.by_status("drafted")
    assert len(props) == 1 and props[0].rule_text == "Use PowerShell on Windows."
    assert props[0].pattern_id == "pwsh"
    md = paths.proposals_md_path().read_text(encoding="utf-8")
    assert "Use PowerShell on Windows." in md and props[0].id in md

def test_empty_rule_text_is_skipped(home):
    paths.ensure_dirs()
    patterns_store.save(_p("pwsh", 9))
    runner = _runner_returns({"rule_text": "", "rationale": "already covered",
                              "target_file": "~/.claude/totalrecall-rules.md"})
    n = proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    assert n == 0 and proposals_store.by_status("drafted") == []

def _with_evidence(p, tools):
    from totalrecall.models import Evidence
    p.evidence = [Evidence(f"s{i}", t, [1], "2026-06-14T00:00:00Z", f"h{i}")
                  for i, t in enumerate(tools)]
    return p

def test_prompt_tells_the_drafter_where_the_rule_is_reachable(home):
    paths.ensure_dirs()
    patterns_store.save(_with_evidence(_p("pwsh", 5), ["claude-code"] * 3 + ["codex"] * 2))
    seen = {}
    def runner(prompt, model, cwd, env):
        seen["prompt"] = prompt
        return json.dumps({"type": "result", "result": json.dumps(
            {"rule_text": "R", "rationale": "x", "target_file": "f"})})
    proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    payload = json.loads(seen["prompt"].split("```json\n", 1)[1].split("\n```", 1)[0])
    assert payload["pattern"]["evidence_tools"] == {"claude-code": 3, "codex": 2}
    assert payload["pattern"]["reachable_sessions"] == 3

def test_proposals_md_shows_evidence_source_breakdown(home):
    paths.ensure_dirs()
    patterns_store.save(_with_evidence(_p("pwsh", 5), ["claude-code"] * 3 + ["codex"] * 2))
    runner = _runner_returns({"rule_text": "R", "rationale": "x", "target_file": "f"})
    proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    md = paths.proposals_md_path().read_text(encoding="utf-8")
    assert "证据来源: claude-code×3, codex×2" in md

def test_proposals_md_lists_patterns_skipped_as_unreachable(home):
    paths.ensure_dirs()
    patterns_store.save(_with_evidence(_p("codex-only", 6), ["codex"] * 6))
    patterns_store.save(_with_evidence(_p("pwsh", 5), ["claude-code"] * 3 + ["codex"] * 2))
    runner = _runner_returns({"rule_text": "R", "rationale": "x", "target_file": "f"})
    proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    md = paths.proposals_md_path().read_text(encoding="utf-8")
    assert "跳过" in md and "codex-only" in md and "codex×6" in md
    assert md.index("[p-pwsh]") < md.index("codex-only")     # drafts first, skipped list after

def test_rule_text_copied_in_managed_file_format_is_normalised(home):
    # The drafter sometimes mimics existing_rules verbatim: a leading "- " bullet and the
    # "_(TotalRecall: 反复 N 次 · 最近 D)_" footer. apply() adds both itself.
    paths.ensure_dirs()
    patterns_store.save(_p("pwsh", 9))
    runner = _runner_returns({"rule_text": "- Use PowerShell on Windows.\n  _(TotalRecall: 反复 14 次 · 最近 2026-09-05)_",
                              "rationale": "x", "target_file": "f"})
    proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    assert proposals_store.by_status("drafted")[0].rule_text == "Use PowerShell on Windows."

def test_does_not_redraft_existing(home):
    paths.ensure_dirs()
    patterns_store.save(_p("pwsh", 9))
    runner = _runner_returns({"rule_text": "R", "rationale": "x",
                              "target_file": "~/.claude/totalrecall-rules.md"})
    proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    n2 = proposer.propose(top_n=10, min_occ=3, now=NOW, model="m", runner=runner)
    assert n2 == 0 and len(proposals_store.all()) == 1   # idempotent per pattern
