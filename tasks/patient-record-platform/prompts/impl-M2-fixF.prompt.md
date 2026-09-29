你是资深前端工程师兼交互设计师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。请修复 Claude 在 M2 浏览器验收中发现的前端问题：`tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md` 中"M2 浏览器验收发现"一节的 **U1 至 U5**。

**只改前端。** 另一个任务正在同时修改后端，它会把页面内容接口改为默认返回"阅读视图"（R1/R2）：
- 只返回所选来源的块，按阅读顺序排列；
- 表格只出现一次；
- 另有一个 `other_text` 分组，存放水印等其他文字；
- `?view=all` 可以取回全部内容。

请按这个约定适配。字段名以后端最终实现为准；如果后端还没完成，就先做兼容：新字段存在时使用新字段，不存在时按旧的内容单元列表显示。

# 必读

- `FINDINGS.md` 中 M2 的部分，以及同目录下的截图 `61-detail-default.png`、`62-p40-转录.png`、`63-p40-highlight.png`、`64-p58.png`、`65-filter-low.png`、`66-1366.png`
- `frontend/src/components/patient-records/`（`RecordWorkspace`、`RecordTranscript`、`RecordProgress`、`RecordReader`）
- `frontend/src/lib/patient-record-reading.ts`、`frontend/src/lib/patient-records.ts`

# 要求

- **U1**：进入"对照"模式时，自动收起页面列表（用户仍然可以手动展开）。在 1440 和 1366 宽度下，原件和转录**左右并排**，两边各自独立滚动；只有窄屏时才改为上下排列。
- **U2**：转录改为连贯的**文档式排版**：
  - 段落按行显示；表格按表格显示；
  - 不再给每个块套一张卡片，也不再在每个块上放一个"定位这段内容"链接；
  - 点击块本身即可在原件上定位，悬停时有轻微高亮，并提供键盘可访问的焦点样式；
  - `other_text`（水印等）放在末尾，默认收起，标题为"页面上的其他文字（可能是水印或页眉）"。
- **U3**：页面列表只对非"较可靠"的页显示标记（需核对 / 低可信度 / 识别失败 / 疑似空白）；较可靠的页只显示页号。列表顶部显示汇总，例如"需核对 57 页 · 低可信度 6 页"，点击汇总项即可筛选。
- **U4（缺陷）**：病案号、住院号等号码在标题和副标题中**完整显示**，日期**绝不能截断**。如果某处确实需要部分隐藏，只对身份证号做。
- **U5**：只有在表格确实存在结构问题时，才显示"这张表的行列未能可靠对应，请以原图为准"。对于电子页"数值尚未对齐"的限制，改为温和的说明"表格结构由图像识别得到，数值以原文文字为准"。
- 坐标框选沿用现有的换算逻辑；后端会把页面范围内的 OCR 坐标标记为可以框选（R4），前端要据此在扫描页上显示精确框。

# 测试

- 更新或新增以下测试：对照模式下自动收起页面列表并左右并排；文档式转录（无卡片，点击块即可定位）；`other_text` 默认收起；页面列表只标记非较可靠页，汇总项可以筛选；号码完整显示、日期不截断；两种表格提示的显示条件。
- 必须通过（运行前 `cd frontend`）：`npm run test:patient-records`、`npm run test:route-ledger`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`

# 纪律

不要 commit、push 或切换分支；不启动服务；`frontend/tsconfig.json` 中由开发服务自动改动的部分不算你的改动；JSX 单行不超过约 160 个字符；证据放到 `tasks/patient-record-platform/evidence/m2-fixF/`。

# 最终回复

中文，写明：每一项的修复方式、页面结构（用 ASCII 简图画出）、测试命令与结果统计。
