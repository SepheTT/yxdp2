你是资深后端工程师。你在仓库工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）中实施**阶段 1 的 M1.1：最小通用文档归属**。这是高风险任务：共用数据表改造一旦出错，就会破坏现有知识库。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：重点读 §2.1、§2.8、§2.12、§3.1、§3.2、§3.3、§5 的 M1
2. `tasks/patient-record-platform/doc-engine-reuse-assessment.md`：Q2（归属耦合清单）
3. `AGENTS.md` 的 Decision and Execution Standard
4. `backend/tests/README.md`：测试隔离方式

# 本任务范围（只做这些）

1. 在 `backend/app/core/database_pg.py` 中新增以下表（字段以计划 §3.1 为准，只建 M1 需要的字段，不预建 M2–M5 的表）：
   - `documents`
   - `encounters`
   - `encounter_identifiers`
   - `encounter_identity_confirmations`
   - `encounter_versions`：含 `active/voided` 状态和 revision
   - `encounter_lifecycle_events`
2. 共用引擎归属通用化，目标是让"病历上传版本"也能成为文档来源：
   - `document_ingest_requests.source_document_id`、`document_parse_runs.source_document_id`（包括初始化 DDL 中 `fk_document_parse_runs_source_document` 这段，约在 `database_pg.py:5761`）、`document_structure_annotations`、`document_structure_repairs` 的来源外键，改为指向 `documents`。
   - `document_retrieval_projections`、`kb_chunks` **不改**，它们属于阶段 2。
3. 知识库文档与 `documents` 一一对应，**既有 `kb_documents.doc_id` 保持不变**。推荐做法：KB 文档的 `documents.document_id` 直接等于其 `doc_id`。
   - 存量数据回填：初始化时为已有的 `kb_documents` 补齐对应的 `documents` 行，重复运行时要幂等。
   - 新增数据：**每一条插入 `kb_documents` 的代码路径，都必须保证对应的 `documents` 行同时存在**。你必须二选一：
     - 用 `grep` 穷举全部插入点，在报告中逐一列出 `路径:行号`
     - 或采用数据库层面的保证（例如触发器）并说明理由

     两种方式都必须有测试证明。
4. 初始化必须**可重复运行、可在已有数据库上升级**：删除旧外键、添加新外键都要幂等，并且要防止下次启动时旧 DDL 把旧外键加回来。
5. 不改变知识库任何现有行为：摄入、解析、检索、权限、生命周期清理全部保持不变。病历的业务适配（读取、状态回写）属于后续任务，本任务不做。

# 明确不做

上传接口、身份识别、前端、解析流水线改造、检索、第三层、作废接口逻辑（只建表）、删除任何旧代码。**严禁使用或配置 MiniMax-M2.7。**

# 测试（先写测试，再改实现）

新增单元测试，至少覆盖以下内容：
- 在全新数据库上初始化两次，结果一致（幂等）
- 在带有旧外键和存量 KB 数据的数据库上初始化：完成回填，外键已切换，数据数量和 ID 不变
- 知识库新建文档时，自动存在对应的 `documents` 行
- 病历归属的 document 可以被 parse run / ingest request 引用
- 非法引用（不存在的 document）被外键拒绝

运行方式（必须用这个测试库和解释器）：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

新测试全部通过后，再运行与知识库摄入、解析、文档结构、检索相关的现有测试模块（用 grep 找出相关的 `test_*.py`），在报告中列出运行了哪些、结果如何。

# 全量回归（必须做）

改动前的基线：全量 10311 个测试中，已有 306 条失败或出错，清单见 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt`。完成后请用同样的环境变量跑全量：

    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'

然后与基线清单逐行比对。**不允许出现基线之外的新失败**；如果出现，要么修复，要么证明它与本次改动无关（给出证据）。报告中写明总数和比对结果。

# 纪律

- 只修改完成本任务所必需的文件；**不要 git commit，不要 push，不要切换分支**。
- 不要连接或修改 `pharmacy_review` 这个应用数据库，只使用上面的测试库。
- 对现有代码的每个判断都要附 `路径:行号`。

# 最终回复（会被保存为报告）

用中文写，包含：
1. 改了哪些文件，每个文件改了什么
2. `kb_documents` 插入点清单（或数据库层保证方案）及其证据
3. 新增测试的列表和运行结果（贴出最后的统计行）
4. 运行过的现有测试模块及结果
5. 你认为仍存在的风险，以及没有核实的事项
