import json
from pathlib import Path
from totalrecall.adapters.codex import CodexAdapter

FIX = Path(__file__).parent / "fixtures"

def _parse():
    return CodexAdapter().parse(FIX / "codex_basic.jsonl")

def test_session_meta_fields():
    s = _parse()
    assert s.tool == "codex"
    assert s.session_id == "cdx-001"
    assert s.cwd == "D:/work/demo"
    assert s.git_branch is None
    assert s.is_analysis_session is False
    assert s.started_at == "2026-06-13T14:40:56Z"
    assert s.ended_at == "2026-06-13T14:41:20Z"

def test_turns_roles_and_developer_skipped():
    s = _parse()
    roles = [t.role for t in s.turns]
    assert roles == ["user", "assistant", "tool"]      # developer skipped
    user = [t for t in s.turns if t.role == "user"][0]
    assert user.text == "use PowerShell not bash"
    tool = [t for t in s.turns if t.role == "tool"][0]
    assert tool.tool_name == "shell"

def test_events_edit_churn_toolerror_interrupt():
    s = _parse()
    kinds = {e.kind for e in s.events}
    assert "churn" in kinds and "tool_error" in kinds and "interrupt" in kinds
    churn = [e for e in s.events if e.kind == "churn"]
    assert churn[0].ref == "D:/work/demo/a.py"          # a.py edited 3x
    assert any(e.kind == "interrupt" for e in s.events)  # turn_aborted

def test_stats():
    s = _parse()
    assert s.stats.n_turns == 3
    assert s.stats.n_edits == 4          # a.py x3 + b.py x1
    assert s.stats.n_tool_errors == 1    # b.py patch success=false
    assert s.stats.duration_s == 24.0    # 14:41:20 - 14:40:56

def test_garbage_line_skipped():
    s = _parse()
    assert len(s.turns) == 3   # parsed despite trailing garbage

def test_first_session_meta_wins_on_resume(tmp_path):
    f = tmp_path / "resumed.jsonl"
    f.write_text(
        '{"timestamp":"2026-05-30T19:31:57Z","type":"session_meta","payload":{"id":"orig-001","cwd":"D:/work/a"}}\n'
        '{"timestamp":"2026-05-30T19:32:00Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"hi"}]}}\n'
        '{"timestamp":"2026-05-30T19:33:00Z","type":"session_meta","payload":{"id":"fork-002","cwd":"D:/work/b"}}\n',
        encoding="utf-8")
    s = CodexAdapter().parse(f)
    assert s.session_id == "orig-001"   # first session_meta, not the later fork
    assert s.cwd == "D:/work/a"


def _custom_call(call_id, code):
    return json.dumps({"timestamp": "2026-11-02T06:29:46Z", "type": "response_item",
                       "payload": {"type": "custom_tool_call", "status": "completed",
                                   "call_id": call_id, "name": "exec", "input": code}})


def _custom_output(call_id, text, *receipts, kind="custom_tool_call_output"):
    return json.dumps({"timestamp": "2026-11-02T06:29:47Z", "type": "response_item",
                       "payload": {"type": kind, "call_id": call_id,
                                   "output": [{"type": "input_text", "text": t} for t in (text, *receipts)]}})


def _parse_lines(tmp_path, *lines):
    f = tmp_path / "custom.jsonl"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return CodexAdapter().parse(f)


def test_custom_tool_call_becomes_tool_turn_with_inner_tools(tmp_path):
    code = 'const r = await tools.exec_command({cmd:"dir"});\ntext(await tools.web__run({}));'
    s = _parse_lines(tmp_path, _custom_call("c1", code))
    tool = [t for t in s.turns if t.role == "tool"]
    assert len(tool) == 1
    assert tool[0].tool_name == "exec:exec_command+web__run"
    assert tool[0].tool_status is None
    assert "exec_command" in tool[0].text


def test_custom_tool_call_without_inner_tools_keeps_plain_name(tmp_path):
    s = _parse_lines(tmp_path, _custom_call("c1", "text(1 + 1);"))
    assert s.turns[0].tool_name == "exec"


def test_apply_patch_inside_custom_call_counts_edits(tmp_path):
    code = ('const patch = `*** Begin Patch\n*** Add File: D:/work/a.md\n+x\n'
            '*** Update File: D:/work/b.md\n@@\n-y\n+z\n*** End Patch`;\n'
            'text(await tools.apply_patch(patch));')
    s = _parse_lines(tmp_path, _custom_call("c1", code),
                     _custom_output("c1", "Script completed\nWall time 0.1 seconds\nOutput:", "{}"))
    assert s.stats.n_edits == 2
    assert s.stats.n_tool_errors == 0


