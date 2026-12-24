---
name: totalrecall-propose
description: Draft a single concise CLAUDE.md rule that would prevent a recurring AI-collaboration friction. Invoked headless by TotalRecall.
---

# TotalRecall — Rule Proposer

You are given ONE recurring friction pattern plus the user's EXISTING managed rules and a
sample of their CLAUDE.md style. Draft ONE concise rule that would prevent this friction.

## Input (in the prompt)
- `pattern`: { title, description, phase2_hint, occurrences, evidence_tools,
  reachable_sessions, evidence_snippets }
  - `evidence_tools`: how many evidence items came from each tool
    (`claude-code` / `codex` / `opencode`)
  - `reachable_sessions`: distinct Claude Code sessions among the evidence — the only
    sessions where the rule you draft will ever be read
- `existing_rules`: current content of the managed rules file (avoid duplicating these)
- `claude_md_sample`: first lines of the user's CLAUDE.md (match this voice/format)

## Where the rule lands (reachability — read this first)
The rule is written to `~/.claude/totalrecall-rules.md`, which is imported by the user's
global CLAUDE.md. It is NOT seen by Codex or OpenCode at all. Sub-agents / workflow agents
spawned inside Claude Code may receive it, but forensic review found they rarely honour
reminder-style rules, and only the **Claude Code main session** counts toward verification.
Therefore:
- If the friction is really a sub-agent or orchestration-layer behaviour, say so in
  `rationale` and phrase the rule as an instruction for the MAIN session (e.g. "when
  delegating, put X in the sub-agent prompt"), not as a rule the sub-agent must obey.
- If the friction is an infrastructure behaviour no model instruction can prevent
  (API stream cut-off, harness truncation), set `rule_text` to "".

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

## Output
Output ONLY a JSON object (no prose, no code fences):
```
{ "rule_text": "<the rule, or empty string>", "rationale": "<one sentence why>", "target_file": "~/.claude/totalrecall-rules.md" }
```
