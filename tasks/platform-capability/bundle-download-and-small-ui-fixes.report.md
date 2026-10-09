# 普通能力按版本下载目录包与两处界面修复

## 范围与完成条件

仅处理三项已授权需求：精确版本原目录下载、院内待确认病历行摘要、运行结果中的中文状态与警告。完成条件为原目录 bytes 保真、固定版本、原权限拒绝、缺件/篡改拒绝；两项界面更正且结构化合同不变；指定离线验收、全量测试、前端相关回归和 tsc 通过。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-smallfix`。
分支：`feat/bundle-download-and-small-ui-fixes`。
实际 HEAD：`29dbc151065acbb574df546f96f5da8d3406505d`，已含内容发布 #806/#811。
开始时本地 `origin/main` 为 `6f192df599fc39ada35c70e857b85460a21be840`，比 HEAD 多 #815（AI 标注 PR3）。本次保持分支与 HEAD，不执行合并、commit 或 push；验收结论针对上述实际 HEAD 加本次工作区差异，不能视为已在 #815 基线上验证。后续同步时 `offline_manifest.json` 的两项尾部追加需同时保留。

开始已有的未跟踪 `.codex-out/` 保留。

## 根因与实现

### 1. 精确版本目录包

既有 Markdown 导出不能保留 references/assets/scripts 和二进制；内容发布 PR2 已有可信的精确快照读取器，无需另建快照链路。

- 新增 `GET /api/v1/skills/{skill_id}/versions/{version_id}/bundle-download`。
- 沿用 `require_role("viewer")` 和既有 `check_skill_export`，原目录仅限 owner/admin；能查看共享能力摘要不等于可下载源码。403 在读取快照前返回。
- 精确查询同时约束 skill ID 和 version ID，直接复用 `content_release_service._read_general_snapshot` 的身份、清单、path/size/hash、内容摘要与符号链接核对。无 latest/可变原目录回退，也不创建或修补快照。
- `is_published` 是当前发布指针，新版发布会清除旧版标记；下载以已封存的 `snapshot_digest` 与快照一致性为准，因此历史发布版本仍可下载。
- 复用既有 `_zip_info`、SHA-256 和 canonical JSON 工具，将 ZIP 写入循环提取为共用 `_write_zip_entries`；响应在内存中构造，不写数据库或导出目录。
- ZIP 中 `bundle/` 保留原目录路径及原 bytes；根目录 `manifest.json` 记录精确 ID、快照摘要及逐文件 path/size/SHA-256，`manifest.sha256` 核对 manifest，`X-Skill-Bundle-Hash` 为整包 SHA-256。元数据放在原目录外，避免覆盖能力原有的 `manifest.json`。
- 无发布快照、原目录缺少 SKILL.md、任何声明文件缺件/篡改/额外未声明文件均拒绝（409）；不存在的精确版本为 404。只处理普通能力的 default/deep_agent 原目录，临床包和 workflow 不在此接口范围。
- 在既有 `SkillResourcePanel` 增加“下载目录包”，独立提示词编辑器与内嵌编辑器均传入所选版本。草稿未生成快照时禁用，提示仅下载所选发布快照、不含未保存修改；沿用按钮、loading 和 toast。

### 2. 我的病历列表

`patient-records/page.tsx` 的待确认版本摘要直接取 `original_name`，所以院内来源显示内部保存文件名。来源元数据已有 `source.mc_code`，但版本 API 未投影给前端。

`_version_view` 仅为院内来源增加只读 `source_record_number` 展示字段；列表显示“院内病案 · 病案号 XXX”，空值显示“院内病案”。搜索增加对该来源号码的匹配，原有文件名匹配保留。PDF 仍取原文件名。未改存储、身份候选、确认或处理流程；病案号仍属未确认来源信息。

### 3. 运行结果中的内部代码

- “病历引用状态：not_found”由后端 `patient_record_result_contract.render_report` 拼接。改为使用 `patient_record_report_presentation.report_status_label`，新报告文本显示中文；输出对象、审计状态码与验证分支保持原样。
- 历史保存文本的三个结果入口使用 `patientRecordReportText`，复用既有 `recordReportStatus`；仅投影宿主报告的状态行，普通模型文本及带“原文：”的引用内容保留。
- 警告代码由 runtime/report gate 生成，原先前端直接输出字符串，复用入口还将对象警告转成 `[object Object]`。新增唯一的警告展示映射 `lib/run-warning-presentation.ts`，复用文档已有警告映射，并接入 `SkillRunDetailPage`、`UnifiedSkillRunPage`、`RunResultRenderer` 的现有警告区域。
- `tool_runtime_file_operations_unavailable` → “本次运行无法使用文件操作工具。”；`patient_record_items_repaired_or_omitted` → “部分病历报告条目已修正或省略，请结合原文核对。”。未知代码提供中文核对提示；中文原有说明保留。原码/对象放在默认收起的“技术详情”中。
- 未改 warning 生成、运行逻辑、模型/预算/证据门或结果合同。

## 验证

新增验收组只在 `scripts/acceptance/offline_manifest.json` 末尾追加，包含 `tests.unit.test_skill_bundle_download` 和 `tests.unit.test_small_ui_presentation`。

后端检查使用新建的独立 `bundle_smallfix_20261009_test`，DSN：`postgresql://postgres:postgres@127.0.0.1:5432/bundle_smallfix_20261009_test`；全量脚本另用 `bundle_smallfix_full_20261009_test`，同样使用 `postgres:postgres@127.0.0.1:5432`。两个库互相隔离；解释器为主仓 `backend/.venv/bin/python`。设置 `YXDP2_TEST_MODE=1`、`LLM_MOCK_MODE=true`，沿用 test_env 的数据库/网络隔离。

