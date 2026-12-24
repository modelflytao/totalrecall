from __future__ import annotations
import hashlib
import json
import os
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from . import paths, config
from .models import NormalizedSession, Finding, Evidence

# Absolute path to the analysis skill, resolved from the installed package
# location (src/totalrecall/orchestrator.py -> <repo>/skills/...). A relative
# path would break when the worker runs with an arbitrary cwd (e.g. spawned by
# the SessionEnd hook from the ended session's project dir).
SKILL_PATH = Path(__file__).resolve().parent.parent.parent / "skills" / "totalrecall-analyze" / "SKILL.md"


def _session_payload(s: NormalizedSession, max_input_tokens: int = 20000) -> dict:
    # Cap the prompt size: a single huge session (e.g. a 14 MB transcript with
    # thousands of turns) would otherwise build a multi-million-token prompt that
    # fails or costs a fortune. Keep the most recent turns that fit the budget
    # (friction/corrections cluster near where the user reacts).
    budget_chars = max(2000, max_input_tokens * 4)   # ~4 chars per token
    dicts = [{"idx": t.idx, "role": t.role, "text": (t.text or "")[:2000],
              "tool_name": t.tool_name, "tool_status": t.tool_status}
             for t in s.turns if not t.is_meta]
    total = sum(len(d["text"]) for d in dicts)
    truncated = False
    if total > budget_chars:
        kept: list[dict] = []
        used = 0
        for d in reversed(dicts):
            tlen = len(d["text"]) + 50
            if used + tlen > budget_chars and kept:
                break
            kept.append(d)
            used += tlen
        dicts = list(reversed(kept))
        truncated = True
    return {
        "session_id": s.session_id, "tool": s.tool,
        "turns": dicts,
        "events": [asdict(e) for e in s.events],
        "stats": asdict(s.stats),
        "turns_truncated": truncated,
    }


def build_prompt(session: NormalizedSession, catalog: list[dict],
                 max_input_tokens: int = 20000) -> str:
    skill = SKILL_PATH.read_text(encoding="utf-8") if SKILL_PATH.exists() else ""
    payload = {"session": _session_payload(session, max_input_tokens), "catalog": catalog}
    return (skill + "\n\n# INPUT\n```json\n"
            + json.dumps(payload, ensure_ascii=False) + "\n```\n"
            + "\nReturn ONLY the JSON array of findings.")


def _extract_json_array(text: str):
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return []
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return []


def _snippet_hash(session: NormalizedSession, turn_refs: list[int]) -> str:
    by_idx = {t.idx: t.text for t in session.turns}
    blob = "\n".join(by_idx.get(i, "") for i in turn_refs)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _failure_reason(proc) -> str:
    """Human-readable cause of a failed `claude -p` run. The CLI puts usage-limit /
    auth errors in the JSON envelope's "result" field; surface that, not the JSON head."""
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    try:
        result = str(json.loads(stdout).get("result") or "")
    except (json.JSONDecodeError, AttributeError):
        result = ""
    if result:                       # the real cause; node/npm warnings on stderr are noise
        return f"{result} | stderr: {stderr[:200]}" if stderr else result
    if stderr:
        return f"{stderr} | stdout: {stdout[:200]}" if stdout else stderr
    return stdout


def _evidence_ts(session: NormalizedSession, turn_refs: list[int]) -> str | None:
    """When the friction happened: the latest referenced turn that carries a timestamp,
    falling back to session end. Stamping session end mis-dated pre-apply friction in a
    session that straddled a rule's applied_at as a post-apply recurrence."""
    by_idx = {t.idx: t.ts for t in session.turns}
    stamped: list[str] = [ts for i in turn_refs if (ts := by_idx.get(i))]
    if not stamped:
        return session.ended_at

    def _key(ts: str):
        try:
            return (1, datetime.fromisoformat(ts.replace("Z", "+00:00")), ts)
        except ValueError:
            return (0, datetime.min.replace(tzinfo=timezone.utc), ts)   # unparseable sorts first
    return max(stamped, key=_key)


def default_runner(prompt: str, model: str, cwd: str, env: dict) -> str:
    # Prompt goes via stdin: it can exceed the Windows command-line length limit.
    # shell=True lets the npm shim (claude.cmd on Windows / claude on PATH) resolve
    # the same way the user's shell does (CreateProcess can't launch .cmd directly).
    cmd = f"claude -p --output-format json --model {model}"
    proc = subprocess.run(
        cmd, shell=True, input=prompt, cwd=cwd, env=env,
        capture_output=True, text=True, timeout=300,
    )
    if proc.returncode != 0:
        try:
            with paths.log_path().open("a", encoding="utf-8") as fh:
                fh.write(f"claude runner exit {proc.returncode}: {_failure_reason(proc)[:500]}\n")
        except Exception:
            pass
        # Raise (don't return "") so process_path marks the session PENDING
        # (retryable) instead of done-with-zero-findings. A non-zero exit is
        # almost always a transient rate/usage-limit or network failure; silently
        # discarding loses the session forever (is_new() never re-analyzes a done
        # session). reconcile re-enqueues pending sessions on the next worker run.
        raise RuntimeError(f"claude runner failed: exit {proc.returncode}")
    return proc.stdout


def analyze(session: NormalizedSession, catalog: list[dict], model: str,
            runner=default_runner, max_input_tokens: int = 20000) -> list[Finding]:
    paths.ensure_dirs()
    prompt = build_prompt(session, catalog, max_input_tokens)
    env = dict(os.environ)
    env[config.load().analysis_marker_env] = "1"
    raw_stdout = runner(prompt, model, str(paths.analysis_cwd()), env)
    try:
        result_text = json.loads(raw_stdout).get("result", "")
    except json.JSONDecodeError:
        result_text = raw_stdout
    items = _extract_json_array(result_text)

    findings: list[Finding] = []
    for it in items:
        refs = [int(x) for x in it.get("turn_refs", [])]
        ev = Evidence(session_id=session.session_id, tool=session.tool, turn_refs=refs,
                      ts=_evidence_ts(session, refs), snippet_hash=_snippet_hash(session, refs))
        findings.append(Finding(
            category=it.get("category", "unknown"),
            description=it.get("description", ""),
            severity=int(it.get("severity", 1)),
            evidence=ev,
            pattern_id=it.get("pattern_id"),
            slug=it.get("slug"),
            phase2_hint=it.get("phase2_hint"),
        ))
    return findings
