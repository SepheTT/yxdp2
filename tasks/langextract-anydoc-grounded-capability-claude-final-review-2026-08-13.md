# LangExtract + AnyDoc 能力开发 Claude 闭环报告

> 日期：2026-08-13
> 分支：`codex/langextract-anydoc-grounded-capability`
> 范围：开发完成度复审；不包含能力激活、正式 Workflow 发布、提交、推送或部署
> 最终结论：`APPROVE`

## 闭环过程

1. Claude 首轮代码评审给出 `CHANGES REQUIRED`，识别四个开发阻断：
   - active legacy Document IR 缺少 `structural_path` 时 Workflow 抽取失败；
   - 同一 run 的多个事实集可能被错误去重或截断，共享证据块可能错配蒸馏单元；
   - `exact_only` 输出可能暴露未校验的 `review_required` 文本；
   - current engine 对不支持的 `guideline/custom` scope 可能返回“空且完整”。
2. Codex 逐项修复，并同时关闭直接相关的来源版本/hash、确定性选择、iteration 禁止、前置门禁、AnyDoc 格式路由、warning/version 以及多引用绑定问题。
3. 回归中发现并修复两个新增边界：
   - 共享 block 不能用两条平行数组隐式配对，改为显式 `(structure_node_id, unit_id)`；
   - 新证据化路径按审核单元保留候选，但旧蒸馏路径继续维持原有跨单元去重语义。
4. Claude 最终执行 closure-only 只读复审，确认四个 P1 均已收口，直接相关 P2 未发现阻断，结论为 `APPROVE`。

## Claude 最终确认

- legacy Document IR 可派生稳定结构路径，真实 Workflow executor 路径有测试覆盖；
- 事实集按内容保留，不再按 run/schema 错误合并；Deep Agent 不再固定截断；共享 block 使用显式节点—单元目标对；
- `exact_only` 的 `facts/records/source_refs` 仅包含 verified exact 事实，未校验候选只保留不含原文值的 unresolved 元数据；
- current engine 对 `guideline/custom` 显式 fail closed，不把能力不支持伪装为“原文无事实”；
- strict SHA-256/source version、确定性 KB 文档选择、iteration 禁止、蒸馏前置门禁、DOC/DOCX/CSV 候选路由与 XLS/XLSX legacy 保留、共享 AnyDoc version/warnings、多引用投影均未发现开发阻断；
- 两个默认仍为 `NON_PDF_PARSER_BACKEND=legacy`、`GROUNDED_EXTRACTION_ENGINE=current`，因此开发完成不等于能力激活。

## 独立验证

- 历史定向后端回归：437 tests，全部通过（非全仓套件）；
- Workflow 前端测试：通过；
- document-grounded Chat 前端测试：通过；
- Next.js production build：通过；
- `pip check`：通过；
- 自动对照验收：重新生成，结论仍为 `keep_legacy / keep_current`；
- `git diff --check`：通过。

## 当前 Gate

开发阶段：`COMPLETE / APPROVE`。

激活阶段：`NOT READY`，继续被以下事实阻断：

- XLS/XLSX 语义尚未达到候选解析激活标准，明确继续走 legacy；
- 抽取对照仍是合成契约样本，缺少临床金标、审核人和真实 registry/audit 收据；
- 最终镜像仍有既有 High/Critical 漏洞，须修复、移除或由用户书面接受；
- 正式医院离线交付包和剩余恶意输入隔离样本尚未完成。

本报告不授权切换默认值、批量重建历史文档、发布正式 Chat Workflow、提交、推送或部署。

## 2026-08-13 后续自动验证闭环

- Claude 对抽取协议四文件做了最新只读 closure review：JSON envelope fail-closed、interval/source-hash 校验、unaligned 平台复核和对应测试均通过，结论 `APPROVE`。
- 后端定向验收：28/28 通过；`pip check` 通过；`git diff --check` 通过。
- 前端 document-grounded Chat、文档蒸馏 Phase C、知识库文档知识入口相关测试通过；Next.js production build 通过。
- 脱敏真实文档对照已在最新代码上重跑：case-a 候选目标召回 0.800（current 0.400），case-b 候选 1.000（current 0.000）；属性字段匹配率也提高。该结果只证明工程对照，不替代临床金标。
- 本轮仍未改变两个默认开关，激活判定仍为 `NOT READY`。
