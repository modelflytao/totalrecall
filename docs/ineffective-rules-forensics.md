# "修复无效"规则取证分析——为什么提醒式规则压不住

_2026-07-06 · 基于 1549 个已分析会话 / 148 个模式的运行数据 · 43 条 post-apply 复发证据逐条开箱验证_

## 背景

　　截至 2026-07-05，TotalRecall 共应用 7 条 CLAUDE.md 规则（Phase 2），闭环验证判定其中 6 条为 ⚠️修复无效：长报告截断续读提示、不要寒暄、评审先调 review skill、绝不直读 skill 文件、Windows 用 PowerShell、子代理交付列文件清单。本文对这 6 条规则的全部 43 条 post-apply 复发证据做了逐会话取证（打开原始 transcript 核对行为是否真实发生、规则是否在该上下文中、行为主体是主会话还是子代理），并对 TotalRecall 自身的归因与闭环判定源码做了机制审计。

## 方法

- 从 `~/.totalrecall/patterns/*.json` 提取 6 条规则 applied_at 之后的全部复发证据（会话 ID、来源工具、时间戳、turn 引用），定位 26 个原始 transcript（`~/.claude/projects`、`~/.codex/sessions`）。
- 每条规则一个取证代理，逐会话验证三件事：规则是否可达、违规是否真实、主体是主链还是子代理；每份取证结论再过一道立场反转的对抗复核（尽力推翻）。另派一个机制审计代理通读 merger / strength / catalog / applier / render 及分析器 SKILL 提示词。
- 共 13 个代理、约 180 万 token。对抗复核实际推翻了第一轮的多个判定（详见文末"方法论旁证"），最终结论以复核修正后为准。
- 判定分类：**A 规则不可达**（该上下文根本没有规则）/ **B 规则在场仍违规**（真实的提醒失效）/ **C 误归因**（行为未发生或与规则语义无关）。

## 总判定

　　**"6/7 修复无效"这一结论大部分失真。** 43 条复发证据的真实构成：约 12–14 条纯误归因（C），约 14 条发生在规则到不了的上下文（A：Codex 会话、子代理、会话早于 applied_at），只有约 15 条是规则在场仍违规的真实复发（B）——其中 13 条集中在 bash-not-powershell 一条规则上。六条规则里只有一条是真的"提醒压不住"，其余五条要么在正常起效，要么从未获得公平的验证机会。

## 逐条判定

| 规则 | 复发证据 | A 不可达 | B 真复发 | C 误归因 | 定性 |
|------|---------|---------|---------|---------|------|
| 长报告截断须加续读提示 | 6 | 0 | 0 | 6 | 判定完全失真 |
| 不要寒暄/只输出结果 | 4 | 0 | 3–4（几乎全在子代理层） | 0–1 | 投放缺口，非规则文本无效 |
| 评审先调 review skill | 3 | 0 | 1 | 2 | 规则实际在起效 |
| 绝不直读 skill 文件 | 14 | 11（Codex） | 0 | 3 | 判定完全失真 |
| Windows 用 PowerShell | 15 | 1 | 13 | 1 | 唯一真正压不住的规则 |
| 子代理交付列文件清单 | 1 | 0 | 0 | 1 | 应为待验证/已解决 |

### 1. response-truncation（长报告截断续读提示）——0 真复发

　　6 条证据无一是"模型接近输出上限静默截断"：1 条是规则应用会话自身的 pattern 名自指命中；2 条是 API Stream idle timeout（带显式报错，用户输"继续"恢复）；3 条是 harness 机械截断（task-notification 预览截断、子代理 StructuredOutput 载荷上限重试）。这类摩擦本质是基础设施行为，不是模型可控行为，提醒式规则无从拦截——该规则从未获得被证伪的机会。

### 2. ignored-no-preamble（不要寒暄）——真实复发，但几乎全在编排层

　　3–4 条为真实违规，但违规主体几乎全是 workflow 编排的子代理：在 "return ONLY this (no preamble)"、"Structured output only."、"只输出该章节的 markdown 正文……不要寒暄" 等编排契约下，子代理交付仍以 "Here is the deliverable" / "The advisor is rate-limited, so I will proceed… Here is the section." 等前导句开头。仅 1 条是主会话违规（7f8c3329：规则确证在场，指令下达 17 秒后仍以"收到——"开场，最终交付丢弃了要求的 JSON 格式）。规则措辞锚定中文口令"不要寒暄"，对英文等价契约触发弱；且用户级 CLAUDE.md 管不到编排层子代理。

### 3. code-review-skill-not-invoked（评审先调 skill）——规则在起效

