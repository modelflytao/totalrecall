from totalrecall import orchestrator


def test_default_runner_sends_prompt_via_stdin(monkeypatch, home):
    captured = {}

    class FakeProc:
        returncode = 0
        stdout = '{"type":"result","result":"[]"}'
        stderr = ""

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return FakeProc()

    monkeypatch.setattr(orchestrator.subprocess, "run", fake_run)
    out = orchestrator.default_runner("HUGE PROMPT TEXT", "claude-sonnet-4-6", ".", {})
    assert captured["kwargs"]["input"] == "HUGE PROMPT TEXT"
    assert "HUGE PROMPT TEXT" not in str(captured["cmd"])
    assert captured["kwargs"].get("shell") is True
    assert out == '{"type":"result","result":"[]"}'


def test_failed_run_logs_the_result_message_not_the_json_head(monkeypatch, home):
    # `claude -p` reports usage-limit / auth errors inside the "result" field of a long
    # JSON envelope; logging the first 500 chars of the envelope hid the actual reason.
    import pytest
    from totalrecall import paths

    class FakeProc:
        returncode = 1
        stdout = ('{"type":"result","subtype":"success","is_error":true,"duration_ms":1,'
                  '"duration_api_ms":0,"num_turns":1,"stop_reason":"stop_sequence",'
                  '"session_id":"abc","total_cost_usd":0,"usage":{' + '"x":0,' * 80 + '"y":0},'
                  '"result":"You have hit your usage limit. Resets at 3pm."}')
        stderr = ""

    monkeypatch.setattr(orchestrator.subprocess, "run", lambda cmd, **kw: FakeProc())
    with pytest.raises(RuntimeError):
        orchestrator.default_runner("p", "m", ".", {})
    log = paths.log_path().read_text(encoding="utf-8")
    assert "You have hit your usage limit" in log
    assert '"usage":{' not in log


class _Proc:
    def __init__(self, stdout, stderr, returncode=1):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode

def test_failure_reason_prefers_json_result_over_noisy_stderr():
    # node/npm warnings on stderr must not hide the usage-limit message again
    proc = _Proc('{"is_error":true,"result":"usage limit reached"}',
                 "(node:123) ExperimentalWarning: something\n")
    reason = orchestrator._failure_reason(proc)
    assert reason.startswith("usage limit reached")
    assert "ExperimentalWarning" in reason          # still kept, after the real cause

def test_failure_reason_uses_stderr_when_stdout_is_not_json():
    assert orchestrator._failure_reason(_Proc("garbage", "boom")) == "boom | stdout: garbage"

def test_failure_reason_falls_back_to_raw_stdout():
    assert orchestrator._failure_reason(_Proc("garbage", "")) == "garbage"
