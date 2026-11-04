# 正文补录 · 本机真实浏览器验收（第三次）

日期：2026-11-05 凌晨。被测代码：worktree `yxdp2-wt-textsupp`（分支 `feat/text-supplement`，未提交改动，含第五轮修复），**原样运行，没有打任何补丁**。
证据目录：`tasks/text-supplement-2026-11-04/acceptance-local-round3/`（下文“图 NN”指文件名前缀）。

## 结论先说：FAIL

N1、N2、N4、N5 修好了；N6 字段与取值已经和普通切片落在同一范围；N7/N8 大部分修好。
**但 N3 没修好：补录过的资料问答仍会整轮失败**，四份里 M32、M36 用正常问题必失败（M24、M25 这次通过）。这是阻断级，所以总体 FAIL。

| 项 | 结果 | 一句话 |
| --- | --- | --- |
| N1 上传建索引 | **PASS** | 四份说明书上传后全部 `success / activated`，可以问答（图 01） |
| N2 应用后生效 | **PASS** | 四份共 5 处补录（M32 补段、M25 合标题、M36 旋转页段内插入、M24 两处改错字）全部“已生效”，没有 three_way_mismatch；草稿坐标已是整数网格 |
| N3 问答含补录 | **FAIL（阻断）** | M32、M36 仍报“资料身份或原文校验失败，本轮未生成摘录”；根因定位到向量检索读取端 `.strip()`，见第 3 节 |
| N3 出处/核验详情无补录痕迹 | PASS（在成功的两份上） | M24、M25 答案含补录文字，出处卡片和核验详情里没有“补录/人名/草稿”字样 |
| 增强核验 | PASS | 资料问答页面四份都走“增强核验”，M24、M25 显示“增强核验 · 已执行额外模型核查”且成功 |
| N4 ⋯菜单项 / 浮层链接 | **PASS** | 真鼠标点“这段前后漏了内容/这段有错字”直接打开编辑器（图 02）；“在原 PDF 中查看”点开 PDF（图 06，M24 含更正浮层也可） |
| N4 Esc | **PASS** | Esc 只关菜单 / 浮层 / 版本记录弹窗，抽屉保留 |
| N5 清单关后锁页 | **PASS** | 管理→正文补录待确认→×关闭后，body `pointer-events:auto`，无残留弹窗，点文件行正常（图 21） |
| N6 字段与取值 | **PASS** | 四份补录切片的键结构、行字段集合、quality_issues、bbox 形状、bbox_space、block_kind 都是普通切片取值的子集；专用字段 grep 为 0 |
| N7 / N8 | 大部分 PASS | 剩几处低优先级小问题，见第 4 节 |
| M24 撤销 / 退回预览 / 重新解析提醒 | PASS | 撤销后“禁忌”章节消失、“贮藏”保留；退回原因空格时不可点、红底白字；重新解析需勾选才可继续 |

## 1. 环境（进程保留运行）

| 项 | 值 |
| --- | --- |
| 旧环境 | 已按 pid 停掉 accept2 的 8020/8092/8093/3100 及 review/kb/docdist 三个 worker（停前核对了命令行、cwd、环境变量里的 `textsupp-accept2`）；库 `pharmacy_review_textsupp_accept2` 和 `~/.yxdp2/textsupp-accept2/storage` 保留未删 |
| 数据库 | 新建 `pharmacy_review_textsupp_accept3`，worktree 的 `init_db()` 建表；从 `pharmacy_review` **只读** `pg_dump --data-only` 导出 6 张模型配置表（行数与源一致：provider 2、registry 7、routing 37、snapshot 60、version 1、health 270）和 6 条 system_settings（同 round2）。registry 里无 MiniMax；本次 18 次模型调用全部是 `qwen3.8-27b`（llm_call_audit）。注意：拷来的 `default_llm_model` 设置值是 `MiniMax-M2.5`（源库原样，round2 同），未被使用，但按项目规则 MiniMax 供应商也禁用，建议源库清掉 |
| Redis / Qdrant / 存储 | `redis://127.0.0.1:6379/11`；集合 `textsupp_accept3_chunks`（上传前建好，1024 维 Cosine）；`~/.yxdp2/textsupp-accept3/storage` |
| 进程 | 后端 8020、review/kb/docdist、ocr-adapter 8092、agent-runtime 8093（worktree dist，后端起来后再起）、前端 3100（worktree 代码重新 `next build`，dist `.next-accept3`，`NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8020/api/v1`） |
| PYTHONPATH | `yxdp2-wt-textsupp/backend`（不是 patched 副本） |
| 脚本 | `~/.yxdp2/textsupp-accept3/`：env.sh、start.sh、start-runtime.sh、docs.sh、secdoc.sh、waitlast.sh、waitchat.sh、snap.sh；日志在 `logs/` |
| 收尾 | `frontend/tsconfig.json` 构建后已还原（`git diff` 为空）；worktree 代码未改；新增的只有本报告、`acceptance-local-round3/` 证据目录、`frontend/.next-accept3/` 构建产物（未跟踪，和 round2 的 `.next-accept` 同类）；没有 git commit；没碰 8000/3000/8090/8091；没写 `pharmacy_review` |
| 操作方式 | 点击、拖动框选、输入、快捷键都是扩展发出的真实鼠标键盘事件；JS 只用于读状态、把目标段落滚到可见位置、展开折叠块。文件上传用扩展的文件上传接口 |

