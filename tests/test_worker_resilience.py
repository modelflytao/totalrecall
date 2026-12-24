"""Outages must not burn the whole queue, and manual commands must not race the worker."""
import pytest
from totalrecall import worker, queue, ledger, paths, orchestrator, cli


@pytest.fixture
def quiet(home, monkeypatch):
    paths.ensure_dirs()
    monkeypatch.setattr(worker.reconcile, "run", lambda: 0)      # don't scan real ~/.claude
    monkeypatch.setattr(worker.opencode_export, "sync", lambda **k: 0)
    return home


def _enqueue(home, n, prefix="s"):
    for i in range(n):
        p = home / f"{prefix}{i}.jsonl"
        p.write_text('{"type":"user","sessionId":"%s%d","message":{"role":"user","content":"hi"}}\n'
                     % (prefix, i), encoding="utf-8")
        queue.enqueue(str(p))


def _failing(calls, exc):
    def analyze(*a, **k):
        calls.append(1)
        raise exc
    return analyze


def test_worker_stops_after_three_consecutive_runner_failures(quiet, monkeypatch):
    calls = []
    monkeypatch.setattr(worker.orchestrator, "analyze", _failing(calls, orchestrator.RunnerError("not logged in")))
    _enqueue(quiet, 10)
    worker.run()
    assert len(calls) == 3
    assert queue.size() == 7            # untouched jobs wait for the next run


def test_bad_output_does_not_trip_the_breaker(quiet, monkeypatch):
    calls = []
    monkeypatch.setattr(worker.orchestrator, "analyze", _failing(calls, ValueError("unparseable")))
    _enqueue(quiet, 5)
    worker.run()
    assert len(calls) == 5 and queue.size() == 0
    assert "unparseable" in paths.log_path().read_text(encoding="utf-8")


def test_a_success_resets_the_breaker(quiet, monkeypatch):
    seq = iter([0, 0, 1, 0, 0, 1])
    calls = []
    def analyze(*a, **k):
        calls.append(1)
        if next(seq):
            return []
        raise orchestrator.RunnerError("flaky")
    monkeypatch.setattr(worker.orchestrator, "analyze", analyze)
    _enqueue(quiet, 6)
    worker.run()
    assert len(calls) == 6


def test_retry_command_also_stops_during_an_outage(quiet, monkeypatch):
    calls = []
    monkeypatch.setattr(worker.orchestrator, "analyze", _failing(calls, orchestrator.RunnerError("down")))
    _enqueue(quiet, 6)
    lg = ledger.Ledger.load()
    for i in range(6):
        lg.mark_pending(f"s{i}", str(quiet / f"s{i}.jsonl"))
    lg.save()
    cli.main(["retry"])
    assert len(calls) == 3


def test_manual_synth_yields_to_a_running_worker(quiet, monkeypatch, capsys):
    from totalrecall.locking import try_worker_lock
    monkeypatch.setattr(cli.synth, "run", lambda cfg: pytest.fail("raced the worker"))
    with try_worker_lock():
        assert cli.main(["synth"]) == 1
    assert "busy" in capsys.readouterr().out
