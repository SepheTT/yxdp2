# 知识库 OCR 有界并发与识别进度

状态：**PARTIAL**。有界并发、持久化进度及桌面显示已实现，OCR 专属离线/真实解析验证完成；完整 test-all 未全绿，真实上传至启用未通过。没有提交、推送或部署。

当前不能宣称完整发布就绪的原因：两项与 OCR 无关的路由诊断在未修改 HEAD 中同样失败；真实隔离上传的解析后阶段未完成。以下分别给出已完成范围和验证缺口。

## 目标与边界

目标是缩短扫描 PDF 的页批 OCR 等待时间，并在资料库、知识库列表及详情中显示持久化的“已识别 x/N 页”。验收关注并发上限、页序、原重试与降级、取消/超时、进度一致性和桌面 DOM；不调整解析质量、分块、索引、向量、知识准入或证据门。

工作区为 `yxdp2-wt-ocrpar`，分支 `feat/ocr-bounded-concurrency-progress`；开始时 HEAD 与本地 `origin/main` 均为 `0d9d57ed791bfeade219bd307b7e718ac2056d4f`。保留原有 `.codex-out/`，没有修改主仓、重启 8000/3000、SSH、提交或推送。

已读取 AGENTS.md 执行标准、两份优先文档、OCR adapter 的 README/云端与自部署实现、PDF 路由及 canonical ingest。指定的 `tasks/ocr-mineru-selfhost-backend-design-2026-06-10.md` 在当前工作区与主仓文件名检索中未找到，不能引用其内容；以下链路以现行代码为准。

## 根因与实现

链路为 `kb_worker.index_kb_document` → `run_canonical_ingest` → `_resolve_parse_run/_parse_source` → `execute_parse_plan` → `parse_pdf_routed` → `parse_pdf_with_vlm` → 页批 → OCR adapter `/api/paas/v4/layout_parsing`。云端适配器创建上传批、上传 PDF、轮询、下载 ZIP；自部署适配器提交 `/tasks`、轮询并获取结果。原业务端逐批阻塞等待，扫描文档的主要时间累加在 OCR，而后续流水线不是本次提速目标。

