# M2 Fix 2: table notice classification

## Decision

`patient_record_pages.py` currently writes four `structure_issues` values:

| Value | Classification |
| --- | --- |
| `原生几何表格候选；行列和合并关系尚未核对` | Candidate, not a demonstrated defect |
| `结构来自 OCR、数值尚未对齐` | Numeric provenance/alignment note, not a structure defect |
| `表格结构与原文数值尚未对齐` | Numeric alignment note, not a structure defect |
| `表格没有 HTML 单元格，保留原始草稿` | Demonstrated missing structure; defect |

The read projection also recognizes explicit issue text for `行列冲突`, `合并关系异常`, `合并单元格异常`, `结构缺失`, `解析失败`, and `单元格越界` as defects. Those values are classification support, not claims that M2-A currently emits them. `needs_review`, coordinate quality, and unreviewed candidate text alone do not establish a defect.

For every table unit returned by the page content endpoint (`reading`, `all`, and `other_text`), `structure_defect` is a boolean. `structure_note` is a user-facing string or `null`. Existing fields and historical content remain present. Electronic text-layer tables supplemented by OCR receive `表格结构由图像识别得到，数值以原文文字为准。`. The frontend displays the amber notice only for `structure_defect === true`, and displays the gray note only when `structure_note` is present. Missing new fields on older responses do not trigger amber.

## Verification

- Backend patient-record modules: 49 + 47 = 96 tests passed; final reading regression rerun: 11 passed. Logs: `backend-patient-records.txt`, `backend-patient-records-additional.txt`, `backend-reading-final.txt`.
- Frontend: `npm run test:patient-records` 19/19; `npm run test:route-ledger` passed (75/75 routes); `npm run test:phase0-capabilities` passed (including 8 Node test cases); `npx tsc --noEmit -p tsconfig.json` passed. Logs: `frontend-*.txt`.
- Backend final full suite: 10,408 tests; 91 failures, 219 errors, 63 skipped. See `backend-full-final-rerun.txt` and `backend-baseline-diff.txt`. Against `../baseline/backend-failing-before-M1.txt`, the only five added failure names are the known sandbox `ps`/process-start-time cases, outside patient-record modules; one baseline failure name disappeared.
- An earlier full run (`backend-full-final.txt`) had one additional unrelated failure because a randomly generated timestamp contained `68`, while its test rejects that substring anywhere in the output. `backend-unrelated-flake-rerun.txt` shows this test passing on immediate isolated rerun. The final full run did not reproduce it.

Tests used `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test`, `PYTHONPYCACHEPREFIX=/tmp/pycache-prp`, `PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend`, and `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`. No application service was started or application database connected manually.
