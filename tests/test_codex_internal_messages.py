import json

import pytest

from totalrecall.adapters.codex import CodexAdapter
from totalrecall.orchestrator import build_prompt


def _parse(tmp_path, namespace="collaboration", target="/root", message="gAAAAAopaque"):
    path = tmp_path / "messages.jsonl"
    payload = {"type": "function_call", "name": "send_message", "namespace": namespace,
               "arguments": json.dumps({"target": target, "message": message})}
    path.write_text(json.dumps({"type": "response_item", "payload": payload}), encoding="utf-8")
    return CodexAdapter().parse(path)


@pytest.mark.parametrize("target", ["/root", "/root/reviewer"])
def test_internal_transport_has_readable_semantics(tmp_path, target):
    session = _parse(tmp_path, target=target)
    assert session.turns[0].tool_name == "collaboration.send_message"
    assert target in session.turns[0].text
    assert "gAAAAAopaque" not in build_prompt(session, [])


def test_visible_internal_message_preserves_content(tmp_path):
    session = _parse(tmp_path, message="Task failed, please inspect the logs.")
    assert "Task failed, please inspect the logs." in session.turns[0].text


@pytest.mark.parametrize("namespace,target", [("external", "/root"), ("collaboration", "/rooted"),
                                           ("collaboration", "someone@example.com")])
def test_other_messages_retain_original_evidence(tmp_path, namespace, target):
    session = _parse(tmp_path, namespace=namespace, target=target)
    assert session.turns[0].tool_name == "send_message"
    assert "gAAAAAopaque" in session.turns[0].text
