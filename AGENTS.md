# AGENTS.md

This file is the single source of repository rules for every agent working here — Codex reads it directly, and Claude Code loads it through the `@AGENTS.md` import in `CLAUDE.md`. Change rules here only; do not copy them into `CLAUDE.md`.

## 二院分支规则（仅 `hospital/eryuan` 分支，优先阅读）

本分支是从主线拉出的二院长期分支，院内从这里部署。完整交接见 `docs/hospital/HANDOVER.md`。

1. 只从主线合入（`origin/main` → 本分支，至少每周一次），不把整条分支合回主线。
2. 通用修复先给主线提合并请求，进主线后再随合并回到本分支；本分支只放院内专用的东西。
3. 院内专用代码放新文件；共享文件只加最小接线（路由注册、建表、菜单配置、可选参数且默认不变）。前端院内接口放 `frontend/src/lib/hospital-api.ts`。
4. 主线运行核心（出处核对、台账、结果契约）行为不变；院内运行用 `options.hospital_live_view=true` 标记。
5. 密钥、固定令牌、院内地址不进仓库、不进浏览器代码；MiniMax-M2.7 永久禁用。
6. 下文主线规则中关于两台测试机、主会话与执行会话分工、合并 main 授权的条款针对主线团队，本分支以第 1–5 条和下文技术规则为准。

## Project Overview

General AI agent platform; healthcare is the application scenario, not the platform's identity. Users describe a job in plain language and the authoring assistant turns it into a **skill** (one job: requirements, judgement rules, output format) or a **workflow** (several steps or skills chained, including "run per record/row, then summarise"). At run time the model reads the skill and decides which generic platform tools to call (patient-record tools, knowledge retrieval, label/interaction data, tables, files, sandboxed code execution) and answers in the format the skill asks for. Business rules live in skill content, never in platform code. (Direction set 2026-10-16. New table skills compile to the `check_items/v1` ledger on the tool runtime; the checker is only an opt-in compatibility path.)

The platform itself only provides thin generic shells: citation checking, batch execution, coverage (nothing silently skipped), capacity (a large patient record is delivered as a directory and read on demand; other material still pages through continuation reads and end-of-loop compaction), tolerant output parsing, and traceability. Current direction and acceptance criteria: `tasks/skill-framework-v2/goal-2026-10-16.md`.

**Core invariant:** Every conclusion must be traceable to its source text or reference; no black-box conclusions. Target (Now, not yet uniform across runtimes): an item whose citation cannot be verified is downgraded to "待人工核对" instead of discarding the whole report. Citation checks are tiered (user, 2026-11-08; `docs/handoff/RULES.md` R34): fabrication-type failures are hard-blocked; unverifiable details are flagged, not downgraded.

**Priority docs:** `00_READ_FIRST_FOR_CODER_CLAUDE.md` — current developer guide (overrides older docs on conflict); `tasks/skill-framework-v2/goal-2026-10-16.md` — current direction.

## Decision and Execution Standard (Required)

All AI agents and developers working in this repository must follow these rules:

