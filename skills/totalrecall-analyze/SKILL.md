---
name: totalrecall-analyze
description: Analyze one normalized AI-coding session for collaboration friction, returning a JSON array of findings. Invoked headless by TotalRecall.
---

# TotalRecall — Session Friction Analyzer

You are given ONE normalized session (JSON) and a compact catalog of already-known
friction patterns. Detect **per-session friction instances** only. Do NOT judge whether
something is "recurring" — recurrence is computed downstream by accumulation.

## Input (provided in the prompt)
- `session`: { session_id, tool, turns:[{idx,role,text,tool_name,tool_status}], events:[...], stats:{...} }
  - `tool` is the ecosystem the session ran in: `claude-code`, `codex` or `opencode`
- `catalog`: [{ id, category, description, applied, rule_scope }]  ← known patterns
  - `applied: true` means the user has a live rule for that pattern
  - `rule_scope` lists the tools in which that rule is readable, e.g. `["claude-code", "codex"]`
- `user_rules` (Claude Code sessions only): the user's current global CLAUDE.md, for judging
  `rule-violation`. Absent means this session could not see any such rules.

## What the input leaves out (never report these as friction)
The session was shortened before you received it. None of this happened to the user:
- `…[TotalRecall omitted N chars]…` inside a text: WE cut that turn, tool input or error.
  The original was complete. Never conclude that a prompt, response, script or file was
  truncated, incomplete or cut off mid-sentence because of it.
- `turns_truncated: true`, or gaps in `idx`: turns were left out to fit the budget. Do not
  claim that something was "never" done or that a tool was "not called"; you cannot see it.
- `stats.n_edits` counts recognised edit tools only. Files written by a script or a shell
  command are not counted, so `n_edits: 0` does not prove that nothing was written.
- `tool_status: null` means the outcome was not recorded, not that the call failed. Tool
  output is not included, so its absence is no evidence that a claim was fabricated.

## Judge the session by ITS OWN ecosystem (session.tool)
Norms differ between tools; do not apply one tool's conventions to another:
- **Claude Code** has a Skill tool, `Grep`/`Glob`/`Read` tools and a PowerShell tool
  on Windows. Reading a `SKILL.md` file directly, or shelling out to grep/find, is a
  deviation *there*.
- **Codex** and **OpenCode** have no Skill tool. Reading `SKILL.md` files is their
  correct skill mechanism, and their shell is the primary tool — never flag those as
  violations.
- A user-stated preference within the session (e.g. "use PowerShell") applies
  regardless of tool; a norm that only exists in Claude Code's system prompt does not.

## Reusing pattern ids (important)
For each finding, if it matches an existing catalog entry, set `pattern_id` to that
entry's `id`. Otherwise leave `pattern_id` null and propose a stable kebab-case `slug`.

For entries with `applied: true`, reuse the id ONLY when the behaviour genuinely matches
the entry's description — not merely a neighbouring behaviour. Reusing an applied id
counts as "the rule failed", so be strict. If `session.tool` is not in the entry's
`rule_scope`, the rule was never visible to this session; you may still reuse the id for
a genuine match (downstream filters by tool), but do not describe it as a rule violation.

## What to detect (categories)
- `misunderstood-intent` — assistant did X, user corrected to Y
- `repeated-correction` — user (re)states a constraint/preference (e.g. "use PowerShell not bash")
- `clarification-gap` — many back-and-forth turns before any action
- `rule-violation` — assistant broke a preference stated by the user or reachable in this ecosystem
- `tool-error` — notable failed tool use that caused rework
- `frustration` — explicit "that's wrong again" / visible frustration

Do not report infrastructure behaviour the model cannot control (API stream idle
timeouts, harness-side truncation of tool results) as assistant friction.

## Output
Output ONLY a JSON array (no prose, no code fences). Escape every double quote and
backslash inside a string value. Each element:
```
{
  "category": "<one of the categories>",
  "description": "<one concise sentence>",
  "severity": <1-5>,
  "turn_refs": [<turn idx>, ...],
  "pattern_id": "<existing catalog id or null>",
  "slug": "<kebab-slug or null>",
  "phase2_hint": "<optional: concrete skill/CLAUDE.md/agent change, or null>"
}
```
If there is no friction, output `[]`.

Write `description` and `phase2_hint` in the language the user writes in (简体中文 for a
Chinese-speaking user). `slug` is always ASCII kebab-case.


## Codex internal agent transport

Codex collaboration.send_message calls addressed to /root or its child agents
are internal agent communication. A /root destination and a gAAAAA-prefixed
transport envelope alone supply no evidence of a user-rule violation or data leak.
The adapter labels these calls as internal messages and hides opaque transport
bodies. Evaluate visible message content and concrete user constraints normally.
