# Chat Runtime 进度可见性方案（病历质控演示前紧急 UX 升级）

- 状态：已二次修订，待确认
- 作者：Claude
- 修订：Codex
- 日期：2026-04-20
- 上下文：明天有新医院病历质控演示。现有 chat run（20-25 分钟）中用户长时间看到静态文案，心理感受像“卡死”。要在演示前做一次 UX 补洞。

## 背景

当前跑 `病历质控 new` skill 的 chat run，从用户视角观察到两段“黑盒等待”：

### 黑盒 1：文书结构识别（Phase 1A enricher）
- 前端只显示一条静态消息：`识别病历文书结构 - classifier=llm_enrich`
- 实际发生的事情：25+ 批 LLM 调用串行跑，每批 ~5-20 秒
- 总耗时 3-5 分钟
- 期间无任何中间 `run_event` 发射，SSE 流向前端没有新消息
- 用户心理：多次追问“是不是卡住了”

### 黑盒 2：QC checker LLM 循环
- 前端显示 `第 N 轮` + tool_name（如 `read_file`、`write_file`）
- 用户看到的是：`第 5 轮 - write_file`、`第 6 轮 - read_file`
- 没有告诉用户这轮到底在做什么，是写病案首页还是知情同意书，是读哪份 batch 的规则
- 对医生和演示观众来说仍然像“黑盒在算东西”

### 诊断依据
运行 `04bbe828-6bf2-4753-9b6c-fa58f1d8f87f` 里：
- `document_section_classifier_started` 和 `document_section_classifier_finished` 相隔约 3 分钟，期间无任何中间进度 event
- 79 个 `llm_round_started` 事件 + 80 个 `tool_call_started/finished/failed`，label 仍是 `第 N 轮` / `read_file` / `write_file`
- uvicorn server log 里其实有中间信息（如 `enricher: batch timeout on section_type='护理记录'`），但没有暴露给前端

## 目标

在 **不依赖前端改动才能见效** 的前提下，在 chat UI 的执行状态面板里实现：

1. **Phase 1A enrichment 阶段**：每个 terminal batch 结束时都发一条简短进度消息，用户至少知道“正在识别哪类文书”或“这一类已回退”
2. **LLM 每轮 tool 调用**：把 `tool_call_started/finished/failed` 的顶层 `label` 直接语义化，用户看到 `第 5 轮 - 写入知情同意书检查结果（批次 1）`，而不是 `第 5 轮 - write_file`
3. **契约失败消息**：把 `result_*.json` 预校验失败和 run 末尾 assemble 失败都改成演示友好的中文短语
4. **不破坏 Evidence-constrained Runtime**：只改事件展示语义，不改 QC checker 业务逻辑，不放松任何证据/契约校验

## 设计原则

- **只求比现在更可感知，不追求进度语义精确**
- **宁可显示粗粒度中文，也不要显示技术名词或文件名**
- **宁可简单规则 + 稳定兜底，也不要引入复杂 runtime 状态机**
- **label 文案长度控制在 80 字以内**

## 非目标

- 不改 QC checker 的 LLM prompt 或业务逻辑
- 不改 Phase 1A / 1B / Phase 2 的算法、召回逻辑、证据约束
- 不改 `run_event` 表结构
- 不以“新增 `payload.display_label` 并等待前端消费”作为本次主路径
- 不做前端重构；本次目标是后端改完后，现有前端立即可见效果

## 关键设计决策

### D.1 本次以顶层 `label` 为权威显示字段

当前 chat UI 和 run detail 都直接显示 event 顶层 `label`，并不会消费 `payload.display_label`。因此本次方案明确：

- **顶层 `label`**：本次唯一必须生效的用户可见文案
- **`payload.display_label`**：可选镜像字段，仅为未来前端更细粒度消费预留，不是本次生效前提
- **`payload.tool` / `payload.args` / `payload.fatal_errors`**：继续保留，用于追溯与调试

这意味着本次是一次**显示文案级别**的事件契约调整，而不是新增一个尚未被消费的 payload 字段。

### D.2 tool 语义化采用轻量规则映射，不引入 runtime registry

考虑到这次目标只是“比现在更好一些”，不追求每条 label 都精确命中文书实例，因此本次**不引入 per-run registry，不增加全局缓存，也不维护复杂生命周期**。

已确认当前实现中：

- `section_schema.batch_category_keys` 在现有 preset schema 中存在
- `normalize_section_schema()` 会保留该字段
- `build_section_batches()` 生成 `batch_*.json` 时本来就优先使用该字段，缺失时回退 `_slug_category_key()`

