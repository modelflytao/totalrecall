from __future__ import annotations
import json
from . import paths
from .models import Pattern, pattern_to_dict, pattern_from_dict


def _path_for(pid: str):
    return paths.patterns_dir() / f"{pid}.json"


def save(p: Pattern) -> None:
    paths.ensure_dirs()
    paths.write_atomic(_path_for(p.id), json.dumps(pattern_to_dict(p), indent=2, ensure_ascii=False))
    _rebuild_index()


def get(pid: str) -> Pattern | None:
    fp = _path_for(pid)
    if not fp.exists():
        return None
    return pattern_from_dict(json.loads(fp.read_text(encoding="utf-8")))


def archive(pid: str) -> None:
    """Take a pattern out of the library but keep its file (see paths.merged_dir)."""
    fp = _path_for(pid)
    if fp.exists():
        paths.merged_dir().mkdir(parents=True, exist_ok=True)
        fp.replace(paths.merged_dir() / fp.name)
        _rebuild_index()


def all() -> list[Pattern]:
    if not paths.patterns_dir().exists():
        return []
    out = []
    for fp in paths.patterns_dir().glob("*.json"):
        if fp.name == "index.json":
            continue
        out.append(pattern_from_dict(json.loads(fp.read_text(encoding="utf-8"))))
    return out


def index_ids() -> list[str]:
    fp = paths.patterns_index_path()
    if not fp.exists():
        return []
    return json.loads(fp.read_text(encoding="utf-8")).get("ids", [])


def _rebuild_index() -> None:
    # file name == id, so listing is enough (this used to re-parse the whole library per save)
    ids = sorted(fp.stem for fp in paths.patterns_dir().glob("*.json") if fp.name != "index.json")
    paths.write_atomic(paths.patterns_index_path(), json.dumps({"ids": ids}, indent=2))