**给用户亲手点**（登录 admin / admin123）：`http://127.0.0.1:3100/library`
- M32 `?file_id=97ed5da5-2b15-4891-a81f-572bb99c6fe7`；M36 `ee55b0ae-4359-430c-8341-66295b6e0467`；M25 `1b089572-8dea-49dd-a1c3-74832002476b`；M24 `63ad4b4b-9f87-4ce7-a297-062326c92ba6`
- 解析内容抽屉：右侧详情标题旁“⋯”→“查看系统识别的内容”→“原文内容”。M24 的第 2 页要点底部“加载更多原文”。
- 想亲眼看 N3：在 M32 问“这份说明书的【禁忌】写了什么？”，或在 M36 问“这份说明书的贮藏和包装分别是什么？”。

文档 ID：M32 `46e83f59…`、M36 `f73829a5…`、M25 `a32791aa…`、M24 `3b68b3a7…`。

## 2. 每份样本

### M32 注射用乳糖酸红霉素（漏【禁忌】）
- 抽屉第 2 段“⋯”→真鼠标点“这段前后漏了内容”→编辑器打开（图 02，N4）。左图“【禁 忌】…”行无编号框（D3 仍正常）。
- 26/27 之间“+”→“在这里补一段”，三行预览顺序正确；框选、存草稿（草稿卡片在空隙处就地显示）、勾核对、确认、应用（图 03）。
- **应用后“已生效”**（图 04），草稿坐标 `[373.0, 726.0, 619.0, 758.0]`，`bbox_space=page_image_normalized_1000/v1`。章节：“禁忌”= 新补段，“注意事项”从原标题开始 ✅。
- 抽屉自动刷新，“已补录”浮层字段齐全（图 05），浮层里“在原 PDF 中查看”真鼠标可打开 PDF（图 06）。
- **问答失败**：“资料身份或原文校验失败，本轮未生成摘录。”（图 07，N3）。

### M36 恩格列净片（第 5 页侧转）
- 第 5 页未旋转时编号框贴侧转文字（图 11）；转 270° 后在 6 号段“雌性和雌性|(1) 10mg”处键盘移光标→“在这里插入”，填“【贮藏】密闭保存。【包装】”，在旋转图上框选（图 12）。草稿坐标 `[455.0, 452.0, 491.0, 581.0]`（未旋转页图坐标，窄高形）。
- 应用→已生效（图 13）。章节：“贮藏”= 【贮藏】+ 密闭保存。；“包装”= 【包装】+ 原 (1)(2) 两行 ✅。
- **问答失败**（图 18，N3，同一根因）。

### M25 注射用盐酸罂粟碱（标题两片颠倒）
- 抽屉 35“【禁”的“⋯”→真鼠标点“这段有错字 / 标题不对”→编辑器；“选标题第一片”→在 34 用点击+Shift 点击选中“忌】”→“预览合成”，类型自动切到“补/修标题”，原来“【禁｜忌】”→“【禁忌】”，两片各框一次（图 08）。预览前文是“…门冬氨酸氨基转移酶增高。”，不再误报“（页首）”✅。
- 确认框“【禁｜忌】→【禁忌】”（图 09）；已生效（图 10）。“禁忌”章节 = 【禁忌】+ 1–6 条 ✅；抽屉徽章“含更正”（图 28，N7-6 已按设计改）。
- 问答“【禁忌】有哪些”：列出 6 条，引用含合并后的【禁忌】标题（图 17）✅。

