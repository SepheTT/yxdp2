你是资深前端工程师兼交互设计师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。实施阶段 1 的 **M4-B：七维度分类界面（计划 M4.5）**。

M4-A 的后端已经实现，**尚未提交**，工作区中已有这些代码，你只读、不改。**本任务只改前端**，不改 `backend/` 下的任何文件。

与此同时，Claude 正在开发库中用真实模型运行后端，请不要启动或停止任何服务。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：§4.7 的七维度部分（包括 ASCII 草图）、§4.4（详情页三种显示方式）、§4.5（进度横幅）、§4.11（文案），以及 §5 中的 M4（浏览器验收要求）
2. `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md`：M1–M3 中暴露过的交互问题，**避免重犯**。重点：
   - 浮层要通过 `components/ui/dialog` 的 `DialogPortal` 挂到 body 上；
   - 颜色变量是十六进制，`bg-xxx/95` 这种透明度写法不生效；
   - 不要让卡片套卡片；
   - 待核对只标出不可靠的部分，不要满屏告警。
3. 后端接口（只读，权限和版本绑定由后端负责）：
   - `backend/app/api/v1/patient_records.py` 中的 `GET /versions/{version_id}/facts/summary` 和 `GET /versions/{version_id}/facts?dimension=&page=&page_size=&needs_review_only=`
   - 数据结构见 `backend/app/services/patient_record_facts_storage.py` 中的 `summary()` 和 `list_facts()`，字段契约见 `backend/app/services/patient_record_fact_schema.py`
   - 进度接口中的 `facts` 阶段
4. 前端现状：
   - `frontend/src/components/patient-records/`：`RecordWorkspace` 是阅读工作区；`RecordSearch` 的结果面板点击后会定位到同一版本对照视图中的页和块，并在原件上高亮，**出处跳转请复用这一机制**；此外还有 `RecordProgress` 和 `RecordTableViewer`
   - `frontend/src/lib/api.ts`
   - `frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx`

# 用户能做什么

在病历详情页中，按七个维度查看整理出来的信息，并能从每一行回到原文核对：

- 七个维度：基本信息、诊断、医嘱／用药、检验、检查报告、生命体征、手术／操作；
- 用户能清楚知道哪些内容待核对、哪些没能整理，以及整理进度。

# 设计要求

1. **入口**：详情页中增加"分类信息"视图，与原件、转录、对照视图并列，或者放在同一层级的切换中，由你判断，并说明理由。切换过去不能丢失当前的阅读位置。
2. **维度导航**：七个维度，每个都显示条数，待核对条数用温和的标记显示。某个维度没有条目时，显示"这份病历中暂未整理到检验记录"之类的文字，不能留白。
3. **各维度的展示**（参考 §4.7 草图）：
   - **检验**：按"项目名称 + 单位"分组；列为时间，行为项目（例如"血红蛋白 102 g/L"）。时间不明的单独列出。单位不同的，不合并到同一行。显示原文异常标记（↑↓、H、L 等），前端**不要自行判断异常**。可以按项目名筛选、只看待核对。
   - **医嘱／用药**：显示起止时间、原文名称、剂量／途径／频次、长期或临时。组合关系不明确时显示提示（⚠ 组合关系不明确，请查看医嘱原件）。**不能写成"已执行"或"已停用"这类推断。**
   - **诊断**：原文、编码、类别，以及疑似或排除属性（原文中有才显示）。
   - 其他维度：以简洁的表格或列表显示原值和时间。
   - 所有值都显示**原值**。标准化值只用于排序和分组，不替代原文显示。
4. **出处**：每一行都有"第 N 页"链接，点击后进入同一版本的对照视图，定位到该页和块并高亮，复用搜索面板的定位方式。多来源的事实可以查看全部来源。无法精确框选的来源，说明"只能定位到页"。
5. **状态**：
   - 整理中：显示进度（已完成和总工作项数）；
   - 失败：说明失败原因，并告诉用户原文仍然可以查阅；
   - 已发布但有失败清单：在顶部用一条说明列出"以下 N 处内容未能整理：第 x 页……"，可以展开，并能跳到原页；
   - 尚未开始：说明"文书目录整理完成后会自动开始"。
   - **不提供"重新整理"按钮**，也不显示内部批次。
6. **进度横幅**：`RecordProgress` 中增加"整理分类信息"这一阶段。
7. **质量**：
   - 支持深色模式；在 1366、1440 宽度和窄屏下都要可用；
   - 可以用键盘操作；
   - JSX 单行不超过约 160 个字符；
   - 文案用大白话，不出现 fact、generation、work item、atom 等工程词；
   - 沿用现有组件和风格。

# 测试

- 前端 DOM 测试：
  - 七个维度的条数和空状态；
  - 检验分组（单位不同不合并，时间不明单列）；
  - 医嘱的组合提示；
  - 出处点击后定位到对照视图，并调用了定位回调；
  - 整理中、失败、有失败清单、尚未开始四种状态；
  - 进度横幅的新阶段。
- 必须通过（先 `cd frontend`）：
  - `npm run test:patient-records`（新增的测试文件要加入该脚本）
  - `npm run test:route-ledger`
  - `npm run test:phase0-capabilities`
  - `npx tsc --noEmit -p tsconfig.json`
- **不要跑后端测试**（本任务不改后端）。开发过程中只跑改到的测试文件，最后再完整跑一次上面四项。

# 纪律

- 不要 commit、push 或切换分支；不启动或停止服务；不改 `backend/`；不读取 `.env`。
- `frontend/tsconfig.json` 中由开发服务自动产生的改动不算你的改动，不要提交这部分。
- 证据放到 `tasks/patient-record-platform/evidence/m4b/`。

# 最终回复

用中文写明：

1. 页面结构（用 ASCII 简图画出实际实现）；
2. 各维度的列设计；
3. 各状态的处理方式；
4. 出处跳转的实现；
5. 测试统计；
6. 你认为交互上仍然不理想的地方。
