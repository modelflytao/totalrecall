"""The normalized Claude Code session must describe what happened, not transcript artefacts."""
import json
from totalrecall.adapters.claude_code import ClaudeCodeAdapter


def _parse(tmp_path, rows):
    p = tmp_path / "s1.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return ClaudeCodeAdapter().parse(p)


def _row(role, content, **extra):
    return {"type": role, "sessionId": "s1", "timestamp": "2026-06-10T10:00:00Z",
            "message": {"role": role, "content": content}, **extra}


def _use(tid, name="Bash", kind="tool_use", **inp):
    return {"type": kind, "id": tid, "name": name, "input": inp}


def _result(tid, error=False, content="out"):
    return {"type": "tool_result", "tool_use_id": tid, "is_error": error, "content": content}


def test_api_request_replay_rows_are_not_counted_as_conversation(tmp_path):
    # Claude Code also logs `api-request-blob` rows that replay earlier messages; counting
    # them made whole sessions look as if every action had been executed twice.
    say = [{"type": "text", "text": "checking"}, _use("t1", command="ls")]
    s = _parse(tmp_path, [
        _row("user", "please check"),
        _row("assistant", say),
        {"type": "api-request-blob", "sessionId": "s1", "hash": "h",
         "message": {"role": "assistant", "content": say}},
    ])
    assert [(t.role, t.tool_name) for t in s.turns] == [
        ("user", None), ("assistant", None), ("tool", "Bash")]


def test_tool_error_is_attributed_by_tool_use_id(tmp_path):
    # Parallel calls: the FIRST one failed. "Most recent ok turn" blamed the last one.
    s = _parse(tmp_path, [
        _row("assistant", [_use("t1", "Read"), _use("t2", "Grep")]),
        _row("user", [_result("t1", error=True), _result("t2")]),
    ])
    assert {t.tool_name: t.tool_status for t in s.turns} == {"Read": "error", "Grep": "ok"}
    assert [e.ref for e in s.events if e.kind == "tool_error"] == ["Read"]


def test_failed_tool_turn_carries_the_error_message(tmp_path):
    s = _parse(tmp_path, [
        _row("assistant", [_use("t1", command="foo")]),
        _row("user", [_result("t1", error=True, content=[{"type": "text", "text": "foo: not found"}])]),
    ])
    assert "foo: not found" in s.turns[0].text


def test_server_side_tool_calls_are_visible(tmp_path):
    # advisor / server web search are logged as server_tool_use; ignoring them produced
    # "advisor was never called" findings for sessions that did call it.
    s = _parse(tmp_path, [_row("assistant", [_use("t1", "advisor", kind="server_tool_use")])])
    assert [t.tool_name for t in s.turns] == ["advisor"]


def test_long_edits_still_count_towards_churn(tmp_path):
    big = "x" * 3000
    s = _parse(tmp_path, [
        _row("assistant", [_use(f"t{i}", "Write", content=big, file_path="C:/a.py")]) for i in range(3)])
    assert [e.ref for e in s.events if e.kind == "churn"] == ["C:/a.py"]


def test_tool_input_keeps_chinese_readable_and_marks_the_cut(tmp_path):
    s = _parse(tmp_path, [_row("assistant", [_use("t1", command="你好" * 600)])])
    assert "你好" in s.turns[0].text and "\\u4f60" not in s.turns[0].text
    assert "TotalRecall omitted" in s.turns[0].text


def test_system_reminder_is_stripped_but_the_real_prompt_survives(tmp_path):
    s = _parse(tmp_path, [
        _row("user", "<system-reminder>\nlots of rules\n</system-reminder>\n修一下登录"),
        _row("user", "<system-reminder>only noise</system-reminder>"),
    ])
    assert [t.text for t in s.turns] == ["修一下登录"]


def test_harness_authored_user_rows_are_meta(tmp_path):
    s = _parse(tmp_path, [
        _row("user", "<task-notification>done</task-notification>"),
        _row("user", "<local-command-stdout>ok</local-command-stdout>"),
        _row("user", "This session is being continued...", isCompactSummary=True),
        _row("user", "real words"),
    ])
    assert [t.text for t in s.turns if not t.is_meta] == ["real words"]


def test_user_interrupt_becomes_an_event(tmp_path):
    s = _parse(tmp_path, [_row("user", [{"type": "text", "text": "[Request interrupted by user]"}])])
    assert [e.kind for e in s.events] == ["interrupt"]
