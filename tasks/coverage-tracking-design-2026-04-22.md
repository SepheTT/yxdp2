# Controller-Level Coverage Tracking 设计草案

- 状态：可直接实施
- 日期：2026-04-22
- 缘起：run `d093bcf2` 在 60 轮后 LLM 主动 `list_files /output` 自我收尾，只完成 5/13 个主 result 文件，`document_report_autofill_failed` 才报 `missing_result_file` × 8
- 共识：不做 prompt-only 方案；必须是 controller 硬门控

## 一、核心要求（Codex 已同意的边界）

1. **硬门控，不是 prompt 增强** — 在 tool call 入口做验证
2. **completed 按"文件存在 + 通过预校验"判定**，不按"曾经 write 成功过的 event log"
3. **不限制写入顺序** — missing > 0 时只禁止 finalize / 写无关文件 / 覆盖 completed；允许写任意 missing 文件
4. **辅助操作不限制** — read_file / list_files / execute_command 都放行

## 二、数据结构

```python
@dataclass
class RunCoverageState:
    expected_result_files: set[str]    # 从 contract_summary.expected_result_files 读
    completed_result_files: set[str]   # 每次 tool_result 后重算
    fission_files: set[str]             # result_*__fission_*.json 临时文件（不计 completed）

    @property
    def missing(self) -> set[str]:
        return self.expected_result_files - self.completed_result_files

    @property
    def is_complete(self) -> bool:
        return not self.missing

    def to_diag(self) -> dict:
        return {
            "coverage_expected_count": len(self.expected_result_files),
            "coverage_completed_count": len(self.completed_result_files),
            "coverage_missing_count": len(self.missing),
            "coverage_missing_files": sorted(self.missing),
        }
```

## 三、completed 判定（幂等、基于状态）

```python
def recompute_completed(
    session,                    # sandbox session to read /work files
    scan_bundle: dict,
    current_state: RunCoverageState,
) -> RunCoverageState:
    """Rescan /work/ and validate each expected file against contract."""
    completed: set[str] = set()
    for result_file in current_state.expected_result_files:
        path = f"/work/{result_file}"
        ok, content = session.read_text_file(path, max_chars=_MAX_RESULT_READ)
        if not ok:
            continue  # not present yet
        try:
            payload = json.loads(content)
        except ValueError:
            continue  # exists but unparseable — don't count
        validation = validate_single_document_result_file(
            scan_bundle=scan_bundle,
            result_file_name=result_file,
            result_payload=payload,
        )
        if not validation.get("errors"):
            completed.add(result_file)
    return replace(current_state, completed_result_files=completed)
```

**幂等性保证**：每次 tool_result 后重扫。不依赖事件历史。LLM 即使删文件 / 覆盖、状态也能即时反映真实。

## 四、硬门控触发点

### Gate 1: finalize / assemble 前

```python
def check_finalize_allowed(state: RunCoverageState) -> tuple[bool, str | None]:
    if state.is_complete:
        return True, None
    return False, (
        f"还缺 {len(state.missing)} 个主 result 文件未补齐："
        f"{sorted(state.missing)}。"
        "请先写完所有 result_*.json 再进 finalize/assemble。"
    )
```

**触发时机**：
- `document_report_autofill` tool call 前
- LLM 发出 final message（认为已完成）前
- 任何尝试读 `/output/report.md` 前

### Gate 2: write_file 前

```python
def check_write_allowed(
    path: str,
    state: RunCoverageState,
) -> tuple[bool, str | None]:
    """Only applies to /work/result_*.json writes (main result files)."""
    if not _is_main_result_path(path):
        return True, None  # fission / template / other files not gated
    filename = _path_to_filename(path)

    # Reject: writing a file NOT in expected set
    if filename not in state.expected_result_files:
        return False, (
            f"`{filename}` 不在契约期望的 result 文件清单中。"
            f"合法目标：{sorted(state.missing)}"
        )

    # Reject: overwriting a completed file (except via fission merge)
    if filename in state.completed_result_files:
        return False, (
            f"`{filename}` 已完成且通过契约校验。不得重写。"
            "如需局部修改请走 fission 路径。"
        )

    # Allow: writing any missing main result file (no order constraint)
    return True, None
```

