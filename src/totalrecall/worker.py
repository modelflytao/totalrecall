from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from . import (queue, ledger, config, catalog, merger, render, reconcile,
               orchestrator, paths, synth, adapters, opencode_export)
from .locking import try_worker_lock


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _count_projects(lg: ledger.Ledger) -> int:
    return len({str(Path(p).parent) for p in lg.done_paths()})


def process(path: str, cfg: config.Config) -> str:
    """Process one transcript. Returns "analyzed", "skipped", "failed" (this session) or
    "runner-failed" (claude itself is unavailable)."""
    lg = ledger.Ledger.load()
    p = Path(path)
    if not p.exists():
        # Transcript pruned (Claude Code cleans old sessions): a pending entry for it
        # can never be retried, so forget it instead of showing it in `status` forever.
        if lg.drop_pending_path(str(p)):
            lg.save()
        return "skipped"
    if not lg.is_new(p):
        return "skipped"
    session = adapters.for_path(p).parse(p)
    if session.is_analysis_session:                 # ingest-layer self-exclusion
        lg.mark_done(session.session_id or path, p); lg.save()
        return "skipped"
    cat = catalog.build(cfg.catalog_topk, _now())
    try:
        findings = orchestrator.analyze(session, cat, cfg.extract_model,
                                        max_input_tokens=cfg.max_input_tokens)
    except Exception as e:
        lg.mark_pending(session.session_id or path, str(p)); lg.save()
        paths.log(f"analysis failed for {session.session_id or path}: {type(e).__name__}: {str(e)[:300]}")
        return "runner-failed" if isinstance(e, orchestrator.RunnerError) else "failed"
    merger.merge(findings, now=(session.ended_at or _now().isoformat()))
    lg.mark_done(session.session_id or path, p); lg.save()
    return "analyzed"


def process_path(path: str, cfg: config.Config) -> bool:
    """Process one transcript. Returns True if it produced an analysis."""
    return process(path, cfg) == "analyzed"


class Breaker:
    """Trips after LIMIT consecutive runner failures: during a login/limit/network outage
    every further call fails too, so stop instead of burning through the whole queue."""
    LIMIT = 3

    def __init__(self):
        self.failures = 0

    def record(self, outcome: str) -> bool:
        if outcome == "runner-failed":
            self.failures += 1
        elif outcome == "analyzed":
            self.failures = 0
        return self.failures >= self.LIMIT


def run_once() -> None:
    cfg = config.load()
    for path in queue.drain():
        process_path(path, cfg)
    _refresh(cfg)


def _refresh(cfg: config.Config) -> None:
    lg = ledger.Ledger.load()
    render.write(_now(), n_sessions=len(lg.done_paths()), n_projects=_count_projects(lg))


def run() -> str:
    with try_worker_lock() as got:
        if not got:
            return "busy"
        cfg = config.load()
        if cfg.sources.get("opencode"):
            try:
                # incremental only: cheap watermark probe inside; first-run cold backfill
                # is deferred to the manual `sync-opencode` (HOLE B). Silent-fail.
                opencode_export.sync(first_run_ok=False)
            except Exception:
                pass                      # OpenCode db issues must never abort the worker
        reconcile.run()
        breaker = Breaker()
        analyzed = 0
        # crash-safe loop: claim one job, process, then delete it. If the worker is
        # killed (machine sleep/crash) mid-session, the job file remains and is
        # re-processed on the next run (idempotent via the ledger) -- no bulk re-work.
        while True:
            job = queue.claim_next()
            if job is None:
                break
            job_file, path = job
            outcome = process(path, cfg)
            analyzed += outcome == "analyzed"
            # periodic synth keeps the pattern library consolidated during big backfills
            if (outcome == "analyzed" and cfg.synth_every_n_sessions > 0
                    and analyzed % cfg.synth_every_n_sessions == 0):
                try:
                    synth.run(cfg)              # consolidation failure must not abort the backfill
                except Exception as e:
                    paths.log(f"synth failed: {type(e).__name__}: {str(e)[:300]}")
                _refresh(cfg)
            queue.complete(job_file)
            if breaker.record(outcome):
                paths.log(f"claude unavailable; stopped with {queue.size()} job(s) still queued")
                break
        _refresh(cfg)
        return "done"
