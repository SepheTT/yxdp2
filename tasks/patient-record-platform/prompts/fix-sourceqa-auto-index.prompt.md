你是资深后端工程师。在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`、分支 `fix/patient-record-sourceqa-auto-index`（基于 origin/main 44d56ffe4）修一个病历问答的接线缺陷。用户已要求修复，范围仅限下文。

# 现象（Claude 已核实）

本机用户按正常流程上传病历（version f9a81953-...，文书整理与事实整理均已完成），在聊天里"选择病历"后提问"都用了哪些药"，问答失败：

    UndefinedTable: relation "patient_record_sourceqa_indexes" does not exist

根因：病历问答（engine=source_qa）必须先有该病历的检索索引，但**正式流程从不建索引**：

- `backend/app/services/patient_record_sourceqa_index.py` 的 `build_index()` 只被手动脚本 `scripts/patient_record_sourceqa_index.py` 调用；
- 建表 `ensure_schema()` 只在 `build_index()` 里调用，注释写明"Explicit trial indexing owns DDL; ordinary startup and KB reads do not"——这是阶段 2 试验期的约定，合并上线时没有改成正式流程；
- 因此正常上传的病历提问全部失败（本机、中间机均如此）。此前验收都是先手动跑脚本，所以没暴露。

Claude 已对这一份病历手动跑过脚本（151 个片段），这份不用再处理，但自动流程要能正确对待它（已有有效索引就跳过）。

# 要求

1. **建表进正式启动流程**：`patient_record_sourceqa_indexes` 按其他病历表的现行方式在启动时创建（沿用本项目"先查是否存在、已存在就跳过，不抢锁"的启动 DDL 做法，见 README 中"启动时 DDL 抢锁"一节与 `prompts/impl-startup-ddl-lock.*`）。为记录建索引状态，可以给该表增加必要的列（例如 status、attempts、error_code、updated_at），只加不删，已存在的表要能补列。说明你的取舍。
2. **自动建索引**：
   - 在病历 worker 中新增建索引任务（放在哪个 worker/队列由你按现有分工决定并说明；建索引会调用 embedding 和 Qdrant，注意不要拖慢 OCR/文书整理的单并发队列）。
   - 触发：某个版本的文书整理进入终态（complete 或 failed——failed 时 `patient_record_sourceqa_chunks` 本来就有按页兜底）后建索引。
   - 兜底扫描：参照现有 `dispatch_structure` / `dispatch_facts` 的 cron 方式，定期找出"版本有效、文书整理已终态、但没有有效索引（没有记录，或记录的 projection 与当前文书目录算出的 projection 不一致）"的版本并排队。这样既补上已有病历，也覆盖文书重新整理后的索引过期（`require_index` 现在会抛 `PATIENT_RECORD_INDEX_STRUCTURE_CHANGED`）。
   - 同一版本同一时间只建一次（job_id 去重或租约，参照现有做法）。
   - 失败要有上限：可重试错误重试有限次数；授权类错误（如 `PATIENT_RECORD_RETRIEVAL_ENDPOINT_NOT_AUTHORIZED`、模型/端点禁用）直接记为失败，不反复重试、不反复调用外部 embedding。
   - `build_index` 目前需要一个 `user` 做访问检查。worker 中用什么身份由你按现有 worker（结构/事实整理）的做法决定——不得绕过作废（voided）检查，不得扩大可访问范围；说明理由。
3. **提问时索引未就绪的提示**：`patient_record_sourceqa_service` 等调用处，在索引不存在、正在建立、建立失败、或已过期时，不要把数据库错误带给用户，返回明确的中文状态，例如"这份病历的问答索引正在建立，请稍后再问"/"问答索引建立失败：<原因>，请联系管理员"。沿用现有失败结果的结构（gaps/notice 等），前端能正常显示即可；若需前端改动，只做最小改动。
4. **病历详情页进度**：若 `RecordProgress` 已有阶段列表，增加"问答索引"一项（已完成/建立中/失败）；如果需要较大改动，只在报告中说明，不做。
5. 保留手动脚本可用（它仍可用于重建），但它和自动流程共用同一段代码。
6. **测试**（不调用真实 embedding / 模型，用现有测试替身）：
   - 启动建表/补列幂等；
   - 文书整理完成后排队建索引；兜底扫描能找出缺失与过期的版本，已有有效索引的跳过；
   - 已作废版本不建；
   - 授权错误不重试，可重试错误有上限；
   - 提问时索引缺失/建立中/失败返回明确提示，不再出现 UndefinedTable；
   - 相关已有测试不回归。运行方式：在 worktree 的 `backend/` 目录下用 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest tests.unit.<模块> -v`（沙箱可能不允许起本地 Redis/PG，跑不了的写明，Claude 在沙箱外复测）。

# 非目标

不改检索/问答算法、不改切片方式、不改文书整理与事实整理、不改授权策略的含义；不碰数据库数据、不重启服务、不部署。

# 纪律

不读取或打印 `.env`/密钥；MiniMax 永久禁用；不提交、不推送（Claude 审核后提交）；改动最小，匹配周边代码风格。

# 最终回复

中文：改了哪些文件、为什么；建索引任务放在哪个队列及理由；worker 用的身份及理由；表结构变化；测试命令与结果（含跑不了的）；遗留或疑问。