**不检查**：
- read_file / list_files / execute_command — 完全放行
- fission 临时文件（`result_*__fission_*.json`）— 由 P0b fission 逻辑另管
- result_template_*.json — 平台 prewarm 产物，LLM 本就不应写

### Gate 3: LLM 声称完成

如果 LLM 在 final message 中表达"已完成"（可通过 checker 工具或一个新 `report_ready` 信号），用 Gate 1 阻断。

## 五、集成点

在 `deep_agent_tool_runtime_service.py::run_tool_runtime_agent` 主循环内：

```python
# Init once per run, after prewarm
coverage_state = RunCoverageState(
    expected_result_files=_extract_expected(prewarmed_scan_bundle),
    completed_result_files=set(),
    fission_files=set(),
)

# After each tool_call_finished / tool_call_failed that touched /work/:
coverage_state = recompute_completed(session, prewarmed_scan_bundle, coverage_state)
trace_coverage_diag.append(coverage_state.to_diag())

# Before every write_file tool call:
if tool_name == "write_file":
    ok, msg = check_write_allowed(tool_args["path"], coverage_state)
    if not ok:
        tool_payload = {"ok": False, "path": path, "error": msg, "blocked_by": "coverage_gate"}
        # skip actual write

# Before invoking document_report_autofill (or equivalent finalize path):
ok, msg = check_finalize_allowed(coverage_state)
if not ok:
    # inject coverage error back as tool_result forcing LLM to continue
    ...
```

## 六、Observability

每次 tool_result 后更新 trace 的 coverage block：

```python
trace["coverage"] = {
    "expected_count": ...,
    "completed_count": ...,
    "missing_count": ...,
    "missing_files_latest": ...,
    "gate_write_rejections_count": ...,
    "gate_finalize_rejections_count": ...,
    "coverage_state_history": [... snapshot per round ...],  # optional
}
```

SSE event 层面，`tool_call_failed` 已承担 gate 拒绝信号；另加一个 `coverage_progress` event 可选，标注每次 completed 变化时的 diff。

## 七、测试骨架（参考）

见 `backend/tests/unit/test_coverage_tracking_skeleton.py`（同步附带）。覆盖：

- **基线态**：expected={a,b,c}, completed=∅, missing={a,b,c}
- **写 a 成功**：completed={a}, missing={b,c}
- **写 b 内容有错（evidence_not_in_source）**：validator 拒，completed 不变
- **写 b 第二次正确**：completed={a,b}
- **试图 finalize 时 missing=c**：Gate 1 拒
- **试图覆盖 a**：Gate 2 拒
- **试图写非 expected 的 xxx.json**：Gate 2 拒
- **写任意 missing（c 或 b 都可）**：Gate 2 允许
- **read_file / list_files**：不受 gate 限制
- **fission 临时文件**：不计入 completed，不 block

## 八、边界和非目标

### 非目标

- 不做 coverage-based **重试策略升级**（交给 P0b fission 路径）
- 不限制 LLM 对**已 completed 文件**的读 / 引用（只禁止覆盖）
- 不按顺序推进（LLM 可任意挑 missing 里的文件写）

### 边界

- 如果 `expected_result_files` 为空（非 document-runtime 场景），整个 coverage gate **禁用**。`is_complete = True`，所有 gate 不触发。
- Fission merge 完成时（`result_*__fission_*.json` 被合并回 `result_*.json`），由 P0b merge 逻辑负责更新 completed_result_files，coverage_state 下次 rescan 自然捕获。

## 九、与既有 P0 retry cap 的交互

- Gate 2 write_file 拒绝 **不计入** `_VALIDATOR_RETRY_CAP` 的 retry 池（那个 cap 只作用于 P0 语义 code）
- coverage gate 拒绝产生的 `tool_call_failed` event_code 用独立新 code：`coverage_gate_violation` 或 `coverage_missing_files_block_finalize`

## 十、工程量估计

- coverage state + recompute：~80 行
- 两个 gate 函数 + 集成点：~100 行
- 单测（8 个场景）：~200 行
- Trace / diagnostics 暴露：~30 行
- **合计 ~400 行**，2-3 天

## 一句话

**Controller 维护完成度；LLM 写哪个由它挑，finalize 由 controller 决定能否进**。其他一切照旧。