def test_repeated_custom_patches_trigger_churn(tmp_path):
    code = 'text(await tools.apply_patch("*** Update File: D:/work/a.md\\n@@"));'
    lines = []
    for i in range(3):
        lines.extend([_custom_call(f"c{i}", code), _custom_output(f"c{i}", "Script completed", "{}")])
    s = _parse_lines(tmp_path, *lines)
    assert [e.ref for e in s.events if e.kind == "churn"] == ["D:/work/a.md"]


def test_explicit_receipt_counts_only_reported_files(tmp_path):
    code = 'text(await tools.apply_patch("*** Update File: planned.md"));'
    receipt = "Success. Updated the following files:\nM actual.md\nA another.md"
    s = _parse_lines(tmp_path, _custom_call("c", code), _custom_output("c", "Script completed", receipt))
    assert s.stats.n_edits == 2


def test_patch_text_without_apply_patch_call_is_not_an_edit(tmp_path):
    code = 'text("tools.apply_patch(*** Update File: demo.md");'
    s = _parse_lines(tmp_path, _custom_call("c", code), _custom_output("c", "Script completed", "{}"))
    assert s.turns[0].tool_name == "exec"
    assert s.stats.n_edits == 0


def test_pending_and_aborted_patch_is_not_an_edit(tmp_path):
    code = 'text(await tools.apply_patch("*** Update File: demo.md"));'
    s = _parse_lines(tmp_path, _custom_call("c", code),
                     _custom_output("c", "Script running with cell ID 7", "{}"),
                     json.dumps({"type": "event_msg", "payload": {"type": "turn_aborted"}}))
    assert s.turns[0].tool_status is None
    assert s.stats.n_edits == 0


def test_wait_finalizes_only_matching_cell_and_only_once(tmp_path):
    code = 'text(await tools.apply_patch("*** Update File: demo.md"));'
    wait = json.dumps({"type": "response_item", "payload": {"type": "function_call",
                      "name": "wait", "call_id": "w", "arguments": '{"cell_id":"7"}'}})
    result = _custom_output("w", "Script completed", kind="function_call_output")
    s = _parse_lines(tmp_path, _custom_call("c", code), _custom_call("other", code),
                     _custom_output("c", "Script running with cell ID 7", "{}"), wait, result, result)
    assert s.turns[0].tool_status == "ok"
    assert s.turns[1].tool_status is None
    assert s.stats.n_edits == 1


def test_script_completion_cannot_confirm_conditional_or_unreported_patch(tmp_path):
    code = 'text(await tools.apply_patch("*** Update File: demo.md"));'
    s = _parse_lines(tmp_path, _custom_call("unused", "if (false) " + code),
                     _custom_output("unused", "Script completed", "{}"),
                     _custom_call("no-receipt", code), _custom_output("no-receipt", "Script completed"))
    assert s.stats.n_edits == 0


def test_failed_custom_call_is_tool_error_and_rolls_back_edits(tmp_path):
    code = 'text(await tools.apply_patch("*** Update File: D:/work/a.md\\n@@"));'
    s = _parse_lines(tmp_path, _custom_call("c1", code),
                     _custom_output("c1", "Script failed\nError: boom\n"))
    tool = [t for t in s.turns if t.role == "tool"][0]
    assert tool.tool_status == "error"
    assert s.stats.n_tool_errors == 1
    assert s.stats.n_edits == 0
    assert any(e.kind == "tool_error" and e.ref == "c1" for e in s.events)

def test_memory_citation_markup_is_not_part_of_the_reply(tmp_path):
    # Codex's own instructions demand this block and its client hides it from the user.
    from totalrecall.adapters.codex import CodexAdapter
    import json
    f = tmp_path / "rollout-citation.jsonl"
    msg = lambda text: json.dumps({"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}})
    f.write_text(msg("Done.\n<oai-mem-citation>\n<rollout_ids>\n</rollout_ids>\n</oai-mem-citation>") + "\n" + msg("<oai-mem-citation>x</oai-mem-citation>") + "\n", encoding="utf-8")
    assert [t.text for t in CodexAdapter().parse(f).turns] == ["Done."]
