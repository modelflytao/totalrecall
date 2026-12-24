from __future__ import annotations
import json
import re
from pathlib import Path
from ..models import NormalizedSession, Turn, Stats
from .. import paths
from ..clip import clip
from ..events import extract_events


TOOL_INPUT_CHARS = 500
TOOL_ERROR_CHARS = 300
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
# user-role rows written by the harness, not by the user
_HARNESS_TAGS = ("<task-notification>", "<local-command-stdout>", "<local-command-stderr>",
                 "<local-command-caveat>", "<bash-stdout>", "<bash-stderr>")


def _text_from_content(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for item in content if isinstance(content, list) else []:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(item.get("text", ""))
    return "\n".join(parts)


def _tool_uses(content):
    if not isinstance(content, list):
        return []
    return [i for i in content if isinstance(i, dict) and i.get("type") in ("tool_use", "server_tool_use")]


def _tool_results(content):
    if not isinstance(content, list):
        return []
    return [i for i in content if isinstance(i, dict) and i.get("type") == "tool_result"]


class ClaudeCodeAdapter:
    tool = "claude-code"
    subagent_tool = "claude-code-subagent"

    @staticmethod
    def is_subagent_path(path: Path) -> bool:
        # <project>/<sid>/subagents/agent-*.jsonl -- these share the parent's sessionId,
        # so the path is the only way to tell a sub-agent run from the main session.
        return "subagents" in Path(path).parts or Path(path).name.startswith("agent-")

    def parse(self, path: Path) -> NormalizedSession:
        session_id = cwd = git_branch = ""
        started_at = ended_at = None
        turns: list[Turn] = []
        is_analysis = False
        idx = 0
        by_tool_id: dict[str, Turn] = {}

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
            session_id = o.get("sessionId") or session_id
            if o.get("cwd"):
                cwd = o["cwd"]
                cwd_norm = cwd.replace("\\", "/").rstrip("/")
                analysis_root = str(paths.analysis_cwd()).replace("\\", "/").rstrip("/")
                if cwd_norm == analysis_root or "/.totalrecall/analysis" in cwd_norm:
                    is_analysis = True
            if "gitBranch" in o:
                git_branch = o.get("gitBranch")

            # Only these rows are conversation. Others (e.g. "api-request-blob") replay
            # earlier messages and would make every action look executed twice.
            if o.get("type") not in ("user", "assistant"):
                continue
            msg = o.get("message")
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            content = msg.get("content")
            is_meta = bool(o.get("isMeta"))
            is_side = bool(o.get("isSidechain"))

            if role == "assistant":
                txt = _text_from_content(content)
                if txt.strip():
                    turns.append(Turn(idx, "assistant", ts, text=txt,
                                      is_sidechain=is_side)); idx += 1
                for tu in _tool_uses(content):
                    inp = tu.get("input", {})
                    fp = (inp.get("file_path") or inp.get("notebook_path")) if isinstance(inp, dict) else None
                    turn = Turn(idx, "tool", ts, tool_name=tu.get("name"),
                                tool_status="ok", is_sidechain=is_side, file_path=fp,
                                text=clip(json.dumps(inp, ensure_ascii=False), TOOL_INPUT_CHARS))
                    turns.append(turn)
                    if tu.get("id"):
                        by_tool_id[tu["id"]] = turn
                    idx += 1
            elif role == "user":
                results = _tool_results(content)
                if results:
                    for tr in results:
                        turn = by_tool_id.get(tr.get("tool_use_id"))
                        if turn is None or not tr.get("is_error"):
                            continue
                        turn.tool_status = "error"
                        why = _text_from_content(tr.get("content")).strip()
                        if why:
                            turn.text += "\n[tool error] " + clip(why, TOOL_ERROR_CHARS)
                    continue  # tool_result user lines are not user-authored turns
                if is_meta:
                    continue
                txt = _REMINDER.sub("", _text_from_content(content)).strip()
                if txt:
                    harness = bool(o.get("isCompactSummary")) or txt.startswith(_HARNESS_TAGS)
                    turns.append(Turn(idx, "user", ts, text=txt, is_meta=harness,
                                      is_sidechain=is_side)); idx += 1

        tool = self.subagent_tool if self.is_subagent_path(path) else self.tool
        session = NormalizedSession(
            tool=tool, session_id=session_id, cwd=cwd, git_branch=git_branch or None,
            started_at=started_at, ended_at=ended_at, is_analysis_session=is_analysis,
            turns=turns, events=[], stats=Stats(n_turns=len(turns)),
        )
        extract_events(session)   # populate A-class events + stats (was done by the worker)
        return session
