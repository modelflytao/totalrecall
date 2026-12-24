"""Headless runner: lean flags, tolerant parsing, and no silent loss of analyses."""
import json
import pytest
from totalrecall import orchestrator
from totalrecall.models import NormalizedSession, Turn, Stats

ITEM = {"category": "tool-error", "description": "d", "severity": 3, "turn_refs": [0],
        "pattern_id": None, "slug": "s", "phase2_hint": None}


def _sess():
    return NormalizedSession("codex", "s1", "/p", None, None, None, False,
                             turns=[Turn(0, "user", None, text="hi")], stats=Stats())


def _run(envelope):
    return orchestrator.analyze(_sess(), [], "m", runner=lambda *a: json.dumps(envelope))


def test_object_shaped_text_result_is_accepted(home):
    assert len(_run({"result": json.dumps({"findings": [ITEM]})})) == 1


def test_unescaped_quotes_inside_text_are_repaired(home):
    # Chinese prose quoting the user broke ~4% of real results; returning [] marked those
    # sessions done forever with their friction discarded.
    raw = ('```json\n[{"category": "frustration", "description": "用户说"不对"，要求"重来"。", '
           '"severity": 3, "turn_refs": [0], "slug": "s", "phase2_hint": "写成 \\"A\\" 即可"}]\n```')
    f = _run({"result": raw})[0]
    assert f.description == '用户说"不对"，要求"重来"。' and f.phase2_hint == '写成 "A" 即可'


@pytest.mark.parametrize("broken, meant", [
    (r'grep 用了 (?!\s) 断言', r'grep 用了 (?!\s) 断言'),            # regex: \s is not a JSON escape
    (r'写到 D:\work 目录', r'写到 D:\work 目录'),
    ('用户说"不对", 然后"重来", 最后放弃', '用户说"不对", 然后"重来", 最后放弃'),   # ASCII comma after quote
    ('第一行\n第二行', '第一行\n第二行'),                              # raw newline
])
def test_other_common_json_slips_are_repaired(home, broken, meant):
    raw = '{"findings": [{"category": "tool-error", "description": "' + broken + '", "severity": 2, "turn_refs": [0]}]}'
    assert _run({"result": raw})[0].description == meant


@pytest.mark.parametrize("text", ["", "I could not analyze this.", '[{"description": "cut of'])
def test_unusable_result_raises_instead_of_reporting_zero_findings(home, text):
    with pytest.raises(ValueError):
        _run({"result": text})


def test_error_envelope_with_exit_zero_raises(home):
    with pytest.raises(RuntimeError):
        _run({"is_error": True, "result": "usage limit reached []"})


def test_one_malformed_finding_does_not_discard_the_others(home):
    out = _run({"result": json.dumps([{**ITEM, "turn_refs": None, "severity": "high"}, "junk", ITEM])})
    assert [f.slug for f in out] == ["s", "s"]
    assert out[0].severity == 1 and out[0].evidence.turn_refs == []


def test_severity_is_clamped_to_the_documented_range(home):
    assert _run({"result": json.dumps([{**ITEM, "severity": 50}])})[0].severity == 5


class _Proc:
    def __init__(self, code=0, out="{}", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def _capture(monkeypatch, *procs):
    calls = []
    def fake_run(cmd, **kw):
        calls.append((cmd, kw))
        return procs[min(len(calls), len(procs)) - 1]
    monkeypatch.setattr(orchestrator, "_run_tree", fake_run)
    return calls


def test_runner_skips_the_users_customizations(home, monkeypatch):
    # hooks, plugins, MCP servers and skills added ~40k tokens to every single analysis
    calls = _capture(monkeypatch, _Proc())
    orchestrator.default_runner("p", "m", ".", {})
    cmd, kw = calls[0]
    for flag in ("--safe-mode", "--strict-mcp-config", "--tools", "--no-session-persistence", "--system-prompt"):
        assert flag in cmd
    assert kw["encoding"] == "utf-8"
    assert "--json-schema" not in cmd


def test_analysis_runs_at_medium_effort(home, monkeypatch):
    # measured on real sessions: comparable findings, 22-35% cheaper than the default; "low" adds noise
    calls = _capture(monkeypatch, _Proc(0, '{"result": "[]"}'))
    orchestrator.analyze(_sess(), [], "m")
    assert "--effort medium" in calls[0][0]


def test_timeout_kills_the_whole_process_tree(home):
    # With shell=True only the shell was killed; `claude` kept the pipes open, so the call
    # (and the worker lock) hung for as long as claude ran.
    import subprocess, sys, time
    cmd = f'"{sys.executable}" -c "import time; time.sleep(12)"'
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        orchestrator._run_tree(cmd, input="", cwd=str(home), env=None, shell=True, timeout=1,
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert time.monotonic() - start < 8


def test_runner_creates_its_working_directory(home, monkeypatch):
    # `propose` / `synth` on a fresh install crashed: the analysis dir did not exist yet
    _capture(monkeypatch, _Proc())
    orchestrator.default_runner("p", "m", str(home / "analysis"), {})
    assert (home / "analysis").is_dir()


def test_old_cli_without_lean_flags_falls_back(home, monkeypatch):
    calls = _capture(monkeypatch, _Proc(1, "", "error: unknown option '--safe-mode'"), _Proc(0, "OK"))
    assert orchestrator.default_runner("p", "m", ".", {}) == "OK"
    assert "--safe-mode" not in calls[1][0]


def test_runner_failure_log_line_is_timestamped(home, monkeypatch):
    import re
    from totalrecall import paths
    paths.ensure_dirs()
    _capture(monkeypatch, _Proc(1, "", "boom"))
    with pytest.raises(orchestrator.RunnerError):
        orchestrator.default_runner("p", "m", ".", {})
    assert re.match(r"\d{4}-\d\d-\d\dT.*boom", paths.log_path().read_text(encoding="utf-8"))