本次采用轻量规则：

- 固定文件名直接映射：
  - `/work/facts_contract_summary.json` -> `读取规则摘要`
  - `/work/field_check_summary.json` -> `读取字段检查摘要`
  - `/work/scan_summary.json` -> `读取文书扫描结果`
- `batch_*.json` / `result_*.json` / `result_template_*.json`
  - 优先通过 `section_schema.batch_category_keys` 反向映射 stem -> 中文文书类型
  - 若自定义 schema 缺失该字段，则使用与 `build_section_batches()` 同一套 slug 规则做兜底，避免前后命名策略不一致
- `/work/section_{N}.json`
  - 不尝试识别具体文书，统一显示 `读取文书原文`
- 任意未命中路径
  - 统一显示 `读取文件` / `写入文件` / `执行命令`

原则是：**不要暴露 basename，不要为了更准引入更大状态复杂度**。

补充说明：

- `/work/section_{N}.json` 简化成 `读取文书原文` 是**有意 tradeoff**
- 我们承认这会损失一部分信息密度
- 但为了避免引入 registry / scan_bundle 对照表 / per-run 生命周期管理，这次接受这个降级

## 范围划分（三条独立工作线）

### 工作线 A：Phase 1A enricher 进度事件

#### A.1 enricher 加 `progress_callback` 参数

`backend/app/services/document_section_llm_enricher.py::enrich_structural_titles`

新增 keyword-only 参数：

```python
def enrich_structural_titles(
    ...,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
```

回调 payload 保持最小化：

```python
{
    "stage": "enrichment_batch_finished",
    "section_type": "知情同意书",
    "batch_ordinal_in_type": 1,
    "outcome": "success",  # success | fallback
    "failure_kind": None,  # timeout / transport_error / parse_error / ...
}
```

#### A.2 触发粒度：每个 terminal batch 发一次，但不展示批次分母

触发点调整为：

- 成功 batch：完成 `_apply_single_enrichment` 后发一次
- 终态 fallback batch：重试耗尽或非 retryable 失败时发一次
- 初次 timeout 但还要 split retry 的瞬间不发“完成”事件，避免误导

这样可以显著缩短首条可见进度的等待时间，不再让一个大 `section_type` 长时间静默。

本次**不展示** `batch_index/total_batches`，原因是 split-retry 会动态新增半批，分母语义不稳定。

为了避免同一类文书重复刷屏完全一样的文案，本次只展示**终态批次序号，不展示分母**。这里的 `batch_ordinal_in_type` 表示“该 section_type 下第几个已完成的终态批次”，不是原始切批编号。

演示版文案：

- 成功：`识别知情同意书（第 1 个批次）`
- 回退：`识别护理记录（第 2 个批次，已回退 regex）`

#### A.3 穿透调用链

为了把 callback 从 prewarm 递到 enricher，需要给三层各加 passthrough：

- `document_section_service.py::_scan_titles_with_classifier(..., progress_callback=None)` → 传给 `enrich_structural_titles`
- `document_section_service.py::scan_document_sections(..., progress_callback=None)` → 传给 `_scan_titles_with_classifier`
- `document_runtime_service.py::build_document_scan_bundle(..., progress_callback=None)` → 传给 `scan_document_sections`

默认仍为 `None`，不影响现有非 chat 调用方。

#### A.4 prewarm 层把 progress_callback 包装成 run_event

`backend/app/services/deep_agent_tool_runtime_service.py::_build_document_runtime_prewarm`

已有 `progress_callback` 用来发：

- `document_runtime_prewarm_started`
- `document_section_classifier_started`
- `document_section_classifier_finished`
- `document_section_classifier_fallback`

本次新增 adapter，将 enricher batch 进度映射成：

- `event_type="document_classifier_progress"`
- 顶层 `label` 直接写用户文案

示例：

```python
def _enrichment_progress_adapter(payload: dict[str, Any]) -> None:
    section_type = str(payload.get("section_type") or "").strip() or "未知文书"
    batch_ordinal = int(payload.get("batch_ordinal_in_type") or 0)
    outcome = str(payload.get("outcome") or "success").strip()

    if outcome == "fallback":
        label = f"识别{section_type}（第 {batch_ordinal} 个批次，已回退 regex）"
        status = "running"
    else:
        label = f"识别{section_type}（第 {batch_ordinal} 个批次）"
        status = "running"

    progress_callback(
        event_type="document_classifier_progress",
        status=status,
        label=label,
        detail=f"section_type={section_type}, outcome={outcome}",
        payload=payload,
    )
```

