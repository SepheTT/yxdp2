你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，M1 已完成）。现在实施阶段 1 的 **M2-A：逐页识别策略与统一的"页面解析结果"（对应计划中的 M2.1 和 M2.2）**。这是高风险任务：它决定病历内容会不会丢、会不会错。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§2.2、§2.3、§2.4、§2.5、§2.13，以及 §5 中的 M2
2. `tasks/patient-record-platform/emr-sample-parse-probe-2026-09-26.md`：三份真实样例的特征
3. `tasks/patient-record-platform/doc-engine-reuse-assessment.md` 的 Q3，包括末尾 Claude 的核对记录
4. `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md` 中的 B1：**PDF 文字层的阅读顺序是乱的**，这是 M1 的教训
5. 现有代码：
   - `backend/app/parsing/pdf_router.py`、`vlm_ocr_parser.py`（逐页选择、批次、页号映射、`structured_content`）、`fast_parser.py`、`types.py`
   - `ocr-adapter/app/backends/mineru_common.py`
   - `backend/app/services/patient_record_identity.py` 中的 `_read_page`：M1 已经实现了"扫描页判定"和"单页 OCR 授权"，可以复用或提炼，但不要破坏 M1

# 本任务范围

实现一个**病历专用的逐页解析模块**，例如 `backend/app/services/patient_record_pages.py`（名字可以自定，需说明理由）。输入一份病历 PDF，输出每一页的统一"页面解析结果"。**本任务只产出结果，不负责持久化和任务编排**（那是 M2-B）。

1. **页面解析结果**：字段按计划 §2.3，至少包括
   - 物理页号（从 1 开始）、页面尺寸、旋转角度与坐标变换
   - 页面状态：成功 / 低可信度 / 疑似空白 / 失败
   - 识别方式、解析器及策略版本
   - 文字层原文、OCR 原文、选用的内容及选用理由
   - 块列表：类型、顺序、文字、位置、来源方式
   - 表格：原始结构（HTML 或行列、合并关系）、表级位置、结构问题
   - 图片区域与未识别区域
   - 质量信号、质量等级及其原因
   - 原始响应的哈希

   用 Pydantic 或 dataclass 定义清楚，并写明版本号。

2. **逐页策略**（按计划 §2.3 的表格）：
   - **电子正文页**：使用 PyMuPDF 文字层，块带坐标。**块的阅读顺序按页面上的位置重排**（从上到下、从左到右，要处理好多栏布局），不能直接用文字层原有的顺序。
   - **电子页含表格或正文图片**：保留文字层的块作为**权威数值**；同时可以对该页补做 OCR，拿到表格结构（HTML 单元格和表级 bbox），两份都保存，并标注"结构来自 OCR、数值尚未对齐"。**不要**用 OCR 的数字替换文字层的数字（对齐留到 M3）。表格的判定方式需要说明，并用样例 1 的第 24 页检验单、第 28 页医嘱单验证。
   - **扫描页**：**不能按字数判定**。样例 2 每页有约 80 字的水印文字层，按字数会被误判为电子页。要综合考虑图片覆盖面积、文字是否集中在少数重复片段等因素。扫描页走 OCR。
   - **横向或旋转的页面**：记录旋转变换，确保坐标能映射回原页。
   - **疑似空白页**：结合图片和文字判断；拿不准时照样识别。
   - OCR 失败的页：状态记为失败，并附可读原因；**不影响其他页**。
3. **OCR 调用**：
   - 通过现有的 OCR 适配器入口调用（先读 `pdf_router` / `vlm_ocr_parser`，复用现有入口，不新写 HTTP 客户端）。
   - 把需要 OCR 的页**组成子 PDF 按批发送**，批大小参考现有的 `BATCH_MAX_PAGES`，并正确映射回物理页号。
   - **不设总页数上限**，不使用任何截断模式。
   - 调用前必须检查病历 OCR 传输授权（`patient_record_processing_policy`，M1.3 已有的 `_authorize_transmission`）。未授权时，扫描页状态记为失败，原因为"OCR 未授权"，**不能悄悄当作空白处理**。
4. **质量等级**（计划 §2.5）：较可靠 / 需核对 / 低可信度 / 识别失败 / 疑似空白。
   - 至少实现这些信号：只识别到水印、正文图片面积大但识别出的文字很少、疑似手写（可以用 OCR 返回的特征或文字形态做启发式判断，需说明依据）、页号映射异常、文字层与 OCR 的数字冲突（只在两者都有时判断）。
   - 硬风险不能被其他信号抵消。
   - 保存信号原值和触发原因；**不输出百分比准确率**。
5. **命令行工具**：例如 `python -m app.services.patient_record_pages <pdf> --out <json>`，用于对真实 PDF 跑出结果。Claude 会用它在开启云端 MinerU 的隔离环境中验收三份样例。

# 明确不做

持久化到数据库、任务编排、续跑、进度、第二层入库（M2-B）、前端、文书切分、第三层、搜索。**严禁使用 MiniMax-M2.7。**

# 测试（先写测试，并且必须使用真实样例）

- 样例 1（`docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf`，仓库内）：直接解析文字层。断言：
  - 49 页全部有结果
  - 第 34、35、49 页被判为需要 OCR 或疑似空白（这几页没有文字层）
  - 第 24 页、第 28 页被识别为含表格
  - 按位置重排后，第 28 页的块顺序中"长期医嘱单"标题排在表格内容之前
- 扫描页：用 `tasks/patient-record-platform/evidence/emr-probe-2026-09-26/` 下保存的**云端 MinerU 真实返回**（`s2_mineru_table_first.json`、`s3_mineru_table_first.json`，其中有 `metadata.structured_content`）作为 OCR 回放夹具，模拟 OCR 调用（不要发真实网络请求）。断言：
  - 样例 2 的水印页被判为扫描页并走 OCR
  - 样例 3 中只有水印的空白页（例如第 9、21、24、33 页）被标为疑似空白或低可信度，不能当作正常正文
  - 样例 3 的手写护理记录页（例如第 57 页）被标为需核对或低可信度
- OCR 未授权时，扫描页状态为失败，原因明确。
- 批次页号映射：打乱批次顺序后，页号仍然正确。

运行环境：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

完成后跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许出现新增失败。已知情况：沙箱中与 `ps` 相关的 5 条失败；`test_medication_order_safety_readiness_scripts` 在全量运行中偶发失败。

# 纪律

不要 commit、push 或切换分支；不连接任何应用库；不向外部发出真实 OCR 请求；不修改知识库现有的解析行为（如果需要复用现有函数，只能新增参数或新增函数，且默认行为不变）。证据放到 `tasks/patient-record-platform/evidence/m2a/`。

# 最终回复

用中文写明：
- 模块和数据结构
- 各类页面的判定规则及依据
- OCR 分批方法
- 质量信号和等级规则
- 三份样例（用回放夹具时）的逐页状态统计，包括各类页面的数量
- 测试统计与全量比对结果
- 风险与未核实事项
