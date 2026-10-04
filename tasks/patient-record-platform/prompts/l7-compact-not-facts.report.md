本次仅关闭一项 review finding：恢复有原文用药条目的既有交付结构，避免把已验证的事实引用流程改成模型自行组装事实。

`linked()` 已恢复与其他种类相同的 `fact_id=identity`、`dimension`、`record_refs=[{source_ref, subrange}]`、`originals` 返回值；`compact_medication()` 保持没有任何事实字段。生产代码中已删除新增的 `original_refs` 分支，`prune_originals()` 恢复只依据 `record_refs`。

`select_materials()` 保留逐条裁剪：先按既有顺序耗尽非用药积木和附件，再从最后一条用药开始移除 `fact_id`、`dimension`、`record_refs`，调用 `prune_originals()`，按 `entry_id` 记录 `record_evidence_missing` gap。其他条目仍引用的共享原文保留，全部用药台账条目保留；原文耗尽后才逐条裁掉可选扩展字段。

用药 `model_note` 恢复原年龄/体重说明，仅追加指定句子：“没有 record_refs 的用药条目只是台账导航：该条无原文，只能记台账，不能作为事实引用。”积木描述中 #621 的台账不适用类别码、短理由、单列且不计已查/未查措辞保留。新增 8 项测试及 `test_patient_record_ledger_coverage.py` 已适配恢复后的结构。

样本 4 的证据来自仓库外 `s4/tool-acceptance/service-snapshot.json`：第 13 页 `13:blocks:26..29`，occurrences `31:4..31:7`。原始事实均被标为 `medication_order` / `order_type=出院带药`，没有 dose/frequency；对应原文实际是护理饮食与避免感染、两周后随访复查、追踪病理结果、病情变化及时就诊，均非药品。离线重算确认四项仍为 `unresolved_items`，`classification=undetermined`、`classification_reason=fact_source_not_uniquely_resolved`、`source_role=narrative_mention`、`order_type=None`。这是上游误标，本次未改出院规则或提取逻辑。

从各自 `backend/` 串行运行下列两组测试，统一指定 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7ledger_test`、`YXDP2_TEST_MODE=1`、`LLM_MOCK_MODE=true`，并启用现有 `L7_MEDICATION_SNAPSHOT` 样本 1 冻结回放。

```sh
python -m unittest discover -s tests -p 'test_patient_record*.py' -v
python -m unittest discover -s tests -p 'test_*.py' -v
```

基线为 `origin/main` 的 `ebe4ab1fdaa6cc95676d10c45b4cba24360b0c0a`，通过 `git archive` 导出到临时目录；修改版保留当前工作区未提交修改。

| 测试 | origin/main | 修改版 | 新增失败 |
| --- | --- | --- | --- |
| patient_record | 936 项；22 错误；2 跳过 | 944 项；22 错误；2 跳过 | 0；错误名单相同 |
| FULL | 11,518 项；92 失败；274 错误；65 跳过 | 11,526 项；90 失败；273 错误；65 跳过 | 0 |

新增 8 项全部通过，包括旧事实结构、紧凑导航边界、裁剪后引用被拒绝、最后条目优先、非用药与附件先耗尽、共享原文保留及完整出院规则入提示词。两组测试均未全绿；patient_record 错误涉及缺少本地回放文件及导入路径。全量仅基线出现的三项涉及文档蒸馏和用药安全 readiness；未将这些差异归因于本次修复。

[patient_record 修改版日志](/private/tmp/l7compact-fix1-after-focused.log)、[基线日志](/private/tmp/l7compact-fix1-origin-focused.log)；[FULL 修改版日志](/private/tmp/l7compact-fix1-after-full.log)、[基线日志](/private/tmp/l7compact-fix1-origin-full.log)；[失败名单对照](/private/tmp/l7compact-fix1-comparison.json)。

四次测试的数据库连接审计均仅含 `pharmacy_review_l7ledger_test`。`git diff --check` 通过，五个被测代码/测试文件在测试后哈希未变化。未读取或修改 `.env`，未调用真实模型，未提交。

READY（本次修正与离线回归；全套测试仍未全绿）。
