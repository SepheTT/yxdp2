# 一份材料：审核对象原文依据修复

## 目标与边界

本次用户粘贴文字、实际读取的本次上传文件作为审核对象原文；逐字引文可核验，改写、伪引、跨对象拼接仍需人工。资料原文继续按本次工具真实交付核验，`source_text` 检查项不能用对象原文替代。只改通用依据核验与当前运行提示，不改模型、预算、Skill 定义、数据库业务数据或服务。

## 只读事实

连接 `pharmacy_review` 时显式设置 `default_transaction_read_only=on`，快照见 `tasks/evidence/material-object-original-basis/readonly-run.json`。运行 `9bf04820-8a55-40bd-bd34-b2b464d6d832` 为 `studio_eval` / `deep_agent` / `tool_runtime_v1`，没有工具调用和 served_sources。`inputs_json` 和 `input_text` 保存了本次粘贴文字；`original_records` 能登记它的 input 字段和完整 passage。版本没有 `evidence_requirements`，因此 finding 的 `require=record` 为默认“对象原文或资料原文均可”的底线，并非要求外部知识库。

**当前落库记录与走查描述不一致**：output 没有未核验出处警告，持久化 floor 是两条“已核对依据”，`needs_manual=false`；唯一 warning 是 `tool_runtime_search_skill_kb_no_readable_docs`。Studio `/previews/{run_id}` 的 `_project_saved_version_preview` 及普通 detail 归一化只投影保存的 output / floor，没有重新核验。未核验出处那段文字由 `kb_citation_audit.py:audit_kb_citations` 产生，不是页面根据空知识库自行生成。因此不能从这份当前快照断言该 run 的全部结论已落库降级，也未调用浏览器或真实模型复现当时页面。

两条实际 finding：

| finding | require | 保存依据 | 问题 |
|---|---|---|---|
| 对本品任何成分过敏者禁用 | record | input 字段中的真实连续原文 | 合法依据，但旧 matcher 从正文/带 bullet 的原文行隐式匹配，不是显式 object_original quote |
| 严重肝功能不全者禁用 | record | 同一 section 后面慎用条目的原文 | 第二条“【禁忌】严重肝功能不全者禁用。”并非输入的连续原文；未独立拒绝，且慎用条目未独立分段，形成兜底 |

## 因果链与最小修复

1. 旧 `record_basis` 显式对象引文只识别“审核对象原文”，普通“原文：”交给工具资料 matcher；后续 `audit_kb_citations` 没有当前对象输入。非 bullet 的真实对象引文会被当作无工具交付的资料引用清理。带 bullet 的引文又未进入引用 matcher，可能由正文近似字段匹配兜底。修复让两处复用同一宿主对象原文引文识别器，记录 `kind=record / role=object_original`，普通逐字引文必须完整连续匹配本对象字段或 passage（忽略空白）；真实引文后的伪造后缀不能被丢弃。显式带引号的对象引文关闭近似字符匹配，保留已有排版及明确有序省略规则；资料 matcher 的原文匹配规则未放宽。
2. 旧 finding 分段只把有结论词的 bullet 当条目，导致慎用等无结论词的摘录附到前条。修复按独立条目核验其原文声明，禁止借用下一条依据；资料可见引用审计也按条目边界分段。
3. 上传原件读取后原先只扩充 rows，丢失包含字段标签/换行的完整 passage。两个通用执行器只在成功读取本次上传对象时补登记完整 passage，分开的文件/读取段不拼接；生成文件、未登记原件、样例不能成为输入依据。
4. 无编号、无判断关键词的纯摘录也对原文声明建立核验结果，不再依赖“禁用”等词触发；已经声明 `source_text` 的文本能力继续使用更严的资料答案出口。
5. 具名资料、页码、source_ref 继续走原资料核验，不能以输入中的相同字句救回伪造出处。强制 `source_text` 缺真实资料原文仍需人工。

`tool_runtime_search_skill_kb_no_readable_docs` 在 deep runtime 构建声明的 search_skill_kb 工具时、builder 返回 None 产生。该版本声明 search_skill_kb，但未绑定资料、试跑 kb_scope 也为空；这是本能力本次可读依据集合为空，不代表整个知识库为空，更不否定粘贴材料。保留诊断码，显示文案改为：**本次运行没有可读取的依据资料。可核对你提供的材料原文；需要外部依据时，请补充资料。** DOM 测试覆盖可见文案和技术详情。

