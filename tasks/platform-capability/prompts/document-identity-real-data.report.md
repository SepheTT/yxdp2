# 文档身份卡第 1 段：真实 49 篇抽取质量修复

日期：2026-10-06。worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-doccard1b`。分支：`fix/document-identity-real-data`。开始时 HEAD / 本地 `origin/main`：`b38acfbeb58fbf844f78b98553dc6ab4d57132cf`（含 #689）。方案：`tasks/platform-capability/document-identity-cards-plan.md`。

## 冻结目标与边界

完成条件：同一真实 49 篇快照，说明书所有可拼接且 splitter 可识别的章节均可定位；锚点可从真实 IR 重建；产品值去标签/规格噪声，有歧义留空；标签限指定段落并设上限；执行合成回归和独立库全量后端，0 failures / 0 errors，结束 drop 自建库。

Now：仅修改身份候选抽取器及相应合成夹具。Later：多规格与多个文号的逐项关联、多企业角色映射、补齐无法确定的元数据、真实 49 篇人工确认。Not needed：生成模型、重解析/重索引、修改 splitter、检索/模型政策、UI、真实库写入、部署。

## 根因与真实数据证明

对既有 `~/.yxdp2/doc-identity/candidates-49.json` 与修前只读重跑进行内存比较：49/49 source_snapshot 相同，49/49 candidate 相同。该文件实际为 **235 unlocatable + 5 missing = 240 条状态记录**，不是 240 unlocatable 再另加 5 missing。以下按这一已核实的真实分母报告。

12 篇说明书（按正式类型或说明书标题识别，包含分类修正候选）：11 篇 assemble 成功，10 篇识别出章节，1 篇 `label_order_unreliable`，另 1 篇可拼接但没有可识别章节。3544 个可拼接片段：char_end−char_start 与 evidence_text 长度匹配 3544/3544；source_unit/page 匹配 3544/3544；canonical hash 匹配 3544/3544；旧裸 hexdigest 匹配 **0/3544**。

因果链：canonical projection 的 `chunk_text_hash` 生成 `sha256:<hex>` → 抽取器用裸 `hashlib.sha256(...).hexdigest()` 比较 → 每个章节首个片段即被拒绝 → 全部章节无锚点。原合成夹具同样伪造裸 hash，因而不能复现真实失败。splitter 已复用，问题在 hash 契约。

修复直接使用 canonical `chunk_text_hash`，夹具改为同一真实契约。继续检查字符范围、source_ref、chunk/unit/page、parse/projection/doc 身份与完整覆盖；拼接插入的分隔换行不伪装为原文证据。一片失败即整章 unlocatable，拒绝 partial ready。抽取版本升为 `document_identity/v2`，同快照新抽取不会命中 v1 的候选去重。

所有缺失/定位失败都有具体 reason_codes：`section_heading_missing`、`label_order_unreliable`、`label_window_discontinuity`、`anchor_source_ref_invalid`、`anchor_char_range_invalid`、`anchor_identity_missing`、`anchor_identity_mismatch`、`anchor_evidence_hash_mismatch`、`anchor_span_uncovered`。非说明书拼接失败不再生成虚假的说明书三章。

## 章节修前 / 修后

| 12 篇说明书 | 修前 | 修后 |
| --- | ---: | ---: |
| ready | 0 | 232 |
| unlocatable | 235 | 3 |
| missing | 5 | 5 |

修后 3 条 unlocatable 全来自同一篇 `label_order_unreliable`；5 条 missing 为 `section_heading_missing`。10 篇有章节的说明书，识别到的 232 个章节全部 ready，与当前真实 splitter 逐章计数完全一致。主章按文档去重：用法用量 10 篇，儿童用药 9 篇，禁忌 9 篇。与方案历史 9/8/8 分别统计；当前对照用同一真实快照，不混用分母。

| 章名 | 修前 ready | 修后 ready 条数 | 修后覆盖篇数 |
| --- | ---: | ---: | ---: |
| 药品名称 | 0 | 10 | 10 |
| 成份 | 0 | 12 | 10 |
| 性状 | 0 | 10 | 10 |
| 适应症 | 0 | 9 | 9 |
| 规格 | 0 | 10 | 10 |
| 用法用量 | 0 | 11 | 10 |
| 不良反应 | 0 | 13 | 10 |
| 禁忌 | 0 | 9 | 9 |
| 注意事项 | 0 | 19 | 10 |
| 孕妇及哺乳期妇女用药 | 0 | 9 | 9 |
| 儿童用药 | 0 | 9 | 9 |
| 老年用药 | 0 | 10 | 10 |
| 药物相互作用 | 0 | 9 | 9 |
| 药物过量 | 0 | 10 | 10 |
| 药理毒理 | 0 | 12 | 9 |
| 贮藏 | 0 | 10 | 10 |
| 包装 | 0 | 10 | 10 |
| 有效期 | 0 | 10 | 10 |
| 执行标准 | 0 | 9 | 9 |
| 批准文号 | 0 | 9 | 9 |
| 上市许可持有人 | 0 | 7 | 7 |
| 生产企业 | 0 | 10 | 10 |
| 药代动力学 | 0 | 5 | 5 |

真实 IR 核验：21 篇源 IR 从 DB 指定的 generation 加载并校验 hash；对 **3307 个章节/字段/标签锚点**核对 doc/parse/projection/unit/chunk/page、char 范围与 evidence hash；先重建完整 chunk，再以锚点范围重建片段并逐字比较。全部 0 错误，IR 读取失败 0。统计含不同字段重复引用同一 chunk，不当作独立源片段数。

## 产品字段

字段边界统一使用 splitter 的章节范围（兼容空格、换行和 `[]` 标题），厂家只从生产企业章取，持有人只从持有人章取。清洗去企业名称等前缀；批准文号只接受一个明确、规范的国药准字；规格保留数值/单位，去列表编号、统一括号和空白、去重，不删小数。保留原来未清洗范围的出处。坏锚点、噪声、不同值均不成为非空字段。

| 字段 | 修前非空篇数 | 修后非空且清洗通过篇数 |
| --- | ---: | ---: |
| generic_name | 9 | 9 |
| brand_name | 6 | 5 |
| dosage_form | 9 | 9 |
| specifications | 10 | 10 |
| approval_number | 9 | 1 |
| manufacturer | 7 | 3 |
| marketing_authorization_holder | 7 | 7 |
| ingredient_qualifier | 9 | 8 |
| revision_date | 6 | 6 |

批准文号 9→1：8 篇的完整批准文号章分别出现 2 或 3 个不同文号，旧首行截取把一个规格的文号冒充整份文档唯一文号；现留空并标 `ambiguous_approval_number`。厂家 7→3：生产企业章有 7 篇存在不同企业名称，标 `ambiguous_manufacturer`；不拿持有人章企业补厂家。原标非空不等于身份确定，宁留空。成份 9→8 是多章首行成份不同；商品名 6→5 为包含其他字段的噪声，均有 issue。多文号/多企业进一步映射是后续人工或独立任务，不在本段猜测。

## 标签与出版元数据

说明书疾病仅从适应症章用现有手工维护词表取；药物标签仅采用药品名称章的通用名称，保留盐型/复方/剂型。指南及其他文档仅使用在原文找到的标题及前两页、最多 8000 字符内的显式摘要/适用范围/适用人群段；每段最多 1500 字符并遇关键词/正文标题结束。词表不使用 suffix regex、自动合并词条或 spaCy；去通用碎片和子串重复，疾病上限 10、药物上限 5，截断/未知标 issue。全部非空标签有可验证的原文锚点。

| 每篇数量分布（49 篇） | 疾病修前 | 疾病修后 | 药物修前 | 药物修后 |
| --- | ---: | ---: | ---: | ---: |
| 0 | 13 | 37 | 10 | 39 |
| 1-5 | 0 | 11 | 3 | 10 |
| 6-10 | 1 | 1 | 3 | 0 |
| 11-20 | 0 | 0 | 6 | 0 |
| >20 | 35 | 0 | 27 | 0 |

疾病总数 7428→25，单篇最大 1312→10；药物总数 2652→13，单篇最大 676→4。

12 篇说明书修后疾病 21 个（8 篇非空）、药物 9 个（9 篇非空，单篇 1 个）。其余 37 篇疾病 4 个（4 篇非空）、药物 4 个（1 篇非空）；稀疏是明确的保守策略，不宣称已覆盖所有真实主题。

publication_year 0→10：仅从原文匹配的标题年份、明确出版/发表日期、版权年或期刊年卷期获取，有冲突留空，排除参考文献，不用上传时间。publisher 仍为 0：可拼接文档的前两页 canonical projection 没有匹配到明确机构字段，不从作者/协会出现次数或标题猜发布者；未知保留 null + issue。当前没有读取被 projection 排除的出版元数据块去补字段。

## 验证与约束

聚焦：42 tests，0 failures / 0 errors（`.codex-out/focus.log`）；最终加跑 bootstrap/存储隔离回归共 78 tests，0 failures / 0 errors（`.codex-out/focus-final.log`）。含真实写法的 canonical URI hash、重叠窗口、跨页/跨 unit、粘连/分行/空格标题、方括号、hash/身份/范围/引用失败码、企业前缀、厂家与持有人隔离、规格小数、多规格文号、不同企业、限定标签段/上限/去子串、正文及参考文献负例、出版日期歧义。含既有 PG 身份服务及 L7 章节回归。

最终固定代码独立空库全量后端：**12,622 tests，12,508 通过，114 skipped，0 failures / 0 errors，518.002 秒，退出码 0**。日志 `.codex-out/final-full-backend.log`。跳过项按原测试环境条件，不当作已执行通过。连接日志只包含 `yxdp2_doccard1b_final_20261006_test`；源码 SHA-256 与测试前冻结值相同。首轮中间全量 12,620 tests、114 skipped、0 failures / 0 errors（520.312 秒）记录于 `.codex-out/full-backend.log`，不代替最终结果。

本任务 3 个自建库（focus/full/final）已全部 drop；每个删除前活动连接 0，删除后存在数 0。证据 `.codex-out/test-database-cleanup.json`。

最终全量命令（预先创建上述独立空库，结束 drop）：

```bash
TMPDIR="$PWD/.codex-out/tmp" ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_doccard1b_final_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/final-isolation" \
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py'
```

真实 49 篇命令修前、修后各执行，只读 repeatable-read 事务，最后 rollback，0 数据写入、0 确认。修前/修后 49/49 source_snapshot 相同。没有调用真实生成模型、读取 `.env`、打印真实正文、导出仓库副本或写真实库；诊断/脚本/候选/日志/缓存均在本 worktree `.codex-out`。初次验证的框架临时夹具使用系统 TMPDIR 并随进程清理；最终验证显式设置 TMPDIR 为 `.codex-out/tmp`，临时存储仅属于独立测试进程，设置 `ALLOW_UNSAFE_REPO_STORAGE=true` 允许这一丢弃环境，不改变真实服务存储政策。未修改已有 `.codex-out/codex.log`、`prompt.md`。

复现（候选 JSON 包含身份元数据与锚点，无章节正文；不要 cat 候选）：

```bash
PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
scripts/document_identity_candidates.py \
  --dsn postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
  --expected-count 49 --output .codex-out/candidates-after.json
```

计数/原因码证据：`.codex-out/diagnosis-before.json`、`historical-comparison.json`、`quality-summary.json`、`anchor-validation.json`。诊断脚本：`identity-diagnose.py`、`product-reasons.py`、`validate-anchors.py`。这些脚本只输出计数与原因码，真实正文只在内存中参与匹配/重建。

## Git 验收版本

结束时 HEAD 仍为 `b38acfbeb58fbf844f78b98553dc6ab4d57132cf`，本地 `origin/main` 已由外部工作推进至 `8ac208518f0735f751ef9517ce0e9e61b816b4d0`。本任务没有 fetch / rebase / merge；验收针对固定 HEAD 加本次修复。两份任务源码在 HEAD 与结束时 origin/main 之间无差异；本次源码在全量测试期间没有漂移。

## 交付文件

仅 `backend/app/services/document_identity_extractor.py`、`backend/tests/unit/test_document_identity_extractor.py` 与本报告；方案未改。无 commit / push / merge / release / 部署。

READY
