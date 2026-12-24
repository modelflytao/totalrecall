from __future__ import annotations
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from . import paths, config
from .clip import clip
from .models import NormalizedSession, Finding, Evidence

# Absolute path to the analysis skill, resolved from the installed package
# location (src/totalrecall/orchestrator.py -> <repo>/skills/...). A relative
# path would break when the worker runs with an arbitrary cwd (e.g. spawned by
# the SessionEnd hook from the ended session's project dir).
SKILL_PATH = Path(__file__).resolve().parent.parent.parent / "skills" / "totalrecall-analyze" / "SKILL.md"


TURN_TEXT_CHARS = 2000
USER_RULES_CHARS = 16000


class RunnerError(RuntimeError):
    """`claude -p` itself failed (limit, login, network): says nothing about the session."""


# Codex records these as user messages, but the user did not write them
_INJECTED = ("# AGENTS.md", "<environment_context>", "<user_instructions>", "<codex_internal_context")


def _select_turns(dicts: list[dict], budget_chars: int) -> list[dict]:
    """Fit an oversized session into the budget, most telling turns first: the original
    request, user turns (that is where corrections are), failures and what surrounds
    either, then the most recent rest. Order and idx are preserved."""
    size = [len(json.dumps(d, ensure_ascii=False)) + 2 for d in dicts]
    users = [i for i, d in enumerate(dicts) if d["role"] == "user"]
    request = [i for i in users if not dicts[i]["text"].startswith(_INJECTED)][:1]
    errors = [i for i, d in enumerate(dicts) if d["tool_status"] == "error"]
    near = {j for i in users + errors for j in (i - 1, i, i + 1) if 0 <= j < len(dicts)}
    everything = range(len(dicts))
    tiers = [            # (candidates newest first, share of the budget usable so far)
        ([len(dicts) - 1] + request + users[:1], 1.0),
        (sorted(users, reverse=True), 0.6),
        (sorted(near, reverse=True), 0.85),
        (reversed(everything), 1.0),
    ]
    kept: set[int] = set()
    used = 0
    for candidates, share in tiers:
        for i in candidates:
            if i not in kept and (used + size[i] <= budget_chars * share or not kept):
                kept.add(i)
                used += size[i]
    return [dicts[i] for i in sorted(kept)]


def _session_payload(s: NormalizedSession, max_input_tokens: int = 20000) -> dict:
    # Cap the prompt size: a single huge session (e.g. a 14 MB transcript with
    # thousands of turns) would otherwise build a multi-million-token prompt.
    budget_chars = max(2000, max_input_tokens * 4)   # ~4 chars per token
    dicts = [{"idx": t.idx, "role": t.role, "text": clip(t.text or "", TURN_TEXT_CHARS),
              "tool_name": t.tool_name, "tool_status": t.tool_status}
             for t in s.turns if not t.is_meta]
    truncated = len(json.dumps(dicts, ensure_ascii=False)) > budget_chars
    if truncated:
        dicts = _select_turns(dicts, budget_chars)
    return {
        "session_id": s.session_id, "tool": s.tool,
        "turns": dicts,
        "events": [asdict(e) for e in s.events],
        "stats": asdict(s.stats),
        "turns_truncated": truncated,
    }


def _user_rules(cfg: config.Config) -> str:
    """The user's global CLAUDE.md with its direct `@file` imports inlined. The runner no
    longer loads it, so sessions that are bound by it get it as explicit input."""
    p = Path(os.path.expanduser(cfg.claude_md))
    if not p.exists():
        return ""
    out = []
    for line in p.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        ref = line.strip()
        target = p.parent / os.path.expanduser(ref[1:]) if ref.startswith("@") and " " not in ref else None
        if target is not None and target.is_file():
            out.append(target.read_text(encoding="utf-8-sig", errors="replace"))
        else:
            out.append(line)
    return clip("\n".join(out), USER_RULES_CHARS)


def build_prompt(session: NormalizedSession, catalog: list[dict],
                 max_input_tokens: int = 20000, user_rules: str = "") -> str:
    skill = SKILL_PATH.read_text(encoding="utf-8") if SKILL_PATH.exists() else ""
    payload = {"session": _session_payload(session, max_input_tokens), "catalog": catalog}
    if user_rules:
        payload["user_rules"] = user_rules
    return (skill + "\n\n# INPUT\n```json\n"
            + json.dumps(payload, ensure_ascii=False) + "\n```\n"
            + '\nReturn ONLY the JSON array of findings.')


# What may follow the quote that really closes a JSON string. A comma only counts when
# another JSON token follows it, so `说"不对", 然后` stays inside the string.
_AFTER_STRING = re.compile(r'\s*(?:$|:|[}\]]|,\s*(?:["{\[\-\d]|true|false|null))')
_VALID_ESCAPE = re.compile(r'\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})')


def _repair_json(text: str) -> str:
    """Fix the slips models make in prose-heavy JSON: unescaped double quotes inside a
    string ({"d": "用户说"不对"后"}) and lone backslashes (regexes, Windows paths)."""
    out, inside, i = [], False, 0
    while i < len(text):
        c = text[i]
        if inside and c == "\\":
            m = _VALID_ESCAPE.match(text, i)
            out.append(m[0] if m else "\\\\")
            i += len(m[0]) if m else 1
            continue
        if c == '"':
            if inside and not _AFTER_STRING.match(text, i + 1):
                out.append("\\")
            else:
                inside = not inside
        out.append(c)
        i += 1
    return "".join(out)


