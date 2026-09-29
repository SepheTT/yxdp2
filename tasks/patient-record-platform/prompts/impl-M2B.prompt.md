你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，M1 和 M2-A 已提交）。实施阶段 1 的 **M2-B：逐页结果持久化、分批编排、续跑、重试与真实进度**（对应计划中的 M2.3 和 M2.4）。这是高风险任务：长病历能不能完整处理完、内容会不会丢，都取决于它。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§2.2、§2.4、§2.8、§2.10、§2.12、§3.1（`document_parse_pages`、`document_content_units`）、§3.2、§3.3、§3.4（进度与重试接口），以及 §5 中的 M2
2. `tasks/patient-record-platform/prompts/impl-M2A.report.md`，尤其是末尾 Claude 的审核记录：**真实云端 OCR 在多页批次中会偶发某页返回空正文，单独重送该页即可成功**
3. `backend/app/services/patient_record_pages.py`（M2-A 的逐页解析，这里只调用它，不改变它的分级语义）
4. 现有的编排与持久化做法：
   - `backend/app/services/document_ingest_request_service.py`
   - `backend/app/services/document_parse_orchestrator_service.py`（parse run 与 IR 写入）
   - `backend/app/services/document_ir_repository_service.py`（磁盘制品）
   - `backend/app/services/patient_record_identity.py`（M1.3 的持久化任务表 + arq cron 派发模式）
   - `backend/app/worker.py`、`backend/app/kb_worker.py`（注意知识库 worker 的整项任务超时是 1800 秒）
5. `backend/app/api/v1/patient_records.py`

# 本任务范围

1. **数据表**（按计划 §3.1，只建本任务需要的）：
   - `document_parse_pages`：解析 ID + 物理页号唯一；包含状态、识别方式、质量等级与信号（含 `affects_grade`）、尺寸 / 旋转、完整内容制品路径与哈希、原始响应哈希、失败原因、尝试次数。
   - `document_content_units`：解析 ID + 单元 ID 唯一；包含页号、顺序、类型（段落 / 表格 / 图片区域 / 未识别区域）、**完整文本**、原始表格引用、坐标、质量、使用限制。
   - 为病历上传版本建立 parse run（使用 M1.1 已通用化的 `documents` 归属），并让 `encounter_versions` 关联到当前的 parse run（计划 §2.8：上传版本直接关联解析结果）。
2. **编排**：
   - 上传后**立即**开始整份解析，不等待身份确认。和 M1.3 的身份任务相互独立、互不阻塞。
   - 按页分批，批大小沿用 M2-A 的规则。**每批结果写入数据库后才算完成**，进度按已持久化的页数计算。
   - 任务要能中断后续跑：用持久化的任务 / 批次表、租约与超时回收，以及页面唯一键，保证重复投递不会重复发布。进程重启后，已完成的页**不会重跑**。
   - **不受单一任务总超时约束**：每批是一个独立作业，或由派发器逐批推进。**不得**依赖知识库 worker 的 1800 秒整项超时。选择哪个队列要说明理由；同时要避免抢占知识库摄入的并发。
   - **重试策略**：
     - 批次中某页返回空正文或失败时，**自动把该页单独重送**，最多 2 次；
     - 网络 / 服务暂时不可用时，按有限次数退避重试；
     - 仍然失败的页，最终状态为"识别失败"，并记录可读原因；
     - **失败的页绝不能被当成空白页或跳过。**
   - 手动重试接口：只重试指定的失败页或未完成页，**不重跑已经成功的页**。
3. **完整转录（计划 §2.2）**：
   - 把 M2-A 页面结果中的**全部**段落、表格、图片区域、未识别区域都写入 `document_content_units`，同时保存完整的原始响应制品及其哈希。
   - **不经过**知识库的表格安全隔离、短页置空、检索排除等逻辑，那些只能影响检索，不能影响存储和查阅。
   - 知识库原有链路保持不变。
4. **进度与读取接口**（在 `/api/v1/patient-records` 下，权限与 M1 相同：上传人或管理员可读写，viewer 只读，chat_first 拒绝）：
   - 进度：各阶段状态（已接收 / 识别中 x/N / 部分可查阅 / 可查阅），以及成功、失败、待处理、低可信度、需核对、疑似空白的页数，和最近一次更新时间。
   - 页面清单：每页的状态、等级、原因，支持按"只看失败 / 低可信度"过滤。
   - 读取某页的完整转录内容（内容单元，按顺序排列，带坐标和来源）。
   - 手动重试失败页。
   - 所有读取都**绑定上传版本和 parse run**，不依赖知识库的"当前生效版本"指针。

# 明确不做

文书切分、第三层、搜索、前端（M2.5 会另派任务）、版本合并、删除知识库链路中的任何东西。**严禁使用 MiniMax-M2.7。**

# 测试（先写测试）

- 使用 M2-A 的回放夹具（`tasks/patient-record-platform/evidence/emr-probe-2026-09-26/s*_mineru_table_first.json`）模拟 OCR，不发送真实请求：
  - 样例 3（119 页）从头到尾处理：页数完整（119 条页面记录），内容单元数量与 M2-A 的页面结果一致，没有漏页或重复。
  - **中断续跑**：模拟处理到一半进程退出，重新派发后，已完成的页不重跑（通过调用计数断言），最终完整。
  - **空正文重试**：模拟某批中某页返回空正文，单独重送后成功，最终该页成功；一直失败时，最终为"识别失败"并记录原因，其他页不受影响。
  - 重复投递不重复发布。
  - 手动重试只影响指定的页。
  - 进度数字与页面状态一致。
  - 权限矩阵（沿用 M1 的测试方式）。
  - 知识库的 canonical 摄入回归测试保持通过。
- 运行环境：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

- 完成后跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许新增失败。已知情况：沙箱中与 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 偶发失败。

# 纪律

不要 commit、push 或切换分支；不连接应用库或 `pharmacy_review_prp_dev`；不发送真实 OCR 请求；只改必需的文件；每个判断附 `路径:行号`；证据放到 `tasks/patient-record-platform/evidence/m2b/`。

# 最终回复

用中文写明：
- 数据表
- 编排方式：队列、派发、租约、续跑
- 重试策略
- 接口列表（方法、路径、权限）
- 如何保证不丢页、不重跑
- 测试统计与全量比对结果
- 风险与未核实事项
