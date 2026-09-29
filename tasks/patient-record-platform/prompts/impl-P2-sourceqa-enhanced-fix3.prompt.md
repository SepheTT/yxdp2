你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区中未提交的改动请保留。不要启停服务。

# 真实运行结果（fix2 之后）

Q10、Q11 的语义核验全部失败，报错 `source_qa_input_capacity_exceeded`（上限 96000 字节）。

Claude 用 Q11 的真实 sources 做了测量：
- 12 个单元，原样 JSON 序列化后共 219,247 字节。
- 体积最大的几个字段：
  - `exact_evidence_scope` 43KB
  - `source_identity` 43KB
  - `physical_spans` 39KB
  - `search_text` 24KB
  - `evidence_text` 24KB
  - `text` 24KB
- 同一批单元经 `source_qa_service.model_sources` 投影后只有 31,688 字节。

# 根因

`backend/app/services/patient_record_sourceqa_enhanced.py` 的 `assess`（约第 174 行）用 `{'unit_ref':sid, **unit, ...}` 把单元的内部字段全部放进了审核输入。这些字段包括身份、定位区间、检索文本，以及三份重复的正文。

主线的审核输入经过模型输入投影（见 fix2 报告中引用的 `document_source_limited_explanation_service.py:1178`），生成步骤也使用 `model_sources` 投影。

# 要求

1. 审核（semantic_review / semantic_recheck）和修订（revision）送给模型的 sources/evidence，与生成步骤使用**同一套**模型投影；也可以按主线审核投影的字段口径来做，二者选一，并写明依据（附"文件:行号"）。
   - 必须保留：`unit_ref` / 引用编号、文书名、页码、原文 `text`、表头上下文（不可引用），以及 fix2 新增的 `candidate_cited` / `read_context` 标记。
   - 内部身份字段、区间、hash、`search_text` 等不再送给模型，但保留在服务端，继续用于原文校验和"看原页"。
2. `_validated_review` 等服务端校验的行为不变（它们依据的是服务端的 sources，不依赖送给模型的投影）。
3. 测试（先写）：
   - 审核输入不包含内部字段；
   - 保留字段完整；
   - 用与 Q11 同规模的构造数据（12 个单元，每单元带 2KB 正文和较大的身份与区间字段）验证投影后不超过上限、投影前会超过上限；
   - 修订输入同样经过投影。
   - 运行命令：`offline_tests.py`，外加改动涉及的测试。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- MiniMax 永久禁用。
- 证据放在 `evidence/p2-sourceqa-enhanced/fix3/`。

# 最终回复

用中文说明：投影依据、改动点、测试统计。
