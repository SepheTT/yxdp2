你是资深前端工程师兼交互设计师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`；M1 与 M2-A/M2-B 后端已提交）。实施阶段 1 的 **M2.5：阅读界面——真实进度、原件 / 转录 / 对照、页面质量提示与失败重试**。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§2.5、§2.10、§4.4、§4.5、§4.11，以及 §5 中的 M2
2. `tasks/patient-record-platform/phase1-plan-review-claude.md`：P2-5、P2-6
3. `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md`：M1 验收中暴露的交互问题，不要重犯
4. 后端接口（`backend/app/api/v1/patient_records.py`）：
   - `GET /versions/{id}/progress`
   - `GET /versions/{id}/pages?status=...`（按失败 / 低可信度过滤）
   - `GET /versions/{id}/pages/{page_no}/content`（该页的内容单元，按顺序，带坐标、质量和使用限制）
   - `POST /versions/{id}/retry`
   - 原页 PNG：`GET /versions/{id}/pages/{page_no}.png`（后端按 2 倍缩放渲染）

   先读接口代码和 `backend/app/services/patient_record_processing.py` 中的 `content_units`、`progress`，弄清楚字段含义，特别是坐标空间：PyMuPDF 的 points，以及 MinerU 的 `mineru_normalized_1000`。
5. 现有前端：`frontend/src/app/(reviewer)/patient-records/`、`frontend/src/components/patient-records/`（M1 的 `RecordReader`、`RecordStatusBanner` 等）、`frontend/src/lib/patient-records.ts`、`frontend/src/lib/api.ts`

# 本任务范围

用户此时能做到：在详情页顶部看到**真实**的逐页进度；查阅已完成页面的转录；按原件 / 转录 / 对照三种方式阅读；找到失败页和低可信度页并重试。

1. **共用进度组件**（计划 §2.10、§4.5）：
   - 数据来自 `progress` 接口，**不能用计时器伪造百分比**。
   - 收起时显示一行，例如："正在识别 68/119 页：成功 65 页 · 失败 3 页 · 待处理 51 页"，并提供"关闭页面也会继续处理"的说明。
   - 展开后显示阶段（原件已接收 / 逐页识别 / 文书整理与分类整理——后两项此时显示"尚未开始"）、失败页清单（原因 + "重试"按钮 + "看原页"），以及"只看失败页""只看低可信度页"两个入口。
   - 身份确认前嵌在上传页；确认后显示在详情页顶部横幅。识别未完成时轮询，完成后停止轮询。
2. **详情页阅读区**（计划 §4.4，这一步还没有文书目录——文书目录是 M3）：
   - 左侧用**可收起的页面列表**临时代替目录：每页显示页号和质量标记，例如"需核对""低可信度""识别失败""疑似空白"。不能只靠颜色，要同时有文字或图标说明。支持筛选失败页和低可信度页。窗口宽度小于约 1440px 时默认收起。
   - "原件 / 转录 / 对照"三种显示方式始终可以切换。切换时保持同一版本、同一页，以及选中的块。
   - 转录面板：按顺序显示该页的内容单元。
     - 段落直接显示文字。
     - 表格按行列渲染（`raw_structure` 中有 HTML 时，**安全地**渲染为只读表格，不能用 dangerouslySetInnerHTML 直接插入未清洗的内容；或者先解析成二维数组再渲染）；结构有问题时提示"这张表的行列未能可靠对应，请以原图为准"。
     - 图片区域和未识别区域显示占位说明，并附"看原页"入口。
     - 页面级质量原因显示在面板顶部，例如"手写较多，内容可能有误"。
   - **联动**：在转录中点击一个块，原页上高亮它的位置（需要正确换算坐标空间和 2 倍缩放；没有可靠坐标时显示"已定位到第 N 页，暂不能精确框选"）；在原页翻页时，转录跟着切到同一页。
   - 失败页：原件照常可以查看，转录区显示失败原因和"重试"按钮。
   - 长病历按需加载，不能一次渲染 119 页的内容。
3. **文案**：面向医生、药师，用大白话，不出现 unit、parse run、bbox 等工程词。关键文案参见计划 §4.11。

# 设计与质量要求

- 沿用 M1 的组件和风格，支持深色模式。在 1366、1440 宽度和窄屏下都要可用：窄屏时对照模式改为上下排列，或者只提供原件 / 转录切换。
- 所有 JSX 单行不超过约 160 个字符；复杂部分拆成子组件。
- 接口出错时局部报错并可重试，不能整页白屏。

# 测试

- 为以下内容编写 dom / 单元测试：进度文案与轮询的启停、三种显示方式的切换及状态保持、坐标换算（两种坐标空间 × 2 倍缩放 × 页面旋转为 0 的情况）、表格 HTML 的安全渲染（带 `<script>` 或事件属性的输入必须被清理）、失败页重试。
- 必须通过（运行前 `cd frontend`）：
  - `npm run test:patient-records`（新增测试加到这个脚本里）
  - `npm run test:route-ledger`
  - `npm run test:phase0-capabilities`
  - `npx tsc --noEmit -p tsconfig.json`

# 纪律

**只改前端**，不要 commit、push 或切换分支，不启动服务（浏览器验收由 Claude 来做）。如果 `frontend/tsconfig.json` 被开发服务自动改动过，不要把它作为你的改动。证据放到 `tasks/patient-record-platform/evidence/m2.5/`。

# 最终回复

用中文写明：页面结构（用 ASCII 简图画出实际实现）、组件拆分、坐标换算方法、各状态的处理方式、测试命令与结果统计，以及你认为交互上仍然不理想的地方。
