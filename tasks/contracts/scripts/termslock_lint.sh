#!/usr/bin/env bash
# termslock_lint.sh — enforce TermsLock v1 over 8 contract bodies
# Usage: bash tasks/contracts/scripts/termslock_lint.sh
# Exits 1 if any drift detected.
#
# See _TermsLock-v1.md §15 for the canonical rule list.

set -e

ROOT="tasks/contracts"
EXCLUDE_FLAGS="--exclude=_TermsLock-v1.md --exclude-dir=scripts"
errors=0

fail() {
  echo "FAIL: $1"
  errors=$((errors + 1))
}

scan() {
  local pattern="$1"
  local rule="$2"
  local exception_pattern="$3"
  local hits
  if [ -n "$exception_pattern" ]; then
    hits=$(grep -rEn "$pattern" "$ROOT" $EXCLUDE_FLAGS 2>/dev/null | grep -vE "$exception_pattern" | wc -l | tr -d ' ')
  else
    hits=$(grep -rEn "$pattern" "$ROOT" $EXCLUDE_FLAGS 2>/dev/null | wc -l | tr -d ' ')
  fi
  if [ "$hits" -gt 0 ]; then
    fail "$rule"
    if [ -n "$exception_pattern" ]; then
      grep -rEn "$pattern" "$ROOT" $EXCLUDE_FLAGS 2>/dev/null | grep -vE "$exception_pattern" | sed 's/^/    /'
    else
      grep -rEn "$pattern" "$ROOT" $EXCLUDE_FLAGS 2>/dev/null | sed 's/^/    /'
    fi
  fi
}

DEPRECATION_EXCEPTIONS='已砍|DEPRECATED|废弃|历史名|历史字段|旧名|旧字段|拆字段|拆为|拆分|不再有|不再用|~~|历史 backlog|原文档|原单字段|原 needs|按 TermsLock.*砍|→ uses_legacy_rule_reasoner|→ needs_kb_docs|needs_kb_docs|needs_kb_chunk'

echo "=== Check 1: deprecated LaunchContract field names (TermsLock §2.2) ==="
scan '\bneeds_kb\b' \
  "field 'needs_kb' deprecated; use needs_kb_docs / needs_rule_assets" \
  "$DEPRECATION_EXCEPTIONS"
scan '\bneeds_rules\b' \
  "field 'needs_rules' deprecated; use uses_legacy_rule_reasoner + needs_rule_assets" \
  "$DEPRECATION_EXCEPTIONS"
scan '\brequires_rule_assets\b' \
  "field 'requires_rule_assets' deprecated; rename to needs_rule_assets" \
  "$DEPRECATION_EXCEPTIONS"

echo "=== Check 2: nonexistent rule_assets columns (TermsLock §3.1) ==="
for col in "rule_assets\.version\b" "rule_assets\.source_doc_id\b" "rule_assets\.kb_evidence_required\b" "rule_assets\.actionable\b" "rule_assets\.payload_json\b"; do
  scan "$col" \
    "nonexistent column '$col' (rule_assets has only rule_card_json)" \
    'DEPRECATED|不存在|INVALID|内部 JSON 字段|实测表.*没有|（不是 rule_assets'
done

echo "=== Check 3: PPI method_type wrong value (TermsLock §1.2) ==="
scan 'method_type.*"ppi_medication_review"|"ppi_medication_review".*method_type' \
  "PPI method_type wrongly written as 'ppi_medication_review'; canonical method_type is 'medication_analysis_case_review' (review_type/domain_variant is 'ppi_medication_review')" \
  'DEPRECATED|domain_variant|review_type|domain variant|应是.*medication_analysis_case_review|不是.*ppi_medication_review|轴 1 业务'

echo "=== Check 4: illegal final_outcome values (TermsLock §6.2) ==="
for val in "blocked_capacity_exceeded" "blocked_persist_failed" "blocked_by_snapshot_contract"; do
  scan "final_outcome.*$val|\"$val\"|'$val'" \
    "illegal final_outcome value '$val' (only normal | insufficient_info | blocked)" \
    'DEPRECATED|errors\[\]|error_type|block_reason|^.*禁止.*'
