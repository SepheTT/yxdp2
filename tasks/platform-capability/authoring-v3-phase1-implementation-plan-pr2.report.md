# 第 1 期 PR2：用户原文编译（含修订 1）

状态：READY（本 PR2 冻结分支的实施与离线验收；不是部署或与新增 main PR 组合的验收）。

## 冻结目标与代码基线

仅实现保存的七栏原文 → 服务器确定性拼装 → 现有正式 session/candidate/apply → 唯一未发布版本，按用户显式选择「一份材料 / 表格逐行或分组 / 一次住院病历」复用已有合同。

完成条件：原文、预览、包正文和实际提示词前缀逐字相同；三种选择 generate→apply；表格声明与自动批量意图正确；修改失效；同 revision 竞争、PG commit 后响应失败、Redis TTL 恢复均不重复建能力/版本；要求的离线脚本通过，平台验收零跳过。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3`。分支：`feat/authoring-v3-phase1-pr2`。开始时 HEAD 与 origin/main 均为 `9277c15385a68c8a010e8d464e6c4ff2367dd116`。

执行期间共享 origin/main 更新为 `a00ee7b9dfeaddd5a2a69f09f8d30b296bae049c`（#811 内容发布、#812 工作流卡片、#813 批注依赖）；本工作树 HEAD 未变化。本报告验证冻结分支，不声称已验证与这些新增 PR 的合并组合；未 rebase、commit、push 或操作 index。`offline_manifest.json` 仅在本分支文件末尾追加新组，后续同步 main 时须保留双方追加组。

现场因果链：PR1 只保存原文；正式 session 原有 TTL 不能作为持久恢复身份；apply 先提交 PG 后完成 Redis；既有包入口 trim 正文，创建的 logic_notes 包含整个 SKILL.md，实际 prompt owner 再 trim；既有基线文本读取跳过 binary。这些具体边界决定了本轮窄增量，无新运行轨。

已读 Decision and Execution Standard、Skill 创建协议、能力来源索引及计划 §3.4–3.6；用户本轮实施指令承接已批准计划/修订，无重复确认。医学判断质量 N/A：本轮是平台创建接线，未创建默认医学规则或选取默认医学资产。部署环境、生产目录及实际模型资格未作验收断言；actor catalog/ACL 的执行测试均在隔离库、测试配置下。

## 实现与复用

- `authoring_form_assembler.py` 是唯一正文 owner：固定七栏顺序和标题，`# ` + 名称，栏目间固定 `\n\n`；raw 不 trim、不改内部换行；选填空栏保留标题。版本化 YAML 安全 serializer 仅包装 frontmatter，create/revise 共用，用户内容不生成配置。
- `authoring_form_compile_service.py` 新增 prepare/generate 薄服务；API/TS 只增契约和调用函数。选择保存在 form_json 的 `processing`；病历 `record_variant` 为明确结构化选择，默认现有通用病历检查，不从正文推断药学轨。
- 通用复用可选 textarea + text 合同；表格复用必填单对象 text、`table_check_declaration`、`check_items/v1`、`frozen_table_items_v1` 和 `table_batch_intent`；住院复用 `check_one_record` 的 input/report/material plan。配置与工具均由现有 `_input_schema/_output_schema/_normalized_draft_tools/_draft_skill_config/_new_deep_agent_policy` 生成，无模型/预算覆盖。
- 提取现有 exact-route `TableChecksOrganizeOutput` helper，仅把 checks 原文交模型；逐字 source_quote 验证仍由旧 owner 执行。非空失败/ask 不造清单，可重试；通用/病历可明确 raw_only 核对继续；表格必须有已核对逐项清单。逐项「未见问题引资料」开关在 prepare 中重新生成清单核对 hash。
- PG 短事务保留 source revision/hash、assembler version、稳定 session/request/apply 身份和编译源；历史 generation 锚点不会被新 revision 覆盖。正式 `create_session → submit_candidate → apply_session → apply_session_candidate` 未旁路；Redis NX 恢复只限 form 来源，之后继续用原 CAS/lease。apply 写边界按稳定身份加窄事务锁，防止 TTL 中途丢失时竞争写入。
- 恢复先用 `_find_existing_apply/_find_existing_revise_apply` 查 PG 精确结果，已落版本只回读。首次与恢复响应均为 `skill_id/version_id`；GET form 无 Redis 依赖且可恢复 commit 后丢失的结果。新 revision 改稿走 revise 和精确基线，旧目录不改；未落版本的失败可重新核对或修改。
- form-only 确认、候选正文/配置/文件 hash guard 在正式 submit、apply lease 和写边界检查；form session 不接受聊天正文生成。专业模式 TTL、brief、聊天及 serializer 保持旧行为。
- form create 的 logic_notes 显式保存编译正文；实际 `_build_system_prompt` 仅对 form 来源保留其末尾空白，原宿主来源/安全提示仍追加。未改变证据门或运行轨。
- 全量原始 bytes + 严格 UTF-8 读取；安全路径、大小写碰撞、README 冲突、脚本后缀和 byte 配额校验。UTF-8 文本按角色入包；二进制仅宿主 metadata/library 引用，不进目录。明确肯定的 binary 路径依赖阻生成，否定/说明性提及不误拦。实际旧基线含 binary 或软链也阻止 form revise，避免专业编辑后被文本投影遗漏。
- prepare/generate 复查 actor catalog、ACL、reference readiness 与资产 bytes；硬规则投影固定 `code/field_keys/asset_id/message_template/owner_ref`。邮件/HIS 仅匹配明确肯定执行句且当前空操作库存证明缺失；否定、说明、未知库存或已有操作不宣称不可用。未知 catalog 返回暂时无法核对，不显示「审查通过」。