1. **Necessity first.** Freeze one concrete goal, its measurable completion condition, and the observed causal chain before designing or changing code.
2. **Do not overengineer.** Choose the smallest solution that closes the current verified problem. Future possibilities, genericity, architectural elegance, or technical novelty do not justify expanding scope.
3. **Separate problem layers.** Performance, correctness, evidence safety, model policy, infrastructure, and UI/product concerns are separate work unless evidence proves they must change together.
4. **Evidence before expansion.** Every added action must identify the observed failure it prevents, why it is required now, which acceptance metric it changes, and what happens if it is deferred. If these cannot be answered, do not do it.
5. **Require approval for material scope growth.** Before adding infrastructure/services, changing global model or deployment policy, generalizing one case into a platform protocol, crossing into another runtime/UI/Artifact/governance area, or starting large benchmarks/evaluation cycles, explain necessity and cost and obtain explicit user approval.
6. **Use `Now / Later / Not needed`.** Optional hardening and generalization stay out of the current implementation by default. Reviews validate the agreed scope; they do not authorize new scope.
7. **Stop when done.** Verify with the original reproduction and proportionate tests, report what remains optional, and stop once the completion condition is met. If three consecutive actions do not improve the target metric, stop and re-check the root cause.
8. **Review discipline.** A read-only review changes no code, database, running state, branch, or plan. Read the current git state, code, database, and runtime evidence yourself — do not defer to a plan, a Codex summary, or another agent's conclusion. When a review is scoped `closure-only`, re-check only the named findings; do not reopen the architecture. Reserve P0/P1 for issues that directly block the current goal, safety, data consistency, or release; P2 goes to follow-up unless you explain why it blocks. Never describe a planned test as one that already passed — unit tests, real runs, database checks, and browser verification prove different facts, so pick by risk. End with an explicit `APPROVE / CHANGES REQUIRED` or `READY / NOT READY`.
9. **MiniMax-M2.7 is permanently banned.** Never select, recommend, configure, route to, or silently retain it; MiniMax provider endpoints are banned too. The ban is enforced in code at three layers from a single source (`backend/app/core/forbidden_models.py`): config load, registry writes, and model resolution. If a plan, config, environment variable, or database row names it, report the conflict before acting and propose a non-M2.7 alternative — never switch silently, and never carry it forward. An explicit user ban or non-goal outranks any historical plan or default config.
10. **Git and dirty-worktree discipline.** Tracked and untracked user changes belong to the user unless proven part of the current task; never overwrite, revert, delete, or incidentally reformat unrelated work, and never use destructive git operations to clean the tree. Stage only files the current task explicitly covers. Review, implementation, commit, push, merge, and release are separate authorization stages — none of the later ones is implied by an earlier one. Standing exception: merging to main is pre-authorized under the conditions in `docs/handoff/RULES.md` R6; deploying to the middle machine still needs per-deploy user confirmation; the verification machine may be deployed once the exact-SHA pre-deploy full gate passes and a verified backup exists, reporting afterwards (R2). If concurrent external edits appear, re-read the affected files and re-judge rather than assuming the repository is unchanged.

### Skill Authoring

当任务涉及创建、改造、迁移、评估或接线 skill 时,在修改生产文件前必须先读
`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`,按其中流程查询实时平台能力与资产,
提交接线方案并等待用户确认。查不到的能力必须报告为缺口,不得猜测或自创平台机制。例外:用户已拍板口径和方向之下的纯技术接线,由主会话审核后代确认(`docs/handoff/RULES.md` R7);新口径、新方向、用户可见变化仍等用户。

## 协作规则（Claude Code 与 Codex 共用）

以下是用户对所有助手的长期要求。完整版（每条带用户原话、日期、来源，以及已作废的旧规则）在 `docs/handoff/RULES.md`，下面的编号与它对应。用户给出新要求或改口时，当场改那份文件和这里的摘要（走 PR）；新原话与旧规则冲突时以更新的为准，拿不准就问用户。

### 用户长期规则（摘要）

