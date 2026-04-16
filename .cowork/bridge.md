---
agent: Codex
timestamp: 2026-04-12T10:21:52.140094+00:00
cwd: /Users/ryan/Documents/dev/vscodeprjs/yxdp2
branch: codex/universal-skill-platform
head: f2c06e65cf4dcbf8fc52caf4e0f3e4c1f776dddd
---

# Cowork Bridge

## Handoff Intent
用户主动要求把当前工作交接出去。下一位接手者应直接继续 raw-doc MFE-1，不要重复此前的 summary-mode 搭建工作。

## Current Goal
当前目标是把 `qwen3.5-27b` 的 raw-doc `MFE-1` 跑通并拿到可信结论。文件可读性问题已解决到“可复制到仓库本地副本”，现在的主要问题变成 raw-doc 文本提取质量与 rerun 是否能显著改善评分。

## Status Summary
此前的 Phase 1 / MFE-1 基础设施已经完成：gold baselines、evaluator、prediction runner、summary-mode 结果与文档均已落地。最近新增了 raw-doc 独立 manifest，并让 runner 在 raw-doc 失败时写 `pending` 而不是整轮挂死。随后把外部两份 `.docx` 成功复制到仓库内 `tasks/phase0/raw-doc-inputs/`，并把 `source-note.md` 路径切到了本地副本。`backend/app/parsing/docling_parser.py` 已进一步修成“保留段落边界”的原生 `.docx` 提取，`parse_document()` 对本地副本 smoke check 成功。注意：`tasks/phase0/model-fit-eval/results/raw-doc/mfe1-eval-report.json` 里的 raw-doc fail 结果是 **旧版扁平提取文本** 跑出来的，已经过时；我随后发起了新的 quick rerun（`--hybrid-runs 1`），但用户中途打断了进程，未形成新的稳定结果文件。

## Repository Snapshot
- Branch: `codex/universal-skill-platform`
- HEAD: `f2c06e65cf4dcbf8fc52caf4e0f3e4c1f776dddd`
- Last commit: `f2c06e6 feat: add phase1 model gateway check script`
- Working tree: `dirty`

## Working Tree
- Modified: `.cowork/bridge.md`
- Modified: `backend/app/parsing/docling_parser.py`
- Modified: `tasks/phase0/golden-cases/case-a/source-note.md`
- Modified: `tasks/phase0/golden-cases/case-b/source-note.md`
- Untracked: `backend/scripts/eval_phase1_model_fit.py`
- Untracked: `backend/scripts/run_phase1_model_fit_predictions.py`
- Untracked: `backend/tests/fixtures/mfe1_eval/`
- Untracked: `backend/tests/unit/test_docling_parser.py`
- Untracked: `backend/tests/unit/test_mfe1_eval.py`
- Untracked: `backend/tests/unit/test_phase1_model_fit_prediction_runner.py`
- Untracked: `tasks/phase0/model-fit-eval/`
- Untracked: `tasks/phase0/raw-doc-inputs/`
- Untracked but unrelated/noise: `tasks/phase0/handoff-2026-04-12.md`
- No staged changes

## Files Touched
- `backend/app/parsing/docling_parser.py` - 为 `.docx` 增加安全原生提取路径；先尝试原生文本，再 fallback；最新版本保留段落边界，避免把整份病历压成一段文本。
- `backend/scripts/run_phase1_model_fit_predictions.py` - 新增 `raw_doc` source mode、raw-doc/source payload 抽取、`pending` payload 回写，以及 source-mode 感知的 case hints。
- `backend/scripts/eval_phase1_model_fit.py` - MFE-1 evaluator；此前已支持 repo-relative 路径与 pending case。
- `backend/tests/unit/test_docling_parser.py` - 覆盖 `.docx` 原生提取优先级与段落边界保留。
- `backend/tests/unit/test_phase1_model_fit_prediction_runner.py` - 覆盖 raw-doc source payload、pending payload、source-mode hints 行为。
- `tasks/phase0/golden-cases/case-a/source-note.md` - 已将病例源路径改到本地副本 `tasks/phase0/raw-doc-inputs/case-a.docx`。
- `tasks/phase0/golden-cases/case-b/source-note.md` - 已将病例源路径改到本地副本 `tasks/phase0/raw-doc-inputs/case-b.docx`。
- `tasks/phase0/raw-doc-inputs/case-a.docx` - 从原外部目录复制到仓库内的本地 raw-doc 副本。
- `tasks/phase0/raw-doc-inputs/case-b.docx` - 从原外部目录复制到仓库内的本地 raw-doc 副本。
- `tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json` - raw-doc 独立评测 manifest。
- `tasks/phase0/model-fit-eval/results/raw-doc/...` - raw-doc 结果目录；当前已有旧版提取产生的 qwen27 fail 结果，需覆盖重跑。
- `tasks/phase0/model-fit-eval/README.md` / `mfe1-runbook.md` / `mfe1-production-recommendation.md` / `results/README.md` - 已回填 raw-doc 流程说明，但其中“内容不可读”表述在 source-note 改到本地副本后已部分过时，待 rerun 后统一刷新。

