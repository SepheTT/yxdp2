# 创建助手三个通用缺口：Batch 1

状态：READY（实现与指定离线验证完成；真实部署后浏览器验收由 Claude 执行）。

## 目标与范围

在医院部署后不改程序，药师从同一个创建助手完成资料选择、创建和表格逐对象审核。验收条件：已选资料不丢失，应用后有真实 `skill_kb_bindings` 且能读回；参考选择框排除内部/待审/运行文件；表格需求无需先另建审核者再回来重新填写，执行仍逐对象调用同一已发布 Skill 版本。

工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authgaps`，分支 `feat/authoring-gaps-batch1`，起点和现场 `origin/main` 均为 `c0a7f62e578cd568d7d3015e37937b2a6fdbcd49`。未提交、推送、重启或部署。已有 `.codex-out/` 未修改。未读/打印 `.env`，未调用真实模型，未写业务库；业务库存查询均先执行 `SET default_transaction_read_only=on`。测试使用隔离的 `*_test` 库。

原记录 `tasks/platform-capability/creation-benchmark-log-2026-10-08.md` 在本 worktree 不存在；没有补写或冒充读过该记录。本报告以用户给出的浏览器路径、现场代码和只读库记录为依据。已读 Skill 创建协议和能力来源索引，按用户“直接修”的明确授权实施平台接线；本次不创建实际业务 Skill，不制定专业判定规则（硬判/非硬判业务范围 N/A）。

## 1. 选择即绑定，应用后读回

现场链路为 `CapabilityAuthoringShell → create_session → 候选 → apply_session_candidate → _bind_resources → create_file_binding → bind_existing_doc`。已有绑定服务不是缺失；问题是创建入口仅在 `source=bound` 时发送资料，切换来源会隐藏并丢弃已选项，且候选可缩减资源列表。基准 #11 的现存已发布版本需求卡实际为 `source=runtime`、`resource_refs=[]`；现在有两条 reference 绑定，但这一只读快照不能证明绑定是创建时自动产生的，也不能重建完整浏览器操作历史。

修复：

- 已选资料持续显示并提交，不因切换运行输入来源而消失；只有明确移除才删除。
- 有需求确认记录的会话以用户选择为绑定依据，候选编辑不能静默删掉已确认资料。
- 应用前重新核对文件权限、生命周期、正式知识文档资格及索引状态；失败指出所选文件名/标识和原因，先阻止写入，不静默丢弃。
- 继续通过 `create_file_binding → bind_existing_doc` 写入同一张表；复用 #726 的 `ON CONFLICT DO NOTHING`。重复且启用、角色相同的绑定按幂等成功处理，禁用/角色冲突明确拒绝。
- 业务事务提交后核对绑定，再确认 Redis 会话已应用。会话恢复和编辑器显示真实读回的“已绑定 N 份”及资料名称。发布沿用应用时的 Skill 级绑定，没有第二套发布绑定表。

**改造已有 Skill：** 入口本身没有新增资料选择框，而是继承 Skill 级绑定，`resource_mode=inherited_readonly`；版本共享这些绑定。没有把版本改造扩大为对已发布版本生效的资源改写。显式传入新增资源会拒绝，并说明到现有编辑器参考资料区调整；已有绑定原样继承并可核对；真实应用改造版本的 PG 回归还覆盖 `binding_role=NULL` 的旧参考绑定，按现有服务的 reference 语义核对，避免误报丢失。该边界没有被绕过。

## 2. 参考资料选择框统一过滤

现场 `files` 没有 `upload_origin`，可靠字段为 `source_channel`、`visibility_scope`、`owner_user_id`、`lifecycle_status`；正式文档身份和可检索状态在 `kb_documents.doc_type/index_status/is_searchable`。只读库存中内部文件主要是 `system_seed`、`skill_md`，没有正式 KB 文档；正式文件主要是 `kb_upload`、`library_upload` 加指南/共识/说明书/规章类型。

统一参考资格：来源属于 `kb_upload / system_kb_upload / library_upload / document_distillation`，且有正式 KB 记录、类型为 `guideline / paper / consensus / drug_label / policy`。无文件的已发布蒸馏 KB 文档仍通过原有编辑器 KB 选择入口、`source_channel=distillation` 和相同类型条件显示。

过滤在服务端列表的计数与分页之前进行；仍叠加原有权限和生命周期条件。不看文件名，回归测试故意使用名为 `SKILL.md` 的正式指南和名为 `指南.pdf` 的内部文件证明这一点。创建助手（含保留的旧创建页面）和 Skill 编辑器参考绑定选择框复用同一条件；`kb-selectable` 的蒸馏文档分支同步过滤。

**不能可靠区分的类别及默认处理：**

- `legacy`、未知来源、`doc_type=other`：默认不列为参考，不能仅凭“看起来像指南”的文件名恢复资格。
- 个人上传若已明确分类为指南等正式文档，可以选择；个人上传的待审表格/普通材料通常为 `other` 或没有 KB 记录，默认排除。
- 同时被标成正式来源和正式文档类型的错误分类文件，现有字段无法进一步识别其真实业务用途；本次不引入文件名黑名单或新的分类系统。
- 样例选择框、表格上传和试跑输入保持原用途，不套用参考资格，否则会把真正要审核的 CSV/XLSX 一起过滤掉。未批量重分类或回填历史资产。

## 3. 表格一次描述，自动接线

现有 `SkillBrief` 的独立表格入口强制选择已发布审核者，编译器又只允许冻结已发布依赖。直接冻结一个新草稿会违反已有生命周期，因此采用最短的分阶段组装：

1. 选择“独立表格”，默认“**一起创建单对象审核**”，填写要求、选择正式判断依据，核对后生成一个普通 `deep_agent + tool_runtime_v1` 单对象审核草稿；不调用创建模型，原文直接保留，知识检索用既有 `search_skill_kb`。
2. 应用时绑定资料并保存批量组装意图。界面引导先试跑、核对并发布这一精确版本。
3. 普通 `publish_version` 全部原有发布检查成功后，自动通过现有 `apply_general_workflow_v2_draft` 生成未发布的表格批量草稿，冻结这个已发布审核者版本；编辑器显示批量草稿链接。重复发布/完成组装不会再造一份入口。
4. 核对、试跑、发布批量草稿后，运行端上传表格，确认 `user-table-coordinates/v1` 列映射和 `group_key_field`，沿用 `user_table_review/v1 → iteration → skill → table_review_result`。

**取舍：** 并非在第一次应用时强行生成可运行的两个草稿；第一次生成审核者及组装意图，发布成功后自动生成第二个草稿。用户不用回到创建助手重复描述或手工选择审核者。批量只负责传递对象，专业要求保留在单对象 Skill 中，不复制一套判断规则；长需求也不会被复制进有长度限制的批量模板节点。仍可在同一表格入口选择既有已发布审核者复用。

现场 `resolve_publish_readiness` 对普通 `general_flexible` 使用 `general_skip`，并不是所有通用 Skill 都有强制试跑审批门；本次保留真实规则，未把 UI 引导说成服务端强制证明，也未降低任何原有发布/证据门。批量的专业资料由子 Skill 自己的真实绑定与证据回执消费；没有新增第三条执行路径。

## 验证

新增后端 `test_authoring_gaps_batch1` 已登记 `scripts/acceptance/offline_manifest.json`，覆盖资料不丢失、来源/类型过滤、分页计数、权限/索引错误传输、重复绑定、提交后读回、改造继承、应用前撤销与无部分 Skill 写入、无既有审核者创建、长需求及精确版本自动关联/幂等。原有资料问答测试夹具的旧来源 `library` 改为生产支持的 `library_upload`。

前端新增 `npm run test:authoring-gaps`：真实主入口组件覆盖选择资料后切换来源仍提交、表格无需先选已发布审核者；DOM 覆盖两处参考选择框过滤参数、样例不误过滤、绑定读回文字、自动批量链接。`npm run test:workflow` 含相关 authoring、skill-platform、表格分组/列映射/运行界面测试；`tsc --noEmit` 通过。

- 最终平台离线验收：340 项，失败 0、错误 0、跳过 0。
- 仓库根 `scripts/test-all.sh`：首轮 13,090 项发现 1 个旧表格 Brief 兼容性错误，已将新建审核者识别改为需求卡记录的 Skill 主轨，而非仅看审核者字段缺失；相关 28 项回归已通过。最终重跑通过：后端 13,094 项，失败 0、错误 0、跳过 114；HMAC proxy 3/3 通过，根脚本退出码 0。旧绑定 NULL 角色改造场景另在最终 340 项平台验收中重新通过。
- `git diff --check`：通过。

复现命令（在仓库根执行后端命令；前端命令在 `frontend`）：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authgaps_acc_test PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python bash scripts/acceptance/run_platform_acceptance.sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/authgaps_all_test PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python bash scripts/test-all.sh
npm run test:authoring-gaps
npm run test:workflow
./node_modules/.bin/tsc --noEmit
```

本次前端复用主 checkout 的已安装依赖（本 worktree 的 `frontend/node_modules` 为忽略的符号链接），未修改共享依赖；实际 npm 命令使用 `/tmp/authgaps-npm-cache` 避免不可写的用户缓存。完整运行输出位于 `/tmp/authgaps-acceptance.log`、`/tmp/authgaps-all-final.log`、`/tmp/authgaps-frontend-new.log`、`/tmp/authgaps-frontend-related.log`、`/tmp/authgaps-tsc.log`。

真实部署后浏览器端到端由 Claude 验收，本次未冒充真实模型或浏览器实跑通过。

## Now / Later / Not needed

Now：上述三个闭环及要求的离线验证。
Later：部署后沿用户给出的浏览器路径验收；对来源不明/`other` 文档人工核对与分类；已有批量入口保持原精确版本，升级审核者后若需同步入口应另行明确版本升级行为。
Not needed：新绑定机制、第三种表格运行轨、模型配置/基础设施改动、证据底线变化、病历读取修改、业务库回填。
