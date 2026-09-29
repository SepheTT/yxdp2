#!/usr/bin/env bash
# 用法：bash regression.sh；仅Claude沙箱外执行。预期各模块退出0，逐个保留日志。
# 测试会写专用*_test库的隔离schema，绝不能指向prp_dev；不启停任何服务。
set -euo pipefail
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
export PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache-prp-closeout
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
OUT=tasks/patient-record-platform/evidence/phase1-closeout/results
mkdir -p "$OUT"
modules=(test_patient_record_api test_patient_record_processing test_patient_record_m5a test_patient_record_structure_storage test_patient_record_search_table test_patient_record_facts_storage test_patient_record_document_ownership test_document_rag_reset_service test_document_rag_reset_cli test_upload_service test_library_api test_canonical_ingest_v3 test_canonical_ingest_activation_blocked_state test_kb_async_ingest_strategy test_kb_worker_ingest_request_required test_kb_preview test_kb_table_projection test_default_agent_kb_scope_service test_kb_index_reliability)
failed=0
for module in "${modules[@]}"; do
 "$PY" -m unittest "tests.unit.$module" -v > "$OUT/$module.log" 2>&1 || failed=1
 tail -n 4 "$OUT/$module.log"
done
(cd frontend && npm run test:patient-records) > "$OUT/frontend-patient-records.log" 2>&1 || failed=1
exit "$failed"