- **红线**：R1 禁用 MiniMax-M2.7（第 9 条）。R2 中间机部署前要用户对这一次确认，且排在验证机部署并验收完成、且本机与验证机浏览器走查问题修完之后（11-17、11-18）；验证机门禁通过（小改动用合并时受影响测试即可，见 R27）、备份完成即可部署，事后汇报；两机删除或覆盖已有数据仍先问；验证机与本机的安全/权限设置可按验收需要直接改（11-16）。R3 执行会话和评审模型（Codex 与 Google 的模型同等授权，11-20）可读配置和密钥，但不打印、不写入；汇报不出现患者身份。
- **R4 一口气做完（长期）**：已定目标内的诊断、开发、合并 main、派执行会话、本机测试、两机只读排查都直接做，权限关卡不问，额度不限；改目标/方向、换全局模型或部署策略、把单个案例做成平台机制，先说一句并等回复（等待时并行干别的）；工具层权限拒绝不绕过。
- **R6 合并 main 长期授权**：亲自读过报告和关键 diff、已合最新 origin/main、safe_merge 验收与相关单测通过，就用 `~/.yxdp2/ops/safe_merge.sh` 合并并告知；要登记主干已知失败才能过的先问。
- **R7 代确认**：测试资料是否与医院一致、已定口径下的纯技术接线，主会话审完代确认并在记录里标明；新方向、用户可见变化仍问；业务口径二选一等能给推荐项的，直接按推荐执行并事后说明（11-16）。R8 两机运维走固定脚本（前端包只用 `build_frontend.sh`；改入库规则后重做老文件；切换版本要在跑任务为 0）。
- **汇报**：R10 写清替用户做的决定、做了什么和怎么回退、额度用量、检查类任务的自动结论率；分批交付说清这批在总计划的位置和合并后用户多了少了什么；先用三句话回主线，不用测试编号。R11 承诺的下一步当条就启动，改顺序先说理由。R12 交接记录随状态即时更新，不另建看板或 `tasks/todo.md`。
- **R13 七问（第一要务）**：方向、合理正确、易用、能否更快、顺序、已有能力、需不需要业务判断；每个派活提示词和批量试跑前写出来，答不上来就不发。
- **R39 先走通主流程（11-17）**：技能初版只靠确定性保障（出处存在/送达/属本材料/字面逐字＋就地标注），模型自核类机制作精修不作门槛；机械缺陷先离线回放；技术毛病执行会话当轮修，封存盲评与每步评审只用于方向变化和最终验收；每技能初版约一天时间盒，不收敛就收窄范围；漏写/语义正确率报数不阻断。
- **R41 历史数据是验证工具不是兼容对象（11-24）**：历史数据正确且方便就直接拿来验证改动（更快、少花模型调用），用不上再新跑；历史数据有错或格式过时就跳过，不为迁就它做无谓改动，评审不以此阻断。仍在产生新数据的现行格式照常支持；历史数据打开不得报错，给一句降级说明即可。
- **R14** 同根因第二次出现或连续三次没改善就停下回到设计；新加规则/门禁前先问防什么风险、有没有更简单的办法；先看结论对不对再看格式。**R15** 先查已有能力（前后端都搜、点名文件），能用就不造新轮子。
- **R16** 单个技能的问题在技能内容里解决，不动平台；动平台必须对象无关，并用用药、医保/收费、检查检验三类对象检验；系统是通用智能体平台不是药学系统；模型答错只改输入表达和技能内容，不提换模型。**R17** 需要业务判断的机制只能由技能作者声明，技术和证据处理归平台。R18 检查类结果只列问题和需人工项，形态由技能定。R19 新旧同批清理。**R42** 方向不能穷举：平台改动抽与任务类型无关的核心＋薄适配，首批只接一类也不写死；通用性用冻结结果离线证明，不逐方向真跑调试（11-28）。
- **R20 界面**：商业产品标准，普通医务人员能用、无技术词、与现有页面同一套组件；先出可点原型；模型起草不了就给引导式填写；只做桌面宽度。
- **R21 别把想象当现实**：改造前亲自核对执行路径和读回链路；“没有/做不到/模型能力如何”这类断言宽搜并实测；记录里的“现状”只是线索，说之前先查库或代码；文档标成熟度。**R22** 院内三个硬约束：进院后程序不能改、只有一个大模型（qwen3.6-35b-a3b）、上下文 128K（11-12 院内确认，与向量、MinerU 同卡）；由此任何场景都不能要求升级程序才能做：创建与运行必须有覆盖任意描述的通用兜底，结构化类型只作增强（12-03）。
- **执行会话协作**：R23 主会话负责骨架、调度、审核、真实验证，开发/修复/实验/部署/补录等执行 12-15 起改回 `gpt-6.2-sol` high、纯机械活派 `gpt-5.6-luna`、Claude 只留主会话（GPT 额度恢复；12-06 至 12-14 曾派 Claude `opus` 5.5 medium 子会话，此前 11-30 晚起派 `gpt-6.2-sol` high，每轮一个新会话、带 `model_auto_compact_token_limit=150000`、`tool_output_token_limit=6000`；测试输出写文件只看摘要；浏览器走查仍用 Claude），设计评审讨论 11-20 起用 Gemini 4 Neon（`agy --mode plan` 只读，授权与纪律同 Codex；Neon 额度用尽或连续 5 次连不上才回到 `gpt-6.2-astra`（11-30）；Google 的模型只做评审，部署等具体活不交给它）；主会话直接派，不让用户转贴；做动作、下指令、定方案前先交评审模型商量并过七问，按已审具体方案执行，实质变化再审，小修不免审（11-14）。档位（11-29，12-12 改）：GPT 评审用 `gpt-6.3-astra`，默认 low、大方向评审 medium（取代 6.2 high/xhigh）；写代码交 opus medium 子会话；方案、消费方穷举与 closure 交 Neon，代码首轮评审交 astra（11-29 晚），每类全量测试只跑一次；astra 与 Neon 都不可用时，评审改派不带对话记忆的 Claude `fable` 5.2 子会话（默认 medium，较大改动首轮 high，只给 diff/任务/报告、只读、每轮一次，12-06）。R24 派活提示词带七问、可复用能力清单、密钥不打印、界面对照页、通用性自查，验收条件先查 main 基线再写，续派贴上一轮 verdict 原句。R25 执行会话运行中不改它的文件，派下一轮前确认上一轮已退出。
- **开发与验证**：R26 调试用小样逐步扩大，全量只在最后验收。R27 平时用 test-affected 静态选测加固定冒烟，共用核心/清单/配置退回全量；中间机部署构建前、医院出包前和每晚 02:30 在 main 上并行全量（验证机小改动免全量，含少量前端，改动先本机调完攒批再部署，12-03），显式隔离项仍执行并报告，不靠删测试提速。R28 讨论评审阶段不动生产代码。R29 工程纪律见完整版（排除自身干扰、查实际进程与版本、偶发失败转确定性测试、git 链失败即停、改共享契约列全消费方等）。
- **验收**：R30 能写出 → 能通用 → 稳定准确，缺一不可。R31 最终验收挑难例重跑，两次结论一致率 ≥80% 算稳定。R32 真实数据加冻结参照，与参照一致即正确。R33 精度大差不差，必报自动结论率，转人工不是方案。R34 引用核对分层。R40 核对规则准入（11-21）：只硬拦程序不靠理解中文、就能查实的事实违反（如编号不存在或没送达、错资料错版本），且只拦受影响的最小单元，其余照发，并就地标注或附原文；材料局部不可读或严重失真时照常用其余可核原文作答，并在答案中标明位置与补救办法，不据缺口推断“未记载”（11-29）；整题不发只用于毫无可发布依据；新增硬拦须有真实错例，并在冻结的真实输出上证明只挡坏、不伤好；“换个说法还能写错”记作已知限制，不阻断。R35 以普通用户身份在浏览器走完真实任务，排查交付按功能区的缺口清单。R36 流程跑通不等于内容完成。
- **运维**：R37 后台等待只按 PID 并设超时（`~/.yxdp2/bin/wait-pid.sh`）。R38 硬盘低于 15GB 主动清理（11-16 由 20 调为 15）（PG 数据目录与被库引用的不动），Docker 用清华镜像，运维脚本在 `~/.yxdp2/ops`。

