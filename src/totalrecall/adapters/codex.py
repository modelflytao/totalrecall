from __future__ import annotations
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from ..models import NormalizedSession, Turn, Event, Stats
from ..clip import clip

EDIT_CHURN_THRESHOLD = 3
_TEXT_TYPES = ("input_text", "output_text")
# Current Codex runs shell, patch and web tools inside one `exec` custom tool,
# as JavaScript calling tools.<name>(...), so the real tools live in its input.
_JS_STRING = r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`'''
_JS_COMMENT = r"//[^\n]*|/\*.*?\*/"
_INNER_TOOL_RE = re.compile(
    rf"(?:{_JS_STRING}|{_JS_COMMENT})|\btools\.([A-Za-z_]\w*)\s*\(", re.DOTALL)
# Match leading, unconditional calls whose emitted text blocks can be paired
# with their arguments. Arbitrary JavaScript cannot be inferred from its source.
_PATCH_CALL = re.compile(
    rf"\s*(?:const\s+(?P<var>\w+)\s*=\s*(?P<value>{_JS_STRING})\s*;\s*)?"
    rf"text\(\s*await\s+tools\.apply_patch\(\s*(?(var)(?P=var)|(?P<arg>{_JS_STRING}))"
    r"\s*\)\s*\)\s*;?", re.DOTALL)
_PATCH_FILE_RE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$", re.MULTILINE)

# Codex's memory feature orders the model to end replies with this block, and the client
# removes it before display: it is neither visible to the user nor a mistake.
_MEMORY_CITATION_RE = re.compile(r"\s*<oai-mem-citation>.*?(?:</oai-mem-citation>|\Z)", re.DOTALL)


def _parse_ts(ts):
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def _text_from_content(content) -> str:
    if not isinstance(content, list):
        return ""
    return "\n".join(i.get("text", "") for i in content
                     if isinstance(i, dict) and i.get("type") in _TEXT_TYPES)


def _inner_tools(code: str) -> list[str]:
    return list(dict.fromkeys(m[1] for m in _INNER_TOOL_RE.finditer(code) if m[1]))


def _internal_message(p: dict) -> str | None:
    """Recognize Codex collaboration messages addressed to its agent tree."""
    if p.get("namespace") != "collaboration" or p.get("name") != "send_message":
        return None
    try:
        args = json.loads(p.get("arguments", ""))
    except (TypeError, ValueError):
        return None
    if not isinstance(args, dict):
        return None
    target = args.get("target")
    if isinstance(target, str) and (target == "/root" or target.startswith("/root/")):
        message = args.get("message", "")
        if isinstance(message, str) and message.startswith("gAAAAA"):
            return f"Codex internal agent message to {target}. Transport-encrypted body unavailable."
        return f"Codex internal agent message to {target}: {message}"
    return None


def _patch_arguments(code: str) -> list[list[str]]:
    patches = []
    pos = 0
    while match := _PATCH_CALL.match(code, pos):
        literal = match["value"] or match["arg"]
        try:
            if literal.startswith('"'):
                patch = json.loads(literal)
            elif "${" in literal or "\\" in literal:
                break  # interpolated or escaped JS text needs evaluation
            else:
                patch = literal[1:-1]
        except ValueError:
            break
        patches.append([p.rstrip("\r") for p in _PATCH_FILE_RE.findall(patch)])
        pos = match.end()
    return patches


@dataclass
class _ExecCall:
    turn: Turn
    patches: list[list[str]]
    files: list[str] = field(default_factory=list)

    def accept_receipts(self, blocks: list[str]) -> None:
        for body in blocks:
            if not self.patches:
                break
            paths = self.patches.pop(0)
            if body.strip() == "{}":  # apply_patch returned its empty success object
                self.files.extend(paths)
            elif body.startswith("Success. Updated the following files:\n"):
                self.files.extend(re.findall(r"^[AMD] (.+)$", body, re.MULTILINE))


class CodexAdapter:
    tool = "codex"

    def parse(self, path) -> NormalizedSession:
        session_id = cwd = ""
        started_at = ended_at = None
        turns: list[Turn] = []
        events: list[Event] = []
        file_counts: Counter[str] = Counter()
        n_edits = 0
        n_tool_errors = 0
        idx = 0
        pending: dict[str, _ExecCall] = {}
        cells: dict[str, _ExecCall] = {}

        for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                o = json.loads(raw)
            except json.JSONDecodeError:
                continue
            ts = o.get("timestamp")
            if ts:
                started_at = started_at or ts
                ended_at = ts
            typ = o.get("type")
            p = o.get("payload")
            if not isinstance(p, dict):
                continue
            if typ == "session_meta":
                # first session_meta wins (resumed/forked sessions carry several;
                # the first is the canonical session id/cwd, avoiding id collisions)
                session_id = session_id or (p.get("id") or "")
                cwd = cwd or (p.get("cwd") or "")
                continue
            ptype = p.get("type")
            if typ == "event_msg":
                if ptype == "turn_aborted":
                    events.append(Event("interrupt", ts, str(p.get("turn_id", "?"))))
                continue
            if typ != "response_item":
                continue
            if ptype == "message":
                role = p.get("role")
                if role in ("user", "assistant"):
                    text = _text_from_content(p.get("content"))
                    if role == "assistant":
                        text = _MEMORY_CITATION_RE.sub("", text)
                    if text.strip():
                        turns.append(Turn(idx, role, ts, text=text)); idx += 1
                # role == "developer" (system/dev instructions) -> skip
            elif ptype == "function_call":
                if p.get("name") == "wait" and cells and p.get("call_id"):
                    try:
                        args = json.loads(p.get("arguments", ""))
                    except (TypeError, ValueError):
                        args = None
                    if isinstance(args, dict) and (cell := str(args.get("cell_id"))) in cells:
                        pending[p["call_id"]] = cells.pop(cell)
                turns.append(Turn(idx, "tool", ts, tool_name=p.get("name"),
                                  tool_status="ok", text=clip(str(p.get("arguments", "")), 500)))
                if internal := _internal_message(p):
                    turns[-1].tool_name = "collaboration.send_message"
                    turns[-1].text = internal
                idx += 1
            elif ptype == "custom_tool_call":
                code = str(p.get("input", ""))
                name = p.get("name") or "custom"
                is_exec = name == "exec"
                if is_exec and (inner := _inner_tools(code)):
                    name = f"{name}:{'+'.join(inner)}"
                turn = Turn(idx, "tool", ts, tool_name=name, text=clip(code, 500))
                if is_exec and p.get("call_id"):
                    pending[p["call_id"]] = _ExecCall(turn, _patch_arguments(code))
                turns.append(turn)
                idx += 1
            elif ptype in ("custom_tool_call_output", "function_call_output"):
                call_id = p.get("call_id")
                call = pending.pop(call_id, None)
                if call is None:
                    continue
                output = p.get("output")
                if not isinstance(output, list):
                    continue
                blocks = [b["text"] for b in output if isinstance(b, dict)
                          and b.get("type") in _TEXT_TYPES and isinstance(b.get("text"), str)]
                if not blocks:
                    continue
                header = blocks[0].split("\n", 1)[0]
                call.accept_receipts(blocks[1:])
                if match := re.fullmatch(r"Script running with cell ID (\S+)", header):
                    cells[match[1]] = call
                elif header == "Script completed":
                    call.turn.tool_status = "ok"
                    file_counts.update(call.files)
                    n_edits += len(call.files)
                elif header == "Script failed":
                    call.turn.tool_status = "error"
                    n_tool_errors += 1
                    events.append(Event("tool_error", ts, call_id))
            elif ptype == "patch_apply_end":
                changes = p.get("changes")
                if isinstance(changes, dict):
                    for fp in changes.keys():
                        file_counts[fp] += 1
                        n_edits += 1
                if not p.get("success", True):
                    n_tool_errors += 1
                    events.append(Event("tool_error", ts, str(p.get("call_id", "patch"))))
            # function_call_output (unstructured output) / reasoning / others -> skip

        for fp, count in file_counts.items():
            if count >= EDIT_CHURN_THRESHOLD:
                events.append(Event("churn", None, fp))

        start, end = _parse_ts(started_at), _parse_ts(ended_at)
        duration = (end - start).total_seconds() if start and end else 0.0
        return NormalizedSession(
            tool=self.tool, session_id=session_id, cwd=cwd, git_branch=None,
            started_at=started_at, ended_at=ended_at, is_analysis_session=False,
            turns=turns, events=events,
            stats=Stats(n_turns=len(turns), duration_s=duration,
                        n_tool_errors=n_tool_errors, n_edits=n_edits),
        )