done

echo "=== Check 5: skill_dsl_bundle used as DB column (TermsLock §3.5) ==="
scan 'skill_versions\.skill_dsl_bundle|SELECT.*skill_dsl_bundle|fetch.*skill_dsl_bundle' \
  "skill_dsl_bundle used as DB column; persistent column is compiled_dsl_json" \
  'runtime|GraphState|state\[|不存在|应是.*compiled_dsl_json'

echo "=== Check 6: TermsLock binding header missing ==="
for f in "$ROOT"/*.md; do
  base=$(basename "$f")
  [[ "$base" == "_TermsLock-v1.md" ]] && continue
  if ! grep -q "_TermsLock-v1.md" "$f"; then
    fail "$f missing TermsLock binding header"
  fi
done

echo "=== Check 7: V0 forbidden clinical-judgment phrases (TermsLock §17 / contract §5.17) ==="
V0_EXCEPTIONS='禁止|不允许|DEPRECATED|审查规则|grep|forbidden|应避免|不输出|不出"|不出 "|不出临床|❌|含临床判断|含临床|不要|不能出|generate_report\.py|事实描述|文案规范|严禁|表头|table.*禁|字眼|暗示"|（不是|事实层面|不出 V0|V0 决策|含 LLM 推荐|含"问题|与 V0 决策'
for word in "不合理" "违例" "建议改用" "应该改" "临床推荐" "临床判断"; do
  scan "$word" \
    "V0 forbidden phrase '$word' in contract body" \
    "$V0_EXCEPTIONS"
done

echo "=== Check 8: rule_asset bare field access (round 18 P0-1 / P0-2) ==="
# 裸 rule.source_doc_id / rule_asset.source_doc_id（不只是 rule_assets.source_doc_id）
# 真实绑定走 rule_asset_sources.kb_doc_id（database_pg.py:910）
for pat in "\brule\.source_doc_id\b" "\brule_asset\.source_doc_id\b" "\brule\.version\b" "\brule\.kb_evidence_required\b" "\brule\.actionable\b" "\brule\.payload_json\b"; do
  scan "$pat" \
    "bare rule field '$pat' references nonexistent column; use rule_asset_sources.kb_doc_id (KB binding) or rule_card_json (other fields per TermsLock §3.1)" \
    'DEPRECATED|不存在|INVALID|应是|实测|应改为|rule_asset_sources|rule_card_json'
done

echo "=== Check 9: function-arg style nonexistent rule fields (round 18 P0-1) ==="
# upsert_rule_asset(source_doc_id=..., version=..., payload_json=..., kb_evidence_required=..., actionable=...)
for arg in "source_doc_id=" "kb_evidence_required=" "payload_json=rule" "actionable=True"; do
  scan "$arg" \
    "function arg '$arg' references nonexistent rule_assets column (TermsLock §3.1: only rule_card_json TEXT)" \
    'DEPRECATED|应改为|rule_card_json|rule_asset_sources|不存在|实测无该字段'
done

echo "=== Check 10: hardcoded free-text planner (round 18 P0-3 / TermsLock §9) ==="
# V1 stub 必须 raise on missing hint.product_id；不能 hardcoded "PPI"/"处方"
scan '"PPI" in intent|"处方" in intent|_ppi_hardcoded_plan' \
  "hardcoded free-text PPI planner forbidden (TermsLock §9: V1 stub must require hint.product_id; LLM intent is V2/Phase E)" \
  'DEPRECATED|应改为|raise.*hint|不允许|不接受'

echo "=== Check 11: stale 'draft（待与 TermsLock 对齐）' status header ==="
# 文档已对齐后必须升级状态行；reviewer 用此判断契约是否真的 cleaned
scan '状态：\*\*draft（待与 _TermsLock-v1\.md 对齐）\*\*|状态：.*待与 TermsLock 对齐' \
  "stale status header '待与 TermsLock 对齐'; bump to 'aligned-with-TermsLock-v1' once content is cleaned" \
  'DEPRECATED'

echo "=== Check 12: step count inconsistency (round 18 P0-6) ==="
# Implementation-Order 同时说 5 步 / 8 步 / 9 步；按 TermsLock SSOT 9 步
for stale in '\*\*5 步\*\*实施顺序' '\*\*8 步\*\*' '5 步实施顺序' '8 步，第 15 轮重排'; do
  scan "$stale" \
    "stale step count '$stale'; SSOT is 9 steps (Step 0' / 0.5 / 1 / 2 / 2.5 / 2.7 / 3 / 4 / 5)" \
    'DEPRECATED|历史|应是 9 步'
done

echo "=== Check 13: ingest_case file validation residue (round 18 P0-5) ==="
# graph 内 ingest_case 不应再读 launch_contract.accepts_file_types；service-layer LaunchInputValidator 才校验
scan 'ingest_case.*accepts_file_types|ingest_case.*mime check|ingest_case.*拒绝非声明类型' \
  "ingest_case must NOT validate file types in graph; LaunchInputValidator service layer is SSOT (TermsLock §13)" \
  'DEPRECATED|应改为|service layer|service-layer|LaunchInputValidator|graph 外|不再 raise|不再做 mime|audit 字段|仅作 audit|不再做.*校验|仅负责读 file'

echo "=== Check 14: table_batch must bypass LLM assess_findings (round 19 P0-1) ==="
# 收紧 exception：原 'v1' 太宽（任何含 v1 的行都豁免，会让 'table_batch v1 走 assess' 漏过）
# 改为只豁免明确"旁路 / 不调用 / 断言未调用"等正向声明
scan 'assess_findings\s+← 复用主链|table_batch.*assess_findings|真实 PPI Excel.*assess|→ assess →' \
  "clinical_table_batch path must bypass assess_findings_with_llm; V0 table batch cannot run LLM clinical assessment" \
  '现有|旁路|不进|不调用|不得调用|必须旁路|断言未调用|其他路径仍走|DEPRECATED|conditional edge|postprocess_findings'

echo "=== Check 15: ProductRegistry executable pseudo-code (round 19 P0-2) ==="
scan 'from backend\.app\.services\.skill_normalizer\.registry import REGISTRY|\bREGISTRY\.get\(' \
  "ProductRegistry pseudo-code imports nonexistent REGISTRY; use get_registry_entry()" \
  'DEPRECATED|不存在|不引用'
scan 'domain_variant: str\s*(#|$)' \
  "ProductEntry.domain_variant must be Optional[str]; canonical entries have no domain_variant" \
  'DEPRECATED|Optional'

echo "=== Check 16: rule references must not pollute evidence source_kind (round 19 P0-3) ==="
scan '"source_kind": "rule_ref"|source_kind=.*rule_ref|source_kind=\"rule_ref\"|source_kind="rule_ref"' \
  "rule references must use non-evidence _rule_refs[]; source_kind='rule_ref' is forbidden" \
  'DEPRECATED|禁止|不得|不写'

echo "=== Check 17: published_rule_id is not skill-rule binding (round 19 P0-4) ==="
scan 'skill_versions.*published_rule_id|published_rule_id.*skill_versions|关联通过 published_rule_id' \
  "published_rule_id belongs to rule_asset_candidate_rows only; skill-rule binding uses compiled_dsl_json" \
  'DEPRECATED|不是|仅属于|中间态'

echo "=== Check 18: table_cell preview/download/audit semantics (round 19 P0-6/P0-7) ==="
scan 'FEATURE_PRODUCT_CAPABILITY_REGISTRY' \
  "unknown feature flag FEATURE_PRODUCT_CAPABILITY_REGISTRY; use FEATURE_PRODUCT_REGISTRY_V1" \
  'DEPRECATED'
# 之前 codex 写成 `meta\|download`（grep -E 里 `\|` = literal `|`），导致 0 matches false-pass。
# round 20 再修：grep -E 不支持 `(?!...)`，必须用普通 ERE + exception filter。
scan 'download.*table_cell|table_cell.*download|table_cell.*FileResponse' \
  "table_cell only extends meta endpoint; download must be forbidden or 405" \
  'DEPRECATED|禁止|不得|不返回|不支持|405|不加|table_cell 禁止 download|download 对 table_cell 禁止|不开放 download'
scan 'access_type="meta".*table_cell|table_cell.*access_type="meta"' \
  "table_cell preview audit must write table_cell_preview, not generic meta" \
  'DEPRECATED|不再|不得|禁止'

echo "=== Check 19: stale MRS step references (round 19 P0-8) ==="
scan 'Step 0 全部|真实 PPI Excel e2e 跑通：finding 含' \
  "Implementation-Order MRS still references old Step 0 or puts real PPI e2e in infra step" \
  'DEPRECATED|Step 0'\''|Step 4|留到 Step 4'

echo "=== Check 20: frozen snapshots must not lazy-upgrade (round 20 P0-1) ==="
scan 'selected_skills_json snapshot retry 时升 v2|已存 v1 selected_skills_json snapshot retry.*升 v2|仅补 v2 字段' \
  "frozen selected_skills_json snapshots must not be lazy-upgraded or patched during retry; use explicit backfill or blocked" \
  'DEPRECATED|禁止|不得|不在运行|不可|blocked|backfill'

echo "=== Check 21: table batch capacity must fail closed (round 20 P0-2) ==="
scan '截断 \+ warning|拆分（patients 数组分页）|analysis_result_json 大小.*拆分|findings 数 / run.*截断|evidence_links 数 / finding.*截断|warning 后继续' \
  "table batch capacity overflow must be blocked; no truncation, warning-continue, or write-side patients split" \
  'DEPRECATED|禁止|不得|不允许|不静默|不写|历史|读取|提示用户'

echo "=== Check 22: ProductRegistry pseudo-code import path (round 20 P1-7) ==="
scan 'from backend\.app\.' \
  "contract pseudo-code should import app.* inside backend runtime, not backend.app.*" \
  'DEPRECATED|误用|错误|不应|forbidden'

echo "=== Check 23: table_cell audit is preview-only in V0 (round 20 P1-5) ==="
scan 'table_cell_export|table_cell_raw_view' \
  "V0 table_cell audit must only add table_cell_preview; export/raw_view audit types are out of scope" \
  'DEPRECATED|不支持|不在 V0|禁止|不得|误用|漂移'

echo "=== Check 24: rule_assets.scope must stay platform scope (round 20 P0-4) ==="
scan 'scope="ppi_medication_review"|scope='\''ppi_medication_review'\''' \
  "rule_assets.scope accepts only platform scopes case/general; put PPI applicability in rule_card_json.applies_to or compiled_dsl_json" \
  'DEPRECATED|禁止|不得|错误|非法'

echo "=== Check 25: LaunchInputValidator must support case_id effective files (round 20 P0-3) ==="
scan 'file_ids: list\[str\],' \
  "LaunchInputValidator interface must accept optional file_ids plus case_id; case_id-only launch paths are valid" \
  'DEPRECATED|Optional|历史'

echo "=== Check 26: topology stage must not require real PPI Excel (round 20 P1-6) ==="
workflow_hits=$(grep -nE '真实 PPI Excel 端到端' "$ROOT/ClinicalTableBatchWorkflow.md" 2>/dev/null | wc -l | tr -d ' ')
if [ "$workflow_hits" -gt 0 ]; then
  fail "ClinicalTableBatchWorkflow topology/stub stage must not require real PPI Excel e2e; real Excel belongs to Step 4 PPI parser/engine"
  grep -nE '真实 PPI Excel 端到端' "$ROOT/ClinicalTableBatchWorkflow.md" 2>/dev/null | sed 's/^/    /'
fi

echo ""
if [ "$errors" -gt 0 ]; then
  echo "Total $errors lint errors. Fix before merging contracts."
  exit 1
fi
echo "All TermsLock lint checks passed."
