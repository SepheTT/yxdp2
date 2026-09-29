你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `7ec494301`）。实施阶段 1 的 **M5-A：M5 的后端部分**（M5.1 版本选择、M5.2 合并候选、M5.3 合并事务、M5.5 知识库与历史保护）。界面（M5.4）另派任务，**本任务不改前端**，但要为界面提供清晰的接口。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§2.8、§2.9、§2.12，§3.1 中的 `encounter_merges` / `encounter_lifecycle_events` / `encounter_versions`，§3.4 中的接口组，§4.8、§4.9，§5 中的 M5（含浏览器验收要求）
2. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` 中与版本、合并、作废相关的决定
3. **现状（先读懂，再动手）**：
   - `backend/app/api/v1/patient_records.py`：M1 已实现上传、身份确认（包括"保存为已有就诊的新版本"）、版本作废与恢复、整条病历作废，以及权限检查 `_reader` / `_writer` / `_version`；
   - `backend/app/core/database_pg.py`：病历相关表；
   - M2–M4 的内容接口（页面、文书、搜索、表格、事实）是怎样绑定上传版本的。
   - 先写一份现状清单：M5 要求的每一项，哪些已经有了、哪些缺失、哪些有问题。再按清单补齐。**已经完成的部分不要重写。**

# 要做的事

**M5.1 版本选择**

- 同一次就诊多次上传，每次上传都形成新版本，内容相同也不例外；同一请求的重试靠幂等键合并。
- 区分"最新上传"和"默认可读版本"。默认可读版本指最新的、有效的、并且第二层可读的版本。新版本还在处理或处理失败时，默认仍指向旧的可读版本，**不能覆盖旧版本**。已作废的版本不参与默认选择。
- 版本列表接口返回：上传时间、上传序号、处理状态（识别、目录、分类信息）、是否有效、是否为默认。**不暴露内部的整理批次。**
- 所有内容接口都绑定到明确的版本。省略版本时，只在入口解析一次默认版本。历史版本的读取要重新检查当前权限；缺失的内容要明确报错，**不能退回最新版本**。

**M5.2 合并候选**

- 只在**同一上传人**的有效就诊之间给出候选，依据是身份号码匹配规则：病案号 + 住院次数 → 住院号，同医院或同来源。
- 同号但住院次数或日期冲突的，只作提示，不作为可合并候选；同名不同人的，不作为候选。
- 已作废的就诊不作为候选。

**M5.3 合并事务**

- 由用户确认合并：把来源就诊合并进目标就诊，保留全部上传版本、号码、确认依据和原始 ID。
- 写入 `encounter_merges` 记录，内容包括来源、目标、确认人、理由、合并前的 revision 和时间。
- 提交时重新校验权限、上传人、身份和双方的 revision：
  - **管理员也不能跨上传人合并**；
  - 禁止循环合并；
  - 并发时靠 revision 冲突让后提交的一方失败。
- 旧就诊 ID 要能通过合并记录解析到目标（例如旧链接访问时返回重定向信息）。**不改写历史出处**；不拼接 PDF，不混合两个版本的事实，不对医嘱去重。
- 合并可以撤销吗？计划未要求撤销，**一期不做撤销**。在报告中说明你的判断。

**M5.5 知识库与历史保护**

- 知识库的删除、重置、重新解析操作不能影响病历的原件、制品和内容。参考 `document_rag_reset_service.py` 中已登记的保护项，补齐 M4 新增的表和制品，例如事实批次、录制文件、覆盖检测结果。
- 已作废的数据仍然受引用保护，不被清理。
- 作废新版本后，旧的有效版本仍然可读；整条病历作废后，默认列表中隐藏；恢复后保持原 ID、哈希和进度。

# 测试（先写测试；使用真实测试库）

- 版本：
  - 重复上传产生新版本；
  - 新版本失败或处理中时，默认版本仍是旧的可读版本；
  - 作废新版本后退回旧版本；
  - 历史版本链接读取的仍是原内容；
  - 缺失的内容明确报错。
- 合并：
  - 同上传人可以合并；
  - 不同上传人合并被拒绝，**管理员也被拒绝**；
  - revision 冲突时失败；
  - 禁止循环合并；
  - 旧 ID 能解析到目标；
  - 合并后版本、号码、事实和出处都不变。
- 保护：
  - 知识库重置不影响病历；
  - 作废后恢复，ID、哈希和进度都不变。
- 权限：所有新接口都先拒绝 `chat_first` 和无权用户。

开发时只跑改动涉及的测试和病历模块，**不要跑后端全量测试**。病历模块的跑法如下：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

另外运行 `test_document_rag_reset*` 等与知识库保护相关的测试。

# 纪律

- 不要 commit、push 或切换分支；不启停服务；不连接 `pharmacy_review_prp_dev`；不发真实模型或 OCR 请求；不读 `.env`；不改前端。
- 启动时补字段和索引，必须沿用刚修好的"先检查、存在就跳过"方式（见 `database_pg.py` 中的相关辅助函数）。
- 证据放到 `tasks/patient-record-platform/evidence/m5a/`。

# 最终回复

用中文写明：

1. 现状清单：哪些已有、哪些新增；
2. 接口列表：方法、路径、权限，以及请求和响应中的关键字段，供界面任务直接使用；
3. 默认版本的选择规则；
4. 合并的规则和事务语义；
5. 保护项的补充情况；
6. 测试统计。
