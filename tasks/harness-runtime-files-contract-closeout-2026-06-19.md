# Runtime Files Contract Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 4 / runtime files data-source contract

## 交付

- `docs/skill-authoring/RUNTIME_FILES.md`
- `docs/skill-authoring/DATA_SOURCES.md`
- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/README.md`
- `docs/skill-authoring/ledger.yaml`
- `backend/tests/unit/test_skill_authoring_docs.py`

## 口径

这刀没有发明新的 runtime 字段。它把现有代码已经支持的路径写清楚:

```text
input_files / runtime_file_ids
  -> visibility checked resolution
  -> staged read-only under /input
  -> read_file or /skill/scripts consume /input/<name>
  -> /work for intermediate files
  -> /output for final artifacts
```

## 边界

- runtime uploaded files 是文件输入, 不是平台 KB evidence。
- PDF parsed text sidecar 是 opportunistic, 不能假设每个 PDF 都有。
- DB table/view 查询、真实 PHI case context、case facts as evidence 仍不在本刀。

## 验收

新增文档测试锁定:

- runtime files capability 不再是 `future_needed`。
- 关键 code anchors 以 symbol 形式存在。
- `RUNTIME_FILES.md` 明写 `/input` read-only、`/work`/`/output`、非 KB evidence 边界。
