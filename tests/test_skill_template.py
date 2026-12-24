from pathlib import Path

SKILL = Path("skills/totalrecall-analyze/SKILL.md")

def test_skill_exists_and_specifies_json_array_and_categories():
    text = SKILL.read_text(encoding="utf-8")
    assert "JSON array" in text
    for cat in ["misunderstood-intent", "repeated-correction", "clarification-gap",
                "rule-violation", "tool-error"]:
        assert cat in text
    assert "turn_refs" in text and "severity" in text
    # must instruct reuse of existing pattern ids
    assert "pattern_id" in text and "catalog" in text.lower()


def test_skill_is_tool_aware_about_applied_rule_reachability():
    # Forensics: Codex sessions were judged against Claude-Code-only norms (e.g. "reading
    # SKILL.md" is Codex's *correct* skill mechanism) and matched to applied patterns
    # whose rule they could never have seen.
    text = SKILL.read_text(encoding="utf-8")
    assert "session.tool" in text or "`tool`" in text
    assert "Codex" in text and "OpenCode" in text
    assert "applied" in text and "rule_scope" in text
    assert "Skill tool" in text                       # ecosystem difference spelled out
