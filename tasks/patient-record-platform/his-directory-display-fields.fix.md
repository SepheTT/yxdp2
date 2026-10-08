# 院内病案目录显示字段修复

**READY — 本地修复与指定验收完成；未提交、未部署。**

## 目标与边界

- 工作区：`yxdp2-wt-hisfix`；分支：`fix/his-directory-display-fields`；基线 HEAD：`d0cfefe6748ca5ec72340bf5edbe624bb4d28de7`。
- 完成条件：旧/带显示字段的冻结 generation 均可读用药清单；规范来源篡改仍拒绝；目录、阅读、搜索保持短标题；指定检查通过。
- 禁止事项保持：不写 `pharmacy_review`，不重启服务，不调用真实模型，不 SSH，不 commit/push。原有 `.codex-out/` 未改动。

## 问题与因果链

`snapshot_directory()` 原本核验原件、units、manifest 与目录 artifact 后，向 items 加入 `detail_labels`。
事实 generation 将 items 冻结为 documents；用药服务把实时 items 与冻结 documents 整项比较。
因此，显示字段的增删或变化触发 `medication_source_scope_mismatch`，与来源完整性无关。

验证使用合成院内快照与真实隔离 PostgreSQL generation，不读取或输出患者资料。修复前新增回归执行 6 项：2 失败、2 错误；其中旧冻结与旧短标题冻结均复现 `medication_source_scope_mismatch`。

## 修复

1. `patient_record_snapshots.snapshot_directory()` 默认返回规范 items；仅 `include_display=True` 在核验成功后追加短标题。
2. `patient_record_structure_storage.directory()` 同样默认规范目录。目录接口、文书/明细/unit 阅读及搜索显式请求显示字段，前端无需修改。
3. `canonical_directory_items()` 仅移除已确认的纯显示字段 `detail_labels`，保留顺序、所有规范字段与未知字段。用药比较双方经过此处理；返回计算输入也规范化，避免短标题影响用药 projection/cursor 哈希。历史冻结 JSON 不被重写。
4. units 与 details 仍整项严格比较；目录 artifact、原件、manifest 哈希与 document 边界核验保持。另补齐冻结 `source_manifest` 与实时 manifest 整项相等检查。

## 同类点检查

全仓搜索显示字段定义/使用、snapshot_directory 调用、目录加载与冻结/哈希/比较路径，并追踪下列消费者：

| 路径 | 原问题 | 处理 |
| --- | --- | --- |
| facts storage `load_input`/`manifest` | 显示 items 进入 generation 及 input hash | 默认规范目录；新 generation 不含 detail_labels |
| run context `bind_run` | 显示目录进入 encounter_run_bindings | 通过 structures.directory 的规范默认值修复 |
| chat `start_context` | 显示目录进入 patient_record_qa_runs | 同上；既存上下文保留，不重写 |
| Source QA `load_directory`/`index_context` | 显示目录进入索引上下文 | 规范默认值 |
| Source QA chunks `directory_identity` → index `projection`/`require_index` | 整份 items 中的短标题影响 projection 与结构变化判断 | 仅对院内目录 items 去除 detail_labels；PDF 行为保持 |
| runtime source/readiness、API 扫描确认 | 只需规范目录，原先获得显示字段 | 默认规范目录 |
| 目录接口、阅读、搜索 | 需要短标题 | 显式 include_display=True |

未发现其他可证实的同类纯显示字段污染。文书类型、来源日期、临床字段、PDF 标题/页眉分类及引用内容均具有来源或业务语义，不作为显示字段排除。skill snapshot 的显示名称/版本标签处于 manifest 元数据，content digest 由文件哈希组成；document identity 的 source snapshot 只含文件/parse/projection 身份，均不属于本次问题。

## 回归与验收

新增 `tests.unit.test_his_directory_display_fields`，加入 `offline_manifest.json` 默认“院内快照字段与用药覆盖”组。共 6 项：

- 已发布旧冻结不含 detail_labels，当前用药服务成功读取。
- 已发布冻结带旧短标题，同样成功；输出/分页哈希相同；数据库冻结内容保持原样。
- 篡改单位正文、明细正文/JSON、文书起止边界/成员/身份/顺序/数量、未知字段、manifest 内容及 locator 身份仍拒绝。
- 目录接口、文书/明细/unit 阅读和搜索返回短标题及日期；新冻结与运行/索引目录入口不含短标题。
- 实时 manifest artifact 损坏仍拒绝。
- Source QA projection 忽略院内 detail_labels，保留目录边界/成员/身份/未知字段变化。

| 检查 | 结果 |
| --- | --- |
| 新增回归模块 | 6 项通过，0 跳过 |
| `scripts/acceptance/run_platform_acceptance.sh` | 1440 项通过，失败 0 / 错误 0 / 跳过 0；255.116 秒 |
| `scripts/test-all.sh` | 退出码 0；unittest 计数 13776，失败 0 / 错误 0 / 默认条件跳过 114（707.185 秒）；HMAC 代理 3 项通过 |
| 前端 `npm run test:patient-records` | 退出码 0 |
| 前端 `node_modules/.bin/tsc --noEmit --incremental false` | 退出码 0，无诊断输出 |
| `git diff --check` | 通过 |

测试脚本显式使用 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`，backend/.venv、agent-runtime/node_modules、frontend/node_modules 为主仓依赖的临时软链。
平台验收 DSN：`postgresql://postgres:postgres@127.0.0.1:5432/his_directory_fix_20261009_test`。
全量检查 DSN：`postgresql://postgres:postgres@127.0.0.1:5432/his_directory_all_20261009_test`。
两份测试隔离 DB 连接日志分别只包含各自的独立测试库名。两库均已 DROP DATABASE，maintenance 库查询其剩余数量为 0；三个临时软链均核对目标后删除。全量脚本的 114 项默认条件跳过包括私有历史样本或特定集成开关未提供的测试；新增回归与平台默认验收不依赖私有资料，零跳过。
原始验证日志保留于 `/tmp/his-directory-fix-validation/`（baseline、regression、acceptance、test-all、frontend、tsc 及 isolation 连接记录）。

## 运行影响与剩余边界

- 不需要修改或重生成已发布事实 generation，旧冻结读兼容在服务层完成。
- 若旧 Source QA 索引由带 detail_labels 的目录生成，其既存 projection_id 与规范哈希不同，需要现有调度/重建流程更新；本次未运行业务重建或修改运行状态。旧 fingerprint 不作为规范身份继续接受。
- 期间含显示字段的未完成 fact job，现有 input-hash fencing 可能将其 supersede 并重新调度为规范输入；不改旧 input_hash 或租约策略。
- Now：本次兼容与必要隔离。Later：部署后按既有流程更新受影响索引。Not needed：数据迁移、全局协议、模型或服务配置变更。
- 离线验证证明冻结格式兼容与完整性拒绝；未重新执行用户提供的真实院内能力运行。
