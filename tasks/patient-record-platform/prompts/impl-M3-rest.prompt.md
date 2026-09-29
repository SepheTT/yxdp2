你是资深全栈工程师兼交互设计师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`；M1、M2、M3.1 已提交）。实施阶段 1 中 M3 的剩余部分：**M3.3 只读表格查看、M3.4 病历内关键词搜索、M3.6 文书目录与搜索交互**。前后端都在本任务内完成。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§2.11、§4.4、§4.6、§4.7（表格部分）、§5 中的 M3（浏览器验收要求）
2. `tasks/patient-record-platform/phase1-plan-review-claude.md`：P2-5，以及文末"修订稿复核"中的 **N1：搜索必须按子串匹配**
3. `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md`：M1 和 M2 中暴露过的交互问题，避免重犯
4. 后端现状：
   - `backend/app/services/patient_record_reading.py`（阅读视图：`units` 为选用来源、`other_text` 为水印等、表格的 `structure_defect` / `structure_note` / `can_highlight`）
   - `backend/app/services/patient_record_structure_storage.py` 及文书目录接口（`GET /versions/{id}/documents`、`/documents/{document_id}`）
   - `backend/app/api/v1/patient_records.py`
5. 前端现状：`frontend/src/components/patient-records/`（`RecordWorkspace`、`RecordTranscript`、`RecordProgress`、`RecordReader`）、`frontend/src/lib/patient-record-reading.ts`、`frontend/src/lib/patient-records.ts`、`frontend/src/lib/api.ts`

# 本任务范围

完成后，用户能按文书目录阅读、展开表格，在顶部搜索本版原文，并通过保持打开的结果面板连续定位。

## 后端

1. **关键词搜索** `GET /versions/{version_id}/search?q=...&page=...`：
   - **按子串匹配**：输入什么字就找出包含这些字的所有位置，**词语中间的一部分也要能搜到**。例如搜"他唑巴坦"必须命中"注射用哌拉西林钠他唑巴坦钠"；搜原文中不存在的字串，结果必须为 0。**不要**复用 `retrieval/pg_fts.py` 的切词检索（它使用 `to_tsvector('simple', …)`，对中文子串会漏召回）。
   - 搜索范围：该上传版本阅读视图中的正文单元，包括表格单元格文字（从表格结构中提取纯文本，**不能搜 HTML 标签**）。默认**不包括** `other_text`（水印等），可以通过参数选择包括。
   - 低可信度页面中的文字**要搜到**，并在结果上标注页面质量。
   - 每条结果包含：所属文书（ID、类型、页码范围）、页号、单元 ID、带高亮位置的摘要、能否精确框选。结果按阅读顺序排列，并支持分页。
   - 返回完整性说明：识别失败的页数、仍在处理的页数、文书目录是否已完成。前端据此显示"另有 N 页尚未识别，结果可能不完整"。
   - 权限与 M1 相同；只搜索本版本，不能跨病历、跨版本或进入知识库。
   - 数据量很小（一次就诊约数万字），在服务端直接做子串匹配即可；不需要新增检索基础设施。必要时可以加 trigram 索引，但要说明理由。
2. **表格查看**：为表格单元提供便于前端渲染的行列数据（合并单元格信息、空值与"无法识别"的区别），以及**表格所在的原图区域**。例如新增一个按页和 bbox 裁剪 PNG 的接口，服务端从原件渲染，并校验归属和坐标范围。

## 前端

3. **左侧面板**：分为"文书目录"（默认）和"页面"两个视图。
   - 文书目录按阅读顺序列出每一份文书：类型、页码范围，边界待核对的文书带明确的文字标记。可以按类型筛选或折叠同类文书（例如 4 份检验报告）。
   - 点击某份文书，跳到它的第一个单元，并在原件上高亮。
   - 目录尚未生成时，显示"正在整理文书目录"，这时"页面"视图照常可用。
   - 窗口宽度小于约 1440px 或处于对照模式时，面板默认收起（沿用 M2 的规则）。
4. **顶部搜索框 + 侧滑结果面板**（计划 §4.6）：
   - 搜索不是一个单独的标签页，打开搜索也不会清空当前的阅读位置。
   - 结果按文书分组；点击一条结果，切换到同一版本的对照或当前视图，定位到对应页和块，并在原件上高亮。**面板保持打开**，可以连续点选。
   - 关闭面板后保留命中位置；再次打开时，保留之前的查询和结果滚动位置。
   - 没有结果时显示"没有找到匹配文字"；存在未识别页时追加"未识别页面中的内容可能无法搜到"。搜索失败时要明确提示失败，**不能显示成零结果**。
   - 结果分页；窄屏下面板可以调整宽度，或改为全屏覆盖层。
5. **表格查看**：在转录中的表格旁边提供"查看表格"。打开后，左侧显示原图中的表格区域（可以放大），右侧显示识别出的表格（可以横向滚动）。
   - 有结构缺陷时，先显示原图和原始识别文字，不显示一张看起来准确的矩阵。
   - 跨页表格按页片段分别显示；只承诺整表框选。
6. **进度横幅**：增加"整理文书目录"这一阶段的状态（数据来自进度接口中的 `document_structure`）。

# 设计与质量要求

- 沿用现有组件和风格，支持深色模式；在 1366、1440 宽度和窄屏下都要可用；可以用键盘操作，焦点处理正确；JSX 单行不超过约 160 个字符。
- 文案用大白话（参见计划 §4.11），不出现 unit、parse run 等工程词。

# 测试

- **后端**（先写测试）：
  - 子串命中，包括词语中间的一部分；
  - 表格单元格文字可以搜到，HTML 标签不会被命中；
  - 水印默认不搜，通过参数可以搜到；
  - 低可信度页的结果带有标注；
  - 完整性说明正确；
  - 权限与版本隔离；
  - 裁剪接口校验归属和坐标越界。

  使用 M2 回放生成的真实单元，例如样例 1 中的"甲泼尼龙"、样例 3 中的"哌拉西林"。
- **前端**：目录跳转、搜索面板保持打开并能连续定位、零结果与失败的区分、表格查看的两种状态、进度横幅的新阶段。
- 必须通过：
  - 后端：病历相关模块全部通过；跑全量测试，与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 比对，不允许出现新增失败（已知情况：沙箱中与 `ps` 相关的 5 条失败）。环境：

        cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
        export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
        export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
        export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
        /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

  - 前端（先 `cd frontend`）：`npm run test:patient-records`、`npm run test:route-ledger`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`

# 纪律

不要 commit、push 或切换分支；不启动服务；不连接应用库或 `pharmacy_review_prp_dev`；不发送真实模型或 OCR 请求。`frontend/tsconfig.json` 中由开发服务自动产生的改动不算你的改动。证据放到 `tasks/patient-record-platform/evidence/m3-rest/`。

# 最终回复

用中文写明：接口列表（方法、路径、权限）、子串搜索的实现方式、页面结构（用 ASCII 简图画出实际实现）、各状态的处理方式、测试结果统计，以及你认为交互上仍然不理想的地方。
