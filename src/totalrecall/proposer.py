from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path
from . import patterns_store, proposals_store, paths, config, orchestrator
from .strength import strength, reachable_count
from .proposals_store import Proposal
from .applier import codex_file, normalize_rule_text

SKILL_PATH = Path(__file__).resolve().parent.parent.parent / "skills" / "totalrecall-propose" / "SKILL.md"


def evidence_tools(p) -> dict[str, int]:
    tools: dict[str, int] = {}
    for e in p.evidence:
        tools[e.tool] = tools.get(e.tool, 0) + 1
    return dict(sorted(tools.items(), key=lambda kv: -kv[1]))


def reachable_occurrences(p) -> int:
    """Distinct sessions in which a rule written to the managed rules file could have
    prevented this friction (see strength.reachable_sessions)."""
    return reachable_count(p)


def _open_patterns():
    """Patterns with no proposal history: rejected, drafted-awaiting-review and applied
    ones are all out, so an already-drafted pattern never occupies a top_n slot."""
    taken = {p.pattern_id for p in proposals_store.all()
             if p.status in ("rejected", "drafted", "applied")}
    return [p for p in patterns_store.all()
            if p.status == "active" and not p.applied_at and p.id not in taken]


def select_candidates(top_n: int, min_occ: int, now: datetime):
    # Codex/OpenCode-only recurrence can't be ruled away -> eligibility uses reachable sessions.
    elig = [p for p in _open_patterns() if reachable_occurrences(p) >= min_occ]
    elig.sort(key=lambda p: strength(p, now), reverse=True)
    return elig[:top_n]


def unreachable_candidates(min_occ: int):
    """Recurring patterns that would qualify by raw count but lack enough reachable
    sessions -- surfaced in proposals.md so the gate is visible, not silent."""
    return sorted((p for p in _open_patterns()
                   if p.occurrences >= min_occ and reachable_occurrences(p) < min_occ),
                  key=lambda p: p.occurrences, reverse=True)


def _existing_rules_text(rules_file: str) -> str:
    p = Path(os.path.expanduser(rules_file))
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _claude_md_sample(claude_md: str) -> str:
    p = Path(os.path.expanduser(claude_md))
    if not p.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8").splitlines()[:40])


def _build_prompt(pattern, existing_rules: str, claude_md_sample: str) -> str:
    skill = SKILL_PATH.read_text(encoding="utf-8") if SKILL_PATH.exists() else ""
    payload = {
        "pattern": {"title": pattern.title, "description": pattern.description,
                    "phase2_hint": pattern.phase2_hint, "occurrences": pattern.occurrences,
                    "evidence_tools": evidence_tools(pattern),
                    "reachable_sessions": reachable_occurrences(pattern),
                    "evidence_snippets": [e.session_id for e in pattern.evidence[:5]]},
        "existing_rules": existing_rules,
        "claude_md_sample": claude_md_sample,
    }
    return (skill + "\n\n# INPUT\n```json\n" + json.dumps(payload, ensure_ascii=False)
            + "\n```\n\nReturn ONLY the JSON object.")


def _extract_json_object(text):
    if not isinstance(text, str):
        return None
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def _draft(pattern, cfg, model, runner) -> dict | None:
    prompt = _build_prompt(pattern, _existing_rules_text(cfg.rules_file),
                           _claude_md_sample(cfg.claude_md))
    env = dict(os.environ)
    env[cfg.analysis_marker_env] = "1"
    raw = runner(prompt, model, str(paths.analysis_cwd()), env)
    try:
        result_text = json.loads(raw).get("result", "")
    except json.JSONDecodeError:
        result_text = raw
    return _extract_json_object(result_text)


def _tools_line(pat) -> str:
    return ", ".join(f"{k}×{v}" for k, v in evidence_tools(pat).items())


def _codex_line(prop) -> str:
    if prop.codex_rule_text in (None, prop.rule_text):
        return "Codex: 写入相同规则"
    return f"Codex: 改写为 {prop.codex_rule_text}" if prop.codex_rule_text else "Codex: 不写入"


def _render_md(props: list, skipped: list | None = None) -> None:
    lines = ["# TotalRecall — 规则提案 (proposals)", ""]
    drafted = [p for p in props if p.status == "drafted"]
    to_codex = codex_file(config.load()) is not None
    if not drafted:
        lines.append("_(暂无待批提案)_")
    for p in drafted:
        lines.append(f"### [{p.id}] {p.pattern_id}")
        lines.append("```")
        lines.append(p.rule_text)
        lines.append("```")
        if to_codex:
            lines.append(_codex_line(p))
        lines.append(f"依据: {p.rationale}")
        pat = patterns_store.get(p.pattern_id)
        if pat is not None and pat.evidence:
            lines.append(f"证据来源: {_tools_line(pat)} · 规则可达会话 {reachable_occurrences(pat)}")
        lines.append(f"应用: `totalrecall apply {p.id}`  ·  拒绝: `totalrecall reject {p.id}`")
        lines.append("")
    if skipped:
        lines.append("## 跳过 — Claude Code 主会话中复发不足 (是否起草只看 Claude Code 的复发)")
        for pat in skipped:
            lines.append(f"- {pat.id} (×{pat.occurrences}) · 证据来源: {_tools_line(pat)}"
                         f" · 规则可达会话 {reachable_occurrences(pat)}")
        lines.append("")
    paths.ensure_dirs()
    paths.proposals_md_path().write_text("\n".join(lines) + "\n", encoding="utf-8")


def propose(top_n: int, min_occ: int, now: datetime, model: str,
            runner=orchestrator.default_runner) -> int:
    cfg = config.load()
    created = 0
    for pat in select_candidates(top_n, min_occ, now):   # idempotent: drafted/applied excluded
        draft = _draft(pat, cfg, model, runner)
        if not draft:
            continue
        rule_text = normalize_rule_text(draft.get("rule_text") or "")
        if not rule_text:
            continue                          # skill says already-covered -> skip
        codex_text = draft.get("codex_rule_text")
        prop = Proposal(
            id=f"p-{pat.id}", pattern_id=pat.id,
            target_file=draft.get("target_file", cfg.rules_file),
            rule_text=rule_text, rationale=draft.get("rationale", ""),
            status="drafted", created_at=now.isoformat(),
            codex_rule_text=normalize_rule_text(codex_text) if isinstance(codex_text, str) else None,
        )
        proposals_store.upsert(prop)
        created += 1
    _render_md(proposals_store.all(), skipped=unreachable_candidates(min_occ))
    return created
