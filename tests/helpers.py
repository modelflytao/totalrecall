"""Readers that only the tests need."""
import json
from totalrecall import paths, proposals_store, queue


def drain():
    """Empty the queue the way the worker does; return the transcript paths in order."""
    out = []
    while (job := queue.claim_next()) is not None:
        out.append(job[1])
        queue.complete(job[0])
    return out


def index_ids():
    fp = paths.patterns_index_path()
    return json.loads(fp.read_text(encoding="utf-8"))["ids"] if fp.exists() else []


def by_status(status):
    return [p for p in proposals_store.all() if p.status == status]
