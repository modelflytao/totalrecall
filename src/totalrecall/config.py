from __future__ import annotations
import tomllib
from dataclasses import dataclass, field
from . import paths


@dataclass
class Config:
    extract_model: str = "claude-sonnet-5-6"
    synth_model: str = "claude-sonnet-5-6"
    max_input_tokens: int = 20000
    synth_every_n_sessions: int = 20
    catalog_topk: int = 40
    sources: dict = field(default_factory=lambda: {
        "claude_code": True, "codex": False, "opencode": False})
    store_snippets: bool = False
    analysis_marker_env: str = "TOTALRECALL_ANALYSIS"
    propose_top_n: int = 10
    propose_min_occ: int = 3
    resolved_after_days: int = 14
    rules_file: str = "~/.claude/totalrecall-rules.md"
    claude_md: str = "~/.claude/CLAUDE.md"
    codex_agents_md: str = "~/.codex/AGENTS.md"   # "" = never write rules for Codex


def load() -> Config:
    cfg = Config()
    p = paths.config_path()
    if not p.exists():
        return cfg
    data = tomllib.loads(p.read_text(encoding="utf-8-sig"))
    models = data.get("models", {})
    cfg.extract_model = models.get("extract", cfg.extract_model)
    cfg.synth_model = models.get("synth", cfg.synth_model)
    limits = data.get("limits", {})
    cfg.max_input_tokens = limits.get("max_input_tokens", cfg.max_input_tokens)
    cfg.synth_every_n_sessions = limits.get("synth_every_n_sessions", cfg.synth_every_n_sessions)
    cfg.catalog_topk = limits.get("catalog_topk", cfg.catalog_topk)
    cfg.sources = {**cfg.sources, **data.get("sources", {})}
    cfg.store_snippets = data.get("privacy", {}).get("store_snippets", cfg.store_snippets)
    cfg.analysis_marker_env = data.get("internal", {}).get(
        "analysis_marker_env", cfg.analysis_marker_env)
    p2 = data.get("phase2", {})
    cfg.propose_top_n = p2.get("propose_top_n", cfg.propose_top_n)
    cfg.propose_min_occ = p2.get("propose_min_occ", cfg.propose_min_occ)
    cfg.resolved_after_days = p2.get("resolved_after_days", cfg.resolved_after_days)
    cfg.rules_file = p2.get("rules_file", cfg.rules_file)
    cfg.claude_md = p2.get("claude_md", cfg.claude_md)
    cfg.codex_agents_md = p2.get("codex_agents_md", cfg.codex_agents_md)
    return cfg


def default_toml() -> str:
    return (
        "[models]\n"
        'extract = "claude-sonnet-5-6"   # per-session semantic extraction; Haiku is a cost lever, evaluate first\n'
        'synth   = "claude-sonnet-5-6"   # periodic synthesis (can raise to claude-opus-5-6)\n\n'
        "[limits]\n"
        "max_input_tokens = 20000\n"
        "synth_every_n_sessions = 20\n"
        "catalog_topk = 40\n\n"
        "[sources]\n"
        "claude_code = true\n"
        "codex = false\n"
        "opencode = false\n\n"
        "[privacy]\n"
        "store_snippets = false\n\n"
        "[internal]\n"
        'analysis_marker_env = "TOTALRECALL_ANALYSIS"\n'
        "\n[phase2]\n"
        "propose_top_n = 10\n"
        "propose_min_occ = 3\n"
        "resolved_after_days = 14\n"
        'rules_file = "~/.claude/totalrecall-rules.md"\n'
        'claude_md  = "~/.claude/CLAUDE.md"\n'
        'codex_agents_md = "~/.codex/AGENTS.md"   # used when sources.codex is true; "" = off\n'
    )
