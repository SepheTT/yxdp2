# 批量需求自动继承单份检查 — 实施报告

- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batchbrief`
- 分支：`fix/batch-brief-inherit`
- 基线：`30f53097b5eb90d3b5a984d235d1085697f7e053`（本轮现场 HEAD 与 origin/main 相同）
- 日期：2026-10-06
- 状态：READY。实现与离线验证完成，Claude 浏览器复验步骤见下文。

## 目标与根因

目标：选择已发布单份检查后，不粘贴它的专业需求也能创建固定批量流程；专业要求不能在批量中改写。汇总/展示请求逐项说明支持范围，不能实现或含义不确定时不阻断固定流程；明确新增专业判断时阻断并给出下一步。

原因链：批量输入把专业需求和汇总说明混在一个文本框 → `make_brief` 要求整个 `raw_text.strip()` 是 child `execution_prompt` 的子串 → 正常批量说明不是单份提示词的原文 → 被误报专业方法缺失，无法确认生成。原证明链还用批量输入作为 child prompt 的 quote，容易把汇总请求误当作已进入专业执行内容。

完成条件：原复现说明通过需求核对并产生可编译固定草稿；继承的单份原文、精确版本及 hash 可验证；未支持的汇总内容不伪装为执行内容；专业新增仍阻断；DOM、tsc、相关后端及独立库全量通过，测试库结束后 drop。

## 现场事实源与复用

本任务改平台创建入口，不创建、迁移或接线新 skill。已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 与能力来源索引；沿用用户指定方案，不增加 runtime、汇总算法、模型策略或发布通道。

- 能力目录：`runtime_capability_catalog_service.build_runtime_capability_catalog` → `general_authoring_session_service._brief_catalog`。仍检查当前账号可用的 `input.list<encounter>` 和 `start_input/iteration/skill/output` 节点。
- 已发布单份库存：`skill_brief.add_batch_inventory` → `encounter_skill_run_launch.eligible_child`。继续执行权限、精确版本、发布状态、runtime readiness 和无外部写能力检查。
- 专业要求：已发布版本的 `logic_notes`（actual prompt 的作者文本部分）；`general_task_service._build_system_prompt` 构造实际执行提示，保留其 `prompt_hash`，不向前端提供执行提示的附加运行提示。
- 固定主轨：`encounter_batch_workflow.fixed_batch_definition`；逐份调用原单份版本，使用现有 V2 编译与依赖冻结。
- 汇总边界：`batch_check_service.project_item/summary`，surface `encounter_batch_summary_v1`。每份计数、问题总数、执行状态、报告链接及现有核实状态均来自已保存结果；没有分类份数或优先复核名单算法。
- 资产核验范围：独立测试库的合成已发布单份及真实库存/编译代码。用户指定的 `2b37e769… / fe86e2d3…` 未查询生产数据库，留给 Claude 按下方步骤复验。

## 变更与判定边界

1. 编辑区选择单份后自动显示“单份检查的专业要求（来自已发布版本，只读）”，同时展示版本；切换单份更新只读要求，保留用户已写的汇总说明。
2. 原文本框改为“汇总/展示方面的要求（可选）”。支持留空创建、编辑后清空。批量入口不再要求用户写专业标准，也不插入单份创作范例。
3. 需求卡保存 host-owned `inherited_requirements`，并增加继承项；用户补充原文、最初输入及 code-point spans 继续保存。专业原文的证明绑定 child ID/version、content/prompt/definition hash；确认和应用仍重建当前目录、重新核对漂移。
4. 子句按标点、省略号、“最后汇总”等明确连接词拆分，逐项输出可解释状态：

| 请求 | 状态 | 当前行为 |
| --- | --- | --- |
| 原单份中的要求 | 已继承 / 已保留 | 绑定已发布单份原文与 hash |
| 每份问题数、问题总数、执行状态、逐份报告链接等完整匹配的固定字段请求 | 已支持 | 指向固定汇总字段，不写入单份提示词 |
| 分类/类别份数、优先复核名单、排序、图表等 | 平台暂不支持 | 明确说明当前不会加入草稿，仍可创建固定流程 |
| 无法明确对应现有字段的表述 | 需你确认 | 确认按钮旁说明只创建固定流程，该项不会加入草稿；也可改写后再核对 |
| 明确新增检查、改变专业标准/阈值/剂量、另作合理性判断等 | 需先处理（阻断） | 先修改单份、试跑、核对并发布，然后选择新版本；或删去这项新增要求 |

判定是保守的规则匹配，不是医学语义理解。完整匹配已有汇总字段优先，避免“增加未检查项计数”被误判为新增专业检查；剩余请求检查明确专业变更、汇总缺口，再归入需确认。无法识别的专业内容也不会进入提示词、输入映射或固定图定义，因此不会新增判断。

5. `coverage_for` 仅让专业继承项获得 published-child 的 executable target。汇总项分别报告 supported / unsupported / needs_confirmation，不借用单份 prompt 的原文覆盖证明。
6. 空汇总只对 batch 开放；非 batch 仍要求文本。缺单份、输入不匹配、专业新增等提示改成直接动作说明。

现有单份证据要求、结果校验、批量执行、发布门均复用；本次不改变其判断权限或算法。

## 已执行验证

- 前端 `SkillBrief.dom.test.tsx`：通过。覆盖专业要求只读、单份切换、汇总原文保留、未支持/不确定不阻断、专业新增阻断、空汇总创建及清空编辑、未保存修改禁止确认、原有非批量编辑/hash 确认。
- 前端 `AuthoringWorkflowFlagGate.dom.test.tsx`：6 项通过，保留 workflow flag/deep-link/恢复限制。
- 前端 `tsc --noEmit --incremental false`：退出 0，无诊断。
- 相关后端：63 项通过，0 失败。模块为 `test_authoring_batch_wiring`、`test_batch_brief_inherit`、`test_skill_brief`、`test_brief_route_catalog_view`、`test_batch_check_summary_pg`、`test_general_workflow_v2_encounter_batch`。
- PostgreSQL 集成测试同时验证原复现说明和空说明：真实 session 创建 → 确认 → 固定 candidate → coverage passed → V2 编译及冻结精确单份版本。生成模型入口 mock 断言未调用。另验证 prompt/content drift、身份/证明篡改、legacy 源不可选及权限撤销。
- 精确省略号原句回归：先取得失败回归（`exact-repro-red.log`），补齐连接句拆分，相关 63 项通过。
- 最终全量：**12,754 项，0 失败，114 跳过，541.496 秒，进程退出 0**。使用重新创建的独立库 `yxdp2_batchbrief_final_20261006_test`；测试期间 9 个生产/测试文件的 SHA-256 与冻结快照一致。
- `git diff --check`：通过。

最终日志：`.codex-out/dom-final.log`、`.codex-out/workflow-dom.log`、`.codex-out/tsc-final.log`、`.codex-out/related-acceptance2.log`、`.codex-out/full-acceptance.log`；源文件快照 hash：`.codex-out/final-source-hashes.json`。

日志、临时脚本、缓存、临时存储与源文件 hash 在 `.codex-out/`；没有导出仓库副本。使用现有主 checkout 的 Python 环境和通过临时 symlink 复用的 frontend node_modules，执行的是本 worktree 的代码；验证后删除本任务创建的 node_modules symlink，未修改共享依赖。

测试遵循仓库的 `tests.support.test_env`：不加载根目录或 backend `.env`，mock 模型、隔离 Redis、阻止非 loopback 网络并限定 `*_test` 数据库。`TMPDIR` 指向 `.codex-out/tmp`；为满足临时存储在此目录，测试进程显式设置 `ALLOW_UNSAFE_REPO_STORAGE=true`，不修改生产配置。

任务测试库（不含业务库）：`yxdp2_batchbrief_20261006_test`、`yxdp2_batchbrief_full_20261006_test`、`yxdp2_batchbrief_final_20261006_test`。全部已 drop，并在 `pg_database` 查询核验三个库均不存在；证据 `.codex-out/db-cleanup.json`。各轮数据库连接日志只包含该轮指定的独立库。

复现命令（仓库根目录；先创建指定独立库，结束后 drop）：

```sh
ALLOW_UNSAFE_REPO_STORAGE=true \
TMPDIR="$PWD/.codex-out/tmp" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_batchbrief_final_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/full-acceptance" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
PYTHONPATH="$PWD/backend/tests/support:$PWD/backend" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py'
```

## Claude 浏览器复验步骤（尚未执行）

前提：服务加载本分支前后端；使用原账号与原已发布单份资产。本轮没有重启服务，也没有创建、发布或修改真实 skill。

1. 新建会话打开 `/skill-studio/ai-create?kind=workflow`，选“一批住院”。未选单份时，整理按钮应不可用；不自动选择资产。
2. 选择“围手术期抗菌药物预防用药检查”，核对 `skill_id=2b37e769…` 与精确版本 `fe86e2d3…`，记录完整 ID。只读区应立即展示该已发布版本专业要求；能选择复制，不能修改。
3. 在“汇总/展示方面的要求”粘贴原复现说明：`对选中的多份住院病历逐份运行…最后汇总每份问题数、各类问题出现份数、哪些需药师优先复核`。点击“整理需求，先核对”。不再出现“真实执行内容未保留本次要求”。每份问题数应已支持；分类份数和优先复核名单应各自明确暂不支持；含省略号的首句允许标为需你确认。
4. 点击“确认这些要求并生成草稿”。应出现固定 workflow 草稿；专业继承项已保留，汇总缺口不伪装为 prompt retention。只生成草稿，不试跑、不发布，不调用真实生成模型。
5. 检查响应中的 `brief.inherited_requirements`、`route.batch_proof` 和 `coverage.items`：专业 quote 是单份原文；ID/version/hash 一致；definition 仍逐份调用原单份版本。unsupported / needs_confirmation 项没有 child executable targets。
6. 新会话再次选择同一版本，汇总框留空，应能整理、确认并生成固定草稿。编辑需求卡时清空已有汇总，保存后需重新确认。
7. 另一次编辑写 `新增肾功能检查并调整用药剂量阈值`。应解释先修改单份、试跑、核对、发布或删去新增要求；确认生成不可用。不要实际修改原单份资产。
8. 编辑为 `汇总科室负担`，应显示需你确认并说明只生成固定流程；编辑为 `增加未检查项计数`，应已支持，不能误报专业变更。
9. 若有另一可选已发布版本，可只切换选择验证只读要求更新、汇总文字保留；最后仍选回原版本，不修改或发布资产。

验收记录至少包含：完整所选单份 ID/version、需求卡状态、固定草稿响应与 coverage、只读/留空/专业新增三个 DOM 状态。不能用离线测试代替这次真实浏览器走查。

## 范围与交付

Now：自动继承、只读展示、汇总请求说明、原证明链兼容、上述回归与报告。

Later：如确需分类份数或药师优先复核名单，另行明确类别来源/复核标准与接受条件，再评估实际汇总能力。

Not needed：新增 runtime 或服务、真实生成模型调用、改专业单份内容、扩展批量汇总算法、修改全局模型/部署策略。

没有执行 commit、push、merge、部署或真实发布。浏览器复验由 Claude 按上方步骤执行。

READY
