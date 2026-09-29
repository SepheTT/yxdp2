你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`；M1、M2 已完成）。实施阶段 1 的 **M3.1：两步文书切分（先定边界，再判类型）**，以及 M3.2 中与之配套的按版本读取。这是整个病历中心难度最高、风险最大的一部分。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§2.6、§2.7（其中关于模型调用的约束）、§2.8、§3.1、§3.2（`document_structure_nodes`）、§5 中的 M3
2. `tasks/patient-record-platform/emr-sample-parse-probe-2026-09-26.md`：三份样例的实际文书构成，以及**旧切分器的失败方式**（未知文书被吞并、同一页有多张检验单、连续护理记录被页眉拆成 17 段）
3. `tasks/patient-record-platform/doc-engine-reuse-assessment.md` 的 Q4
4. M2 的产出：
   - `backend/app/services/patient_record_processing.py`（`document_content_units`）
   - `backend/app/services/patient_record_reading.py`（阅读视图：所选来源的块按阅读顺序排列，水印放在 `other_text`）
5. 现有结构表示：`backend/app/core/database_pg.py` 中的 `document_structure_annotations` / `document_structure_nodes`（约第 1509 行起），以及 `backend/app/services/document_structure_annotation_service.py`（只作参考）
6. 模型调用：`backend/app/llm/client.py`（`call_structured_exact`、回退分支）、`backend/app/services/llm_registry_service.py`（任务路由）、`backend/app/services/patient_record_identity.py` 中的 `model_candidates` / `validate_model_meta`（M1.3 的做法）、`backend/app/core/forbidden_models.py`

# 硬约束

- **不得**以 `backend/app/services/document_section_service.py`（旧正则切分器）或 `chart_*` 作为权威。可以参考它的文书类型词表，但它的切分算法已被证明不适用（"不认识就并到前一份"）。
- **边界与类型分开处理**。认不出类型的文书单独成份，类型记为"未识别"；拿不准的边界单独标记为"边界待核对"，**不能默认并入前一份**。类型判断不得反过来修改边界。
- 一页可以包含多份文书（例如一页贴着多张检验单），一份文书也可以跨很多页。**连续的护理记录不能仅因为重复的页眉就被拆开。**
- 每个正文块或表格**恰好归属一份文书**；页眉、页脚、水印等另外标记角色；**未覆盖的内容必须为 0**。程序要自动校验覆盖范围、重叠情况和顺序。
- 切分结果作为可以重新生成的结构注释保存，**不修改**第二层的原始转录。
- **模型**：所有病历相关的模型任务（本任务新增的边界判断、类型判断，以及 M1.3 已有的 `patient_record_identity_v1`）**必须路由到 `qwen3.8-27b`**（用户指定，不使用 deepseek）。
  - 在代码中按任务名写入 `llm_task_routing`，做法参考 `main.py` 启动阶段的 `ensure_document_*_task_route`，保证正式环境也生效。
  - 如果登记表中没有 `qwen3.8-27b`，**明确报错并停止相关任务，不得悄悄回退到其他模型**。
  - **不修改全局默认模型。**
  - thinking 模式的处理方式请参考 `backend/app/services/source_qa_service.py` 中对 qwen 的要求，并说明你的选择。
  - 模型结果必须经过 `validate_model_meta` 同类的校验，mock 和回退结果不得发布。
  - 严禁使用 MiniMax-M2.7。
- 不能把整份长病历一次送给模型：按有重叠的块窗口处理，跨窗口的边界要单独处理。

# 本任务范围

1. **边界识别**：以第二层阅读视图的块为输入，按页面顺序排列。
   - 边界候选来自多种信号：页首或块首的标题形态（居中、字号大、标题词）、版式重新开始（新的表头 / 抬头）、日期与签名、表单变化、续页标记（例如"第 2 页""续"），以及同一页内出现多个独立的抬头区域。
   - 用程序生成候选，由模型对"新文书 / 续篇"做判断，输入为有重叠的上下文窗口。
2. **类型判断**：模板标题明确时用规则判断，其他情况由模型判断（例如入院记录、首次病程记录、日常病程记录、查房记录、手术记录、出院记录、死亡记录、医嘱单（长期 / 临时）、检验报告、检查报告、护理记录、体温单、知情同意书、各类告知书、费用清单、病案首页、会诊记录、麻醉记录等），无法判断的记为"未识别"。**类型体系需要说明**，以通用病历文书为准，不做专科化。
3. **持久化**：扩展 `document_structure_nodes`，或者新建病历文书表（如果选择新建，需要说明理由），记录每份文书的起止单元、页码范围、类型及来源（规则 / 模型）、边界状态（确定 / 待核对）以及覆盖校验结果。结果绑定到上传版本和 parse run。
4. **编排**：M2 的逐页识别全部结束（可查阅）之后，自动进入"整理文书目录"阶段。
   - 使用病历专用队列，按窗口分批，支持续跑；失败时有明确状态，并且不影响已可查阅的第二层内容。
   - 进度接口中增加这一阶段的状态。
5. **接口**：
   - 文书目录：列出每份文书的类型、页码范围、起止单元、是否待核对。
   - 读取某份文书的内容：按单元顺序，可以跨页。
   - 两个接口都绑定上传版本，权限与 M1 一致。

# 明确不做

表格查看界面、搜索、第三层、前端（另外派任务）、合并。

# 测试（先写测试）

- 测试不能依赖真实模型：模型调用用"按规则可复现的替身"模拟，但**替身不能硬编码样例答案**，要能验证流程与约束。
- 使用 M2 回放生成的真实内容单元（三份样例）做结构性断言：
  - 覆盖率 100%，没有重叠，顺序单调；
  - 类型未知的文书不会并入前一份（构造一段"未知表单"插在两份已知文书之间来验证）；
  - 同一页有两个独立抬头时，能切成两份；
  - 页眉重复的连续多页护理记录合并为一份（用样例 3 第 56–114 页验证）；
  - 模型路由缺少 `qwen3.8-27b` 时明确失败；
  - mock 或回退结果被拒绝；
  - 中断后可以续跑。
- 跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许出现新增失败（已知情况：沙箱中与 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 偶发失败）。
- 运行环境：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

- 另外提供一个命令行入口：对指定上传版本（或 parse run），用**真实模型**跑一次切分，并输出目录 JSON。真实运行由 Claude 在隔离环境中完成。

# 纪律

不要 commit、push 或切换分支；不连接应用库或 `pharmacy_review_prp_dev`；不发送真实模型或 OCR 请求；证据放到 `tasks/patient-record-platform/evidence/m3.1/`。

# 最终回复

中文，写明：
- 数据结构
- 边界信号与判断流程
- 类型体系
- 模型路由的实现方式（包括 qwen3.8-27b 的登记方式和 thinking 模式的处理）
- 覆盖校验的方法
- 编排方式与进度
- 接口列表
- 测试统计与全量比对结果
- 风险