### M24 聚多卡醇注射液（错字 + 撤销 + 退回）
- 两处改错字：“ 躹”→“藏”、“、”→“【”，各自框选；草稿卡片“【贮 躹】→【贮藏】”“、禁忌】→【禁忌】”带上下文；确认第一条后核对勾自动取消（图 14）；应用确认框带上下文（图 15）。已生效后“贮藏”“禁忌”两章正确 ✅。
- 问答“贮藏条件是什么”：“该说明书【贮藏】项为：密闭，不超过30°C保存。”（图 16）✅。
- 含更正浮层（图 22）“在原 PDF 中查看”真鼠标可打开到第 2 页 ✅。
- 撤销“、→【”：生成“撤销这处”草稿（图 23），确认来源“确认撤销意图”，应用（图 24）→ 原条目“已被后来的版本替代”，正文回到“、禁忌】”，“禁忌”章节消失、“贮藏”保留 ✅。
- 正文版本记录：最新行“补录 1 处（系统管理员确认）· 当前”，历史行直接有“退回到这个版本”，首版本写“首次识别”，不再有“历史记录未提供”（图 25）✅。退回预览：“表格修复：无”“这些改动将不再生效：第 2 页 · 正文补录 · 藏”；原因只有空格时“退回”不可点，填后可点；按钮红底白字 `rgb(185,28,28)` / 白字；只预览后取消（图 26）✅。
- 重新解析：提醒“这份文件有1处正文补录…”，不勾“我知道补录需要重做”时“继续”置灰，勾上后可点，取消（图 27）✅。本次没再调接口测 409。

### 公共入口
- 管理→“正文补录待确认”：八态计数（已生效 5）、“只看我的”默认不勾（图 19），按资料分组、行分页码/类型/内容/状态（图 20）。关掉后整页可点（图 21，N5 ✅）。

## 3. 新缺陷

### R3-1（阻断，N3 未修好）补录过的资料问答仍整轮失败：向量检索读取端把正文首尾空白 strip 掉

- **复现**：M32 问“这份说明书的【禁忌】写了什么？”（模型实际查询“说明书 禁忌”）；M36 问“这份说明书的贮藏和包装分别是什么？”（实际查询“说明书 贮藏 包装”）→“未能完成 / 资料身份或原文校验失败，本轮未生成摘录。”。会话记录工具结果 `failure_kind: SupplementError`、`publication.status: source_invalid`。
- **已离线复现到具体错误码**（只读脚本 `acceptance-local-round3/scripts/diag_replay_gateway.py`，在真实 accept3 库上调用 `document_retrieval_gateway.search(... semantic_enabled=True)`，仅包装 `verify_served_body_sources` 打印差异）：
  - 抛 `supplement_evidence_position_invalid`；
  - M32：候选 `kbc_3715c60a…` 正文结尾 `…红霉素仅对分裂活跃的细菌有效。`（299 字），投影权威正文是同一句 + `\n`（300 字）；`kbc_4761afe9…` `注册地址:大连市甘井子区营升路9号` vs 同句 + `\n`；
  - M36：`kbc_7ca7b1b4…` `YBH02572020` vs `YBH02572020\n`。
  - 关掉语义检索（只走 PG 词法）同样查询**通过**；PG 的 `retrieval_chunks` / `kb_chunks` 与投影逐条比对**全部一致**（`diag_pg_vs_projection.py`、`diag_kb_chunks_vs_projection.py`，四份 0 差异）；Qdrant 里存的 payload `text` 也**保留了** `\n`。
- **代码位置与根因**：`backend/app/retrieval/vector_qdrant.py` 第 969 行，`search_semantic_remote()` 把 Qdrant 命中转成候选时：
  ```python
  text = str(chunk_payload.get("text") or "").strip()
  ...
  "text": text,
  "evidence_text": text,
  ```
  第五轮只修了 PG 写入/读取（`pg_fts.py` 对 canonical 行不再 strip），**向量读取端没改**。于是只要语义检索命中了一个首尾带空白的正文切片，候选 `evidence_text` 就比投影权威正文少一个换行，`text_supplement_service.verify_served_body_sources()`（约 1820 行，逐字比较）判定位置无效，整轮失败。只在资料有补录（按 `document_structure_repairs` 判定）时才走这道核验，所以没补录的资料不受影响。