### 沟通风格

1. 始终用中文交流。
2. 先用大白话说根因和最短解决方案，再列可选增强；不要先摆框架、术语或模板。
3. 直接指出不必要、绕远或扩大范围的方案。
4. 不用赞美、客套或冗长背景稀释结论；只保留会改变用户决策的信息。
5. 必须停下来提问时，说明缺哪个具体决策、为什么不能安全假设、不同选择会改变什么。

### 提示词与 Review 输出格式

用户要“给我提示词”或要 Review 结果时：

1. 整份交付必须能一次复制粘贴，优先用一个完整的外层代码块。
2. **外层代码块内不嵌套代码块**；里面的命令和代码一律写成缩进纯文本行。
3. 不要把交付拆散到解释、多个代码块或多条消息里。
4. 必须带真实锚点（工作区路径、分支、计划文件、diff/commit），并写明范围、非目标、验证方式和最终 verdict 格式。
5. 已有指定 finding 时，提示词要求 closure-only，不重开全架构评审。

### 中间机与验证机

两台都是测试机，验证机与中间机同一标准（地址、端口、发布脚本和回退命令见交接记录里的 `reference_middle_machine_release.md`、`reference_verification_machine.md`）。

- 不必每次问、事后在汇报里说明做了什么和怎么回退：`ssh`/`scp` 登录、只读查库/看日志、容器内只读脚本、接口原题重问、只读排查。
- **中间机：每次部署前必须先得到用户对这一次部署的确认**（用户 2026-11-10：“部署中间机前与我确认”）；会改变已有数据的修复或重建随部署一起问。
- **验证机：精确提交全量门禁通过、部署前备份完成并核验、活跃任务为 0，即可直接部署，事后汇报**（用户 2026-11-15：“验证机放开”）；部署手册外会改变已有数据的操作仍先问。
- 两台机器上删除或覆盖已有数据都先问。
- 新功能先在本机验证通过再上机；部署前先备份。

