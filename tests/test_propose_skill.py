from pathlib import Path

SKILL = Path("skills/totalrecall-propose/SKILL.md")

def test_skill_specifies_json_object_and_fields():
    text = SKILL.read_text(encoding="utf-8")
    assert "JSON object" in text
    for k in ["rule_text", "codex_rule_text", "rationale", "target_file"]:
        assert k in text
    assert "existing rules" in text.lower()   # instructs to avoid duplicates
    assert "CLAUDE.md" in text


def test_skill_covers_codex_only_rules_and_measurement_artifacts():
    text = SKILL.read_text(encoding="utf-8")
    assert "write_to" in text and "codex_rules" in text
    assert "not a real friction" in text.lower() and "tool output" in text.lower()


def test_skill_states_reachability_and_drafting_norms():
    # Forensics (docs/ineffective-rules-forensics.md): rules that survived were
    # "trigger -> discrete action"; rules that failed left self-exemptable exceptions,
    # anchored on a single-language phrase, or targeted contexts the file can't reach.
    text = SKILL.read_text(encoding="utf-8")
    assert "evidence_tools" in text and "reachable_sessions" in text
    assert "Claude Code main session" in text        # where the managed file is read
    assert "sub-agent" in text.lower() or "subagent" in text.lower()
    assert "trigger" in text.lower() and "discrete action" in text.lower()
    assert "exception" in text.lower()
    assert "language" in text.lower()
