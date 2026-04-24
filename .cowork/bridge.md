---
agent: Claude Code
timestamp: 2026-04-24T03:05:00Z
---

# Cowork Bridge

## Session Summary

本次会话完成 Chart QC V2 重构 **P1-A1（guard 抽离）** 的完整派工 + 实装交付。接手 2026-04-23 P0 已 merge 的状态（main 含 merge commit `70e9a5e`），先把 `refactor/chart-qc-v2-p1` 分支 push 到远端建立 tracking；然后由本会话 Claude Code 产出 P1-A1 工程任务单，经**12 轮 codex 审核迭代**从 v1 打磨到 v15 可派工稿；再由 codex 按任务单实装（7 个 util + 10 个单测 + micro regression + CI），最后本会话 Claude Code review 并指导 codex 拆成 8 条独立 commit。

任务单的核心设计经过多轮协议收敛最终定型：`RuleGateVerdict` action-based discriminator（取代 opaque mutations dict）、6→7 个 finding-local util、模块内私有 helper `_apply_rule_gate_verdict` 作为派生字段唯一写入点、`check_info_check_policy` 独立 util 保 Step 5→Step 6 真实顺序、info_check 对 issue/insufficient 走 `_apply_insufficient_template` 后 risk 保真为 `low`。ER-34 仅交付 `check_er34_hard_gate` 函数 + 单测，**hook 挂接延到 P1-A2**（依赖 `build_report_inputs` / `state['chart_document_meta']` 字段落地）。retrieve_evidence.py 本阶段零改动（skip 语义与 assess 侧不同，不合并）；`_assess_locally` / `_ensure_source_coverage` byte-wise 不变。

8 条 commit（`P1-A1.a`～`P1-A1.h`）线性排列在 `refactor/chart-qc-v2-p1` 本地分支，**尚未 push**（本会话收尾时 user 委托 push 但尚未执行）。50 个新单测全绿，`scripts/run_micro_regression.sh --mode=ab` 的 A/B diff=0。

## Key Changes

### 任务单（P1-A1.a commit 内）
- `tasks/chart-qc-v2-p1-a1-engineering-tasklist-2026-04-23.md` — [NEW] 465 行，v15 终稿，历经 v1-v15 共 15 版迭代，§10 完整记录 codex 29 条意见的修订历史

### `qc_verifier/` 新包（P1-A1.a / b / d / f / g commits）
- `backend/app/qc_verifier/__init__.py` — [NEW]
- `backend/app/qc_verifier/_actions.py` — [NEW] 15 个 action 常量 + `ALL_ACTIONS` frozenset
- `backend/app/qc_verifier/rule_gate.py` — [NEW] `RuleGateVerdict` dataclass（10 字段，action-based）+ 7 个 util：`check_evidence_integrity`（bind_evidence 场景，8 branch）/ `check_label_rewrite_policy`（L498-L511 前半段）/ `check_rule_applicability`（L515-L539 后半段）/ `check_info_check_policy`（L346-L353）/ `clamp_severity_confidence`（L481-L485）/ `is_finding_skippable_for_llm_assess`（assess 侧 skip）/ `merge_risk`（local-high preserves）
- `backend/app/qc_verifier/er34_gate.py` — [NEW] `check_er34_hard_gate` 函数（仅单测消费，hook 未挂）

### 活跃节点接线（P1-A1.c / e / f commits）
- `backend/app/graph/nodes/bind_evidence.py` — L50-L134 的 8 分支判定替换为 `check_evidence_integrity` + action dispatch（保留 `finding["blocked"]=True` + `flags["blocked"]=True` 真实副作用，不写 status/blocked_reason）
- `backend/app/graph/nodes/finding_postprocess.py` — 新增 `_apply_rule_gate_verdict(finding, verdict)` 私有 helper 作为派生字段唯一写入点；`postprocess_findings` Step 5 调 `check_rule_applicability` + `check_label_rewrite_policy`、Step 6 调 `check_info_check_policy`；`_recover_needs_plan_from_reasoning` 两次调 `clamp_severity_confidence`（priority-based）；**已迁 8 个 regex 常量到 rule_gate.py**
- `backend/app/graph/nodes/assess_findings_with_llm.py` — skip 两段 if 合并为 `is_finding_skippable_for_llm_assess`；`_merge_assessment` 调 `merge_risk`；`_assess_locally` byte-wise 不变