### 用户问“做过什么、没做什么、定了没做、试过什么”时去哪查

不用等用户说“接手”，日常对话也照此办：

1. 现状、进行中、待问、**已定未做**、暂缓：Claude 交接记录 `~/.claude/projects/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/memory/MEMORY.md` 和它链接的条目文件。
2. 历史、关键决定的来龙去脉、试过不行的路：`docs/handoff/HISTORY.md`；实验数字看条目里链接的报告。
3. 用户原话、当时怎么问怎么答、记录里没写的细节：先运行 `python3 -I ~/.yxdp2/handoff/bin/build_digest.py`（增量，十几秒），再 `grep -rn 关键词 ~/.yxdp2/handoff/digest/`。这是 Claude 与 Codex 全部本项目对话的精简存档（用户原话、压缩摘要、选择题回答、每轮结论；对话原文 30 天后会被删，存档不删），可能含病历内容，只在本机看。
4. 说出口前对照 git、PR、报告、数据库核实；记录和现场不一致，以现场为准并当场改记录。

Codex 自带记忆（`~/.codex/memories`）里本项目内容截至 2026-10，只含 Codex 自己做过的活；与上面这些冲突时以上面为准。

### 接手（Claude Code ⇄ Codex）

用户说“接手”时，按 work-continuity 技能（`~/.agents/skills/work-continuity/`）做：找到对方的记录 → 对照现场核实 → 在原授权范围内继续。记录只是线索，动手前对照 git、代码、数据库和正在跑的任务核实。本项目的记录位置：

- Claude 交接记录（进度、优先级、用户原话决定、授权）：`~/.claude/projects/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/memory/MEMORY.md`。先读“进行中/待问”，再按链接读条目。用户长期规则已于 2026-11-11 全部移入 `docs/handoff/RULES.md`，记忆里不再存规则。
- Claude 对话原文：上述 memory 目录的上一级 `*.jsonl`，按修改时间取最近的，从末尾往前读。
- Codex 对话原文：`~/.codex/sessions/<年>/<月>/<日>/rollout-*.jsonl`。
- 历史与关键决定（阶段、方向为什么变、已退役的东西、试过不行的路）：`docs/handoff/HISTORY.md`。
- 教训：`tasks/lessons.md` 是犯错记录（其中仍有效的规则已提炼进 RULES.md R29 等）；用户纠正之后，把规律补进去，形成长期规则的同时改 RULES.md。
- 已停用、只作历史（不是当前进度，也不要再维护）：`tasks/roadmap-2026-10.md`（11-02 后不更新）、`tasks/codex-master-board/`（11-04 核对快照，未纳入 git）。
- Claude 账号里文档的本地副本：`~/Documents/yxdp2-claude-docs-backup/`（四份技术交底书 Word+纯文本、设计页 HTML）。
- Codex 当主力时的分工（用户 2026-11-11 同意）：主会话用 `gpt-6.2-astra`（xhigh），负责设计、调度和审核；写代码、修复、实验、部署另派 `gpt-6.2-sol`（xhigh）会话执行，主会话审核结果并做真实验证。
- Codex 当主力后，进度、待问、用户原话决定继续记在上面那份 `MEMORY.md` 和它链接的条目文件里，状态一变当场改（R12），不另建记录；这样谁当主力都只有一份现状。Codex 主会话没有 Claude 那层自动权限拦截，部署中间机、改或删两机数据前必须自己停下来问用户；验证机部署按 R2 的门禁与备份条件执行（R2）。

