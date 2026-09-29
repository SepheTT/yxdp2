# Claude 执行：嵌入图片元数据补算与 Source QA v3 索引

本次 Codex 只完成代码及离线验证。**以下数据库补算和索引重建由 Claude 执行**，尚未执行。保留现有隔离开发环境；不切分支、不提交、不启停服务，不碰其他任务文件。

## 已有版本如何生效

优先补算，无须重新解析、OCR、事实模型或重新生成 M4。补算直接读取同一原 PDF 的嵌入图片坐标和已有原生文字块：

- 校验版本/解析绑定、PDF SHA256、页产物 SHA256、页成员和原生单元文本/坐标；只接受终态解析。
- 默认预览，`--apply` 才写。事务内锁版本、解析任务和页；只写 `document_content_units.content_json.inline_images` 与 `document_parse_pages.quality_signals_json` 中的 `inline_handwriting` 提示。
- 保留页产物、原生响应、原文、所有产物 SHA256、M3/M4 记录。每页补算前后对 M4 使用的 `page_reading_view` 做完整等值检查，变化即中止、回滚。重复补算无变化。
- 有变化时撤销该版本的 Source QA ready 指针，避免旧索引在补算之后继续服务。补算完成后重建 v3 索引。原 v2 不再满足读取就绪条件；v3 chunk 身份绑定标注哈希，标注变化也不能复用旧来源。
- 页面上的其他文字、段落、表格原文仍保留；补算不会识别图片中的字。

使用已经注入进程的隔离环境变量。`PRP_DSN` 是 Claude 确认过的病历隔离库 DSN；`PRP_OWNER_ID` 是版本所属用户 ID；不要把连接凭据写入证据或读取 `.env` 来填充。

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPATH="$PWD/backend"
PRP_PDFS=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出
PRP_EVIDENCE=tasks/patient-record-platform/evidence/p1-inline-image-markers

# 预览；依次确认输出的 m4_input_identical=true 和版本绑定。
"$PRP_PY" scripts/patient_record_inline_images_backfill.py --dsn "$PRP_DSN" \
  --version-id 4f2d10ca-71a4-4c76-90a3-e3aae6fd8823 \
  --original "$PRP_PDFS/山东省_济南市儿童医院_1217263_20260301.pdf" > "$PRP_EVIDENCE/s1-preview.json"
"$PRP_PY" scripts/patient_record_inline_images_backfill.py --dsn "$PRP_DSN" \
  --version-id 9f89575d-cac2-46bf-9f61-7c88a581281e \
  --original "$PRP_PDFS/山东省_济南市儿童医院_1238805_20260301.pdf" > "$PRP_EVIDENCE/s4-preview.json"
"$PRP_PY" scripts/patient_record_inline_images_backfill.py --dsn "$PRP_DSN" \
  --version-id 9542cb05-3e08-4009-be48-9bff945c23f6 \
  --original "$PRP_PDFS/山东省_济南市儿童医院_1212419_20260213.pdf" > "$PRP_EVIDENCE/s5-preview.json"

# 应用：相同命令加 --apply，输出另存为各自 sN-applied.json。
# 例如 s4：
"$PRP_PY" scripts/patient_record_inline_images_backfill.py --dsn "$PRP_DSN" \
  --version-id 9f89575d-cac2-46bf-9f61-7c88a581281e \
  --original "$PRP_PDFS/山东省_济南市儿童医院_1238805_20260301.pdf" --apply > "$PRP_EVIDENCE/s4-applied.json"

# 在三个版本均应用后重建。沿用隔离 PG / Qdrant collection / endpoint allowlist。
"$PRP_PY" scripts/patient_record_sourceqa_index.py --user-id "$PRP_OWNER_ID" \
  --version-id 4f2d10ca-71a4-4c76-90a3-e3aae6fd8823 \
  --version-id 9f89575d-cac2-46bf-9f61-7c88a581281e \
  --version-id 9542cb05-3e08-4009-be48-9bff945c23f6 > "$PRP_EVIDENCE/index-v3.jsonl"
```

索引重建会使用既有 embedding 接口并写隔离 PG/Qdrant，**补算本身不会调用任何模型**；索引也不调用生成模型。现有模型/检索端点授权照旧，不修改模型路由。若版本 ID 与现有绑定不一致，应使用实际目标版本，不能改脚本去绕过绑定检查。

新解析会自动生成这份元数据；运行服务如何加载代码由既有开发环境管理，本任务没有启停服务。补算后已冻结的旧 QA 读取不能继续复用，应重新发起问题。M4 无需重新运行。

## 离线复核

```sh
"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py \
  tasks.patient-record-platform.evidence.p1-inline-image-markers.offline_suite \
  tasks.patient-record-platform.evidence.p1-inline-image-markers.replay_regression
"$PRP_PY" tasks/patient-record-platform/evidence/p1-inline-image-markers/survey.py
```

离线 suite 使用原 runner 的网络/DB/子进程/`.env` 禁止机制。原 `test_patient_record_processing` 是 DB 集成类，15 项明确跳过；原解析 CLI 的 1 项子进程测试明确跳过，其余解析/转写投影/scan_hint/Source QA 隔离/M4 重放均实际运行。新增真实 PDF 测试若缺文件会带原因跳过，不用合成病历替代。历史严格录制测试只读 `/private/tmp/prp-fix13-after-sN.json` 中运行快照和指定生成批次的 `calls.jsonl`，不读金标目录；缺失时明确跳过。