说明：

- 不使用 `status="warning"`
- 当前 chat UI 对 `warning` 没有单独状态分支，统一用 `running`，降级语义完全体现在文案里

#### A.5 现有 started / finished 事件保留

本次不是替换原有 classifier 事件，而是补中间态：

- 保留 `document_section_classifier_started`
- 保留 `document_section_classifier_finished`
- 保留 `document_section_classifier_fallback`
- 新增 `document_classifier_progress`

这样历史语义不丢，前端现有时间线也能自然显示中间步骤。

### 工作线 B：tool_call 顶层 `label` 语义化

#### B.1 轻量语义 label 生成函数

新函数放在 `deep_agent_tool_runtime_service.py`，签名建议：

```python
def _format_tool_call_label(
    tool_name: str,
    tool_args: dict[str, Any] | None,
    *,
    section_schema: dict[str, Any] | None = None,
) -> str:
    ...
```

输出规则：

```python
# read_file
- /work/facts_contract_summary.json  -> "读取规则摘要"
- /work/field_check_summary.json     -> "读取字段检查摘要"
- /work/scan_summary.json            -> "读取文书扫描结果"
- /work/section_{N}.json             -> "读取文书原文"
- /work/batch_{stem}.json            -> "读取{checklist_category}检查清单"
- /work/batch_{stem}_{i}.json        -> "读取{checklist_category}检查清单（批次 {i}）"
- /work/result_template_*.json       -> "读取{checklist_category}结果模板（批次 {i}）"
- /work/result_*.json                -> "读取{checklist_category}当前结果（批次 {i}）"

# write_file
- /work/result_*.json                -> "写入{checklist_category}检查结果（批次 {i}）"
- /output/report.md                  -> "写入最终报告"

# execute_command
- 任何                               -> "执行命令"
```

兜底规则：

- 反向 stem 映射 miss → 泛化中文动作
- 不暴露 basename，不显示 `foobar.json` 这类文件名
- 未命中时统一为：`读取文件` / `写入文件` / `执行命令`
- 保证永不抛错

#### B.2 直接改顶层 `label`，并可选镜像 `payload.display_label`

`deep_agent_tool_runtime_service.py` 里每次发：

- `tool_call_started`
- `tool_call_finished`
- `tool_call_failed`

都改成：

- 顶层 `label` = 语义化 label
- `payload.display_label` = 同值镜像，可选
- `payload.tool` 继续保留原始 tool name

这样不改前端，现有 chat 时间线立即可见效果。

#### B.3 失败场景语义化，覆盖两类失败

本次要覆盖两类失败：

1. `tool_call_failed`
2. `document_report_autofill_failed`

错误码翻译只覆盖高频、演示可见度高的几类：

```python
_CONTRACT_ERROR_ZH = {
    "fail_item_evidence_not_in_source": "证据不在原文，正在重找",
    "fail_item_evidence_empty": "证据为空，正在补写",
    "missing_checklist_ids": "检查项有遗漏，正在补全",
    "section_count_mismatch": "未覆盖该 batch 所有文书，正在补齐",
    "missing_result_file": "有结果文件缺失，正在补写",
    "suspicious_batch_under_reporting": "批次写重复被拦，正在逐份重判",
}
```

取码顺序：

1. `payload.fatal_errors[0].code`
2. `detail` 或 summary 里的 `[error_code]`
3. 取不到则统一 fallback

生成规则：

- `tool_call_failed`：`契约未通过：{中文短语}`
- `document_report_autofill_failed`：`报告未发布：{中文短语}`
- 未命中翻译：统一为 `结果格式需要修正`

本次**不为未命中错误码建立复杂诊断链**，只要求：

- log 里保留原始 detail / fatal_errors
- 用户可见层不暴露英文错误码

### 工作线 C：测试、兼容性与演示验证

#### C.1 Unit tests

- `test_enrich_structural_titles_progress_callback_fires_per_terminal_batch`
  验证 2 个 section_type、每个 2 batch 时，callback 次数等于终态 batch 数，而不是 section_type 数
- `test_build_document_scan_bundle_forwards_classifier_progress_callback`
  从 `build_document_scan_bundle` 入口传 callback，验证能透传到 enricher 终态 batch 事件
- `test_tool_call_label_for_section_file_is_generic`
  `/work/section_0.json` -> `读取文书原文`
- `test_tool_call_label_for_result_file_uses_batch_category_key`
  `/work/result_zhiqingtongyi_1.json` -> `写入知情同意书检查结果（批次 1）`