　　2 条误报：评审请求后的首个动作就是调用 review skill，transcript 留有原话 "This is a review task ('评审'). Per my workflow I invoke the review skill before reading code or analyzing." 与 "我先按规则调用 review 相关 skill，再开始审查。"——被检测器标记的是 skill 派出的审查子代理正常读码。1 条真违规（accbfbe5）：非代码的管理文档评审，可选 review skill 全为代码/PR 向，模型判"无匹配 skill"后直接跳过——规则未规定无匹配 skill 时怎么办；同日复跑会话对同一请求立即调用了 AI-Driven-Decision skill，说明属单次失误而非结构性失效。

### 4. skill-files-read（绝不直读 skill 文件）——0 条规则在场下的真实违规

　　11 条来自 Codex：规则结构性不可达（Codex 不读 `~/.claude/CLAUDE.md`），且 Codex 没有 Skill 工具，其官方技能机制就是读 SKILL.md 文件——"违规行为"在该生态里是唯一正确的加载方式。其中 6 条还是同一次 deep-research 调用（父会话 + 5 个并行子研究员）被重复计数。3 条 Claude Code 会话均为合理读取：技能开发任务中 SKILL.md 是被评审/编辑的对象，或 lark-drive 技能文本自身强制要求 "CRITICAL — 开始前 MUST 先用 Read 工具读取 ../lark-shared/SKILL.md"（技能间指令冲突，非绕过加载机制）。检测器按 "Read + SKILL.md 路径" 字面匹配，不区分生态与意图。

### 5. bash-not-powershell（Windows 用 PowerShell）——唯一大面积真实复发

　　15 条中 13 条为 B 类真实复发，败因分四类：

1. **子代理不受约束**（约 1/3）：主会话全程 PowerShell + 内置 Grep 完全合规（如 408cb114 主链 139 次 PS、0 次 Bash），违规全部发生在 Explore/general-purpose/蓝军子代理内部（find、awk、ls、curl、python -c via Bash）。
2. **POSIX 惯用法先验 + 例外口子**：主链残余违规集中在规则未点名的惯用法——heredoc（`cat >> <<EOF`）、`sed -i`、`|head`/`|tail` 管道、`grep -n`、`git commit -F -`、node/python 一行式——模型将其归入"Bash 仅用于显式 POSIX 脚本"的例外自我豁免。
3. **长上下文衰减 + 会话内自我模仿**：违规密集于深轮次（1da3f599 事件 966–1083、经两次 compaction），最硬证据是 5c98117b——规则文本在压缩后被字面重注入，其后仍连用 grep/find；会话早期一旦 bash 化，后续一路沿用。
4. **外部文档诱导**：照抄 skill 安装文档里的 bash 示例命令。

　　同时要注意规则**部分生效**的证据：这些会话 PowerShell 用量普遍远超 Bash（290:91、139:0），说明规则对"文件搜索"主场景有效，输在高频长尾。另 2 条非 B：1 条 Codex 误判（52 条 shell 全为 rtk powershell/rg，零 bash，命中的是读出的 TotalRecall 模式文本里的 "used bash and grep" 字样）；1 条会话早于 applied_at 启动，且违规发生在无规则注入的 Explore 子代理。

### 6. agent-incomplete-delegation（子代理列文件清单）——唯一证据是误报

　　该会话 7 次子代理委派全部是检索-综述类（prompt 要求"只返回综述本身"），无一委派创建文件；4 份综述全数返回，12 次 Write 全由主会话执行且无缺件。分析器把"并行调研委派"误配进"4 个视图文件只建 1 个"的旧模式。此条实际应为待验证乃至已解决。

## 三层根因

### 第一层：闭环判定机制把噪声放大成"无效"（TotalRecall 自身缺陷）

机制审计在源码中确认了一条对误报零容错的判定链：

- **一次复发定终身**（`merger.py:57-59`、`strength.py:23-27`）：判"已解决"需 14 天零复发，判"无效"只需 1 条证据；状态永久粘滞，规则后来真的生效了也永远显示无效。
- **投放与验证范围错配**（`applier.py:48-64`）：规则只写入 `~/.claude/totalrecall-rules.md`（仅 Claude Code 主会话可达），但复发统计完全忽略 `evidence.tool`——Codex/OpenCode 会话的"复发"照样计入。多源开启后提醒式规则结构上必输。
- **目录钉入 + 模糊归并**（`catalog.py:12-19`、`merger.py:15,27-39`）：已应用模式无条件钉入分析器目录且要求匹配即复用 pattern_id，叠加 description 相似度 ≥0.82 的归并，可用性偏差把边缘行为吸进已应用模式——每次归并即触发 ineffective。
- **分析器无生态约束**（`skills/totalrecall-analyze/SKILL.md`）：payload 含 tool 字段但提示词从未提及，示例还预置 Claude-Code 规范，于是 Codex 读 SKILL.md 被套上 Claude-Code 的规矩判违规。
- **时间戳粗化 + 缺失回落**（`orchestrator.py:110`、`merger.py:9-13,57`）：`evidence.ts` 取会话结束时刻而非摩擦发生时刻，横跨 apply 时点或 resume 的会话把旧摩擦标成"修复后复发"；ts 缺失时回落到分析时刻，而分析永远晚于 apply。
- **呈现不可核查**（`render.py:57-71`）："⚠️修复无效"桶只列标题和规则文本，不展示复发次数、来源工具、证据会话，误判不可见、不可翻案。