| 检查 | 结果 |
| --- | --- |
| 新增针对性单测/API/PG/DOM 组 | 12 项通过，0 失败/错误/跳过 |
| `scripts/acceptance/run_platform_acceptance.sh` | 1,799 项通过，0 失败/错误/跳过（505.512 秒） |
| `scripts/test-all.sh` | 退出码 0；后端执行 14,122 项，0 失败/错误，114 项跳过（1,479.447 秒）；HMAC proxy 3 项通过 |
| `npm run test:patient-records` | 通过 |
| `npm run test:execution-view` | 通过 |
| `UnifiedSkillRunPage.workflowV2.dom.test.tsx` | 6 项通过 |
| `PatientRecordReport.notes.dom.test.tsx` | 6 项通过 |
| 新增目录下载与警告 DOM | 通过（含实际结果页/复用结果入口） |
| `tsc --noEmit --incremental false -p frontend/tsconfig.json` | 通过 |
| `git diff --check` | 通过 |

首轮平台验收为 1,799 项、1 失败、0 错误/跳过：既有 Node consumer 测试因工作树缺少 `agent-runtime/node_modules` 而无法加载 `ajv`。临时软链主仓对应依赖后，该失败项单独通过，随后完整验收重跑通过；未修改该测试或 Node 运行代码。

前端依赖通过临时 `frontend/node_modules` 软链与 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules` 使用；Node consumer 使用临时 `agent-runtime/node_modules` 软链。两个本次新建的测试库均已删除；删除前确认无连接，删除后查询 `pg_database` 两个名称均不存在。两个临时依赖软链均已按实际链接目标核对后删除，主仓依赖目录保留。

平台验收隔离日志只包含 `bundle_smallfix_20261009_test`，外部网络尝试记录为 0。完整输出见 `/tmp/bundle-smallfix-acceptance-final.log`，首轮缺依赖证据见 `/tmp/bundle-smallfix-acceptance.log`，恢复检查见 `/tmp/bundle-smallfix-node-dependency-check.log`。

全量脚本完整输出见 `/tmp/bundle-smallfix-test-all.log`；其数据库连接日志仅包含 `bundle_smallfix_full_20261009_test`，外部网络尝试记录为 0。114 项跳过来自仓库既有的显式 opt-in 集成测试、本地真实数据/历史记录缺失、已退役合同等条件；不将其计为通过，也未为清除这些跳过项而启用真实模型或生产依赖。指定平台离线验收保持零跳过，新增 12 项无跳过。

最终前端输出：`/tmp/bundle-smallfix-patient-records-final.log`、`/tmp/bundle-smallfix-execution-view.log`、`/tmp/bundle-smallfix-warning-dom.log`、`/tmp/bundle-smallfix-unified-dom.log`、`/tmp/bundle-smallfix-report-notes.log`；最终 tsc 输出 `/tmp/bundle-smallfix-tsc-final.log` 为空且退出码 0。

本次仅做离线单测、DOM 与真实独立测试库验证。界面浏览器走查按分工由 Claude 负责，未将 DOM 检查宣称为浏览器验收。

## Now / Later / Not needed

- Now：上述三项实现和指定离线检查。
- Later：Claude 浏览器走查；由后续 Git 阶段处理 #815 基线同步。
- Not needed：重建原目录、补历史快照、增加页面、发布/部署、修改运行合同或全局策略。

未写 `pharmacy_review`，未重启服务、调用真实模型、SSH、commit/push；未使用被禁用模型、provider 或工具。

结论：**READY**（上述实际工作区差异的实现与离线验收就绪；不代表已同步 #815、完成 Claude 浏览器走查或发布）。
