# 正文补录第一轮审核修复单（Claude，2026-11-04）

两路独立静态审核 + 58 份真实草稿暴露的契约缺口。逐条修，每条要有测试或明确说明为何不需要。

## A. 必修缺陷
A1【高】reparse-preflight 用写权限（text_supplements.py:224-226 doc(...,True)），导致非所有者管理员/成员连从未补录的资料也无法重新解析或 MinerU 精确重建（FileDetailPanel.tsx:494,508；kb/page.tsx:236 预检失败即 return）。预检改为读权限；只有存在有效补录时才由 guard_reparse 要求所有者管理员。补测试：非所有者 admin 对无补录文档重解析不受影响。
A2【高】contract.py:468-491 重排序：跨页表格在两页都作为 unit 出现，插入块被两页各编一次号，后页覆盖前页 → 新块排错位置、order_index 量纲错。只对 new_block["page_no"]==page 的插入建 entry。补测试：第 1 页有多个块、锚在跨页表格之后/之前，断言第 1 页顺序与第 2 页序号。
A3【中】document_source_public_view.py BODY_KEYS 缺 figure_text，compact_source 把图中文字的 figure_text{complete_node,window...} 丢掉。加回；补一条走 compact_payload 的测试。
A4【中】source_qa_contract.py:416-423 source_recognition_notice 读顶层 issue_codes，补录块快照 v3 无该字段 → 混合块原 OCR 风险提示丢失，与 recognition_view/neutral_note 不一致。统一从同一来源推导。
A5【中】tool_runtime/kb_delivery.py:27-28 仍用旧 FIGURE_TEXT_NOTICE（“程序识别、未人工核对”），与问答出口不一致；按 Q2 统一为中性图中文字提示（保留“不包含图中连线或路径”能力边界）。
A6【中】KbPreviewDrawer.tsx:447 + DiagnosticSupplementTrace：每条诊断 2 次 trace 请求、每次整份 load_document_ir，且吞错。改为按页/按文档一次请求下发；无补录文档不应产生 N 次 IR 加载。
A7【中】all_library（text_supplement_service.py:569-592）与 library.py:1630-1635 摘要：单份文档 IR 不可读（无 active run / 产物缺失）会让全库清单、管理菜单角标或文件详情整体 409/500。按文档隔离错误，该文档标为不可用状态，其余正常。
A8【中】撤销一处：后续操作插在被撤销补录文字“内部”时，两半拼接仍等于 expected_text，依赖检测漏掉，B 被孤立（service.py:511-523，contract.py:261-273）。按段级交叠/包含判定依赖并 409 supplement_inverse_conflict。补测试。
A9【中】ensure/migration 等会产生新 parse run 的请求（kb_service.py:1224-1403、content_deployment_service.py:1831）只在激活时被拦，OCR 白做；refresh_stale_documents.py:161 遇补录文档抛 SupplementError 中断整批；kb_service.py:1995 先 commit parse_status=pending 再在 create_ingest_request 抛 SupplementError，状态卡 pending。创建请求时就判定并跳过/报告（批量脚本跳过该文档并列出），异常路径回滚状态。确认恢复循环不会反复重建。
A10【低】retry 未检查 unified_ingest_mode()!=MODE_ACTIVE → 500；can_retry 也未套 apply_enabled。
A11【低】草稿保存时不拦硬限（超 256 字/20 条要到确认才 422）：保存时对单条硬限（字数、框面积）直接 422，累计条数仍在确认/应用时判。删除 check_limits 的 pending 死参数或修正其 revert 误判。
A12【低】list 排序用最新修订 created_at，游标基于 draft_id → 编辑后分页漏/重。用稳定排序键。
A13【低】inside 插入 offset 只按码点、无上下文校验：前端必须按 Unicode 码点（非 UTF-16）换算，加前端测试含非 BMP 字符；后端对 inside 插入加前后各若干字的上下文哈希校验。
A14【低】代核 reject 会把已人工确认未应用的项置为 rejected：已人工确认的条目代核不得覆盖（拒绝或跳过并报告）。

## B. 真实数据暴露的契约缺口（必须支持，用真实样本写测试）
B1 双片标题在 IR 中顺序颠倒（M25 e57feb4e：IR 先是以“忌】”开头的正文块，再是“【禁”块）。restore_heading 允许两片在 IR 中相邻但顺序任意；合成后的标题放在 IR 中靠前那一片的位置（其后接该块剩余正文），删除另一片残字，另一块剩余正文原样保留。仍禁止中间隔表格/图形、跨页、超过两片。草稿样例：tasks/text-supplement-2026-11-04/drafts/by-doc/e57feb4e-5570-463a-9d82-d9ad9c785284.json（主仓路径 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/...，只读）。
B2 多栏排版 IR 读序与原图不同（M32 f43048a1：IR 在“不良反应”和“注意事项”之间插入了右栏内容）。插入应选能让章节正确的锚点：此例应为 relation=before 注意事项（新【禁忌】行不会把右栏内容吞进禁忌章节）。确认 contract 支持 before 锚点下 next/prev 的一致性哈希；编辑器里两侧“＋”都可选（前一段之后 / 后一段之前），并在插入的是【】标题行时提示“标题后面的内容会归到这个章节，请选紧挨着正确正文的位置”。补测试：章节 annotation 后禁忌章节只含新行。
B3 表格标题（table caption）错字目前不可编辑：保持不支持（Later），但编辑器/导入对该目标给明确拒绝原因“表格标题和表格内容请用表格修复”，不要静默失败。

## C. 界面与设计图差异
C1 “⋯”菜单两项行为相同（LibrarySupplements.tsx:30）：“这段有错字/标题不对”进入改字模式并预选该段；“这段前后漏了内容”高亮该段前后两个空隙。
C2 详情“需要注意”黄框加“第 N 页 · 正文补录 N 处待确认”条目，点击跳到对应页。
C3 补 4 个异常提示：已被新版替代（顶部警告+去新版查看）；正在生效 N 处（可写草稿、应用置灰并说明）；原 PDF 不在服务器（专用文案）；403 红框“你不能修改这份资料的正文。只有文档所有者中的管理员可以补录。”
C4 拒绝原因=应该换文件时，清单与卡片显示“应换文件”并链接换文件说明（不是状态，只是显示）。
C5 拟稿人/确认人显示人名（display_name 或 username），不显示 user_id。
C6 applying 轮询不得清掉“我已对照原图”勾选、不得重拉原图重算哈希导致闪烁；只刷新状态。
C7 LibraryPageSupplementPanel 请求加错误处理，权限不足/失败要有提示。
C8 impl-report 写 FileMaintenanceDrawer 已接线但无相关改动，更正报告。

## D. 代码风格（合并前必须）
新增/改动代码目前是超长单行、分号并句的密集写法，与相邻代码不一致，A2 就是因此漏看。后端新文件（text_supplement_contract.py、text_supplement_service.py、api/v1/text_supplements.py、document_source_public_view.py、scripts/text_supplement_batch.py、三个测试）用 black 或 ruff format（line-length 120）整理；既有文件里的改动行按所在文件原风格重写。前端新组件按相邻 library 组件风格重写（按 repo prettier 配置，若无则 printWidth 100），TextSupplementEditor 拆成可读的小组件/hooks。只改格式与结构，不改行为，前后测试都要通过。