现在业务端使用 spawn 子进程，每个进程独立打开源 PDF；执行和提交窗口均不超过并发配置。选择进程是因为 [PyMuPDF 官方说明](https://pymupdf.readthedocs.io/en/latest/recipes-multiprocessing.html)不支持多线程调用。父进程按原页索引归并正文、结构页、表格及质量元数据，不依赖完成顺序。仅按批准备临时 PDF，保留既有批页数与大小限制，不一次性读取全部页图；临时文件归父进程目录管理。

`VLM_OCR_BATCH_CONCURRENCY` 在业务端与 adapter 默认均为 **3**，限制 **1..4**，两端应配置相同值。adapter 的单进程共享信号量覆盖 MinerU 提交、轮询、下载整个任务，云端和自部署都受保护。多个 adapter 进程/副本各有独立预算。

单批仍使用原 `_ocr_batch` 的 HTTP 重试、大小拆分、空页旋转和表格修复，全部留在同一个槽内串行进行，没有增加重试次数。失败仍归到相应页并交给既有质量规则。核心页批解析预算为 1740 秒，整体 ARQ 任务时限仍为 1800 秒；canonical 租约失效、任务取消或超时会停止补充任务、终止并回收页批进程。已提交到提供方的任务可能继续完成，未引入远端取消协议。

进度复用 `document_ingest_requests.stage_receipts_json.parser_progress`，记录 total/processed/recognized/failed 页数，按批回传提交，并受现有租约 fencing 保护。同一租约内单调，新租约可重置。它不推进 `last_completed_stage`，不是完成、准入或证据回执。识别计数包含成功 OCR、文字层页及确认的空白页，失败页另计。**无新表、无新列、无新增启动 DDL。**

列表 API 批量附带进度，详情复用相同投影；资料库现有轮询覆盖 queued/running 重解析，知识库在运行中每两秒刷新且避免重叠请求。详情刷新保留当前选择与标签。旧记录或无有效总页数显示“OCR / 解析中”；终态恢复原有状态。原可问答/准入判断不变。

## 云端限额与计费边界

核查日期：2026-10-10。[官方限流说明](https://mineru.net/doc/docs/limit/)列出提交共用 300 次/分钟、结果查询共用 1000 次/分钟，并说明可动态调整。[精准 API 文档](https://mineru.net/doc/docs/)列出每日 2000 页最高优先级额度，超过后降低优先级。当前仓库和所查公开说明没有提供账号实际同时任务上限或并发附加收费规则，不能承诺账号一定允许四并发或无费用变化。

并发本身不改变既有页批数量与重试策略；重试、旋转、表格/页覆盖修复仍可能重复消费页额度。默认三并发、上限四，是当前保守边界；遇到账号限流可将两端调为一或二。未新增服务或跨副本限流基础设施。

## 真实本机对照

从本机已有 PDF 中选择一份 **24 页扫描件**，文字层字符数为零，24 页均含栅格图，满足约 30 页的验证规模。原文件路径与正文没有放入交付物，验证上传名为 `ocr-validation-scan.pdf`。

| 同一文件、每批最多 2 页 | 改动前 | 改动后 |
| --- | ---: | ---: |
| 核心页批 OCR 解析耗时 | 422.804 秒 | 133.567 秒 |
| 最大同时 OCR 任务数 | 1 | 3 |
| 返回总页数 / 成功 OCR 页数 | 24 / 24 | 24 / 24 |
| 失败页数 | 0 | 0 |
| 正文字符数 | 37146 | 37155 |
| 结构表数量 | 4 | 4 |

核心解析提速 **3.165 倍**，耗时降低 **68.4%**。前测使用改动前解析器直接调用；后测使用临时隔离环境中的实际上传 handler、私有 ARQ worker 和 canonical 路由，计时边界均是核心页批解析函数。该数字不等于整条上传至启用耗时，也不能直接推算用户 91 页记录的最终时间。

24 页顺序一致、页数一致。15 页正文哈希完全一致，9 页有小差异，差异页文本相似度 99.67%–99.98%；不能称为逐字一致，也不能据一次对照断言这些差异由并发产生或证明质量等价。离线确定性测试使用固定提供方输出验证归并顺序。

后测进度已真实写入数据库，最终 total=24、processed=24、recognized=24、failed=0，`parser_completed` 回执为 success、24 页。adapter 总计 24 次调用，最大并发 3：前 12 次为核心页批，后 12 次来自原有 IR 页覆盖修复；该质量路径没有修改。正式上传之后在索引阶段失败，不能声明“完整上传至启用成功”。缓存输出诊断定位到隔离实例的 IR/结构注解产物目录未完全覆盖为独立临时目录，在沙箱写入时触发 PermissionError；这是验证环境隔离配置缺口，没有据此修改索引代码或知识门。修正临时产物目录后的离线缓存重放可到 `pg_staged`，之后在 Qdrant 阶段出现 RuntimeError；没有扩大到向量/启用修复。此重放的页批耗时不是性能测量。

隔离包括临时 OCR 8096、独立测试数据库、私有 Redis 端口/数据库、独立 agent_runtime schema、独立 Qdrant collection 和临时文件目录。令牌只由主仓 `scripts/dev/run-with-local-env.sh` 加载。所有实际 OCR 前后对照只各执行一次；后续诊断使用已记录输出，禁止云端 OCR；最后一次重放还使用测试向量并阻止外部 HTTP，只用于隔离环境诊断，不是新的真实解析或生产启用验收。临时 adapter 已关闭，8000/3000 均仍可连接；私有数据库/Redis/临时目录已清理。

## 验证结果

| 检查 | 实际结果 |
| --- | --- |
| 平台完整离线验收 | **2546 项；失败 0、错误 0、跳过 0** |
| 本次 OCR 新测试 | 11 项，已包含于平台验收；并发上限/乱序归并、有限重试与局部失败、取消/整体时限、持久化/单调/fencing/旧收据、桌面 DOM 全部通过 |
| OCR adapter 完整测试 | **60 项全部通过**；覆盖云端与自部署共享预算、错误释放、等待取消 |
| 平台失败及 OCR 定向复测 | **46 项全部通过** |
| 取消事件旧断言关闭复测 | **7 项全部通过** |
| 最终前端类型检查 | `tsc --noEmit --incremental false`，退出码 0，包含排队重解析轮询补充 |
| `scripts/test-all.sh` | **14711 项；失败 3、错误 0、跳过 114；退出码 1** |
| 被 test-all 后端失败阻断的 HMAC 阶段 | 单独补跑：**3 项全部通过** |
| diff / Python 语法 | `git diff --check` 通过；修改及新增 Python 文件 AST 检查通过 |

平台先前一轮有 5 个失败：3 项因工作树缺少 agent-runtime Node 依赖，2 项因新增 DOM 断言误写原有状态文案。已复用主仓既有依赖并修正断言，随后完整平台重跑零失败、零跳过；没有改原状态文案或跳过测试。

完整 test-all 的 3 个失败中，`test_doc_id_plus_request_id_still_runs_the_canonical_pipeline` 是旧断言尚未包含取消事件，已修正并完成上述 7 项复测。另两项为 `test_general_tasks_api_is_indirect_view_consumer` 和 `test_production_skill_runs_view_consumer_roster_matches_diagnostic`：使用 `git archive HEAD backend/app` 的未修改源码单独执行，**两项仍然失败**，证据见 `baseline-roster-failures.json`。没有改运行路由生产代码或放松这两项断言，也没有将局部复测称为完整 test-all 通过。114 次跳过来自私有历史夹具缺失、显式 opt-in 集成检查、退役接口和沙箱主机信息限制等；本次 OCR 测试未跳过。

DOM 实际执行三个脚本：资料库列表、资料库详情、知识库详情；包括页数刷新、完成后隐藏、选择/详情标签保持，以及旧文档从 queued 转 running 自动出现进度。知识库列表复用同一格式化函数及页列表轮询。

数据库套件串行执行。完整平台重跑启动前 `pg_stat_activity=40`，test-all 启动前为 **37**，最后 worker 复测前为 **34**；门禁脚本在计数 ≥45 时每 60 秒复查。本次这些启动均未触发等待。各测试库退出后均已删除；manifest 原有条目与顺序保持不变，只在末尾追加 OCR 分组。没有启用私有/外部模型/大规模集成测试来消除 skip。

证据保留实际失败及关闭过程；可能包含整段源码的诊断行已脱敏，见 `evidence-redaction.json`。真实 PDF 路径、正文和临时上传文件不交付。

## Now / Later / Not needed

- **Now**：本次页批有界并发、现有字段进度、桌面显示及所需验证。
- **Later**：按真实账号额度核定多副本总预算；基线路由诊断失败和隔离上传的 Qdrant/启用验证缺口独立处理。它们不构成修改解析质量或知识门的授权。
- **Not needed**：新表、全局限流服务、解析策略重做、向量/分块改动、手机适配、大规模基准测试。

证据目录：[`ocr-bounded-concurrency-progress.evidence`](./ocr-bounded-concurrency-progress.evidence/)。
