from __future__ import annotations
import os
import re
from datetime import datetime
from pathlib import Path
from .proposals_store import Proposal
from . import paths, patterns_store, proposals_store
from .locking import try_worker_lock
from .strength import reachable_count


def _marker(pattern_id: str) -> str:
    return f"<!-- pattern: {pattern_id} -->"


_FOOTER = re.compile(r"^\s*_\(TotalRecall:.*\)_\s*$")


def normalize_rule_text(text: str) -> str:
    """Strip managed-file decorations a drafter may have copied from existing_rules:
    the leading "- " bullet and the "_(TotalRecall: 反复 N 次 · 最近 D)_" footer line.
    write_rule adds both itself, so keeping them would nest them twice."""
    lines = [ln for ln in (text or "").strip().splitlines() if not _FOOTER.match(ln)]
    body = "\n".join(lines).strip()
    return body[2:].strip() if body.startswith("- ") else body


def write_rule(rules_path, prop: Proposal, occ: int, last: str) -> bool:
    """Append a managed rule block keyed by pattern id. No-op if the marker exists."""
    rules_path = Path(rules_path)
    existing = rules_path.read_text(encoding="utf-8") if rules_path.exists() else ""
    if _marker(prop.pattern_id) in existing:
        return False
    header = ("<!-- Managed by TotalRecall. Edit/remove freely; blocks keyed by pattern id. -->\n\n"
              if not existing else "")
    block = (f"{_marker(prop.pattern_id)}\n- {normalize_rule_text(prop.rule_text)}\n"
             f"  _(TotalRecall: 反复 {occ} 次 · 最近 {last})_\n\n")
    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(existing + header + block, encoding="utf-8")
    return True


CODEX_BEGIN, CODEX_END = "<!-- BEGIN TOTALRECALL-RULES -->", "<!-- END TOTALRECALL-RULES -->"


def codex_file(cfg) -> Path | None:
    """Codex's global AGENTS.md, or None when rules should not be written for Codex."""
    if not (cfg.sources.get("codex") and cfg.codex_agents_md):
        return None
    path = Path(os.path.expanduser(cfg.codex_agents_md))
    return path.resolve() if path.parent.is_dir() else None


def write_codex_rule(path: Path, pattern_id: str, rule_text: str) -> bool:
    """Add a rule to our block in AGENTS.md (Codex has no @import, so it must be inline).
    Everything outside the block, line endings included, is left as it is."""
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    if (old.count(CODEX_BEGIN), old.count(CODEX_END)) not in ((0, 0), (1, 1)):
        raise RuntimeError(f"{path}: damaged TOTALRECALL-RULES block; repair or remove it, then retry")
    if _marker(pattern_id) in old:
        return False
    rule = f"{_marker(pattern_id)}\n- {normalize_rule_text(rule_text)}\n\n"
    eol = "\r\n" if "\r\n" in old else "\n"
    if CODEX_END in old:
        head, tail = old.split(CODEX_END)
        new = head + rule.replace("\n", eol) + CODEX_END + tail
    else:
        block = f"{CODEX_BEGIN}\n## TotalRecall 协作规则\n\n{rule}{CODEX_END}\n"
        gap = "" if not old else "\n" if old.endswith("\n") else "\n\n"
        new = old + (gap + block).replace("\n", eol)
    if old:
        path.with_name(path.name + ".bak-totalrecall").write_bytes(old.encode("utf-8"))
    paths.write_atomic(path, new, newline="")
    return True


def ensure_import(claude_md_path, rules_filename: str) -> bool:
    """Add a one-time `@<rules_filename>` import to CLAUDE.md (backed up). No-op if present."""
    claude_md_path = Path(claude_md_path)
    text = claude_md_path.read_text(encoding="utf-8") if claude_md_path.exists() else ""
    line = f"@{rules_filename}"
    if any(ln.strip() == line for ln in text.splitlines()):   # full-line match (avoid @x.md.disabled collision)
        return False
    if claude_md_path.exists():
        backup = claude_md_path.with_name(claude_md_path.name + ".bak-totalrecall")
        backup.write_text(text, encoding="utf-8")
    claude_md_path.parent.mkdir(parents=True, exist_ok=True)
    sep = "" if (text == "" or text.endswith("\n")) else "\n"
    claude_md_path.write_text(text + sep + line + "\n", encoding="utf-8")
    return True


def apply(ids, cfg, now: datetime) -> int:
    """Apply drafted proposals: write rule (also for Codex), inject import, record on Pattern.
    Acquires the worker lock to avoid racing the background worker's pattern writes."""
    rules_path = Path(os.path.expanduser(cfg.rules_file))
    claude_md = Path(os.path.expanduser(cfg.claude_md))
    codex = codex_file(cfg)
    applied = 0
    with try_worker_lock() as got:
        if not got:
            raise RuntimeError("worker busy; try again shortly")
        for pid in ids:
            prop = proposals_store.get(pid)
            if not prop or prop.status != "drafted":
                continue
            pat = patterns_store.get(prop.pattern_id)
            if pat is None:                       # synth merged/removed it
                prop.status = "stale"
                proposals_store.upsert(prop)
                continue
            codex_rule = prop.rule_text if prop.codex_rule_text is None else prop.codex_rule_text
            if not prop.rule_text and not (codex and codex_rule):
                continue                         # Codex-only rule while Codex is switched off
            if codex and codex_rule:             # first: it is the write that can refuse
                write_codex_rule(codex, prop.pattern_id, codex_rule)
                pat.codex_applied_at = now.isoformat()
            if prop.rule_text:
                # record the count this copy can actually address: Claude Code sessions
                write_rule(rules_path, prop, occ=reachable_count(pat), last=pat.last_seen[:10])
                ensure_import(claude_md, rules_path.name)
                pat.applied_at = now.isoformat()
            pat.applied_rule = prop.rule_text or codex_rule
            patterns_store.save(pat)
            prop.status = "applied"
            prop.applied_at = now.isoformat()
            proposals_store.upsert(prop)
            applied += 1
    return applied


def reject(ids) -> int:
    n = 0
    for pid in ids:
        prop = proposals_store.get(pid)
        if prop and prop.status == "drafted":
            prop.status = "rejected"
            proposals_store.upsert(prop)
            n += 1
    return n