## Commands

### 测试提速（已落地，2026-11-10）

```bash
scripts/dev/test-affected.sh [基准分支]   # 平时：传递依赖选测 + 固定冒烟；默认 origin/main
scripts/dev/test-full.sh [--workers N]   # main 每晚 02:30、两机部署构建前；默认 4 组
```

平时只跑受影响测试；共用核心、清单、配置或无法可靠分析的改动自动退回全量。
前端改动跑相关离线测试脚本与 tsc。部署前必须对拟部署的 main 精确提交跑全量，
不能拿选测、`--backend-only`、dry-run、旧提交或跳过的夜跑代替。显式隔离项仍单独执行、
逐项报告；新增或变型失败阻断。测试不删，原有专门验收/E2E 门禁保持。
仓库隔离清单与选测边界：`scripts/dev/test_quarantine.json`、`scripts/dev/test_policy.json`；
结果默认在 `~/.yxdp2/logs/tests/`，操作与验证证据见 `tasks/test-speedup/REPORT.md`。

### Local Dev Full Stack (canonical first)
When the user asks to start/restart all local services, use these scripts first. Do not hand-start backend/frontend/workers/databases unless these scripts fail and you are diagnosing the failure.

```bash
# Read-only diagnosis: no start/stop/delete/reset/prune.
scripts/dev/doctor-local-stack.sh

# Start the full local dev stack on the canonical ports:
# - native PostgreSQL 16 on 127.0.0.1:5432
# - native Redis on 127.0.0.1:6379
# - native Qdrant on 127.0.0.1:6333
# - OCR adapter on 127.0.0.1:8090
# - backend API on 127.0.0.1:8000
# - all backend workers/scheduler
# - frontend on http://127.0.0.1:3000
scripts/dev/start-local-stack.sh

# Status and health after startup.
scripts/dev/status-local-stack.sh

# Stop app processes only; keep local databases running.
scripts/dev/stop-local-stack.sh

# Stop app processes plus the managed native PostgreSQL/Redis/Qdrant processes.
# This never deletes/reset/prunes Colima or its disk.
scripts/dev/stop-local-stack.sh --infra
```