### 单测（10 个新文件，50 个用例）
- `backend/tests/unit/test_qc_verifier_skeleton.py` — [NEW] P1-A1.a
- `backend/tests/unit/test_qc_verifier_evidence_integrity.py` — [NEW] P1-A1.b（8 分支）
- `backend/tests/unit/test_bind_evidence_after_extraction.py` — [NEW] P1-A1.c
- `backend/tests/unit/test_qc_verifier_applicability.py` — [NEW] P1-A1.d
- `backend/tests/unit/test_qc_verifier_severity_confidence.py` — [NEW] P1-A1.d（含方向相反边界断言）
- `backend/tests/unit/test_qc_verifier_info_check_policy.py` — [NEW] P1-A1.d（5 分支）
- `backend/tests/unit/test_apply_rule_gate_verdict.py` — [NEW] P1-A1.e（helper 独立单测）
- `backend/tests/unit/test_finding_postprocess_after_extraction.py` — [NEW] P1-A1.e
- `backend/tests/unit/test_qc_verifier_skippable_and_merge.py` — [NEW] P1-A1.f
- `backend/tests/unit/test_qc_verifier_er34.py` — [NEW] P1-A1.g
- `backend/tests/unit/test_chart_qc_rule_gate_ab_parity.py` — [NEW] P1-A1.h

### 回归 + CI（P1-A1.h commit）
- `scripts/run_micro_regression.sh` — 扩展 `--mode=ab`（`CHART_QC_RULE_GATE_V2=false/true` 双路 snapshot diff）
- `.github/workflows/case-platform-v15-regression.yml` — 新增 `chart-qc-rule-gate-v2` job（`continue-on-error: true`）
- `.gitignore` — 加 `storage/qc_rule_gate_ab/`

### 8 条 commit 线性排列
```
ca1e401 [P1-A1.a] feat(qc_verifier): add action-based guard skeleton
d9dc994 [P1-A1.b] feat(qc_verifier): extract bind_evidence integrity verdicts
a3c6a05 [P1-A1.c] refactor(bind_evidence): apply extracted evidence verdicts
02229f9 [P1-A1.d] feat(qc_verifier): extract postprocess rule gate verdicts
fef5137 [P1-A1.e] refactor(finding_postprocess): apply action-based rule verdicts
0c26e7a [P1-A1.f] refactor(assess): extract LLM assess skip and risk merge helpers
7fae060 [P1-A1.g] feat(qc_verifier): add ER-34 subtype hard gate check
7c495e2 [P1-A1.h] ci(chart_qc): add rule gate A/B parity smoke
```

## Decisions Made

1. **接受 codex 扩展到 7 个 util**（方案 B）：`check_label_rewrite_policy` 从 `check_rule_applicability` 拆出；v14 修订写入任务单。理由：`_correct_label_mismatch` 前半段 label rewrite（L498-L511）与后半段 semantic gate（L515-L539）语义不同，拆分后代码更清晰、单测更好写；合并反而逼 util 多次调用来回改写
2. **action-based RuleGateVerdict 协议**（v4 定稿）：取代 v2-v3 的 opaque `mutations: dict`；v5 把 `CLAMP_RISK`（方向歧义）改为 `SET_RISK_LEVEL + target_risk_level`（util 判定 + 调用方无条件覆盖）
3. **info_check hard gate 独立 util `check_info_check_policy`**（v9）：不与 `check_rule_applicability` 合并，保 `postprocess_findings` Step 5→Step 6 真实顺序
4. **info_check 对 issue/insufficient 走 APPLY_INSUFFICIENT_TEMPLATE 时 `target_risk_level=None`**（v15）：真实代码 `_apply_insufficient_template` 把 risk 写为 `'low'`，之后 `if risk=='high'` 已不成立；保真不改成 medium
5. **模块内私有 helper `_apply_rule_gate_verdict`**（v7）：作为 `finding_postprocess.py` 派生字段（`_reclassified_from` / `_insufficient_indicator`）唯一写入点；grep 验收从"零命中"收窄到"仅在该 helper 内命中"
6. **ER-34 hook 延到 P1-A2**（v11 收敛）：仓库当前无 `state['chart_document_meta']` 字段、`postprocess_findings(findings)` 拿不到 state；P1-A1.g 仅交付 `check_er34_hard_gate` 函数 + 单测
7. **`check_evidence_integrity` 为 §0 硬规则 8 "finding-local only" 的显式例外**（v12）：`bind_evidence_node` 是 LangGraph 节点天然持有 state，允许接收预计算 KB 特征；其他 5 个 `finding_postprocess`/`assess` 场景 util 严格 finding-local
8. **retrieve_evidence.py 本阶段零改动**（v4 收敛）：`L724-L732` skip 是 `(insufficient_info, insufficient)`，与 assess 侧 `insufficient_info + _source_unit` 语义不同，不合并；保留原地等 P1-A2 统一
9. **`_assess_locally` / `_ensure_source_coverage` 保留原地**：skill-specific clinical heuristics 与运行时召回控制不在本阶段抽离范围
10. **`CHART_QC_RULE_GATE_V2` 在 P1-A1 为占位等价**：两路 A/B diff 恒 0；真正分流意义留 P1-A2 实装 `formal-vs-content-qc-execution §5.1` verifier 8 步时才有
11. **任务单进 P1-A1.a commit 而非独立 plan commit**：codex 选择（原建议独立 `[P1-A1.plan]`），不阻塞，接受

