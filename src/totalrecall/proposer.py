from __future__ import annotations
import json
import os
from datetime import datetime
from pathlib import Path
from . import patterns_store, proposals_store, paths, config, orchestrator
from .strength import strength, reachable_count, reachable_sessions, REACHABLE_TOOL, CODEX_TOOL
from .proposals_store import Proposal
from .applier import codex_file, normalize_rule_text

SKILL_PATH = Path(__file__).resolve().parent.parent.parent / "skills" / "totalrecall-propose" / "SKILL.md"


def evidence_tools(p) -> dict[str, int]:
    tools: dict[str, int] = {}
    for e in p.evidence:
        tools[e.tool] = tools.get(e.tool, 0) + 1
    return dict(sorted(tools.items(), key=lambda kv: -kv[1]))


def rule_tools() -> tuple[str, ...]:
    """Tools that `apply` can currently write rules for."""
    return (REACHABLE_TOOL, CODEX_TOOL) if codex_file(config.load()) else (REACHABLE_TOOL,)


def reachable_occurrences(p, tools: tuple[str, ...] | None = None) -> int:
    """Distinct sessions in which a rule could have prevented this friction
    (see strength.reachable_sessions)."""
    return reachable_count(p, tools or rule_tools())


def _write_to(p, tools: tuple[str, ...]) -> list[str]:
    """Where a rule for this pattern belongs: not in Claude Code if it never happened there."""
    return [t for t in tools if t != REACHABLE_TOOL or not p.evidence or reachable_sessions(p)]


def _open_patterns():
    """Patterns with no proposal history: rejected, drafted-awaiting-review, applied and
    declined (the drafter found that no rule is needed) ones are all out, so an
    already-handled pattern never occupies a top_n slot."""
    taken = {p.pattern_id for p in proposals_store.all()
             if p.status in ("rejected", "drafted", "applied", "declined")}
    return [p for p in patterns_store.all()
            if p.status == "active" and not p.applied and p.id not in taken]


def select_candidates(top_n: int, min_occ: int, now: datetime):
    # A rule can't reach OpenCode or sub-agents -> eligibility uses reachable sessions.
    tools = rule_tools()
    elig = [p for p in _open_patterns() if reachable_occurrences(p, tools) >= min_occ]
    elig.sort(key=lambda p: strength(p, now), reverse=True)
    return elig[:top_n]


def unreachable_candidates(min_occ: int):
    """Recurring patterns that would qualify by raw count but lack enough reachable
    sessions -- surfaced in proposals.md so the gate is visible, not silent."""
    tools = rule_tools()
    return sorted((p for p in _open_patterns()
                   if p.occurrences >= min_occ and reachable_occurrences(p, tools) < min_occ),
                  key=lambda p: p.occurrences, reverse=True)


def _existing_rules_text(rules_file: str) -> str:
    p = Path(os.path.expanduser(rules_file))
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _claude_md_sample(claude_md: str) -> str:
    p = Path(os.path.expanduser(claude_md))
    if not p.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8").splitlines()[:40])


def _build_prompt(pattern, existing_rules: str, claude_md_sample: str, write_to: list[str],
                  codex_rules: str) -> str:
    skill = SKILL_PATH.read_text(encoding="utf-8") if SKILL_PATH.exists() else ""
    payload = {
        "pattern": {"title": pattern.title, "description": pattern.description,
                    "phase2_hint": pattern.phase2_hint, "occurrences": pattern.occurrences,
                    "evidence_tools": evidence_tools(pattern),
                    "reachable_sessions": reachable_occurrences(pattern),
                    "write_to": write_to,
                    "evidence_snippets": [e.session_id for e in pattern.evidence[:5]]},
        "existing_rules": existing_rules,
        "claude_md_sample": claude_md_sample,
    }
    if CODEX_TOOL in write_to:
        payload["codex_rules"] = codex_rules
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


def _draft(pattern, cfg, model, runner, write_to: list[str]) -> dict | None:
    prompt = _build_prompt(pattern, _existing_rules_text(cfg.rules_file),
                           _claude_md_sample(cfg.claude_md), write_to,
                           _existing_rules_text(cfg.codex_agents_md) if CODEX_TOOL in write_to else "")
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
    if not prop.rule_text:
        return "Codex: 仅写入 Codex,不写入 Claude Code"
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
        lines.append(p.rule_text or p.codex_rule_text or "")
        lines.append("```")
        if to_codex or not p.rule_text:
            lines.append(_codex_line(p))
        lines.append(f"依据: {p.rationale}")
        pat = patterns_store.get(p.pattern_id)
        if pat is not None and pat.evidence:
            lines.append(f"证据来源: {_tools_line(pat)} · 规则可达会话 {reachable_occurrences(pat)}")
        lines.append(f"应用: `totalrecall apply {p.id}`  ·  拒绝: `totalrecall reject {p.id}`")
        lines.append("")
    declined = [p for p in props if p.status == "declined"]
    if declined:
        lines.append("## 不需要规则 — 起草时判定为已有规则覆盖, 或规则解决不了 (不再重复询问)")
        lines += [f"- {p.pattern_id}: {p.rationale}" for p in declined] + [""]
    if skipped:
        lines.append("## 跳过 — 在规则写得到的工具中复发不足 (其余来自 OpenCode/子代理)")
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
    tools = rule_tools()
    for pat in select_candidates(top_n, min_occ, now):   # idempotent: drafted/applied excluded
        write_to = _write_to(pat, tools)
        draft = _draft(pat, cfg, model, runner, write_to)
        if not draft:
            continue
        rule_text = normalize_rule_text(draft.get("rule_text") or "")
        codex_text = draft.get("codex_rule_text")
        codex_text = normalize_rule_text(codex_text) if isinstance(codex_text, str) else None
        if REACHABLE_TOOL not in write_to:
            rule_text, codex_text = "", codex_text or rule_text
        declined = not rule_text and not (codex_text and CODEX_TOOL in write_to)
        if declined and not ("rule_text" in draft or "codex_rule_text" in draft):
            continue                          # not an answer: ask again next time
        prop = Proposal(
            id=f"p-{pat.id}", pattern_id=pat.id,
            target_file=draft.get("target_file", cfg.rules_file),
            rule_text=rule_text, rationale=draft.get("rationale", ""),
            status="declined" if declined else "drafted", created_at=now.isoformat(),
            codex_rule_text=codex_text,
        )
        proposals_store.upsert(prop)
        created += not declined
    _render_md(proposals_store.all(), skipped=unreachable_candidates(min_occ))
    return created
