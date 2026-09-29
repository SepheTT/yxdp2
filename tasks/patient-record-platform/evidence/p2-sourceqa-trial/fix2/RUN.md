# fix2 重建与复跑（交 Claude 执行，Codex 未执行）

先等当前第二轮试验自然结束并保留其全部结果。以下命令仅在既有隔离开发环境中执行，沿用该环境的 DB、Qdrant collection 和 retrieval endpoint allowlist。确认隔离 API 已载入 fix2 后再开始新会话；不要与上一轮混跑。Codex 未启停任何服务。

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPATH="$PWD/backend"
# PRP_OWNER_ID 沿用当前试验账号的真实 user_id。
"$PRP_PY" scripts/patient_record_sourceqa_index.py --user-id "$PRP_OWNER_ID" \
  --version-id 4f2d10ca-71a4-4c76-90a3-e3aae6fd8823 \
  --version-id 9f89575d-cac2-46bf-9f61-7c88a581281e \
  --version-id 9542cb05-3e08-4009-be48-9bff945c23f6 \
  --version-id fa25d58b-b212-4fa5-bd70-055359418865 \
  --version-id 668c8462-31ab-481b-8038-4d56790549b5 \
  > tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/index-results.jsonl
```

该步骤写 PG/Qdrant 并调用 embedding；不调用生成模型，不删旧 projection。逐个确认 projection_id 以 `pr-sourceqa-v2:` 开头、ready 登记匹配、chunk_count>0；检查输出 fallback_pages（需核对是否合理）与 oversized_row_chunks。未重建的 v1 ready 会被拒绝，不能继续使用旧会话的冻结目录或来源。

先用新会话检查 Q03/Q06/Q19 的可见来源：p28 长期医嘱、p29–30 临时医嘱；相邻展开不得串文书，组合原文及 physical_spans 与原页对应。检查扫描引用提示。然后沿用固定题集，不改题、不覆盖前轮结果：

```sh
export EXPECT_ENGINE=source_qa
export ALLOW_HOLDOUT=1
export OUT_DIR="$PWD/tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/results/"
RUN_TAG=r1 node tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs all
RUN_TAG=r2 node tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs all
"$PRP_PY" tasks/patient-record-platform/evaluation/phase2/prescore.py \
  tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/results \
  tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/prescore.json \
  --answer-text-only > tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix2/prescore.txt
```

金标评分仅 Claude 执行。用更新的继承行口径重评前轮已存结果，另存输出，避免把评分修正误当成检索增益。Q03 须对照原页核查 13 条长期医嘱，不能凭逐字引用通过就判正确。中文名称检查没有覆盖本类错配，是否扩展由 Claude 决定。保留所有失败、缺口和耗时；模型必须 qwen3.8-27b、thinking off。

沿用上级 RUN.md 的真实隔离探针及浏览器验收步骤；探针有事务内暂时作废动作，只在无并发操作时执行。额外确认旧 projection 不能进入新请求的候选。既有通用 KB 边界测试存在一个白名单失败，见 RESULTS.md，本次未修改其白名单。
