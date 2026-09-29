# Source QA 手写提示与列表送审修复

## 已实现

- `handwriting_inline` 标记明确提示手写可能改变本句的肯定或否定；签名标记保持不变。Source QA 的索引文本、阅读文本和转写展示使用该标记，原文证据文本保持不变。投影从 `pr-sourceqa-v3` 升为 `pr-sourceqa-v4`，旧索引在读取时会被判过期。
- 发布时只检查已发布段落引用的原文单元。若其 `system_annotations` 含 `handwriting_inline`，按原文偏移截取标记前后各 15 字，附加就近提示；公开正文和 `answer_segments` 同时携带。此提示不参与 `publication_outcome`，与 fix5 的「未经核实」提示可共存。
- 带引用、以冒号结尾的引导段落后紧跟无引用 Markdown 列表或表格时，列表或表格并入同一个候选段落；超长时按行切分并重复引导句和引用。普通无引用段落仍留在 `untrusted_draft_remarks`。

## 索引重建命令（未执行）

在本工作目录运行，为每个需要使用 Source QA 的病历版本重复 `--version-id`：

```bash
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/patient_record_sourceqa_index.py \
  --user-id <授权用户ID> --version-id <病历版本ID>
```

## 离线验证

- 新增测试先于实现运行，后端 8 例中 5 个断言失败、1 个报错；前端就近提示断言失败。实现后新增后端 10/10 通过。
- fix5 的原始 114 模块清单加 `offline_tests.py`：1407 run、1326 pass、62 skip、35 error、1 failure。相对 fix6，失败、错误、跳过的用例身份均相同；仅 `test_partial_publication_fix5` 多运行并通过 1 例。唯一 failure 仍是 `test_agent_runtime_phase6_host_policy.test_host_api_rejects_non_object_state_and_invalid_finalizer_contract` 的 503 与既有预期 422 不符。
- 前端 `npm run test:patient-records`、`PatientRecordAnswer.test.tsx`、`InlineImageText.test.tsx`、`PartialPublication.test.tsx` 和 `tsc --noEmit` 均通过。`git diff --check` 通过。
- 完整日志见 `logs/`，逐模块结果见 `results/`、`results.json`、`summary.json`。离线守卫阻断网络、数据库、子进程及私有输入读取；未调用真实模型、启停服务、读取 `.env` 或金标目录。

## 边界

当前只证明离线契约。实际 27B 是否按新标记修正语义判断，需要以后在允许真实运行时确认；即使模型继续忽略标记，已发布段落的就近提示仍由后端确定性生成。
