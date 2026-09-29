你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-mergecheck`。这里是 origin/main 合入病历分支之后的工作区，处于未提交的合并状态，你上一轮已经解决了冲突，见 `MERGE-ANALYSIS.md`。**不要 commit，不要 push，不要切换分支，不要启停服务。**

# 任务 1：核验与修订的模型输入改用 #580 的压缩投影

Claude 已对照合并前后两次真实运行（病历 24 题 × 2）：
- 病历增强模式中，核验（semantic_review / semantic_recheck）和修订（revision）的输入 token 中位数从 10.9k 升到 14.3k（+31%）；
- 生成步骤的输入从 11.4k 降到 10.0k，因为已经用上了 #580 的压缩投影。

原因就是你在 `MERGE-ANALYSIS.md` 里记下的："增强 review/recheck/revision 仍调用未压缩的 `model_sources`"。另外，main 的通用 model view 现在会给普通段落也附上识别规则，所以这几步的输入变大了。

要求：
- `patient_record_sourceqa_enhanced` 在核验和修订时，送给模型的 sources/evidence 与生成步骤使用**同一套** #580 压缩投影。复用 `generation_messages` / `compact_payload` 中已有的函数，不要另写一套。
- 以下字段必须保留：`candidate_cited` / `read_context` 标记、表头、手写标记、引用编号、文书名、页码、原文。
- `evidence_hash` 按实际发给模型的投影计算，服务端绑定的哈希规则保持不变（fix5）。
- `_validated_review` 等服务端校验仍然使用服务端完整的 sources，不受这次改动影响。
- 先写测试：核验和修订的输入经过压缩，保留字段齐全，并且用与 Q11 同规模的构造数据验证输入体积不大于生成步骤的体积。

# 任务 2：真实病历测试夹具移出仓库后，测试可以跳过

用户决定：真实病历原文（包括 `backend/tests/fixtures/patient_record_facts/` 下的 `content_units.csv` 等真实页面数据）不进入仓库，改放在仓库外的 `~/.yxdp2/prp-repo-archive/fixtures/`（目录结构与现在相同）。

要求：
- 找出所有读取 `backend/tests/fixtures/patient_record*` 的测试和工具，例如 M4 重放回归、eval_pages 等。统一改为：先查找仓库内的路径，找不到再查找环境变量 `PRP_REAL_FIXTURES_DIR`（默认值 `~/.yxdp2/prp-repo-archive/fixtures`）；两处都找不到时，用 `unittest.skipTest` 跳过，并在跳过信息中写明"真实病历夹具不在仓库内"。
- 不要用合成数据替代真实数据。
- 列出受影响的测试清单。
- 本任务**不要移动任何文件**，只修改读取逻辑。文件由 Claude 负责移动。

# 验证

- 运行任务 1 相关的病历增强测试、`offline_tests.py`，以及上一轮清单中的主要模块。
- 对任务 2，分别在"夹具仍在仓库内"和"设置 `PRP_REAL_FIXTURES_DIR` 指向一个不存在的目录、并临时让仓库路径不可用"这两种情况下运行受影响的测试。可以用环境变量模拟仓库路径不可用，但不要删除或移动文件。

# 纪律

不调用真实模型，不连接数据库，不读 `.env`，不读取 `~/.yxdp2/prp-phase2-gold/`。在 `MERGE-ANALYSIS.md` 末尾追加一节记录本次改动。

# 最终回复

用中文说明两项改动（附"文件:行号"）、受影响的测试清单和测试统计。