## Decisions And Constraints
- 继续优先做 Track B 的 `MFE-1` raw-doc 收敛；Track A 不是当前优先级。
- 不要误带 `tasks/phase0/handoff-2026-04-12.md`。
- `qwen3.5-27b` 是唯一值得优先做 raw-doc 正式复核的模型；另外两模型先不急着跑，除非 qwen27 的 raw-doc 结果已经稳定。
- 当前 `results/raw-doc/mfe1-eval-report.json` 和 `results/raw-doc/qwen3.5-27b/*.json` 仍反映 **旧版扁平 docx 文本提取**，不要把它们当最终结论。
- 用户偏好：不要中途停下来问；除非一个明确阶段完成，否则直接继续开发。

## Validation
- `PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_docling_parser backend.tests.unit.test_phase1_model_fit_prediction_runner backend.tests.unit.test_mfe1_eval -v` 之前通过（36 tests）
- `PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_docling_parser -v` 在最新段落提取修改后通过（3 tests）
- `python3 -u - <<'PY' ... parse_document(Path('tasks/phase0/raw-doc-inputs/case-a.docx')) ...` smoke check 成功：`success_docx_native`，长度约 `13339`
- `python3 -u - <<'PY' ... parse_document(Path('tasks/phase0/raw-doc-inputs/case-b.docx')) ...` smoke check 成功：`success_docx_native`，长度约 `18428`
- 旧版 raw-doc 正式跑分文件仍在：`tasks/phase0/model-fit-eval/results/raw-doc/mfe1-eval-report.json`，其中 `qwen3.5-27b` 为 fail（`overall_score=0.5725`），但该结果已过时
- 最新 quick rerun 命令：`python3 backend/scripts/run_phase1_model_fit_predictions.py --manifest tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json --models qwen3.5-27b --source-mode raw_doc --hybrid-runs 1 --force`；用户在 `case_a` 进入 `hybrid_signal_judge` 后手动中断，因此没有稳定新结果

## Open Risks Or Blockers
- 最大风险不是文件访问，而是 raw-doc 文本虽然已可提取，但抽取质量是否足够好仍未验证；必须完成 rerun 才知道段落保留是否显著改善 L1/L2/E2E。
- `tasks/phase0/model-fit-eval/results/raw-doc/qwen3.5-27b/case-a-prediction.json` 和 `case-b-prediction.json` 的当前内容很可能仍是旧版提取结果，继续分析前要先覆盖重跑。
- 文档里关于 raw-doc blocker 的表述部分已过时；应在拿到新 rerun 结果后统一刷新，避免误导。

## Next Step
从仓库根目录直接重跑 `qwen3.5-27b` 的 raw-doc quick eval，覆盖掉旧版 raw-doc 结果：先执行 `python3 backend/scripts/run_phase1_model_fit_predictions.py --manifest tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json --models qwen3.5-27b --source-mode raw_doc --hybrid-runs 1 --force`，然后立刻执行 `python3 backend/scripts/eval_phase1_model_fit.py tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json > tasks/phase0/model-fit-eval/results/raw-doc/mfe1-eval-report.json`，检查新指标是否明显优于旧版 fail 结果。

## Resume Instructions
- 先打开 `backend/app/parsing/docling_parser.py` 和 `tasks/phase0/golden-cases/case-a/source-note.md` / `case-b/source-note.md`，确认 source note 已指向 `tasks/phase0/raw-doc-inputs/*.docx`，并确认 `.docx` 原生提取是段落保留版。
- 先运行 quick rerun：`python3 backend/scripts/run_phase1_model_fit_predictions.py --manifest tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json --models qwen3.5-27b --source-mode raw_doc --hybrid-runs 1 --force`；如果用户再次中断，至少确认是否已写出新的 `case-a-prediction.json` / `case-b-prediction.json` 时间戳。
- rerun 完成后立即执行 evaluator 并比对 `tasks/phase0/model-fit-eval/results/raw-doc/mfe1-eval-report.json`；如果 `qwen3.5-27b` 仍然明显 fail，就转入 root-cause diff（重点看 L1 mismatches、course_events、imaging/procedure lines、generic medication normalization）；如果 quick run 已明显改善，再考虑用 `--hybrid-runs 3` 做正式 raw-doc 结论。

## Suggested Prompt
Read `.cowork/bridge.md`, verify the git snapshot, then continue the raw-doc qwen3.5-27b rerun from the Next Step section without repeating the completed summary-mode work.
