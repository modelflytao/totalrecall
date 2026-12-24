---
name: totalrecall-propose
description: Draft a single concise CLAUDE.md rule that would prevent a recurring AI-collaboration friction. Invoked headless by TotalRecall.
---

# TotalRecall — Rule Proposer

You are given ONE recurring friction pattern plus the user's EXISTING managed rules and a
sample of their CLAUDE.md style. Draft ONE concise rule that would prevent this friction.

## Input (in the prompt)
- `pattern`: { title, description, phase2_hint, occurrences, evidence_tools,
  reachable_sessions, write_to, evidence_snippets }
  - `evidence_tools`: how many evidence items came from each tool
    (`claude-code` / `codex` / `opencode`)
  - `reachable_sessions`: distinct sessions among the evidence in which a rule could have
    been read
  - `write_to`: the tools this rule will be written for. If it is only `["codex"]`, the friction
    never happened in Claude Code: set `rule_text` to "" and draft `codex_rule_text` alone
- `existing_rules`: current content of the managed rules file (avoid duplicating these)
- `codex_rules` (only when Codex is in `write_to`): the current AGENTS.md; do not duplicate or
  contradict it in `codex_rule_text`
- `claude_md_sample`: first lines of the user's CLAUDE.md (match this voice/format)

## Where the rule lands (reachability — read this first)
The rule is written to `~/.claude/totalrecall-rules.md`, which is imported by the user's
global CLAUDE.md. A copy can go to Codex's AGENTS.md (see `codex_rule_text`); OpenCode never
sees it. Sub-agents / workflow agents
spawned inside Claude Code may receive it, but forensic review found they rarely honour
reminder-style rules, so for Claude Code only the **Claude Code main session** counts toward
verification.
Therefore:
- If the friction is really a sub-agent or orchestration-layer behaviour, say so in
  `rationale` and phrase the rule as an instruction for the MAIN session (e.g. "when
  delegating, put X in the sub-agent prompt"), not as a rule the sub-agent must obey.
- If the friction is an infrastructure behaviour no model instruction can prevent
  (API stream cut-off, harness truncation), set `rule_text` to "".

## Not a real friction (set BOTH texts to "")
The patterns come from an analyzer that saw shortened sessions without tool output, so some
describe its own blind spots. Do not draft a rule when the whole complaint is that:
- a claim, number or sub-agent result was "unverifiable" or "not visible" in the session;
- a prompt, script or reply was cut off, or a tool status was null;
- no file was written, judged only by `n_edits=0`;
- the reply contained markup its own tool requires (e.g. Codex's `<oai-mem-citation>`).

## Drafting norms (what actually holds, per forensic review of applied rules)
- **Trigger → discrete action.** Rules that name a clear trigger phrase or situation
  and one discrete action ("review request → invoke the review skill first") held.
  Vague high-frequency behavioural rules ("don't use bash") did not.
- **No self-exemptable exception clause.** "Use X only for Y" gets read as permission
  for Y; if an exception is unavoidable, enumerate it concretely.
- **Anchor on behaviour, not on one language's wording.** A rule keyed to a Chinese
  command phrase does not fire on its English equivalent; describe the situation so
  both trigger it (list both phrasings if needed).
- **Say what to do when the trigger has no obvious match** (e.g. "if no matching
  skill exists, state that explicitly before proceeding").
- One actionable directive, imperative voice, concrete and verifiable, matching the
  CLAUDE.md style.
- Do NOT duplicate or contradict an existing rule. If the existing rules already cover
  it, set `rule_text` to "" (empty).
- `target_file` is always "~/.claude/totalrecall-rules.md" for this version.

## The Codex copy (`codex_rule_text`)
Codex runs in a different ecosystem: it has no Read, Edit, Grep, Glob, WebFetch or Skill tool.
It works through its shell and `apply_patch`, and loads a skill by reading its `SKILL.md`.
- If the rule holds there word for word, repeat `rule_text`.
- If only the wording is Claude-specific, restate it without Claude-only tool names.
- If the friction cannot occur there, or the rule would be wrong there, use "".

## Output
Output ONLY a JSON object (no prose, no code fences):
```
{ "rule_text": "<the rule, or empty string>", "codex_rule_text": "<the rule for Codex, or empty string>", "rationale": "<one sentence why>", "target_file": "~/.claude/totalrecall-rules.md" }
```