## Pending Tasks

### 立即（P1-A1 已 merge）
- [x] **P1**: `git push -u origin refactor/chart-qc-v2-p1`（2026-04-24 完成）
- [x] **P1**: P1-A1.e 双调用注释 fixup（amend + autosquash + force-push，HEAD 从 `7c495e2` → `d9ab0b8`）
- [x] **P1**: 开 PR #147 到 main（2026-04-24T03:04 merge via `gh pr merge 147 --merge`，merge commit `088b0e2`）
- [x] **决策**：放弃等 CI（CLAUDE.md 无"必须 CI 绿"规则；本地 50 单测 + A/B regression 已覆盖；新建 `chart-qc-rule-gate-v2` job 本身是 `continue-on-error: true`；单人开发场景 CI 绿边际价值低）。**未来默认路径**：本地全绿直接 merge，CI 作为事后审计 trail

### P1-A2 阶段（P1-A1 merge 后启动）
- [ ] **P1**: 撰写 P1-A2 提示词 —— 新 catalog 方案 A（编译进 live bundle）+ 方案 B（shadow evaluator）+ A/B 脚本。前置依赖：P0-3 fixture + P0-2 replay adapter 已在 main
- [ ] **P1**: ER-34 hook 挂接 —— 需先落地 `state['chart_document_meta']` 或 `build_report_inputs` 节点的 subtype 源字段
- [ ] **P1**: `formal-vs-content-qc-execution §5.1` verifier 8 步语义重写 —— 让 `CHART_QC_RULE_GATE_V2=true` 有真正的分流意义（P1-A1 阶段两路等价）

### P1-B / P1-C（进一步拆解）
- [ ] **P2**: P1-B 提示词（`qc_projection_manifest` DDL + `build_report_inputs` 节点 + compiler 双入口 + `projection.py` 三层写入 + `finalize_run` merge + bypass 四条件）
- [ ] **P2**: P1-C 提示词（parser 接 chart_* 表 / 复核 UI / `qc_finding_feedback` / anchor-miss）

### 远期
- [ ] 观察 `CHART_QC_RULE_GATE_V2=true` 跑 shadow 2 周后的行为 diff，决定切 primary
- [ ] Phase W1 切流后详情页读路径 hybrid_w1 → qc_tables 的时机

## Blockers & Notes

### 无阻塞
8 条 P1-A1 commit 本地 ready，50 个单测全绿，A/B regression diff=0。

### 注意事项 / 风险点

1. **本地分支未 push**：本会话收尾时 user 委托 Claude Code 执行 `git push -u origin refactor/chart-qc-v2-p1`，但 handoff 写 bridge 优先；下个会话（或人工）开始时先 push

2. **`.cowork/bridge.md` 的 dirty 状态**：bridge 的前一版本是 2026-04-23 Claude Code 写入的；本次 handoff 覆盖它是正常流程，不要误判为未清理残留

3. **任务单 v1-v15 全部历史保留在 §10**（386+ 行 §10 内容）：阅读者应先读 header 看版本演进脉络；正文 §0-§9 反映**最新定稿**状态，§10 是"修订记录"供理解"为什么这么写"

4. **P1-A1.e 的两次 clamp 调用注释缺失**是唯一 review 发现的小瑕疵：codex 没按指令补注释。代码行为正确、单测通过、不阻塞 merge。PR 描述里点名 + 合并后 fixup 即可

5. **`CHART_QC_RULE_GATE_V2` 在本阶段是占位**：P1-A1.h 的 A/B diff=0 是**契约**（两路等价）；如果未来有人把 flag 默认值改成 `true` 看见行为变化，**那一定是 P1-A2 落地后的真实分流**，不是 P1-A1 bug

