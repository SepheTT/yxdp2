# 阶段 3 第 1 步交付记录

2026-10-01；worktree `yxdp2-wt-p3-s1`，分支 `feat/phase3-step1-run-context`，基线 `f4bf04bbb`。仅实施已确认总方案第 1 步。代码未提交、未推送。

完成条件：chat 与 general_run 共用查阅算法和病历证据契约；general_run 固定病历版本并逐次授权；本人/他人/admin、作废、parse/hash、跨运行引用等离线专项契约通过；运行入口保持关闭。

## 1. 改动文件及原因

以下路径相对仓库根目录。

| 文件 | 原因 |
|---|---|
| 新 `backend/app/services/patient_record_run_context.py` | 内部运行绑定、宿主 actor 加载、固定快照、逐次授权、chat/run consumer 复核及 continuation 所属 QA 上下文查找。 |
| 新 `backend/app/services/tool_runtime/patient_record_tool_catalog.py` | 五个工具的 schema、executor、required context、read effect、redaction、display 和两种 spec 投影的单一目录。 |
| `backend/app/core/database_pg.py` | 新绑定表、QA consumer 二选一、沿用 catalog 检查与有界 DDL 锁等待。 |
| `backend/app/services/patient_record_tools.py` | 抽出 `execute_context_tool` 共用原 `_EXECUTORS`；overview 使用 consumer view；chat 原封装顺序保持不变。 |
| `backend/app/services/patient_record_qa_evidence.py` | 回执增加 general_run 身份、同 consumer 校验、consumer 发布复核；候选仍不可引用。 |
| `backend/app/services/patient_record_qa_store.py` | 无 chat message_id 的 QA 终态只写 QA run，不写 chat。 |
| `backend/app/services/patient_record_sourceqa_index.py` | general consumer 的宿主授权；仍然 patient_record 域、严格单文档 requested scope。 |
| `backend/app/services/patient_record_sourceqa_reading.py` | 为 general consumer 投影 AuthorizationContext 和 shared QA frozen context，无 chat session 查询或创建。 |
| `backend/app/services/patient_record_sourceqa_service.py` | 脱离 accept/history/append_message 的 general QA adapter；复用增强执行链、持久化终态和外层交付前激活回执；支持注入 fake/replay。 |
| `backend/app/services/tool_runtime/run_tool_context.py` | 增加宿主 `encounter_context` 字段，默认空。 |
| `backend/app/services/tool_runtime/registry.py` | 病历工具严格匹配目录 spec、宿主运行身份及 deep_agent/tool_runtime_v1；无上下文时不暴露。 |
| `backend/app/services/tool_runtime/tool_authority.py` | allowlist 支持声明五个病历工具；声明本身不产生资源授权。 |
| `backend/app/services/deep_agent_tool_runtime_service.py` | 有宿主 encounter_context 时才装配声明的病历共享工具。 |
| 新 `backend/tests/unit/test_patient_record_run_context.py` | 活跃用户与权限撤销、scope/merge、固定快照、跨运行/QA 引用契约。 |
| 新 `backend/tests/unit/test_patient_record_tool_catalog.py` | 双投影一致、身份参数拒绝、候选不可引用、真实共享原文算法的 continuation、交付 gate/redaction 契约。 |
| `backend/tests/unit/test_patient_record_p2m1.py` | chat 的 start → kernel → 发布复核 → mark_returned 顺序回归。 |
| `backend/tests/unit/test_patient_record_p2m1_pg.py` | 隔离 PG 的本人/他人/admin、实际 deep_agent executor 与降权、迁移/XOR/FK/重复 DDL 检查。 |
| `backend/tests/unit/test_patient_record_sourceqa_trial.py` | general QA 的增强 partial/未经独立核验/手写提示保留、严格单文档 scope、异常终态及无 chat 写入。 |
| `backend/tests/unit/test_tool_runtime_registry_security.py` | 无上下文时不可见、伪造 spec/consumer/realm/effect 拒绝。 |

原未跟踪提示词 `prompts/phase3-step1-run-context.prompt.md` 保留未修改。

## 2. 数据结构与迁移安全性

- `encounter_run_bindings.run_id` 是 PK/FK → `general_runs.run_id`；encounter/version 是 FK；保存 context_json、created_at，建立 `(encounter_id, version_id)` 索引。内部 `bind_run` 不自行提交，由未来启动调用方在创建 run 的同一事务调用。
- `patient_record_qa_runs.general_run_id` 是可空 FK → `encounter_run_bindings.run_id`；binding_id 改可空；CHECK `(binding_id IS NOT NULL) <> (general_run_id IS NOT NULL)`。
- 原行 binding_id 必填；新增 general_run_id 默认为 NULL，因此全部满足 CHECK。保留原 binding FK 和来源回执，不迁移或改写历史回执。
- 新表/索引遵循 `metadata.create_all(checkfirst=True)`；旧表新增列、放宽 nullability、增加 FK/CHECK 都先查 catalog，已存在时不发 DDL。缺失对象沿用 250ms lock_timeout、最多 3 次重试和 savepoint。PG 测试证明旧 chat 行可迁移、二者都空/都非空被拒绝、非法 FK 被拒绝，重复检查在另一读事务持锁时发出 ALTER TABLE 0 条。
- DDL 仅在 `pharmacy_review_test` 及测试的独立 schema 验证；未迁移主库。

## 3. 两种使用方的授权与证据

chat 保留 session owner、绑定 revision、`start_context`、发布前再次 `start_context` 和 `mark_returned`。general_run 从持久化运行记录取得 user_id，每次查询当前 users 的 active/role/access_profile；RunToolContext 的缓存 is_admin 不授予权限。