- **为什么第五轮测试没发现**：`test_text_supplement_round5.py` 的 `pipeline()` 把 Qdrant HTTP 换成桩，只验证了“写入 payload 的 JSON 往返”，候选是直接用 PG 行拼出来的，**没经过 `search_semantic_remote` 的读取转换**。
- **影响面**：本库首尾带空白的 canonical 正文切片：M32 2 条、M25 1 条、M36 2 条、M24 0 条（`diag_trailing_newline.py`），和 round2 统计一致。M25 这次没命中那 1 条所以通过，换个问题可能失败；M24 恒通过。
- **附带现象**：失败时 `SupplementError` 这个类名进了模型可见的 toolResult（`agent_runtime.agent_entries` seq 31 的 `retrieval_meta.failure_kind`），会向模型暴露“这份资料有补录”。修好 R3-1 后正常路径不会出现，但失败路径最好改成不带补录字样的通用码。
- **修法方向（仅建议，未改代码）**：与 pg_fts 第五轮的处理一致——canonical 命中（payload 带 `projection_id`）不 strip，原样返回 payload `text`；并补一条经过 `search_semantic_remote` 真实读取转换的回归（含尾随换行）。

### 低优先级观察（不阻断）
1. **生效/撤销卡片不在原位**：M25 合标题生效后卡片出现在右侧列表最末（36 号之后，图 10）；M24 撤销草稿卡片也在列表最末（60 号之后，图 23）。补段、改错字草稿是就地显示的，这两类不是。
2. **“原→新”上下文不一致**：编辑器草稿卡片、应用确认框带上下文；但清单行（`、 → 【`、`躹 → 藏`，图 20）、含更正浮层（“原来：、 / 现在：【”，图 22）、版本记录累计项（“第 2 页 · 藏”）仍无上下文。已生效卡片显示“【贮 躹 → 【贮藏”，比草稿卡片“【贮 躹】 → 【贮藏】”少了右括号。
3. 退回预览里“将恢复：”后面是空的（这次退回到首版本，没有要恢复的补录，应隐藏这一行）。
4. M25 合标题预览“补录后这里读起来是”显示“…增高。【禁｜忌】→【禁忌】CS 扫描全能王® 3亿人都在用的扫描A”：截断在“A”，且没显示紧随标题的正文 1–6 条（实际生效结果正确）。
5. 撤销草稿卡片上没有“将恢复旧识别内容，可能包含原错字”的提示（该文案只在表单里出现，而撤销是一键直接生成卡片，不经表单）。round2 看到过这句，这次没看到。
6. 重新解析提醒“这份文件有1处正文补录”数字两侧缺空格（小排版）。
7. 抽屉“原文内容”M24 第 2 页只显示前 5 个单元，要点“加载更多原文”才看到补录段（设计如此，记录一下以免用户以为没生效）。

## 4. 上次 N1–N8 逐条复验

| 编号 | 结果 | 说明 |
| --- | --- | --- |
| N1 | 修好 | 四份上传全部建好索引，无 `projection_source_boundary_receipt_mismatch` |
| N2 | 修好 | 5 处全部已生效；保存入口把框选坐标取整到 normalized-1000 网格 |
| N3 | **未修好** | R3-1；PG 端修好了，向量读取端漏了 |
| N4 | 修好 | 菜单项、浮层链接真鼠标都能点；Esc 只关当前层 |
| N5 | 修好 | 关清单后 body 无 pointer-events 残留 |
| N6 | 修好 | 见第 5 节；补录段 quality_issues 与普通段相同 `["source_pdf_bbox_text_unavailable"]`，核验详情“PDF 文字层核对未确认一致…”补录引用和普通引用一样有 |
| N7-1 “（页首）” | 修好 | M25、M24 预览前文都是真实上一段 |
| N7-2 改错字预览拆三行 | 修好 | 单行“【贮 ~~躹~~ → 藏】” |
| N7-3 多余“第 1 步” | 修好 | 普通改错字没出现 |
| N7-4 Esc 关整个抽屉 | 修好 | |
| N7-5 列表滚动跳 | 基本修好 | 确认/应用后列表停在原位置；未做长时间观察 |
| N7-6 合标题徽章 | 修好 | 显示“含更正” |
| N7-7 “历史记录未提供” | 修好 | |
| N7-8 原→新无上下文、退回按钮红字 | 部分修好 | 草稿卡片、确认框带上下文，退回红底白字；清单/浮层/版本记录仍无上下文（观察 2） |
| N8 草稿就地 | 部分修好 | 补段/改错字草稿就地；合标题生效卡片和撤销草稿在列表末尾（观察 1） |
| N8 中性提示位置 | 未改（按第五轮说明保持在“核验详情”） | 需用户定 |