## 验证

定向最终版 **93 项通过**（含实际 default/deep 执行器、上传读取、来源边界、DOM 及原有回归）；平台最终版 **2064 项通过，失败 0 / 错误 0 / 跳过 0**。最终 `test-all` **14390 项，OK（114 项条件跳过）**，HMAC **3 项通过**，脚本退出 0。114 条清单见 `tasks/evidence/material-object-original-basis/test-all-skips.json`；新增模块 17 项无跳过。两套完整验收串行执行，最终源码 9 个哈希前后一致。离线模拟调用实际 default/deep finalizer，未调用真实模型；本次复放原 run 输出，合法第一/第三条通过，重拼标题的第二条必须需人工。只核对出处，不宣称医学判断正确。

## 交付与限制

本次原运行不重写；修复不会重算历史结果。不启动/重启服务、不 SSH、不修改主仓文件、不 commit/push。测试只使用独立 `_test` 数据库和隔离 Redis/存储。服务上的 PPI 批量不属于本次任务。


验证日志：

| 验证 | 日志 | 结果 |
|---|---|---|
| 修复前定向复现 | `tasks/evidence/material-object-original-basis/before.log` | 原文入口回归失败；最初同时加载了复用的测试类，之后已改为模块导入，未将此计数充作最终覆盖 |
| 最终定向回归 | `tasks/evidence/material-object-original-basis/focused.log` | 93 项，OK |
| 最终平台验收 | `tasks/evidence/material-object-original-basis/platform-acceptance.log` | 2064 项，0 失败 / 0 错误 / 0 跳过 |
| 最终 test-all | `tasks/evidence/material-object-original-basis/test-all.log` | 14390 项，OK，114 条件跳过；HMAC 3 项通过 |

前两次平台日志保留为 `platform-acceptance-first.log` / `platform-acceptance-second.log`：第一次唯一失败是缺少工作区 Node 依赖 ajv，补齐只读依赖链接后该合同测试通过；第二次唯一失败是已有 100ms 子运行超时测试，其单独复查和最终平台整套都通过。未修改该测试或放宽超时。`test-all-intermediate.log` 是纯摘录补齐前的中间轮次，不充作冻结版本的最终证据。

最终平台 / test-all 启动连接数分别 **31 / 36**，启动守卫在 `pg_stat_activity >= 60` 时每 60 秒检查，未并行运行两套。完整最终隔离日志只出现各自测试库，非本机网络尝试 0；子进程隔离日志已一并归档到 `subprocess-isolation/`。六个专用 `_test` 库均已删除，残留连接 0 / 残留测试库 0，见 `database-cleanup.json`。

## 基线与交付状态：BLOCKED

分支 `fix/material-object-original-basis`，HEAD 为 `2d9a867343cc13ac47047ecb5e4639188083897d`，开工时与本地 origin/main 一致。工作期间 origin/main 持续前进，最终核对为 `b95e1a13304a3de629510eb3911ee799b275a8c7`。生产修复文件未与这些上游提交重叠，唯一同名变更是 `scripts/acceptance/offline_manifest.json`。

已尝试只快进、不创建提交的基线同步；文件系统拒绝写 Git 元数据：`cannot create .../.git/worktrees/yxdp2-wt-objbasis/ORIG_HEAD.lock: Operation not permitted`。未绕过权限、未改主仓文件。因“基于最新 origin/main”尚未满足，整体交付标为 **BLOCKED**，不能把当前冻结基线的通过结果宣称为最新 main 上的验收。

修复代码、回归、文案、manifest 末尾追加和测试库清理均已完成，源码清单见 `source-manifest.json`。在宿主同步时只需先备份/临时撤回本次 manifest 新增项，快进本工作区，再把 `tests.unit.test_material_object_original_basis` 作为新组追加到新 manifest 末尾，保留上游新增组；随后针对新基线复验。其余本次文件不应被覆盖，原有 `.codex-out/` 未触碰。

- **Now**：本次对象/资料原文核验、原件读取登记、逐条及无编号摘录检查、提示、离线回归，已完成。
- **Later**：宿主解决 Git 元数据权限并同步最新基线；提交、推送和发布仍属于另行授权阶段。
- **Not needed**：新增 Skill、对象注册服务、检索服务、模型/预算调整、真实模型评估或主仓服务重启。