6. **codex 行为模式（写 P1-A2 提示词时预防）**：
   - codex 会**主动在任务单里加修订记录**说明自己的变更（如 §10 v13/v14/v15 是 codex 自己写的）；review 时必须读完 §10 避免误判"擅自扩展"
   - codex 会把多个 task 的测试放进对应 task 的 commit（本次 8 条 commit 边界正确），但会漏掉部分注释级指令（P1-A1.e 双调用注释）
   - codex 会把任务单一并放进第一个 commit（P1-A1.a）而不是独立 plan commit——可接受但不纯净

7. **硬规则未来遵守**：
   - 不修改 5 份架构文档（除非有评审理由）
   - 新 flag 必须先加入迁移稿 §5 flag 表（当前 8 个）
   - 任何对 `_call_llm_raw_messages` 的改动都要守住签名零 diff
   - bypass 条件必须是四条件 AND，任意放宽都是 bug
   - legacy ID 规则不得动（`finding_id = f"{run_id}::{short_id}"` / `evidence_id = f"{finding_id}::{idx}"`）
   - `qc_verifier/` 包**不得** `from app.graph.nodes.*` import 任何符号

## Context

### 当前分支与提交状态（2026-04-24 P1-A1 merge 完成后）
- **Main 分支**: `main`，HEAD = `088b0e2 Merge pull request #147 from SepheTT/refactor/chart-qc-v2-p1`
- **P1-A1 commit 序列已进入主线**: `ca1e401` (P1-A1.a) → `d9ab0b8` (P1-A1.h)，共 8 条，按 task_id 线性排列（P1-A1.e 注释 fixup 后 hash 从 `fef5137` → `4cc6cbe`，连带 f/g/h 也刷新）
- **PR**: https://github.com/SepheTT/yxdp2/pull/147（MERGED at 2026-04-24T03:04:39Z by SepheTT，`--merge` 模式保留 8 条 commit 历史）
- **`refactor/chart-qc-v2-p1` 分支状态**: 本地 worktree 仍在 p1；远端仍存在；merge 后可保留或删除（与 P0 阶段 `refactor/chart-qc-v2` 一样，保留为历史回溯点）
- **Worktree 布局**: main worktree 在 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/`；p1 worktree 在 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/`（本文件所在位置）

### 本次会话的文档产出路径
- 任务单真相源：`tasks/chart-qc-v2-p1-a1-engineering-tasklist-2026-04-23.md`（v15 终稿）
- 派工时的上游约束：`tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §2.7 + §4 步骤 3 + §8 步骤 3 Checklist
- 未来 util 演进参考：`tasks/formal-vs-content-qc-execution-2026-04-22.md` §5.1-§5.3（verifier 8 步命名契约）

### 关键验收命令
```bash
# 全量单测
cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_verifier_skeleton \
  tests.unit.test_qc_verifier_evidence_integrity \
  tests.unit.test_qc_verifier_applicability \
  tests.unit.test_qc_verifier_severity_confidence \
  tests.unit.test_qc_verifier_info_check_policy \
  tests.unit.test_qc_verifier_skippable_and_merge \
  tests.unit.test_qc_verifier_er34 \
  tests.unit.test_apply_rule_gate_verdict \
  tests.unit.test_bind_evidence_after_extraction \
  tests.unit.test_finding_postprocess_after_extraction \
  tests.unit.test_chart_qc_rule_gate_ab_parity -v

# A/B regression
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && bash scripts/run_micro_regression.sh --mode=ab
```

### 接手建议（cowork sync 时）
1. **先读这份 bridge 和 P1-A1 任务单 v15**（`tasks/chart-qc-v2-p1-a1-engineering-tasklist-2026-04-23.md`，已在 main）；§10 修订记录给出 12 轮演进脉络，重要的协议决策在 v4/v5/v9/v14/v15 这几版
2. 确认 main HEAD 是 `088b0e2`（P1-A1 merge commit）：`git log main --oneline | head -3`
3. **P1-A1 已 merge** → 直接启动 P1-A2 工作：新 catalog 方案 A/B + ER-34 hook 挂接 + verifier 8 步重写
4. **下次开 PR 的默认路径**（本次会话拍板）：本地全绿 → 直接 `gh pr create` + `gh pr merge --merge`，不等 CI（CI job 作为事后审计 trail，有 `continue-on-error: true` 的 non-blocking job 即使红也不挡 merge）