## 已执行验证

| 验证 | 结果 |
| --- | --- |
| PR2 新增定向 | 30 项通过 |
| 指定 owner + PR1 回归 | 189 项通过 |
| 平台离线验收（最终代码） | 1675 项通过，失败 0 / 错误 0 / 跳过 0；退出 0 |
| TS API | 6 项通过，零跳过 |
| TypeScript | `tsc --noEmit --incremental false` 退出 0 |
| `scripts/test-all.sh`（最终代码） | 退出 0；unittest 13998 项，失败 0 / 错误 0，原有条件跳过 113 项；HMAC pytest 3 项通过 |
| `git diff --check` | 通过 |

实际命令（均显式指定新隔离库，DSN 使用 `postgres:postgres`）：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_pr2_20261009_test bash scripts/acceptance/run_platform_acceptance.sh
RUN_PG_INTEGRATION_TESTS=1 TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_pr2_full_final_20261009_test bash scripts/test-all.sh
# PR2 新增定向：
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authoring_pr2_regression_20261009_test PYTHONPATH=backend backend/.venv/bin/python -m unittest tests.unit.test_authoring_form_assembler tests.unit.test_authoring_form_compile_pg -q
# frontend/：
npm run test:authoring-forms
node node_modules/typescript/bin/tsc --noEmit --incremental false
```

全量 runner 的 113 项跳过来自现有 integration 开关、环境依赖和受限环境的进程元数据访问，不属于新增 PR2 用例。已按原 runner 口径如实保留；平台离线验收本身零跳过。完整跳过原因计数见 `.codex-out/pr2-validation/skip-reasons.json`。未把跳过算作验证通过。

四个任务新建库 `authoring_pr2_20261009_test / authoring_pr2_full_20261009_test / authoring_pr2_regression_20261009_test / authoring_pr2_full_final_20261009_test` 均已删除，PG 回查剩余为 0。backend/.venv、frontend/node_modules、agent-runtime/node_modules 三个本轮临时软链已删除，主仓依赖未删除。清理与完整日志见 `.codex-out/pr2-validation/cleanup.json`、`platform-acceptance.log`、`all-tests.log`、`form-targeted.log`、`owner-regressions.log`、`frontend-api.log`、`frontend-tsc.log`。源文件 hash 再查无漂移，HEAD 未变、index 未改。

新增测试文件：`test_authoring_form_assembler.py`、`test_authoring_form_compile_pg.py`；三组 checked-in golden fixture。旧 PR1 schema 精确预期仅补上两个选择默认字段。offline manifest 新组在文件末尾。

定向：30 项通过，含三种 generate/apply、表格真实隔离 publish→既有自动批量 owner、raw_only/整理失败重试、source guard、API owner 与禁止写宿主字段、实际 library lifecycle/reference readiness、文件变更、binary 不落包/不能继承、选择失效、同 revision prepare/generate 竞争、PG commit 后响应失败、Redis 恢复、生成中保存新 revision、精确未发布基线改稿、三组正文/包 bytes/模型输入前缀一致。

指定 owner/PR1 回归：189 项通过（独立 `_test` 库）。TS API：6 项通过；`tsc --noEmit --incremental false` 退出 0。`git diff --check` 通过。

过程失败及修正：初轮平台验收 1666 项、零跳过，唯一失败为工作树缺 `agent-runtime/node_modules/ajv`；临时软链主仓依赖后该条重跑通过，第二轮平台验收 1673 项零跳过通过。并行 owner 回归曾与同库启动锁测试撞锁，导致新 fixture schema 未初始化；改用独立测试库后 189 项通过，未为测试改生产代码。本轮最后增加实际 binary 基线保护，最终脚本另行重跑。

隔离例子精确 IDs、合同与包/正文 SHA-256 见 `.codex-out/pr2-validation/isolated-examples.json`；这些是真实隔离 PG/Redis 创建记录，模型整理和路由资格为替身，schema 已删除，不是生产能力或真实推理成功记录。运行 run_id：N/A（本轮未启动真实试跑）。源文件 hash 见 `.codex-out/pr2-validation/files.json`。

## Now / Later / Not needed

Now 已做：PR2 后端编译/正式创建/恢复/受限清单/硬规则/接口合同及本轮离线验收。

Later：PR3 填写页及 DOM/浏览器原文对照；PR4 精确版本真实试跑、表格批量试跑和发布人工核对；binary 目录 materialization/跨版本继承属另一计划。隔离发布测试不代表真实模型能力、医学正确性或真实平台发布验收。

Not needed：新运行轨、新存储/服务、AI 正文/配置、模型/预算/证据政策调整；本轮未重启服务、写 pharmacy_review、调用真实模型、SSH、commit/push。没有使用被禁插件或模型。
