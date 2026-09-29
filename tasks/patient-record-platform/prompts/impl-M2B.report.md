M2-B 已实现，**离线工程验收 READY**。未 commit、push、切换分支，未连接应用库或发送真实 OCR 请求。

- **数据表**：新增 `document_parse_pages`、`document_content_units`、`patient_record_parse_batches`；上传版本直接关联 parse run。保存完整内容、质量信号、坐标、响应制品和哈希。[数据库定义](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/database_pg.py:1549)
- **编排与续跑**：独立 `arq:patient_record_parse` 队列，并发 1，每 5 秒派发；每批独立超时 900 秒、租约 960 秒，不占用 KB worker 槽位。页面、内容单元和批次状态原子提交；租约令牌拒绝过期写入，成功页不会再次领取。[编排实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_processing.py:58)
- **重试**：失败或空正文页单独重送，最多追加两次，退避 15/60 秒；耗尽后明确为“识别失败”。手动重试只创建指定失败页任务，未完成页沿用已有任务，成功页不重跑。[提交与重试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_processing.py:253)

接口前缀为 `/api/v1/patient-records`，均绑定上传版本及所属 parse run：[接口实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/patient_records.py:476)。

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/versions/{version_id}/progress` | 上传人或管理员 |
| GET | `/versions/{version_id}/pages` | 同上，支持失败/低可信度过滤 |
| GET | `/versions/{version_id}/pages/{page_no}/content` | 同上 |
| POST | `/versions/{version_id}/retry` | 上传人 member 或管理员 |

viewer 仅可读取自己的记录；全部接口拒绝 chat_first。

**验证结果**：119 页全部持久化，5981 个内容单元逐项核对通过；覆盖中断续跑、重复投递、空正文重试、事务回滚和权限矩阵。专项 14 项、相关回归合计 125 项通过。全量 **10,396 项：91 failures、219 errors、63 skipped**；相对基线仅多出已知 5 项 `ps` 沙箱失败，其他新增失败为 **0**。[测试与差集证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2b/README.md:48)

**未核实**：真实 OCR、真实 worker 故障恢复及院内质量未验收；历史 M1 上传中没有 parse run 的记录尚未自动补解析。[交付边界](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2b/README.md:52)
---

## Claude 审核（2026-09-26）：通过

- 代码审阅：
  - 批次领取带租约令牌，写入前校验令牌，过期写入会被拒绝。
  - 每批在独立的 spawn 子进程中运行，超时即终止；未写入的页由租约回收后重新入队。
  - 失败或空正文的页改为单页批次重试，延迟 15/60 秒，最多 2 次；耗尽后标记为"识别失败"并附原因。
  - 手动重试只重置失败页。
  - 原始响应按内容寻址存为不可变制品，写入后校验哈希。
  - 读取绑定上传版本和 parse run（`bound_run`）。
- Claude 独立运行：病历相关的 6 个模块全部通过；全量 10396 个测试，与基线相比**新增失败为 0**。
- **部署缺口（上线前必须处理）**：`docker-compose.yml` 和 `docker-compose.prod.yml` 中没有 `patient-record-worker` 服务，只更新了本地开发脚本 `scripts/dev/lib-local-stack.sh`。正式部署时如果不补上，病历会一直停在"识别中"。
- 容量说明：并发数为 1，多份病历按顺序排队处理（119 页约 9 分钟），试点阶段可以接受。
- M1 阶段上传的历史记录没有 parse run，不会自动补做解析（目前都是测试数据，可以重新上传）。

## Claude 真实端到端验收（2026-09-26）

在隔离环境（真实云端 MinerU + 专用 worker）中，通过界面上传样例 3（119 页、92.5MB），并持续轮询进度接口，日志见 `evidence/m1-browser/e2e-m2b-s3.log`：

- 进度依次变化：已接收 → 211 秒处理到 24/119（部分可查阅）→ 271 秒 48/119 → 421 秒 72/119 → 481 秒 95/119 → 571 秒 119/119（其中 3 页等待重试）→ 631 秒还剩 2 页 → **661 秒可查阅：119/119 成功，失败 0 页**。
- 批次中有 3 页返回空正文，经**单页自动重试后全部恢复**（与 M2-A 实测发现的现象一致，已闭环）。
- 质量分布：低可信度 6 页，需核对 57 页，其余为较可靠，与回放结果一致。
- 第 117 页（此前在批次中返回空正文的费用明细页）读回 39 个内容单元，共 2412 个字符。
