你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`；M1、M2、M3 已提交）。实施阶段 1 的 **M4-A：第三层（按七个维度整理事实）的后端部分**，即计划中的 M4.1 事实契约、M4.2 全量整理、M4.3 来源门禁、M4.4 内部批次发布，以及供界面读取的只读接口。**本任务不做前端**；界面（M4.5）另派任务。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§1.4、§1.5（"第三层""关键事实""出处"三行）、§2.7（全文）、§2.8、§3.1（`encounter_fact_*` 四张表）、§3.4（"分类信息"一行）、§4.7（七维度部分，了解界面需要哪些数据）、§5 中的 M4
2. `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`：与第三层、出处、模型相关的决定
3. 现有实现（先读懂，再照同一套模式写）：
   - `backend/app/services/patient_record_structure.py`、`backend/app/services/patient_record_structure_storage.py`：M3.1 文书整理。它的持久化模式包括租约、分步推进（`advance`）、完整后校验覆盖再发布（`publish`）、输入哈希 `manifest`、失败码白名单、`pending()` 补建，M4 应沿用同一套模式。文书 ID 的格式为 `structure_id:序号`。
   - `backend/app/services/patient_record_models.py`：病历模型路由。固定使用 **qwen3.8-27b**、关闭 thinking、`call_structured_exact`，拒绝 mock 和各种回退，写入审计。
   - `backend/app/services/patient_record_reading.py`：阅读视图（`units` 为选用来源；`other_text` 为水印等，不参与整理；表格的 `table_rows`、`structure_defect`）
   - `backend/app/services/patient_record_search.py`：从表格结构中提取纯文本和行列
   - `backend/app/services/patient_record_processing.py`：页面质量等级；`schedule_run` 中衔接文书整理的位置；`progress`
   - `backend/app/patient_record_worker.py`：队列、`max_jobs=1`、派发方式
   - `backend/app/api/v1/patient_records.py`：权限（`_reader`／`_version`／`_parse_binding`）和响应头
4. 真实回放数据：`backend/tests/unit/test_patient_record_pages.py` 中的 `sample()`、`FIXTURES`、`ReplayOCR`，以及 M3.1 测试（`test_patient_record_structure*.py`）构造文书输入的方式。

# 要解决的问题（大白话）

一份病历有几十到几百页。整理完成后，用户（以及以后的问答和 skill）要能按七类直接拿到"这份病历里有哪些诊断、用了哪些药、查了哪些化验、结果多少"，而且每一条都能点回原页核对。硬要求有三条：**不漏**、**不编**、**不静默丢失**。

# 设计要求

## 1. 事实契约（M4.1）

七个维度：`basic_info` 基本信息、`diagnosis` 诊断、`medication_order` 医嘱／用药、`lab_result` 检验、`exam_report` 检查报告、`vital_sign` 生命体征、`procedure` 手术／操作。每个维度定义明确的 Pydantic 字段（放在新模块中，例如 `patient_record_fact_schema.py`）。共同规则如下：

- **原值必存**：数字、剂量、单位、日期一律先保存原文字符串。标准化值（数值、单位、ISO 日期）与原值并存；无法标准化时留空，**不猜，不补零**。
- 日期记录精度，取值为 `datetime`／`date`／`month`／`unknown`。原文没有时间就不补时间。
- 检验：项目名、结果原值、单位、参考范围原文、原文异常标记（↑↓、H、L 等，不自行判断异常）、报告时间／采样时间（如有）、报告标识（如有）。
- 医嘱：长期或临时、开始和停止时间原值、原文名称、剂量、单位、途径、频次；输液组合**只按原文明确的组合符号或关系记录**，看不清时标为"组合关系不明确"。**不推断执行状态。**
- 诊断：原文、编码（如有）、类别（入院、出院、门诊、术前、术后、其他），以及原文明确写出的"疑似"或"排除"属性。
- 检查报告：项目、所见原文、结论原文、时间。
- 生命体征：项目、数值原值、单位、时间。
- 手术／操作：名称、日期、原文中明确记录的字段。
- 质量状态 `quality`：
  - `confirmed`：来源页的等级为较可靠，或者是电子版文字层。
  - `needs_review`：来源页为需核对或低可信度；或者字段对应不确定、组合关系不明确；或者在表格有结构缺陷时，由模型对应出的列。
  - 待核对的事实同样发布，但不能冒充已确认的事实。
- **稳定事实 ID**：由"维度 + 来源单元 ID + 行号 + 字段指纹"做哈希得到。同一输入重跑时，ID 不变。
- 重复条目和多条来源全部保留，不去重合并。

## 2. 全量整理（M4.2）

- 输入：**已完成**的文书目录（M3.1 结果），以及该版本解析结果的阅读视图单元（只用选用来源的 `units`，不用 `other_text`）。
- **处理清单**：以"文书 × 块段"为单位建立工作项（对应表 `encounter_fact_work_items`）。
  - 长文书按字数窗口切分；长表格按行窗口切分，每个窗口都重复带上表头。
  - 窗口交界的块或行只能属于一个窗口，不能重复，也不能遗漏。
  - 每个输入单元（包括表格的每一行）都要登记最终状态：`extracted`（抽到事实）、`no_fact`（确认没有相关事实，例如签名行、空白行）、`needs_review`、`failed`。**空数组不能自动当作完成。** 由模型判定的 `no_fact` 必须是模型对该单元的明确表态。
- **规则优先**：
  - 结构可靠的表格（医嘱单、检验单、体温单等）由模型只做一次"表头 → 字段"映射（每张表或每个表头签名做一次），然后由规则逐行生成事实。数值和单位直接从单元格原文取，**不让模型复述数值**。
  - 有结构缺陷的表格，改用逐行文字交给模型，结果全部标为 `needs_review`。
- **模型负责语义部分**：叙述文字（病程、入院记录、出院记录等）中的诊断、用药、操作、检查结论，按窗口交给模型抽取。每条事实必须返回：来源单元 ID、**原文逐字摘录**，以及每个字段在摘录中对应的原文片段。
- **已知难点**，必须覆盖，并各有测试：
  - M2 的 OCR 会把同一页上粘贴的多张检验单合成一个块或一张表。整理时要按报告标识或报告时间，把它们拆回各自的报告，不能把两张化验单的结果混为一张。
  - 连续的护理记录、体温单是长表格，需要跨很多页。
  - 医嘱单中的组合符号（┐┘ 等）。
- 模型任务：在 `patient_record_models.py` 的 `TASKS` 中新增任务名，例如 `patient_record_fact_table_map_v1`、`patient_record_fact_extract_v1`。沿用同一套路由、审计和禁止回退的做法，并关闭 thinking。**禁止 MiniMax-M2.7 和 MiniMax 端点。** 不改全局默认模型，不新增 Agent 循环。
- **性能**：对 119 页的样例，整理必须能在合理的调用次数内完成。提示词中请估算三份样例各自的模型调用次数：规则能完成的，不调用模型。

## 3. 来源门禁（M4.3）

每条事实写入前做确定性校验，不通过就不发布，这条事实所在的单元登记为 `failed` 或 `needs_review`，并给出原因码：

- 来源单元 ID 必须存在于本次输入，页号、表格和行号要对得上；
- 摘录必须是来源单元原文的**子串**（比较时只允许做空白规范化，不允许其他改写）；
- 每个非空字段的原值必须出现在摘录中（规范化方式同上）；
- 标准化值必须能从原值推出（例如数值能从原值字符串解析出来；单位原样取自原文）；
- 模型结果来自 mock、回退或 schema 回退时，整个工作项失败。

## 4. 内部批次发布（M4.4）

- 表：`encounter_fact_generations`（批次、上传版本、解析和文书结果身份、输入哈希、模型与规则版本、状态、覆盖统计）、`encounter_facts`、`encounter_fact_sources`、`encounter_fact_work_items`。实施前先核对命名冲突。
- 触发：文书目录完成后自动排队（参照 `schedule_run` 衔接文书整理的方式），使用同一个病历 worker 队列。另外补一个 `pending()`，用于补建已完成文书目录但还没有事实批次的版本。
- **发布是原子的**：只有全部工作项到达终态、覆盖校验通过（每个输入单元和每个表格行恰好有一个终态）之后，才在一个事务里把该上传版本的"当前事实批次"切换过去。失败或中途中断时，不能覆盖已发布的旧批次；旧批次和它的来源保留，不删除。
- 输入（解析结果、文书目录或规则版本）发生变化时，新建批次，旧批次标为 superseded（沿用 M3.1 的写法）。
- 有工作项失败的批次仍可以发布，但批次上要带失败清单，界面据此显示"以下内容未能整理"。**失败内容不得静默省略。**
- 进度：在进度接口里增加 `facts` 阶段，内容包括状态、已完成和总工作项数、失败数。
- 提供 CLI，例如 `python -m app.services.patient_record_facts_storage --version <version_id> [--once]`，供 Claude 在开发环境里用真实模型跑三份样例（你**不要**自己运行它）。

## 5. 只读接口

权限、版本绑定和响应头与 M3 完全相同，先拒绝无权用户：

- `GET /versions/{version_id}/facts/summary`：各维度的条数、待核对条数、批次状态、失败清单（页号和原因的大白话说明）。尚未开始、处理中、失败三种情况要能区分。
- `GET /versions/{version_id}/facts?dimension=&page=&needs_review_only=`：分页返回，每条附来源（文书 ID 和类型、页号、单元 ID、行号、摘录、能否精确框选）。
- 检验额外提供一个便于画时间表的视图，或者在返回中带上足够的字段，让前端能分组：只有项目名和单位都一致的才归入同一行；时间不明的单列出来。
- 只读取已发布的当前批次；**不提供重新整理接口**。

# 测试（先写测试）

使用真实回放数据：样例 1（电子版）的医嘱和检验页，样例 3（扫描件）第 40–46 页医嘱和粘贴的检验单页，以及身份和诊断所在的首页。模型调用使用**录制的固定结构化输出**做打桩，不连接真实模型。以下每项都要有测试：

- 表格规则逐行生成事实：原值保留，单位和数值从单元格中取，不使用模型复述的内容；
- 叙述抽取：摘录不是子串、字段不在摘录中、伪造单元 ID 时，一律被门禁拒绝；
- 覆盖：每个单元或行恰好有一个终态；空返回不算完成；窗口交界处不重不漏；
- 粘贴多张检验单能拆开；
- 低可信度页得到的事实为 `needs_review`；
- 原子发布：中途失败时，旧批次保持为当前批次；输入变化时新建批次；
- mock 或回退被拒绝；
- 权限与版本隔离；
- 稳定事实 ID 在重跑时不变。

必须通过：

- 病历相关后端模块全部通过；
- 跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不能有新增失败（已知情况：沙箱中与 `ps` 相关的 5 条失败）。

环境：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

# 纪律

- 不要 commit、push 或切换分支；不启动服务。
- 不连接应用库或 `pharmacy_review_prp_dev`；不发送真实的模型或 OCR 请求。
- 不改前端。
- 不改全局默认模型，不引入 MiniMax。
- 不要为了让测试通过而放宽门禁。
- 证据放到 `tasks/patient-record-platform/evidence/m4a/`。

# 最终回复

用中文写明：

1. 表结构；
2. 七维度字段清单；
3. 工作项的切分规则，以及三份样例各自的预计模型调用次数；
4. 门禁规则和原因码；
5. 发布与回滚语义；
6. 接口列表；
7. 测试统计；
8. 你认为最可能在真实数据上出错的三个地方。
