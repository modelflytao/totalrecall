"""What the analyzer is shown: cuts are labelled, user turns survive, rules match the tool."""
import json
from pathlib import Path
from totalrecall import orchestrator, config, paths
from totalrecall.clip import clip
from totalrecall.models import NormalizedSession, Turn, Stats


def _sess(turns, tool="claude-code"):
    return NormalizedSession(tool, "s", "/p", None, None, None, False, turns=turns, stats=Stats())


def test_clip_leaves_short_text_alone():
    assert clip("abc", 10) == "abc"


def test_clip_keeps_head_and_tail_and_says_how_much_it_removed():
    out = clip("A" * 100 + "B" * 100, 60)
    assert out.startswith("A") and out.endswith("B")
    assert "[TotalRecall omitted 140 chars]" in out


def test_long_turn_is_labelled_as_cut_by_totalrecall(home):
    # An unlabelled 2000-char cut made the analyzer report "prompt truncated" (x130) and
    # "response truncated" (x94) as if the user's sessions had really been cut off.
    p = orchestrator._session_payload(_sess([Turn(0, "assistant", None, text="x" * 5000 + "THE END")]))
    assert "TotalRecall omitted" in p["turns"][0]["text"]
    assert p["turns"][0]["text"].endswith("THE END")


def test_over_budget_session_keeps_user_turns_and_first_request(home):
    turns = [Turn(0, "user", None, text="ORIGINAL REQUEST")]
    turns += [Turn(i, "assistant", None, text="a" * 1000) for i in range(1, 10)]
    turns += [Turn(10, "user", None, text="no, wrong")]
    turns += [Turn(i, "assistant", None, text="a" * 1000) for i in range(11, 60)]
    p = orchestrator._session_payload(_sess(turns), max_input_tokens=2500)
    idx = [t["idx"] for t in p["turns"]]
    assert p["turns_truncated"] is True
    assert {0, 9, 10, 11} <= set(idx)       # request, correction, and what it reacted to
    assert idx == sorted(idx)
    assert idx[-1] == 59                    # the ending is still there


def test_codex_injected_context_does_not_pass_for_the_first_request(home):
    turns = [Turn(0, "user", None, text="# AGENTS.md instructions for C:/x\n" + "r" * 1500),
             Turn(1, "user", None, text="<environment_context>cwd</environment_context>"),
             Turn(2, "user", None, text="REAL REQUEST " + "q" * 1300)]
    turns += [Turn(i, "user", None, text="u" * 900) for i in range(3, 40)]
    p = orchestrator._session_payload(_sess(turns, "codex"), max_input_tokens=1500)
    assert 2 in [t["idx"] for t in p["turns"]]

def test_over_budget_session_keeps_failed_tool_turns(home):
    turns = [Turn(i, "tool", None, text="t" * 400, tool_name="Bash", tool_status="ok") for i in range(80)]
    turns[5].tool_status = "error"
    p = orchestrator._session_payload(_sess(turns), max_input_tokens=1000)
    assert 5 in [t["idx"] for t in p["turns"]]


def test_payload_respects_the_budget_including_json_overhead(home):
    turns = [Turn(i, "tool", None, text="x", tool_name="Read", tool_status="ok") for i in range(2000)]
    p = orchestrator._session_payload(_sess(turns), max_input_tokens=1000)
    assert len(json.dumps(p["turns"], ensure_ascii=False)) <= 4000


def _write_rules(tmp_path):
    (tmp_path / "rules.md").write_text("- MANAGED RULE\n", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("PERSONAL RULE\n@rules.md\n@missing.md\n", encoding="utf-8")
    paths.ensure_dirs()
    paths.config_path().write_text(
        f"[phase2]\nclaude_md = '{(tmp_path / 'CLAUDE.md').as_posix()}'\n", encoding="utf-8")


def _prompt_for(tool):
    seen = {}
    def runner(prompt, model, cwd, env):
        seen["p"] = prompt
        return json.dumps({"result": "[]"})
    orchestrator.analyze(_sess([Turn(0, "user", None, text="hi")], tool), [], "m", runner=runner)
    return seen["p"]


def test_claude_code_session_is_judged_with_the_users_rules(home, tmp_path):
    _write_rules(tmp_path)
    p = _prompt_for("claude-code")
    assert "PERSONAL RULE" in p and "MANAGED RULE" in p     # imports are followed


def test_other_tools_never_see_claude_code_rules(home, tmp_path):
    _write_rules(tmp_path)
    for tool in ("codex", "opencode"):
        assert "PERSONAL RULE" not in _prompt_for(tool)


def test_skill_explains_our_markers_and_output_shape():
    text = orchestrator.SKILL_PATH.read_text(encoding="utf-8")
    for needle in ("TotalRecall omitted", "turns_truncated", "user_rules", "tool_status"):
        assert needle in text


def test_config_with_bom_loads(home):
    # Windows PowerShell 5.1 `Out-File -Encoding utf8` writes a BOM
    paths.ensure_dirs()
    paths.config_path().write_text("[limits]\ncatalog_topk = 7\n", encoding="utf-8-sig")
    assert config.load().catalog_topk == 7
