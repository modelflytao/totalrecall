from __future__ import annotations
import json
from pathlib import Path
from . import paths, config

HOOK_COMMAND = "totalrecall hook"


def claude_settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def _load_settings(p: Path) -> dict:
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig") or "{}")
        except json.JSONDecodeError as e:
            # never fall back to {}: writing that back would erase the user's settings
            raise RuntimeError(f"{p} is not valid JSON ({e}); fix it, then rerun `totalrecall init`") from e
        if not isinstance(data, dict):
            raise RuntimeError(f"{p} does not contain a JSON object; left unchanged")
        return data
    return {}


def _already_installed(session_end: list) -> bool:
    for entry in session_end:
        for h in entry.get("hooks", []):
            if HOOK_COMMAND in h.get("command", ""):
                return True
    return False


def install_hook() -> None:
    p = claude_settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = _load_settings(p)
    hooks = data.setdefault("hooks", {})
    session_end = hooks.setdefault("SessionEnd", [])
    if _already_installed(session_end):
        return
    if p.exists():
        p.with_name(p.name + ".bak-totalrecall").write_bytes(p.read_bytes())
    session_end.append({"hooks": [{"type": "command", "command": HOOK_COMMAND}]})
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def scaffold_state() -> None:
    paths.ensure_dirs()
    if not paths.config_path().exists():
        paths.config_path().write_text(config.default_toml(), encoding="utf-8")


def init() -> None:
    scaffold_state()
    install_hook()
