**M1.2 与 M1.5 后端已完成**，未 commit、push 或切换分支；测试仅连接指定的 `pharmacy_review_prp_test`。

### 改动文件

- [patient_records.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/patient_records.py:22)：新增上传、版本原件与页图、列表详情、作废恢复接口。待确认身份的上传保持 `encounter_id=null`，响应标记 `awaiting_identity_confirmation`；生命周期状态独立使用 `active/voided`。
- [main.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/main.py:485)：注册病历路由。
- [library_file_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/library_file_service.py:105)：从资料库列表及按文件 ID 读取中排除病历来源；重复文件清理原有来源白名单也不包含该来源（[第 629 行](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/library_file_service.py:629)）。
- [test_patient_record_api.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_patient_record_api.py:1)：新增 5 项隔离测试。

### API

所有路径均以 `/api/v1/patient-records` 开头。所有接口拒绝 `chat_first`；普通用户和 `viewer` 仅能读取本人记录，管理员可读取全部记录并按上传人筛选。

| 方法 | 路径 | 权限 |
|---|---|---|
| POST | `/uploads` | 本人 `member`、管理员 |
| GET | `/versions`、`/versions/{id}` | 本人、管理员；`viewer` 只读 |
| GET | `/versions/{id}/original`、`/versions/{id}/pages/{page}.png` | 同上，逐次检查权限 |
| GET | `/encounters`、`/encounters/{id}`、`/encounters/{id}/versions` | 同上 |
| POST | `/versions/{id}/void`、`/versions/{id}/restore` | 本人 `member`、管理员；校验版本 revision |
| POST | `/encounters/{id}/void` | 本人 `member`、管理员；校验就诊 revision |

作废的旧链接仍可读取；详情返回 `voided`，PDF 和页图响应携带 `X-Patient-Record-Voided`。作废与恢复保留原 ID，并写入生命周期事件。

### 测试与基线

测试输出和逐行比对保存在 [m1.2-m1.5 证据目录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.2-m1.5/)：

- 先写测试的失败记录：`Ran 4 tests`，`FAILED (errors=3)`。
- 最终专项测试：`Ran 5 tests`，`OK`。
- 最终全量：`Ran 10326 tests in 183.734s`，`FAILED (failures=91, errors=219, skipped=63)`。
- 与基线 306 条失败逐行比对：**305 条复现、1 条未复现；额外 5 条均为本沙箱禁止执行 `ps` 所致的进程回执失败**。相关实现调用 `ps` 读取启动时间（[document_distillation_process_identity.py:70](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/document_distillation_process_identity.py:70)）。未发现本次改动导致的新增失败。

### 风险与未核实事项

100MB 测试验证了底层保存使用有界分块读取；尚未用真实 100MB PDF 完成端到端 HTTP 上传。未连接应用库，也未验证真实病历样例或浏览器流程。身份确认、解析和前端属于后续任务。
---

## Claude 审核（2026-09-26）：修复后通过

首轮审核发现两个问题，已交给 Codex 通过 `impl-M1.2-fix1` 修复：

1. 通用去重逻辑（`upload_service.py:390`）以及另外 7 处通用文件路径只排除了 `external_facade`，没有排除病历渠道。后果是同一用户在资料库上传同一份 PDF 时，会复用病历文件。修复方式：新增共享常量 `core/private_file_sources.py`，统一排除两类私有渠道。
2. 病历上传受通用 100MB 上限约束，而 119 页样例已有 92.5MB。修复方式：新增病历专用上限 `PATIENT_RECORD_MAX_FILE_SIZE_BYTES`，默认 1GB，通用上传的上限不变。

Claude 独立验证：

- 病历相关专项测试 18/18 通过。
- 全量 10330 个测试，与基线相比只多出 1 条"新增失败"：`test_medication_order_safety_readiness_scripts` 中的一条用例。该模块单独运行时，无论是否包含本次改动，连续 3 次和 2 次都全部通过；在全量运行中失败的用例每次都不同，属于测试顺序互相干扰导致的不稳定，与本次改动无关。
- 已确认：事务由 `get_db` 统一提交；权限在每个接口中都做了检查；幂等处理使用 advisory 锁。