两者共用 `patient_record_access` 与 `_EXECUTORS` 内核。general consumer 每次工具调用和发布复核都校验上传人/admin、encounter merge resolve、版本归属、active、可读页，以及冻结的 document/file/hash/parse/revision/page manifest。directory/structure/generation 保持绑定时快照，允许读取该固定历史 superseded 分类批次，不追随当前指针。

每个新查阅/QA consumer 创建 qa_run；source_ref/continuation 只能由宿主查询本 general_run 的来源找到原 QA 上下文，再通过 returned/user/version/parse 校验。模型不能直接指定 QA run、用户、绑定、版本或检索范围。

分类和搜索仍 `citation_eligible=false`。只有成功交付的 read_original 和 Source QA 原文 citation 可引用。general QA 回执在增强终态形成后、外层工具交付复核通过时才激活。增强字段、partial、未经独立核验、扫描与手写提示随完整 envelope 返回；事件/trace 使用目录 redaction，避免把病历正文作为预览持久化。

## 4. 线上不可达的确认

- `RunToolContext.encounter_context` 默认 None；当前唯一通用宿主构造点 `general_task_service._execute_deep_agent` 的 `RunToolContext.from_run` 未传这个字段，deep_agent 的备用构造也未传。
- 生产代码没有 `bind_run` 的调用点；本步只新增内部函数，未接启动 API、输入解析或 UI。
- builder 同时要求宿主上下文、exact 工具声明、deep_agent/tool_runtime_v1 和 host connection；executor 还会重新读取持久化 binding 和当前 actor。单独在版本里声明工具名称不能打开病历权限，已有负例契约验证。
- `git diff --name-only -- agent-runtime backend/app/services/agent_default_tool_executor_service.py backend/app/api backend/app/schemas frontend` 为空。
- gateway spec 仅供离线契约测试；未加入 Node/pi profile、grant、实际 gateway tool inventory 或 executor，未改变 pi 事务边界。

这是本 worktree 的代码可达性证据；没有部署、重启或声称线上已加载这份代码。

## 5. 已执行测试

先从 backend 用 `.venv/bin/python -c 'import app; print(app.__file__)'` 确认输出为本 worktree 的 `backend/app/__init__.py`。测试 bootstrap 禁读 `.env`，关闭 live model routing，使用私有临时 Redis 和测试存储。

最终专项命令（从 backend 执行；TEST_PG_DSN 使用本机专用 `pharmacy_review_test`）：

```sh
.venv/bin/python -m unittest \
  tests.unit.test_patient_record_run_context \
  tests.unit.test_patient_record_tool_catalog \
  tests.unit.test_patient_record_p2m1 \
  tests.unit.test_patient_record_p2m1_pg \
  tests.unit.test_patient_record_sourceqa_trial \
  tests.unit.test_tool_runtime_registry_security
```

结果：**88 tests，2.681s，OK**。包括实际 PG 和 deep_agent executor；QA 使用 fake/replay，未调用真实模型。

指定两个集合的命令：

```sh
.venv/bin/python -m unittest discover -s tests -t . -p 'test_patient_record*.py'
.venv/bin/python -m unittest discover -s tests -t . -p 'test_tool_runtime*.py'
```

首次设置 TEST_PG_DSN 后：patient **644 tests，22 errors**（18 FileNotFoundError、4 ModuleNotFoundError）；tool_runtime **202 tests，2 failures**。之后在 backend 执行相同命令，并将 PYTHONPATH 设置为本 worktree 的 backend 与根目录以满足旧测试的 `backend.tests` / `scripts` 导入：patient **661 tests，70.143s，27 errors**，全部 FileNotFoundError；tool_runtime **202 tests，0.118s，2 failures**。后者两项为 `test_tool_runtime_schema_golden` 的已有 sandbox schema golden 不匹配；独立提取 `git show f4bf04bbb:...deep_agent_tool_runtime_service.py` 中的 `_build_tool_schemas` 执行，确认 baseline schema 与当前完全相同，且都不等于 golden fixture。

缺失的历史材料：`evidence/emr-probe-2026-09-26/s{1,2,3}_mineru_table_first.json`、`evidence/m2a-real/s3.json`、`evidence/p2-sourceqa-degrade/results/` 下 Q05/Q07/Q10/Q24 的 r1/r2 和 Q20-r2。相关测试无法完成；没有将真实病历材料复制进仓库，也没有修改旧测试或 golden。

661 项集合执行后追加的异常终态专项用例已包含在最终 88 项结果中。PG、私有 Redis 和端口绑定未被沙箱阻止。隔离日志只记录 `pharmacy_review_test`；非本地网络尝试日志为空。`git diff --check` 通过。

本次日志保存在 `/tmp/yxdp2-p3-s1-{target,patient,patient-final,tool,tool-final}-tests.log`；隔离记录在相应 `/tmp/yxdp2-p3-s1-*-isolation/`。

## 6. 未做事项与未决项

未开放入口；未实施 S2 输入/外循环模型锁定、S3 报告契约、UI/报告挂回、用药清单工具；未改 Node/pi host/profile/grant 或 pi executor 事务。未读取/打印密钥、调用真实模型、重启业务服务、写主库、操作其他 worktree、提交或推送。

未发现需要扩大本步生产范围的设计问题。范围外 replay 材料与旧 golden 需在 Claude 的沙箱外全量验证中处理；本次不能宣称仓库回归全绿。

**READY：第 1 步专项契约交付。完整仓库回归与发布资格未验收。**