Local stack rules:
- This is a **native local dev** startup path, not Docker/compose for app or DB services.
- Colima is guarded as external data: expected `~/.colima -> /Volumes/KIOXIA1T/colima`.
- Never delete, reset, prune, recreate, or `rm -rf` Colima, Lima disks, Docker data, or `/Volumes/KIOXIA1T/colima`.
- Startup refuses to continue if the local DB does not contain sentinel skill `platform_default_agent_chat` (the platform's built-in default assistant, never retired with business skills), to avoid silently mounting/starting the wrong database.
- Process logs and pid files live under `storage/dev-processes/`.
- KB repair has one automatic owner: backend startup. Restarting only `kb-worker` does not run repair; on a long-running backend use the admin `POST /api/v1/kb/repair` endpoint for an explicit repair pass.

### Backend

测试从**仓库根**运行，用 venv 解释器（`backend/.venv/bin/python` 已把 `backend/` 放进 `sys.path`，无需 activate，也无需 `PYTHONPATH`）：

```bash
# Run all tests
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v

# Run single test
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_phase1_workflow -v
```

模块路径 `backend.tests.*` 与 `-s backend/tests` **只在仓库根成立**：`cd backend` 后 `backend` 这个包名就不存在了（改用 `tests.*`）。用系统 `python3` 而非 venv 解释器则会 `ModuleNotFoundError: No module named 'app'`。

其余命令在 `backend/` 内运行：

```bash
cd backend && source .venv/bin/activate

# Run dev server
uvicorn app.main:app --reload

# Start async job workers (Redis required)
arq app.worker.WorkerSettings         # review worker + KB compatibility fallback
arq app.kb_worker.KBWorkerSettings    # dedicated KB ingest worker (recommended)

# Install backend deps
pip install .
```

### Frontend
```bash
cd frontend
npm install
npm run dev          # Dev server on http://127.0.0.1:3000
npm run build        # Production build (output to .next-build)
npm run dev:clean    # Equivalent to dev (both clean .next first)
```

Note: Frontend uses custom `NEXT_DIST_DIR` — dev builds go to `.next-dev`, production builds to `.next-build`.

### Infrastructure
```bash
docker-compose up -d   # PostgreSQL 16, Redis 7, Qdrant v1.11
```

## Architecture

### Stack
- **Backend:** FastAPI + SQLAlchemy Core + psycopg (Python >=3.9)
- **Frontend:** Next.js 14.2 (App Router) + TypeScript + React 18
- **Databases:** PostgreSQL 16 (via psycopg), Qdrant (vectors), Redis (job queue via arq)
- **LLM:** OpenAI-compatible API with mock mode (`LLM_MOCK_MODE=true`). Uses `instructor` + Pydantic for structured output.

### Runtimes (what executes what)

- **Default assistant chat:** `backend/app/api/v1/chat.py` + Node runtime in `agent-runtime/` — the only ordinary-chat runtime (`AGENT_RUNTIME_ENABLED`); when off or not ready, chat fails closed; source Q&A in `services/source_qa_service.py`.
- **Skills (model calls tools):** `services/deep_agent_tool_runtime_service.py` (`tool_runtime_v1`); generic tools in `services/tool_runtime/` (knowledge search/section read, patient-record tools, files, table rows, sandboxed code execution).
- **Record skills' prepared material and per-item ledger:** `services/material_blocks/` (record per-object / packet checks use the `check_items/v1` ledger).
- **Workflows:** `services/general_workflow_v2_*` (per-item, batch, summary); table batch entry `services/user_table_review.py`; record batch `services/batch_check_service.py`.
- **Checker (table cell-by-cell, compatibility only):** `services/check_runner/` — runs only for a version carrying the `check_runner` marker; new authoring adds it only with `CHECK_RUNNER_AUTHORING=1` (default off, see `check_runner/contract.py`). New table skills run on the tool runtime with the `check_items/v1` ledger. No new checker features; retiring its code is not done yet.
- **Patient-record centre:** `services/patient_record_*` (PDF/HIS import, document structuring, fact extraction, record tools, record report).
- **Knowledge ingest and retrieval:** `services/canonical_ingest_service.py` + `backend/app/retrieval/`.
- **Authoring and release:** `services/authoring_form_*`, `services/general_authoring_*`; publishing in `services/skill_service.py`; cross-environment content release in `services/content_release_service.py` / `content_deployment_service.py`.
- **Model routing:** `services/llm_registry_service.py`; banned-model gate `core/forbidden_models.py`.
- **Retired 2026-10-16:** the LangGraph review pipeline, `medical_strict`, the old chart-QC chain, PPI-specific flows, the clinical-bundle trial sandbox, old editors and seeded sample skills. `backend/app/graph/` keeps only a few parts still referenced by current code — do not build on them.

### Retrieval Stack (`backend/app/retrieval/`)

Hybrid search: BM25 (PostgreSQL FTS) + Qdrant vector search → RRF merge (0.55 lexical + 0.35 semantic + 0.10 rrf; `hybrid_search.py`, `pg_qdrant_stack.py`) → optional BGE reranker.

### LLM Integration (`backend/app/llm/`)

```python
llm_client.call_structured(
    task_name="extract_patient_facts",
    context={...},
    output_model=PatientFactsSchema
)
```

- Prompts stored as `.md` files in `llm/prompts/` (system → tasks → templates)
- Mock mode returns deterministic responses for offline dev
- `LLM_REASONING_SPLIT=true` strips `<think>` blocks from model output (for reasoning models like qwen3)

### Database (`backend/app/core/database.py`)

PostgreSQL only (via `psycopg` with `dict_row`). Table definitions in `database_pg.py` (SQLAlchemy Core). `init_db()` calls `init_pg_tables()` to create all tables. Helper functions `fetch_all/fetch_one/execute` use `%s` placeholders (psycopg style). Retrieval FTS uses `retrieval_chunks` table with tsvector in `pg_fts.py`.

### Frontend Routes (`frontend/src/app/`)

- `(admin)/skill-studio` — authoring (form + workflow cards, trial, publish); `(admin)/library`, `kb` — knowledge; `(admin)/skill-assets` — cross-environment content release; admin/config pages
- `(reviewer)/chat` — assistant chat; `(reviewer)/patient-records` — record centre and record batch; `(reviewer)/scheduled-tasks`
- `skills/[skillId]` — skill detail (versions, rollback, "对话自动选用") and run page; `my-skills`; `skill-runs` — run records
- API client in `frontend/src/lib/api.ts` — all backend calls + TypeScript types

## Environment Variables

Config loaded from `.env` at repo root or `backend/.env` (existing env vars take precedence). Key vars:

```
LLM_MOCK_MODE=true          # false to use real LLM
MODEL_REGISTRY_ENABLED=false # false | shadow | true
SETTINGS_ENCRYPTION_KEY=     # required outside mock; 32-byte base64
LLM_API_BASE / OPENAI_BASE_URL
LLM_API_KEY / OPENAI_API_KEY
LLM_MODEL_NAME=qwen3-32b
LLM_REASONING_SPLIT=true    # strip <think> blocks
RETRIEVAL_STACK=pg_qdrant   # PostgreSQL is the only backend
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review
QDRANT_URL=http://127.0.0.1:6333
EMBEDDING_MODEL_NAME=qwen3-embedding
RERANKER_ENABLED=true
MINERU_ENABLED=false         # MinerU PDF parser (alternative to pymupdf)
REDIS_URL=redis://127.0.0.1:6379
```

## Conventions

- **Evidence enforcement is runtime-specific:** tool-runtime text citations (`tool_runtime/kb_citation_audit.py`), structured result contracts (`tool_runtime/evidence_contract.py`), Evidence Tokens (`tool_runtime/evidence_tokens.py`), record reports (`services/patient_record_result_contract.py`) and checker cells (`services/check_runner/cells.py`, `report.py`) have separate validators. When changing a skill, identify and verify the selected runtime's actual evidence mechanism and failure semantics.
- **Audit metadata is runtime- and lifecycle-specific:** verify the selected runtime's persisted run/audit fields, and separately verify skill-version/package provenance and publish-gate requirements; do not assume one universal four-field run contract.
- **Commit messages:** conventional format `feat:`, `fix:`, `chore:`
- **Results show what matters (current for check-type contracts — `check_items/v1`, checker, record and table reports; see `result_display.is_check_contract`):** list issues and needs-manual items (problem, reason, source, suggestion); normal items are only counted; anything not checked is stated. Execution still records full coverage internally.
- **Retire with the new:** a change that supersedes old UI, APIs, data or artifacts removes them in the same batch (or records why and when); never keep an old capability alive just to serve old artifacts. Before removing something "superseded by X", confirm X covers every entry point that used it (table / record / document / batch).