### 第二层：真实行为大量发生在规则到不了的地方（投放缺口）

　　Codex 与 OpenCode 从不读 `~/.claude/CLAUDE.md`。Claude Code 的子代理（Explore、workflow 编排的 sub-researcher、蓝军代理等）上下文中，提醒式规则约束力近零——bash 违规约三分之一、no-preamble 违规几乎全部出自子代理，而同会话主链是合规的。用户级 CLAUDE.md 是主会话的杠杆，穿透不到编排层。此外，response-truncation 类"摩擦"根本是基础设施行为（API 断流、harness 截断），任何面向模型的文字规则都无从拦截。

### 第三层：规则在场、行为真实时，提醒式文本的结构性弱点（真 B 类的行为学）

- **无触发时机、无强制力**：规则在会话开头读一次，违规发生在"即将发起某次工具调用"的瞬间，中间没有任何钩子。对照很说明问题：**触发词清晰、动作离散**的规则（评审→先调 skill）被证实多次起效；输掉的是**高频、每次工具调用都要对抗预训练习惯**的泛行为规则（别用 bash）。
- **例外口子必被钻**："仅用于显式 POSIX 脚本"→ heredoc、管道、一行式被自我豁免。
- **深上下文衰减 + 自我模仿**：会话越深违规越密，compaction 后规则字面重注入也拉不回已成型的会话风格。
- **措辞锚定过窄**："不要寒暄"锚定中文口令，对 "return ONLY"、"Structured output only." 等英文等价契约不触发。

## 修复建议（按杠杆排序）

1. **verifier 按 `evidence.tool` 过滤**：规则投放到哪里就只用哪里的会话验证——单点改动即可消除最大失真源。
2. **废除一次定终身**：观察窗口内 ≥2 次独立、可达的复发才判 ineffective；去掉状态粘滞，允许后续零复发期把状态翻回。
3. **`evidence.ts` 取摩擦所在 turn 的时刻**；ts 缺失时不参与复发判定，而非回落分析时刻。
4. **分析器提示词加生态与可达性约束**：告知会话来源工具；catalog 条目携带 applied 状态与 tool-scope，并指示"仅在规则可达的上下文中计复发"。
5. **render 给"⚠️修复无效"附证据**（post-apply 复发次数 / 来源工具 / 会话 ID），让误判可被肉眼推翻。
6. **bash 类习惯性摩擦换武器**：文字提醒已被实证压不住，应上 PreToolUse hook 硬拦截（Bash 命令含 grep/find/cat 时拦下或改写）——与 insights 报告 Phase 2 候选建议方向一致。
7. **子代理纪律走编排层**：关键规则写进子代理 prompt 模板/编排脚本，而非指望用户级 CLAUDE.md 穿透。
8. **规则起草规范**：优先"触发词→离散动作"形态；措辞锚定行为特征而非单一语言口令；不留可自我豁免的例外口子。

## 方法论旁证

　　本次取证第一轮探针犯了与 TotalRecall 检测器同款的错误：只搜主 transcript 就宣布"该时刻无事件/全会话无此指令"，被立场反转的对抗复核下钻 `subagents/workflows/` 子代理 transcript 后当场推翻（no-preamble 从"2 真 2 误报"翻成"至少 3 真"；bash 规则 4 个"主链零 Bash"的会话全部在子代理里找到真实违规）。检测器与取证代理输在同一处：**证据在子代理层，眼睛只盯着主链。** 这也反向印证了"子代理是当前观测与治理的共同盲区"这一结论。

## 附录：数据基线

- 规则 applied_at：skill-files / bash-powershell / fixture-writeback / delegation-list 为 2026-06-19T00:20Z；truncation / review-skill / no-preamble 为 2026-06-24T01:19Z。
- 复发证据分布：truncation 6（codex 1 + claude-code 5）、no-preamble 4（全 claude-code）、review-skill 3（全 claude-code）、skill-files 14（codex 10 + claude-code 4）、bash-powershell 15（codex 1 + claude-code 14）、delegation 1（claude-code）。
- 涉及 transcript 26 个（`~/.claude/projects` 19 个、`~/.codex/sessions` 7 个），单文件最大 13.8 MB。
- 附带发现：当前版本 Claude Code transcript 不落盘 claudeMd 注入，"规则是否在场"无法从 transcript 直接检出，只能靠行为原话（如 "Per my workflow…"）、attachment 或旁证推定——这也限制了任何基于 transcript 的规则可达性验证。