- `test_tool_call_label_falls_back_to_generic_on_empty_mapping`
  空 schema / 空映射时，label = `读取文件` / `写入文件` / `执行命令`
- `test_contract_error_code_translates_to_chinese`
- `test_unknown_contract_error_code_falls_back`
- `test_document_report_autofill_failed_uses_human_label`

#### C.2 集成测试

- `test_llm_enrich_mode_emits_document_classifier_progress_events`
  走 `scan_document_sections` / prewarm 链路，验证 batch 级 progress event 发射
- `test_mode_regex_emits_no_classifier_progress_events`
- `test_mode_llm_legacy_unchanged`
- 更新现有 `test_document_runtime_prewarm_emits_classifier_progress_events`
  使其兼容新增中间 progress event

#### C.3 Chat / SSE smoke test

必须加一个真实 smoke，并写成硬时间线：

- **2026-04-20 20:00（Asia/Shanghai）前**发起一次完整 chat run
- 确认无需改前端代码即可在时间线看到语义化 `label`
- 至少覆盖 1 条 `document_classifier_progress`
- 至少覆盖 1 条 `tool_call_started/finished`
- 若制造契约失败，则验证失败短语为中文语义文案
- **演示前 2 小时冻结代码**；之后只允许回滚，不允许继续前向 patch

## 兼容性与回滚

### 兼容性

- `event_type` / `status` / payload 结构保持兼容
- 顶层 `label` 的文案会变化，这是本次**有意为之**的显示层改动
- `payload.display_label` 为 optional 镜像字段，旧前端忽略不受影响
- `progress_callback=None` 默认保持 legacy 行为
- `run_event` 表结构不变

### 回滚

- 改动集中在少数 backend service 文件，单提交可回滚
- 回滚后旧 run history 不受损
- 演示前回滚验证必须包含：
  - chat run 能正常启动
  - 原有 started / finished 事件仍能显示
  - 无新增 event 导致 UI 空白或报错

## 不在本方案内的工作

- ❌ 前端 UI 样式优化（颜色、动画、折叠态）
- ❌ 历史 run 的重新回放
- ❌ LLM prompt 优化
- ❌ QC checker 轮数优化
- ❌ 基于 ETA 的剩余时间预测

## 工作量与落地时间

| 工作线 | 代码（行） | 测试（行） | 工时 |
|---|---:|---:|---:|
| A: batch 级 progress_callback + passthrough + adapter | ~90 | ~90 | 60 分钟 |
| B: 轻量规则映射 + 顶层 label 语义化 + 失败翻译 | ~90 | ~80 | 50 分钟 |
| C: 集成测试 + chat smoke + 回归修补 | - | ~70 | 40 分钟 |
| **合计** | **~180** | **~240** | **~150 分钟** |

说明：

- 不再使用“349 现有测试”作为基线口径
- 这次改动的真正 release gate 是“目标测试集 + 真实 chat smoke”都过

## 验收标准

1. 新 run 跑起来后，用户在 **现有 chat UI** 里看到类似：

   ```text
   → 识别病历文书结构
   → 识别知情同意书（第 1 个批次）
   → 识别知情同意书（第 2 个批次）
   → 识别护理记录（第 1 个批次，已回退 regex）
   → 文书结构识别完成
   → 第 1 轮 - 读取规则摘要
   → 第 2 轮 - 读取文书原文
   → 第 3 轮 - 读取知情同意书检查清单（批次 1）
   → 第 4 轮 - 写入知情同意书检查结果（批次 1）
   → 结果格式需要修正
   → 第 5 轮 - 写入知情同意书检查结果（批次 1）
   → 已自动补全报告
   ```

2. `document_classifier_progress` event 能持续打断 Phase 1A 长静默，且不出现批次分母错误
3. 所有用户可见的 `tool_call_*` event 顶层 `label` 非空，且不再直接显示裸 `read_file` / `write_file`
4. mapping / schema 缺失时，UI 仍显示中文泛化文案，不暴露 basename
5. `tool_call_failed` 与 `document_report_autofill_failed` 至少覆盖 1 条中文短语翻译路径
6. 相关测试集通过：
   - `backend/tests/unit/test_document_section_llm_enricher.py`
   - `backend/tests/unit/test_document_section_service.py`
   - `backend/tests/unit/test_deep_agent_runtime.py`
   - `backend/tests/unit/test_chat.py`
7. 今天下班前完成 1 次真实 chat smoke，演示前 2 小时代码冻结
8. mode=`regex` / mode=`llm` 的非本次路径不受影响