## 5. 字段级对比（N6，accept3 库，补录生效后）

`round5/field-compare.py` 不接受库参数（它读测试夹具、并会覆盖 `round5/field-compare.json`），所以没有直接跑它；按它的口径另写了只读脚本 `acceptance-local-round3/scripts/field_compare_db.py`，直接读 accept3 的 `retrieval_chunks`（当前 active 投影）+ 当前 IR，按 IR 块是否带 `text_supplement_segments` 分组，结果在 `acceptance-local-round3/field-compare-db.json`。

| 资料 | 普通 / 补录切片 | source_ref 键结构 ⊆ 普通 | 行字段集合 ⊆ 普通 | 补录独有取值 |
| --- | --- | --- | --- | --- |
| M32 | 61 / 2 | 是 | 是 | 无 |
| M36 | 201 / 6 | 是 | 是 | 无 |
| M25 | 76 / 2 | 是 | 是 | 无 |
| M24 | 109 / 2 | 是 | 是 | 无 |

- 比较的取值：`block_kind`、`role_hint`、`source_fragment_coverage_status`、`bbox_space`、receipt 的 `status/reason/contract_version/bbox_space/verifier_engine/quality_issues/source_fragment_coverage_status`、bbox 数值形状、`retrieval_tier`、`structure_source_kind`。补录段 `quality_issues` 全是 `["source_pdf_bbox_text_unavailable"]`，bbox 全是整数值 float，`block_kind` 为 `text_segment`/`section_heading`，都在普通段范围内。
- 专用字段 grep（`retrieval_chunks`、`kb_chunks` 整行）：`receipt_hash`、`repair_ref`、`segments`、`tsb_`、`text_supplement`、`supplement`、`draft`、`confirmed_by`、`系统管理员`、`render_id`、`source_proof`、`origin` 全部 **0**。`human_review` 有 18 行，全是 M36 第 4 页表格切片（主线表格流程，与补录无关）；`admin` 是 `owner_user_id`。
- `agent_runtime.agent_entries`（本次 4 轮问答 58 条）：`repair_ref / tsb_ / text_supplement / draft_id / confirmed_by / 系统管理员 / confirmation_receipt / render_id / source_proof / 拟稿 / 已补录 / 含补录 / 含更正` 全 0。命中的 `receipt_hash`（8 条）都是页覆盖字段且值为 `null`；`segments`、`draft`、`origin` 都是通用答案结构和英文指令（answer segments、original_draft、original question）；`human_review: "unknown"`、`origin: "program_recognized"` 是所有证据单元统一值。**例外**：两轮失败问答的 toolResult 里有 `failure_kind: "SupplementError"`（见 R3-1 附带现象）。
- `chat_messages`、`chat_agent_turns`：`SupplementError / text_supplement / tsb_ / 系统管理员 / confirmed_by / repair_ref` 全 0。
- 浏览器页面：M24、M25 问答页全文 `补录 / 已补录 / 含补录 / 含更正 / 系统管理员 / 草稿 / draft / supplement / tsb_ / 拟稿` 全 0。

## 6. 没验到的
- 非管理员 / 只读账号、内容发布 409、批量导入、页首“在这段之前补一段”、拒绝流程、真正执行“退回”和“重新解析”（只走到确认前）、重新解析接口不带 ack 的 409（round2 验过，本次未重复）。
- 资料问答的“普通（非增强）模式”：资料问答页面四次都自动走“增强核验”，没找到切换入口，未单独验。
- N7-5 滚动跳动只做了短时观察。
- Host 内部证据快照未单独找持久化位置，只核对了会话记录和库表。

## 7. 证据清单
`acceptance-local-round3/`：01–28 截图（文件名即内容）；`field-compare-db.json`；`scripts/`：
- `diag_replay_gateway.py`：真实库上重放网关检索并打印补录核验差异（R3-1 定位）；
- `diag_pg_vs_projection.py`、`diag_kb_chunks_vs_projection.py`：PG 两张表与投影逐条比对；
- `diag_replay_verify.py`：用 kb_chunks 行直接跑补录核验；
- `diag_trailing_newline.py`：统计首尾带空白的正文切片；
- `field_compare_db.py`：N6 字段对比。
全部只读。日志：`~/.yxdp2/textsupp-accept3/logs/`。

FAIL
