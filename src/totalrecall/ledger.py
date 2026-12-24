from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from . import paths

# Retry back-off for sessions whose analysis failed (usually a claude usage limit or
# network outage): 30 min after the first failure, doubling per failure, capped at 12 h.
# Without this every worker run (i.e. every SessionEnd) re-tried every pending session.
BACKOFF_BASE_S = 1800
BACKOFF_CAP_S = 43200


def _hash_file(p: Path) -> str:
    h = hashlib.sha1()
    h.update(Path(p).read_bytes())
    return h.hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _parse(ts: str) -> datetime | None:
    try:
        return _aware(datetime.fromisoformat(ts.replace("Z", "+00:00")))
    except (ValueError, AttributeError, TypeError):
        return None


class Ledger:
    def __init__(self, done: dict, pending: dict):
        self._done = done        # session_id -> {"hash":..., "path":...}
        # session_id -> {"path":..., "attempts": n, "last_attempt": iso}
        # (legacy files store a bare path string; normalised on load)
        self._pending = {sid: self._norm_pending(v) for sid, v in pending.items()}

    @staticmethod
    def _norm_pending(v) -> dict:
        if isinstance(v, dict):
            return {"path": str(v.get("path", "")), "attempts": int(v.get("attempts", 0)),
                    "last_attempt": v.get("last_attempt")}
        return {"path": str(v), "attempts": 0, "last_attempt": None}

    @classmethod
    def load(cls) -> "Ledger":
        p = paths.ledger_path()
        if not p.exists():
            return cls({}, {})
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls(data.get("done", {}), data.get("pending", {}))

    def save(self) -> None:
        paths.ensure_dirs()
        paths.ledger_path().write_text(
            json.dumps({"done": self._done, "pending": self._pending}, indent=2),
            encoding="utf-8")

    def is_new(self, path) -> bool:
        path = Path(path)
        cur = _hash_file(path)
        for rec in self._done.values():
            if rec.get("path") == str(path) and rec.get("hash") == cur:
                return False
        return True

    def mark_done(self, session_id: str, path) -> None:
        self._done[session_id] = {"hash": _hash_file(Path(path)), "path": str(path)}
        self._pending.pop(session_id, None)
        self.drop_pending_path(str(path))   # also clears an id-less record for the same file

    def mark_pending(self, session_id: str, path: str, now: datetime | None = None) -> None:
        """Record a failed analysis attempt (increments the back-off counter)."""
        rec = self._pending.get(session_id) or self._norm_pending(path)
        rec["path"] = str(path)
        rec["attempts"] = rec.get("attempts", 0) + 1
        rec["last_attempt"] = _aware(now or _now()).isoformat()
        self._pending[session_id] = rec

    def drop_pending_path(self, path: str) -> bool:
        """Forget pending entries for a transcript that no longer exists."""
        gone = [sid for sid, rec in self._pending.items() if rec["path"] == str(path)]
        for sid in gone:
            del self._pending[sid]
        return bool(gone)

    def retry_due(self, path: str, now: datetime | None = None) -> bool:
        """False while a failed transcript is still inside its back-off window.
        Several records may point at one path (id-less first attempt, then the real id):
        the most recent attempt decides. Unparseable timestamps count as due."""
        now = _aware(now or _now())
        recs = [r for r in self._pending.values() if r["path"] == str(path)]
        latest = None
        for r in recs:
            at = _parse(r["last_attempt"]) if r.get("last_attempt") else None
            if at is None or r.get("attempts", 0) <= 0:
                continue
            if latest is None or at > latest[0]:
                latest = (at, r["attempts"])
        if latest is None:
            return True
        at, attempts = latest
        wait = min(BACKOFF_BASE_S * (2 ** (attempts - 1)), BACKOFF_CAP_S)
        return (now - at).total_seconds() >= wait

    def pending_items(self):
        return [(sid, rec["path"]) for sid, rec in self._pending.items()]

    def done_paths(self) -> set[str]:
        return {rec["path"] for rec in self._done.values()}