def _loads_lenient(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(_repair_json(text), strict=False)     # strict=False: raw newlines


def _findings_from(raw_stdout: str) -> list:
    """Findings from a `claude -p` envelope. Raises when there is no usable answer, so the
    session is retried rather than recorded as friction-free."""
    text = raw_stdout
    try:
        envelope = json.loads(raw_stdout)
    except json.JSONDecodeError:
        envelope = None
    if isinstance(envelope, dict):
        if envelope.get("is_error"):
            raise RunnerError(f"claude reported an error: {str(envelope.get('result'))[:200]}")
        text = str(envelope.get("result") or "")
    start, end = text.find("["), text.rfind("]")
    try:
        items = _loads_lenient(text[start:end + 1]) if 0 <= start < end else None
    except json.JSONDecodeError:
        items = None
    if not isinstance(items, list):
        raise ValueError(f"no JSON findings in the analysis result: {text[:200]!r}")
    return items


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


SYSTEM_PROMPT = "You are a JSON-only analysis function. Follow the instructions in the user message."
# Without these, every call also loaded the user's hooks, plugins, skills, MCP servers and
# CLAUDE.md: ~40k extra tokens, and Claude Code rules applied to Codex/OpenCode sessions.
LEAN_FLAGS = ["--safe-mode", "--strict-mcp-config", "--tools", "", "--no-session-persistence",
              "--system-prompt", SYSTEM_PROMPT]
# --json-schema is deliberately not used: it answers through an extra tool round trip that
# re-reads the whole prompt (measured: 2-3x the input tokens on real sessions).


def _command(model: str, extra: list[str]) -> str:
    args = ["claude", "-p", "--output-format", "json", "--model", model, *extra]
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def _run_tree(cmd: str, *, input: str, timeout: float, capture_output: bool = True, **kw):
    """subprocess.run for a shell command, except that a timeout kills the shell's children
    too. Otherwise `claude` survives, holds the pipes, and the call never returns."""
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=os.name != "nt", **kw)
    try:
        out, err = proc.communicate(input, timeout=timeout)
    except BaseException:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def default_runner(prompt: str, model: str, cwd: str, env: dict, effort: str | None = None) -> str:
    # Prompt goes via stdin: it can exceed the Windows command-line length limit.
    # shell=True lets the npm shim (claude.cmd on Windows / claude on PATH) resolve
    # the same way the user's shell does (CreateProcess can't launch .cmd directly).

    Path(cwd).mkdir(parents=True, exist_ok=True)

    def call(flags):
        try:
            return _run_tree(
                _command(model, flags), shell=True, input=prompt, cwd=cwd, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        except subprocess.TimeoutExpired as e:
            paths.log("claude runner timed out after 300s")
            raise RunnerError("claude runner timed out") from e

    proc = call(LEAN_FLAGS + (["--effort", effort] if effort else []))
    if proc.returncode != 0 and "unknown option" in (proc.stderr or ""):
        proc = call([])                  # CLI too old for the lean flags: slower, still works
    if proc.returncode != 0:
        paths.log(f"claude runner exit {proc.returncode}: {_failure_reason(proc)[:500]}")
        # Raise (don't return "") so process_path marks the session PENDING
        # (retryable) instead of done-with-zero-findings. A non-zero exit is
        # almost always a transient rate/usage-limit or network failure; silently
        # discarding loses the session forever (is_new() never re-analyzes a done
        # session). reconcile re-enqueues pending sessions on the next worker run.
        raise RunnerError(f"claude runner failed: exit {proc.returncode}")
    return proc.stdout


def analysis_runner(prompt: str, model: str, cwd: str, env: dict) -> str:
    return default_runner(prompt, model, cwd, env, effort="medium")


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def analyze(session: NormalizedSession, catalog: list[dict], model: str,
            runner=analysis_runner, max_input_tokens: int = 20000) -> list[Finding]:
    paths.ensure_dirs()
    cfg = config.load()
    # Codex/OpenCode never read ~/.claude/CLAUDE.md, so they are not judged against it.
    rules = _user_rules(cfg) if session.tool == "claude-code" else ""
    prompt = build_prompt(session, catalog, max_input_tokens, user_rules=rules)
    env = dict(os.environ)
    env[cfg.analysis_marker_env] = "1"

    findings: list[Finding] = []
    for it in _findings_from(runner(prompt, model, str(paths.analysis_cwd()), env)):
        if not isinstance(it, dict):
            continue
        refs = [r for r in (_as_int(x, -1) for x in it.get("turn_refs") or []) if r >= 0]
        ev = Evidence(session_id=session.session_id, tool=session.tool, turn_refs=refs,
                      ts=_evidence_ts(session, refs), snippet_hash=_snippet_hash(session, refs))
        findings.append(Finding(
            category=it.get("category") or "unknown",
            description=it.get("description") or "",
            severity=min(5, max(1, _as_int(it.get("severity"), 1))),
            evidence=ev,
            pattern_id=it.get("pattern_id"),
            slug=it.get("slug"),
            phase2_hint=it.get("phase2_hint"),
        ))
    return findings
