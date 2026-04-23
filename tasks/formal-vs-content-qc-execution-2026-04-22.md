# 形式质控 vs 内涵质控 —— 执行分流设计

> 日期：2026-04-22
> 范围：**仅执行路径分流**。不重讨论数据库模型（见 `chart-assets-db-model-2026-04-22.md`）、不讨论 LLM prompt 文本。
> 前提：已确立 `chart_document` / `chart_section` / `qc_rule` / `qc_finding` 等实体；此处只讲两条 pipeline 如何使用它们。

---

## 0. 设计边界

两条 pipeline **共享同一批资产**、**共享同一个 Verifier**、**合并进同一个 Report Compiler**，但**触发方式、执行粒度、输出形态截然不同**。关键差异：

| 维度 | 形式质控 formal QC | 内涵质控 content QC |
|---|---|---|
| 入口 | **checklist-first**：枚举 `applicable_pairs(doc × rule)` | **semantic-first**：LLM 扫 bundle 产候选 |
| 执行粒度 | (chart_document, rule) 笛卡尔 | (bundle, rule_pack) —— 规则作为引导，不枚举 |
| 是否写 pass 行 | **写**。`status ∈ {pass, fail, na, blocked}` 每个 pair 一行 | **不写 pass 行**。只持久化 `confirmed / needs_review / suppressed` |
| LLM 角色 | 仅 fallback：时间提取、签名识别 | 主力：semantic scout 发现候选 |
| Verdict 空间 | `status × verifier_status` | `verifier_status ∈ {confirmed, needs_review, suppressed}` |
| 统计方式 | `fail / (pass + fail + na)` 直接从 `qc_finding` 聚合 | `confirmed / applicable_pairs_count` —— 分母从规则 × 文书枚举动态算 |
| 回归稳定性 | deterministic（多数规则）；100% 可复现 | 依赖 LLM + fingerprint；replay 下稳定，live 下可能漂移 |

> **与早期版本的差异**：早期 §5.1 Step 2 设计过"checklist-aware aggregation"，给内涵 QC 也写 pass 行以方便聚合。**本设计按用户明确指示改为"内涵 QC 不写 pass 行"**，统计从应用侧对规则 × 文书计数得出分母。两份文档冲突以本文为准。

---

## 1. 两者的输入输出

### 1.1 Formal QC

```
输入:
  - ChartContext (via query_documents(selector))
  - qc_rule where qc_type='form_qc' AND is_active=true
  - qc_run context (run_id, parser_version, rulebase_version)

处理:
  applicable_pairs = [(doc, rule)
                      for doc in ctx.documents
                      for rule in formal_rules
                      if applicability_gate(rule, doc)]
  for (doc, rule) in applicable_pairs:
      if rule.hard_gate and not hard_gate_passes(rule, doc): emit(na, suppressed)
      result = checker_registry[rule.checker_id].run(doc, sections)  # deterministic | llm-assist
      emit(result)   # pass / fail / na / blocked + evidence

输出 (每个 applicable pair 一行):
  qc_finding:
    qc_type = 'form_qc'
    subject_type = 'document' | 'section'
    status = 'pass' | 'fail' | 'na' | 'blocked'
    verifier_status = 'confirmed' | 'suppressed'    # 没有 needs_review
  qc_evidence:
    fail / pass 都可带，由 rule.evidence_policy 决定
```

### 1.2 Content QC

```
输入:
  - ChartContext (via query_documents(selector))   # 单一快照，整个 run 共用
  - qc_rule where qc_type='content_qc' AND is_active=true
  - build_content_bundles(ctx=ChartContext) → list[Bundle]
    # bundle 构造**消费冻结的 ChartContext**，不再 by case_id 重查 DB
    # 保证 formal / content / cross 三条 pipeline 看到完全一致的文书集合
    Bundle = {name, bundle_type, chart_document_ids[], related_rules[],
              bundle_fingerprint = sha256(sorted(chart_document_ids))}

处理:
  for bundle in bundles:
      payload = build_bundle_payload(bundle, ctx)          # deterministic bundler，见 §4.2b
      rule_pack = [r for r in content_rules if r.rule_code in bundle.related_rules
                                            and applicability_gate(r, bundle)]
      candidates = llm_semantic_scout(payload, rule_pack)  # 见 §4.2
      for cand in candidates:
          verdict = verifier.run(cand, bundle, ctx)        # 见 §5.2；verifier 也用同一 ctx
          persist(cand, verdict)                           # 含 suppressed，唯一落 qc_finding

输出 (仅候选级别，不按 pair 枚举):
  qc_finding:
    qc_type = 'content_qc'
    subject_type = 'document' | 'section' | 'bundle'
    status = 'fail' (confirmed/needs_review) | 'na' (suppressed)   # 恒非 pass
                                                           # pair 级 pass 由 compiler 按 §1.3.3 公式算出，不落行
    verifier_status = 'confirmed' | 'needs_review' | 'suppressed'   # suppressed 唯一落 qc_finding
  qc_finding_targets:
    bundle finding 的每个 chart_document 落一条 (role ∈ {primary, related, contradicting})
  qc_evidence:
    必带；quote exact match
```

### 1.3 分母/分子约定（pair-level，不混 candidate-level）

**核心规则**：同一个 pair 可能产生多个 candidate finding（LLM scout 可能对同一 (bundle, rule) 提出数条候选）。**所有统计必须先 pair 级折叠，再计数**，否则会出现 finding_rate > 1 / pass 为负 / 指标随 prompt 粒度飘移。

#### 1.3.1 Pair 定义

| 质控类型 | Pair 构成 | 分母来源 |
|---|---|---|
| formal | `(chart_document_id, rule_code)` 或 `(chart_section_id, rule_code)`（视 scope）| `qc_finding` 每 pair 一行，直接聚合 |
| content | `(bundle_fingerprint, rule_code)`；`bundle_fingerprint = sha256(sorted(chart_document_ids))` | 应用侧枚举 applicable `(bundle, rule)` |
| cross | `(bundle_fingerprint, rule_code)`，语义同 content | 应用侧枚举 applicable `(cross_bundle, rule)` |

#### 1.3.2 Pair 级 verdict 折叠（compiler 首步）

```python
# 对 content + cross 在统计前先做折叠
def collapse_to_pair_verdict(findings: list[QcFinding]) -> dict[PairKey, PairVerdict]:
    result = {}
    for f in findings:   # 只看 qc_type in ('content_qc','cross_document_qc')
        key = (f.bundle_fingerprint or canon_subject(f.subject_ref), f.rule_code)
        prev = result.get(key)
        # 优先级：confirmed > needs_review > suppressed > (implicit pass)
        result[key] = max(prev, f.verifier_status, key=VERDICT_PRIORITY.get)
    return result
```

#### 1.3.3 统计定义（折叠后）

| 指标 | formal | content / cross |
|---|---|---|
| 分母 `total_pairs` | **`COUNT(*) WHERE qc_type='form_qc' AND status IN (pass,fail,na,blocked)`**（含 blocked）| 应用侧枚举 `applicable_pairs` |
| 分子 `fail / confirmed` | `COUNT(*) WHERE status='fail'` | `COUNT(pair WHERE pair_verdict='confirmed')` |
| `needs_review` | `COUNT(*) WHERE verifier_status='needs_review'` | `COUNT(pair WHERE pair_verdict='needs_review')` |
| `blocked`（覆盖缺口）| `COUNT(*) WHERE status='blocked'` —— **独立桶**，不藏进 na | ——（content/cross 的"blocked 候选"等价于 suppressed 已计入）|
| `suppressed` | —— | `COUNT(pair WHERE pair_verdict='suppressed')` |
| 派生 `pass` | `COUNT(*) WHERE status='pass'` | `total_pairs - confirmed - needs_review - suppressed` |
| `fail_rate` | `fail / total_pairs` **（分母含 blocked）** | `confirmed_pairs / total_pairs` |
| `coverage_gap_rate` (formal) | `blocked / total_pairs` —— 反映 OCR/解析质量 | —— |

**不变式**（验收必验）：
- formal: `pass + fail + na + blocked == total_pairs`
- content/cross: `confirmed + needs_review + suppressed + pass == total_pairs`
- 任意 pipeline: `finding_rate <= 1`，`coverage_gap_rate <= 1`

**为什么 blocked 必须进分母**：formal checker 在 OCR 差、LLM fallback 低置信、quote matcher 失配时会产 blocked。若把它排除在分母外，OCR 越差 fail_rate 越"好看"，覆盖缺口被伪装。把 blocked 放独立桶 + 计入分母，让"我们没法判断的 pair 数"变成可见的指标，前端可独立渲染 `coverage_gap_rate`。

#### 1.3.4 `applicable_pairs` 枚举

在 compiler 阶段计算，不持久化（P1 视流量再决定是否物化为 `content_applicability` 表）：

```python
def enumerate_applicable_pairs(qc_run_id, qc_type) -> list[PairKey]:
    docs = [d for d in chart_documents_of(qc_run_id) if d.document_subtype != 'unknown_report' or rule.unknown_report_policy=='run']
    rules = [r for r in qc_rules if r.qc_type == qc_type and r.is_active]
    if qc_type == 'form_qc':
        return [(doc.id, r.rule_code) for doc in docs for r in rules if applicability_gate(r, doc)]
    # content / cross：pair 是 (bundle_fingerprint, rule_code)
    bundles = build_bundles(qc_run_id, qc_type)
    return [(b.fingerprint, r.rule_code) for b in bundles for r in rules if applicability_gate(r, b)]
```

#### 1.3.5 `needs_review` 的口径

- **不计入 fail 率分子**（不是最终 fail）；
- 但**占用分母一个 pair**（不算 pass）；
- 前端独立展示"待人工复核"数量。

---

## 2. 两者分别使用的数据库实体

### 2.1 读

| 实体 | formal | content |
|---|---|---|
| `source_file` | ✅ | ✅ |
| `pdf_page` | ✅（时间/签名 OCR 用）| 偶尔（bbox 对齐）|
| `chart_document` | ✅ 核心 | ✅ 核心 |
| `chart_section` | ✅ 核心（section-level 规则）| ✅（bundle 拆分用）|
| `document_subtype_audit` | ✅（读 final_subtype 决定 applicability）| ✅（读 final_subtype；unknown 要按 §4.4 默认 na）|
| `qc_rule` | ✅ filter `qc_type='form_qc'` | ✅ filter `qc_type='content_qc'` |
| `qc_rule` applicable_subtypes / applicability_scope | ✅ | ✅ |

### 2.2 写

| 实体 | formal | content |
|---|---|---|
| `qc_run`（overlay 单条） | 共享 —— 一次 run 两边都写入同一 qc_run | 共享 |
| `qc_finding` | ✅ 每个 applicable pair 一行（pass/fail/na/blocked）| ✅ 仅 confirmed + needs_review +（可选）suppressed |
| `qc_finding_targets` | ❌（单文书为主）| ✅ bundle finding 必写 |
| `qc_evidence` | ✅ fail 必写；pass/na 视 evidence_policy | ✅ confirmed / needs_review 必写 |

### 2.3 实体级约束对两条 pipeline 的影响

- **C5**（evidence 复合 FK 到 pdf_page）：两边都要保证 evidence 的 page 存在；content QC 因 quote 由 LLM 产出，verifier 必须先定位到具体 page 才允许写入。
- **C6**（subject_type 显式）：formal 一般写 `'document'` 或 `'section'`；content 有三种，bundle 必须配 `qc_finding_targets`。
- **C10**（chart_document 实例级唯一）：两边都允许同 PDF 内 text_hash 相同但 (page, title) 不同的文书并存；规则不能按 text_hash 去重 finding。

---

## 3. 两者分别使用的规则库字段

### 3.1 formal QC 使用的 `qc_rule` 字段

| 字段 | 用法 |
|---|---|
| `rule_code` | 业务主键；例 `AR-01` |
| `qc_type` | 必须 `'form_qc'` |
| `document_type` | 决定规则挂在哪类文书 |
| `applicability_scope` | 四态：`all_subtypes / listed_subtypes / section_only / unscoped` |
| `applicable_subtypes` | 仅 `listed_subtypes` 非空；其他必须 NULL（C7）|
| `severity` | 直接搬入 finding |
| `evidence_policy` | `required / preferred / optional`：决定是否必须带 evidence |
| `rule_version` | 入 finding 以便 replay |
| `is_active` | `false` 时整条跳过 |
| `clinical_reviewer` | `is_active=true` 的前置（C7 签核门）|

**YAML catalog 扩展字段**（在 `qc_rules/catalog/formal_*.yaml` 中，加载时解析）：
| 字段 | 用法 |
|---|---|
| `checker_id` | 指向 `qc_formal/checkers/<id>.py`；deterministic 或 llm-assist |
| `time_constraint` | e.g. `{reference: 'admission_time', max_hours: 24}`，供时效类规则 |
| `section_type` | `applicability_scope='section_only'` 时必填 |
| `unknown_report_policy` | `skip`（默认）/ `run`；对 `all_subtypes` 规则遇到 unknown 的行为 |
| `fallback_llm` | `none / time_extractor / signature_detector`；LLM assist 的具体适配器名 |

### 3.2 content QC 使用的 `qc_rule` 字段

| 字段 | 用法 |
|---|---|
| `rule_code` | 业务主键；例 `CR-AR-01` |
| `qc_type` | 必须 `'content_qc'` |
| **`rule_summary`** | **关键**：作为 LLM rule_pack 的载荷；1-2 句话约束 scout 只找这类问题 |
| `document_type` | bundle 构造用 |
| `applicability_scope` / `applicable_subtypes` | 同 formal（用于 applicable_pairs 分母计数）|
| `severity` | 入 finding |
| `evidence_policy` | content QC 一般为 `required` |
| `rule_version` | 入 finding |
| `is_active` | 未 sign-off 只能 shadow |
| `clinical_reviewer` | 签核门 |

**YAML catalog 扩展字段**（`qc_rules/catalog/content_*.yaml`）：
| 字段 | 用法 |
|---|---|
| `bundle_type` | `single_doc / paired / timeline`；决定 bundle 构造策略 |
| `bundle_docs` | `['admission_record']` 或 `['surgery_consent', 'surgery_record']` |
| `llm_hint` | 给 scout 的提示片段（例：`关注诊疗计划与初步诊断的呼应`）|
| `confidence_threshold` | 默认 0.6；该规则专属的 confirmed 阈值 |
| `negative_signal_keywords` | 命中则 finding 降为 `needs_review` |

---

## 4. 两者分别如何使用 LLM

### 4.1 Formal QC 的 LLM 使用：fallback assist only

**使用边界**：

- LLM **不决定** `pass/fail/na`，只返回**结构化事实**。
- LLM 调用由 `checker.fallback_llm` 指定的小适配器发起；**无 chain-of-thought，无工具调用，无 retry**。
- 调用比例目标 **< 20%**（多数 formal 规则纯 deterministic）。

**允许的 assist 类型**（按适配器枚举，仅此三类，新增需 RFC）：

| 适配器 | 输入 | 输出 | 用途 |
|---|---|---|---|
| `time_extractor` | 文本片段 | `{timestamp, confidence, evidence_quote}` | 首次病程 8h 内 / 抢救记录 6h 内补写 |
| `signature_detector` | 签名区文本 | `{has_patient_sig, has_doctor_sig, has_date, evidence_quote}` | 手术同意书三签齐 |
| `seal_detector` | OCR page image + 文本 | `{has_seal, seal_type}` | 病案首页盖章（P2）|

**LLM 输出 schema**：严格 pydantic，超 schema 字段丢弃；调用走 `_call_llm_raw_messages` → replay adapter。

### 4.2 Content QC 的 LLM 使用：semantic scout

**使用边界**：

- LLM **不决定最终 finding**。它是"候选发现者"，verifier 才是裁判。
- **每个 bundle 一次 LLM 调用**，失败即 `blocked`；**禁止** chunk + merge、禁止 retry fission、禁止 tool call 扩展。
- 输入 `rule_pack = [{rule_code, rule_summary, llm_hint}]`，同时带 `allowed_rule_refs` 白名单，超出即 suppressed。

**Scout prompt 要素**（不是 prompt 本身，是 prompt 必须包含的 shape）：

```
system:
  - 你是病历内涵质控候选发现器，不做最终裁判
  - 只能引用 allowed_rule_refs 中的规则
  - evidence_quotes 必须从原文逐字复制，否则 verifier 会拒绝
user:
  - bundle 文本 (chart_document[*].text, 去除无关 section)
  - rule_pack (每条 rule_summary + llm_hint)
  - allowed_rule_refs
```

**Scout 输出 schema**（强 pydantic 校验）：

```python
class CandidateFinding(BaseModel):
    rule_ref: str                       # 必须在 allowed_rule_refs
    bundle_ref: BundleRef               # {type, chart_document_ids}
    candidate_title: str
    evidence_quotes: list[EvidenceQuote]  # 每条至少 {quote, hint_page}
    reasoning_summary: str              # 2-4 句话
    recommended_action: str | None
    model_confidence: float             # 0.0-1.0
```

**LLM 不能做的事**（硬规则）：

- 生成 `severity`（从 qc_rule 取）
- 生成 `verifier_status`（由 verifier 决定）
- 引用白名单外的 rule_code
- 给最终 `status='fail'`（LLM 只产候选；最终 status 由 verifier 回写）
- 多次修改同一 bundle 的判断（没有 retry loop）

### 4.2b Bundle 上下文预算契约（deterministic bundler）

"每 bundle 一次调用、禁止 chunk+merge" 只能兑现**如果 bundle 输入规模有确定性上限**。否则遇到 progress_notes / orders / nursing_records 这类多文书集合，token 体积和延迟完全由实现者临场处理，70 秒预算无法保证。

输入 payload **必须由 `qc_semantic/bundler.py::build_bundle_payload(bundle, ctx)` 按 deterministic 规则生成**，LLM 拿到的是一个确定 shape、确定字节数上限的结构。

#### 4.2b.1 每个 `bundle_type` 的契约字段（YAML catalog 声明）

```yaml
# qc_rules/catalog/bundle_types.yaml
- bundle_type: single_doc
  section_whitelist: null                # null 表示全文；单文书默认全文
  max_chars_per_doc: 20000
  max_docs_per_type: 1
  time_window: null

- bundle_type: admission_snapshot
  bundle_docs: [admission_record]
  section_whitelist: [chief_complaint, present_illness, past_history,
                      preliminary_diagnosis, treatment_plan]
  max_chars_per_doc: 15000
  max_docs_per_type: 1

- bundle_type: progress_followup
  bundle_docs: [examination_report, progress_note]
  section_whitelist: null                # progress_note 按段落全取
  max_chars_per_doc: 8000
  max_docs_per_type:
    examination_report: 10               # 最多 10 份异常报告
    progress_note: 15                    # 最多 15 条病程（按 issued_at desc）
  time_window:
    anchor: examination_report.issued_at
    window_hours: 72                     # 报告后 72h 内的病程

- bundle_type: transfusion_chain
  bundle_docs: [transfusion_order, transfusion_consent,
                crossmatch_record, transfusion_record]
  section_whitelist: null
  max_chars_per_doc: 5000
  max_docs_per_type: 5
  time_window: null

- bundle_type: surgery_consistency
  bundle_docs: [surgery_consent, surgery_record, preop_discussion]
  section_whitelist: null
  max_chars_per_doc: 10000
  max_docs_per_type: 1
```

#### 4.2b.2 确定性截断算法（应用层，非 LLM）

```python
def build_bundle_payload(bundle: Bundle, ctx: ChartContext) -> BundlePayload:
    cfg = BUNDLE_TYPE_CATALOG[bundle.bundle_type]
    selected_docs = []

    for doc_type in cfg.bundle_docs or [d.document_type for d in ctx_docs_of(bundle)]:
        docs = [d for d in ctx.documents_by_type(doc_type)
                if d.id in bundle.chart_document_ids]

        # 1. 时间窗过滤
        if cfg.time_window:
            anchor = resolve_anchor(cfg.time_window.anchor, ctx, bundle)
            docs = [d for d in docs
                    if within_window(d.issued_at, anchor, cfg.time_window.window_hours)]

        # 2. 按 (priority, issued_at desc) 排序
        docs.sort(key=lambda d: (DOC_PRIORITY.get(d.document_type, 99),
                                 -(d.issued_at or datetime.min).timestamp()))

        # 3. 按文书上限裁
        max_n = cfg.max_docs_per_type[doc_type] if isinstance(cfg.max_docs_per_type, dict) \
                                                else cfg.max_docs_per_type
        docs = docs[:max_n]

        # 4. 按 section_whitelist + max_chars_per_doc 裁内容
        for d in docs:
            text = apply_section_whitelist(d, cfg.section_whitelist)
            text = truncate_deterministic(text, cfg.max_chars_per_doc)   # 尾部截断，非首部
            selected_docs.append({
                "chart_document_id": d.id,
                "document_type": d.document_type,
                "document_subtype": d.document_subtype,
                "issued_at": d.issued_at,
                "text": text,
                "truncated": len(d.text) > cfg.max_chars_per_doc,
            })

    payload = BundlePayload(
        bundle_fingerprint=bundle.bundle_fingerprint,
        docs=selected_docs,
        total_chars=sum(len(d['text']) for d in selected_docs),
        truncation_notes=[d for d in selected_docs if d['truncated']],
    )
    assert payload.total_chars <= GLOBAL_BUNDLE_CHAR_CAP           # 硬上限 = 60k chars
    return payload
```

#### 4.2b.3 硬契约（这些全部进验收）

- **所有裁剪在应用层完成**；LLM 收到的 payload 就是最终输入。**禁止** prompt 里用"请只读关键部分"之类的 LLM 级裁剪。
- **全局字符上限**：`GLOBAL_BUNDLE_CHAR_CAP = 60000`（≈ 30k tokens）。超限即 `status=blocked, suppressed_reason='bundle_over_budget'`，不做 chunk+merge。
- `payload.truncation_notes` 必须回报给 compiler，便于前端标注"本次仅看了部分病程"。
- `bundle_fingerprint` **基于裁剪后的 doc_ids + section_whitelist hash 计算**，而非原始 chart_document_ids 集合——保证同一 run 内 payload 与 fingerprint 一一对应，replay 可复原。
- 排序 key `DOC_PRIORITY` / `issued_at desc` 全局定义，不随实现者心情变化。
- 时间窗使用 `chart_document.issued_at`（文书级）；P2 event_timeline 可用时切换成 event 级。

---

## 5. 两者如何共用 Verifier

Verifier 是**同一个 8-step pipeline**（见 foundation 文档 §8.1）。分流体现在"每一步是否强检查、失败如何处理"。

### 5.1 Verifier 8 步在两条 pipeline 下的行为对照

| # | 步骤 | formal 行为 | content 行为 |
|---|---|---|---|
| 1 | quote_exact_match | 由 checker 产 quote，理论必中；不中视作 checker bug，标 `blocked` | 由 LLM 产 quote，不中 → `needs_review` |
| 2 | offset/page resolver | 几乎 skip（checker 自带 page）| 关键步骤；失败 → `needs_review` |
| 3 | rule_exists | 必检 | 必检 |
| 4 | applicability_gate | **前置**，决定是否进入该 pair；gate fail 则整个 pair 不入 finding | **verifier 内检查**；gate fail 时 `suppressed` |
| 5 | hard_gate (ER-34 等) | 失败 → `status=na, verifier_status=suppressed` | 失败 → `suppressed` |
| 6 | negative_signal | 规则 yaml 里声明则检 | 规则 yaml 里声明则检；命中 → `needs_review` |
| 7 | confidence_threshold | checker 返回 `confidence=1.0` 的占多数；LLM assist 返回 <0.6 → `blocked`（非 needs_review） | 常规分档：≥0.6 confirmed；0.4-0.6 needs_review；<0.4 suppressed |
| 8 | dedup (finding_fingerprint) | 同 pair 不重复（pair 本身唯一）| 跨 bundle 可能重复；fingerprint 必检 |

### 5.2 verdict 映射（`qc_finding` 是 suppressed 的**唯一**真相源）

```
# formal
checker.result:
  - "pass"    → qc_finding.status='pass',    verifier_status='confirmed'
  - "fail"    → qc_finding.status='fail',    verifier_status='confirmed'
  - "na"      → qc_finding.status='na',      verifier_status='confirmed' | 'suppressed'
  - "blocked" → qc_finding.status='blocked', verifier_status='suppressed'

# content / cross
verifier_verdict:
  - "confirmed"    → qc_finding.status='fail', verifier_status='confirmed'
  - "needs_review" → qc_finding.status='fail', verifier_status='needs_review'
  - "suppressed"   → qc_finding.status='na',   verifier_status='suppressed'
                     suppressed_reason 存到 finding_detail 首行，便于 audit tab 显示
```

**canonical source = `qc_finding`**（DB）或 `findings.jsonl`（JSON 过渡期）。所有 suppressed 候选**必须入 `qc_finding`**，不允许落 `qc_suppressed_log` 或其他旁路 jsonl。compiler 的 audit tab 只从 `qc_finding WHERE verifier_status='suppressed'` 读；replay / live / JSON / DB 四种模式数据形态一致。

**不再存在 `qc_suppressed_log`**。早期文档里出现过的 "(可选) 或直接落 jsonl" 这一条路径，**自本版起废弃**。

### 5.3 抽象边界

```python
class Verifier:
    def verify_formal(self, pair: FormalPair, checker_result) -> FormalVerdict: ...
    def verify_content(self, candidate: CandidateFinding, bundle: Bundle) -> ContentVerdict: ...
    # 两个方法内部共享同一组私有步骤：
    #   _quote_exact_match / _resolve_page_offset / _rule_applicability
    #   / _hard_gate / _negative_signal / _confidence_bucket / _dedup
```

---

## 6. 两者如何进入同一个 Report Compiler

### 6.1 Compiler 输入

```python
def compile_report(qc_run_id: UUID) -> ReportJSON:
    findings = fetch_all_findings(qc_run_id)                   # 两类混合
    targets  = fetch_finding_targets(qc_run_id)
    evidence = fetch_evidence(qc_run_id)
    unknowns = fetch_unknown_documents(qc_run_id)
    applicable_pairs = enumerate_applicable_pairs(qc_run_id)   # 分母用
    ...
```

### 6.2 Compiler 输出（三类独立 bucket）

```json
{
  "qc_run_id": "...",
  "review_run_id": "...",
  "summary": {
    "formal": {
      "total_pairs": 220,                 // pass + fail + na + blocked
      "fail": 12, "pass": 198, "na": 4, "blocked": 6,
      "fail_rate": 0.0545,                // fail / total_pairs（分母含 blocked）
      "coverage_gap_rate": 0.0273,        // blocked / total_pairs —— OCR/解析覆盖缺口
      "by_severity": {"critical": 1, "major": 6, "minor": 5}
    },
    "content": {
      "total_pairs": 48,                  // 应用侧枚举
      "confirmed": 3, "needs_review": 2, "suppressed": 7, "pass": 36,
      "finding_rate": 0.0625,             // confirmed_pairs / total_pairs
      "bundles_scanned": 12
    },
    "cross": {                            // 独立 bucket，与 content 并列
      "total_pairs": 14,
      "confirmed": 1, "needs_review": 1, "suppressed": 2, "pass": 10,
      "finding_rate": 0.0714,
      "bundles_scanned": 5,
      "missing_required_docs": [          // bundle 缺必需文书时归档
        {"bundle_name": "transfusion_chain", "missing": ["transfusion_consent"]}
      ]
    },
    "unknown_documents": [ ... ]
  },
  "views": {
    "formal": [ /* FormalRow：一行一个 (doc × rule) pair，即便 pass */ ],
    "content": [ /* ContentRow：仅 confirmed + needs_review；suppressed 在 audit tab */ ],
    "cross":   [ /* CrossRow：bundle finding，含 qc_finding_targets 展开 */ ],
    "audit":   [ /* 所有 verifier_status='suppressed' 的 finding（跨三类）*/ ],
    "source_review": { /* pdf_viewer_link 映射 */ }
  },
  "coverage": {
    "rule_families_checked": [...],
    "docs_covered": [...],
    "bundles_covered": [...]
  }
}
```

- `summary.cross` / `views.cross` 是独立口径，不并入 content；`qc_type='cross_document_qc'` 的 finding **只进 cross**。
- `views.audit` 单独聚合所有 suppressed，供审核员查看 LLM 被 verifier 拒掉的候选。
- 统计口径严格遵循 §1.3.3：pair 级折叠后计数。

### 6.3 Compiler 合并 / 去重规则

- **同 `(chart_document_id, rule_code)`** 在 formal fail + content confirmed 同时出现：以 formal row 为主（医院报表口径）；content finding 作为"补充解释"挂在同一 row 下 `enrichment` 字段；两者各自保留 id 不丢。
- **同 `finding_fingerprint`** 已由 DB UNIQUE 挡掉，Compiler 无需处理。
- **排序**：severity desc → qc_type (form_qc → content_qc → cross) → chart_document.start_page asc → rule_code asc。

### 6.4 前端消费

- `views.formal` 渲染为表格：document × rule × status，可筛选 fail/needs_review。
- `views.content` + `views.cross` 渲染为卡片列表，每卡片带 bundle / rule_summary / evidence / recommendation。
- `summary.content.pass` 与 `summary.cross.pass` 由 compiler 按 §1.3.3 算好后下发；前端**不再自行反推**，避免口径漂移。

### 6.5 投影回现有 `review_runs` 报告链（cutover 方案）

现有前端详情页（`review_service.py::get_review_detail` @ line 2316）、导出（`report_service.py::export_report` @ line 12）、共享安全视图读的都是老真相源：

| 老真相源 | 字段/表 | 消费方 |
|---|---|---|
| `review_runs.aggregated_findings_json` | JSONB（post-dedup snapshot，首选）| 详情页 / 导出 |
| `review_runs.derived_views_json` | JSONB（衍生视图）| 详情页分区展示 |
| `findings` 表 | `database_pg.py:642`（fallback when aggregated 缺失）| 详情页 |
| `evidence_links` 表 | `database_pg.py:658` | 详情页证据块 |

如果新 compiler 只写 `qc_finding/qc_evidence/qc_finding_targets`，旧前端和导出都**看不到新结果**——这是 cutover 必须解决的双轨问题。

#### 6.5.1 投影映射表

compiler 跑完后，**在同一事务内**把结果投影到老链路：

| 新实体/字段 | 老实体/字段 | 转换规则 |
|---|---|---|
| `qc_finding.id` | `findings.finding_id` | 直接复用 UUID（字符串化）|
| `qc_run.review_run_id` | `findings.run_id` | 直接使用 |
| `qc_finding.rule_code` | `findings.finding_type` | 1:1；老 `finding_type` 语义扩展为"rule_code 或 rule_family"，前端已按字符串渲染 |
| `qc_finding.severity` | `findings.risk_level` | `critical→high`、`major→medium`、`minor→low` |
| `qc_finding.confidence` | `findings.confidence_score` | 1:1 |
| `qc_finding.verifier_status='suppressed' OR status='blocked'` | `findings.blocked = 1` | 其余 0 |
| `qc_finding.finding_detail` | `findings.reasoning_path` | 直接；若缺则拼 rule_summary |
| `qc_finding.recommended_action`（content/cross）| `findings.recommendation` | 1:1 |
| `qc_evidence.id` | `evidence_links.evidence_id` | 1:1 UUID |
| `qc_finding.id` | `evidence_links.finding_id` | 1:1 |
| `qc_evidence.quote_text` | `evidence_links.quote_text` | 1:1 |
| `qc_evidence.page_number` | `evidence_links.page_no` | 1:1 |
| `chart_document.document_title` | `evidence_links.doc_title` | 通过 chart_document_id 反查 |
| `'case'` | `evidence_links.source_kind` | **固定常量，保 legacy 枚举兼容**（`kb\|case` 二选一，不引入 `chart_document`，避免破坏现有 preview service 签名与详情页徽标）|
| `files.file_id`（= `source_file.storage_file_id`）| `evidence_links.source_id` | 指回 files 表，供现有 preview service 消费 |
| `qc_evidence.chart_document_id` / `chart_section_id` / `source_file_id` | `review_runs.derived_views_json.chart_qc_review.evidence_anchors[evidence_link_id]`（旁路 map）| 资产锚点走旁路 map，**不挤占 legacy 列**（详见 `finding-source-review-ui §3.1.1a`）|
| `qc_finding.subject_type + subject_ref` + `qc_finding_targets`（完整 subject payload）| `review_runs.derived_views_json.chart_qc_review.findings_subject[finding_id]`（旁路 map）| bundle/case 的 `bundle_name / targets[].role` 无法用 legacy 表表达，必须走 subject sidecar（详见 `finding-source-review-ui §3.1.1d`）|
| `qc_finding.{qc_type, rule_code, rule_name, rule_summary, severity, status, verifier_status, finding_title, finding_detail, recommended_action, created_at}`（FindingRow 新 UI 必需字段） | `review_runs.derived_views_json.chart_qc_review.findings_index[finding_id]`（旁路 map）| legacy `findings / aggregated_findings_json` 不承载这些字段（只有 `finding_type / risk_level / reasoning_path / recommendation / confidence_score / blocked`）；必须走 findings_index sidecar（详见 `finding-source-review-ui §3.1.1e`）|
| compiler 产出的 **legacy-flat findings 列表** | `review_runs.aggregated_findings_json` | 整份 JSONB overwrite，**保持 legacy 语义**（仅 fail/needs_review 扁平列表，字段对齐旧 finding shape）；现有 `export_report` / `export_doctor_markdown` / shared-safe 继续消费此字段 |
| compiler 产出的 **三栏 payload**（`{summary, views, unknown_documents, source_files, documents, sections}`）| `review_runs.derived_views_json.chart_qc_review` | 整份 JSONB overwrite 到 `.chart_qc_review` 子节点；新 `/api/v1/chart-qc/reviews/{id}` 端点消费 |
| —— | —— | **不**把三栏 payload 写进 `aggregated_findings_json`（否则破坏 legacy 导出语义，见 `finding-source-review-ui §3.7`）|

**投影规则**：
- **只投影 `status IN ('fail','blocked')` 或 `verifier_status IN ('needs_review','suppressed')`** 的 finding——老 `findings` 表语义上不承载 pass 行，投 pass 会破坏现有统计。
- formal QC 的 `status='pass'`/`status='na'` 行只进 `qc_finding` + `aggregated_findings_json.views.formal`，**不落老 `findings` 表**。
- 跨三类的 finding 都走同一投影路径；`qc_type` 以扩展字段形式塞入 `aggregated_findings_json.views.<bucket>`，老 `findings.finding_type` 不区分 qc_type。

#### 6.5.2 投影代码位置

- 新增 `qc_report/projection.py::project_to_review_runs(qc_run_id, conn)`；在 `compile_report` 返回前调用。
- 受 env flag `QC_PROJECT_TO_REVIEW_RUNS` 控制；P0 / P1 强制 on，P2 切流后保留 90 天兼容，再关闭。

#### 6.5.2b 强幂等策略：`qc_projection_manifest` sidecar

**仅靠"按当前 finding_id 集合删"不够**。若 `qc_finding.id` 重新生成、或上一次投影过但本次不再投影（verdict 从 fail 变 pass/na），旧 legacy 行会残留，验收要求的"不翻倍/不脏读"守不住。

引入 sidecar 表记录每次投影实际写出的行，作为下次清理的权威来源：

```sql
CREATE TABLE qc_projection_manifest (
  review_run_id          TEXT PRIMARY KEY REFERENCES review_runs(run_id) ON DELETE CASCADE,
  last_qc_run_id         UUID NOT NULL REFERENCES qc_run(id),
  projected_finding_ids  JSONB NOT NULL,   -- 上次投影写入的 findings.finding_id 列表
  projected_evidence_ids JSONB NOT NULL,   -- 上次投影写入的 evidence_links.evidence_id 列表
  projected_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

**投影算法（单事务）**：

```python
def project_to_review_runs(qc_run_id, conn):
    qc_run = fetch_qc_run(qc_run_id)
    review_run_id = qc_run.review_run_id

    # 1. 读上一次 manifest（可能不存在）
    prior = fetch_one("SELECT * FROM qc_projection_manifest WHERE review_run_id = %s",
                      (review_run_id,))

    # 2. 按 manifest 精确清理——与本次 qc_finding.id 是否重合无关
    if prior:
        old_ev = prior['projected_evidence_ids']     # jsonb list
        old_fn = prior['projected_finding_ids']
        if old_ev:
            execute("DELETE FROM evidence_links WHERE evidence_id = ANY(%s::text[])", (old_ev,))
        if old_fn:
            execute("DELETE FROM findings WHERE finding_id = ANY(%s::text[])", (old_fn,))

    # 3. 本次要投影的 finding（fail / blocked / needs_review / suppressed，不投 pass/na）
    new_findings, new_evidence = build_projected_rows(qc_run_id)

    # 4. 批量写
    bulk_insert_findings(new_findings)
    bulk_insert_evidence_links(new_evidence)

    # 5. 覆写 aggregated_findings_json / derived_views_json
    update_review_runs_json(review_run_id, compiler_output)

    # 6. UPSERT manifest 记录本次的 id 集合
    upsert("""
      INSERT INTO qc_projection_manifest
        (review_run_id, last_qc_run_id, projected_finding_ids, projected_evidence_ids)
      VALUES (%s, %s, %s::jsonb, %s::jsonb)
      ON CONFLICT (review_run_id) DO UPDATE SET
        last_qc_run_id = EXCLUDED.last_qc_run_id,
        projected_finding_ids = EXCLUDED.projected_finding_ids,
        projected_evidence_ids = EXCLUDED.projected_evidence_ids,
        projected_at = now()
    """, (review_run_id, qc_run_id, json.dumps([f.id for f in new_findings]),
          json.dumps([e.id for e in new_evidence])))
```

**这个设计覆盖的 4 种场景**：
1. 重跑后 `qc_finding.id` 重新生成 → manifest 里记的是上次的 id，照旧删干净。
2. 某条 fail → pass/na，不再投影 → manifest 里仍有该 finding_id，被删。
3. 首次投影（无 prior manifest）→ DELETE 跳过，只做 INSERT。
4. 人工插入的 legacy findings（非 qc 投影产出）→ 不在 manifest 里，不会误删。

**Phase W5 下线清理时**：把 `qc_projection_manifest` 里出现过的所有 finding_ids 汇总删除，再 DROP table。**不允许**在关投影前绕过 manifest 删 findings，否则会破坏"谁写的谁删"契约。

#### 6.5.3 Cutover 阶段

| 阶段 | 写 | 读 | 目标 |
|---|---|---|---|
| **Phase W1**：双写 | 新链路写 `qc_*` **+** 投影回 `review_runs`/`findings`/`evidence_links` | 前端仍读老真相源（`get_review_detail`）| 前端无感切换；老导出照常工作 |
| **Phase W2**：双读校验 | 同上 | `get_review_detail` 内部同时读新老两份，diff 打点上报（只日志不报错）| 发现投影失真的字段 |
| **Phase W3**：切读 | 同上 | `get_review_detail` 改读 `qc_finding/qc_evidence`；`aggregated_findings_json` 变 cache | 新真相源正式上线 |
| **Phase W4**：关投影 | 只写 `qc_*`；`QC_PROJECT_TO_REVIEW_RUNS=false` | 同上 | 老表进入只读/归档 |
| **Phase W5**：清理 | `findings`/`evidence_links` rename 为 `_legacy`（保留 90 天再 DROP）| 同上 | 双轨彻底结束 |

**P0/P1 只做 Phase W1**。W2-W5 在 MVP 之后按 A/B 表现滚动推进。

#### 6.5.4 前端导出兼容

- `report_service.export_report(detail)` 在 Phase W1/W2 读 `detail["aggregated_findings_json"]`；compiler 投影保证此字段含三类 bucket。
- 如现有 export 模板只渲染 `findings` 列表（不识别 `views.formal/content/cross`），compiler 还会在 `aggregated_findings_json.findings` 维护一份**扁平 fail/needs_review 列表**作为兼容字段，确保老模板不炸。
- 导出 markdown 模板在 W3 之前不强制升级。

---

## 7. 医疗病历例子

### 7.1 Formal QC 五例

| # | rule_code | 规则 | applicability_scope | checker 方式 | evidence |
|---|---|---|---|---|---|
| 1 | IC-03 | 手术同意书必须含 患者/授权人签名 + 医师签名 + 日期 | `listed_subtypes = ['surgery_consent']` | deterministic（regex 签名栏）+ `fallback_llm=signature_detector` | 签名区文本片段 + page_number |
| 2 | AR-05 | 入院记录需在入院 24h 内完成 | `all_subtypes`（admission_record 下）| `time_extractor` 提取入院时间 + 病历 issued_at；math 比较 | 两个时间戳片段 |
| 3 | FPN-01 | 首次病程记录须在患者入院 8h 内完成 | `document_type='first_progress_note'` | `time_extractor` + deterministic 比较 | 入院时间 quote + 首次病程 issued_at |
| 4 | ER-34 | 病理诊断报告单完整性（病理号 / 标本 / 镜下所见 / 病理诊断 / 病理医师签名五要素齐）| `listed_subtypes = ['pathology_report']` + hard_gate | deterministic 字段检测；**五项缺一即 fail** | 每个缺失字段一条 negative evidence |
| 5 | DR-02 | 出院记录必须含 出院诊断 / 住院过程 / 出院情况 / 出院医嘱 四个 section | `section_only × 4 section_type` → 拆成 4 条 | deterministic section 存在性 + 非空检测 | section text 前 200 字 |

### 7.2 Content QC 五例

| # | rule_code | 规则 | bundle_type | bundle_docs | LLM 焦点 |
|---|---|---|---|---|---|
| 1 | CR-AR-01 | 入院记录诊疗计划与初步诊断呼应 | single_doc | admission_record | 计划中每项措施是否对应诊断；是否有"查因不明"却给出强干预 |
| 2 | CR-FPN-02 | 首次病程记录诊疗思路完整性（鉴别诊断 + 依据 + 计划 + 关键检查）| single_doc | first_progress_note | 四要素是否齐全；鉴别诊断是否只有罗列没有依据 |
| 3 | CR-IC-07 | 手术风险告知充分性（同意书覆盖实际术中风险）| paired | `[surgery_consent, surgery_record]` | consent 列出的风险 vs surgery_record 实际发生的并发症/改术式 |
| 4 | CR-ER-12 | 异常检查结果在病程中有处理记录（48h 内）| timeline | `[examination_report, progress_note]` | 标异常值（含 "↑↓" 或 panic value）；在后续 48h 病程是否出现处理 |
| 5 | CR-DR-04 | 出院诊断与住院过程一致 | paired | `[discharge_record, progress_note (last 3天)]` | discharge_diagnosis 中每个诊断是否在近期病程中有依据 |

---

## 8. 旧 checklist item → formal QC 归类

> 以下为对典型中文病历质控 checklist（《病历书写基本规范》+ 各省质控清单）的规约化分类，已适配本项目 `inpatient_cn_base_v1.json`。逐条映射到新 `qc_rule.rule_code`（`AR` 入院记录、`FPN` 首次病程、`DR` 出院记录、`IC` 知情同意、`ER` 检查检验、`OP` 手术记录、`AE` 麻醉、`BT` 输血、`NR` 护理、`HP` 病案首页、`ORD` 医嘱）。

### 8.1 必填/结构类（deterministic）

| 旧项 | 新 rule_code | applicability_scope | 备注 |
|---|---|---|---|
| 病案首页 15 项字段完整 | HP-01 … HP-15 | `unscoped` | 每字段一条 rule；整条可归一为 HP-00 概览 |
| 入院记录主诉非空 | AR-01 | `section_only: chief_complaint` | |
| 入院记录现病史非空 | AR-02 | `section_only: present_illness` | |
| 入院记录既往史非空 | AR-03 | `section_only: past_history` | |
| 初步诊断非空且可解析 | AR-10 | `section_only: preliminary_diagnosis` | |
| 首次病程记录诊疗计划非空 | FPN-03 | `section_only: treatment_plan` | |
| 手术记录术式 / 手术者 / 手术日期齐 | OP-01 | `listed_subtypes: ['surgery_record']` | |
| 麻醉记录用药 / 体征 / 麻醉医师齐 | AE-01 | `listed_subtypes: ['anesthesia_record']` | |
| 出院记录四段齐（诊断/过程/情况/医嘱）| DR-02（拆 4 条） | `section_only × 4` | |
| 病理报告单五要素 | ER-34 | `listed_subtypes: ['pathology_report']` + hard_gate | |
| 检查检验报告署名 | ER-21 | `all_subtypes` of examination_report | |

### 8.2 时效类（deterministic + time_extractor fallback）

| 旧项 | 新 rule_code | time_constraint |
|---|---|---|
| 入院记录 24h 内完成 | AR-05 | ref=`admission_time`, max_hours=24 |
| 首次病程记录 8h 内完成 | FPN-01 | ref=`admission_time`, max_hours=8 |
| 主任查房 48h 内 | PR-01 | ref=`admission_time`, max_hours=48 |
| 抢救记录 6h 内补写 | RR-01 | ref=`rescue_time`, max_hours=6 |
| 出院记录当日完成 | DR-01 | ref=`discharge_time`, max_hours=24 |
| 手术记录 24h 内完成 | OP-03 | ref=`surgery_time`, max_hours=24 |

### 8.3 签名/签字/日期类（signature_detector）

| 旧项 | 新 rule_code | applicability |
|---|---|---|
| 手术同意书三签齐（患者/医师/日期）| IC-03 | `listed_subtypes: ['surgery_consent']` |
| 麻醉同意书三签齐 | IC-04 | `listed_subtypes: ['anesthesia_consent']` |
| 输血同意书三签齐 | IC-05 | `listed_subtypes: ['transfusion_consent']` |
| 特殊检查 / 治疗同意书签名 | IC-06 | `listed_subtypes: ['procedure_consent']` |
| 病危通知书签名 | IC-10 | `listed_subtypes: ['critical_notice']` |
| 各级医师查房记录签名 | PR-05 | `document_type='progress_note'` |

### 8.4 不建议归 formal 的老项（**不要放 formal**）

| 旧项 | 原因 |
|---|---|
| "病历书写规范" 含糊总条 | 语义模糊，不可 deterministic；拆到 content |
| "病历客观真实" | 无法机械判；人工审计 |
| "诊疗方案合理" | 语义判断；content |
| "用药合理" | 需比对诊断/检验；cross-doc content |

---

## 9. 旧 checklist item → content QC rubric

把"规则摘要 + LLM 关注点"作为 rubric 交给 semantic scout。每条 rule 的 `rule_summary` + `llm_hint` 就是 rubric。

| 旧项（口语化 checklist）| 新 rule_code | rule_summary（给 LLM 看）| llm_hint |
|---|---|---|---|
| 诊疗方案合理 | CR-AR-01 | 入院记录诊疗计划应与初步诊断逻辑一致，每项干预有对应诊断依据 | 关注计划条目与诊断列表的一一对应 |
| 鉴别诊断思路完整 | CR-FPN-02 | 首次病程应有鉴别诊断 + 每条鉴别的依据 + 进一步检查计划 | 区分"只罗列诊断名"与"带依据的鉴别" |
| 诊断依据充分 | CR-AR-06 | 初步诊断应在现病史/既往史/查体/辅检中至少找到两处支持证据 | 引用原文，标出每条依据所在段落 |
| 知情告知内容充分 | CR-IC-07 | 手术同意书应覆盖术中可能发生的主要风险、替代方案、拒绝后果 | 与 surgery_record 中实际发生的并发症/术式改变做对比 |
| 异常结果处理及时 | CR-ER-12 | 检查异常值（含危急值、↑↓ 标记）应在 48h 内病程出现处理说明 | 扫 examination_report 异常项 → 查 48h 内 progress_note 关键词 |
| 危急值处置规范 | CR-CV-01 | 危急值报告应在 10 分钟内有接收/处置/报告者记录 | 核对 critical_value_log 与病程记录时间差 |
| 抗菌药物使用合理 | CR-ABX-03 | 抗菌药处方应有 诊断依据 + 培养/药敏/经验性使用理由 + 疗程计划 | 对比 drug_order + examination_report(microbiology) + progress_note |
| 治疗反应记录及时 | CR-PR-07 | 用药/治疗后 48h 内病程应有疗效或反应评估 | 用药时间 → 后续病程关键词匹配 |
| 病情变化记录 | CR-PR-08 | 病情加重/好转/并发症出现 24h 内需有专门记录 | 结合生命体征变化、医嘱变化线索识别 |
| 出院小结与住院过程一致 | CR-DR-04 | 出院诊断/治疗过程/出院情况应与病程记录最后 3 天的结论呼应 | discharge_record vs 末 3 日 progress_note |
| 死亡病例讨论记录 | CR-DX-01 | 死亡病例应有讨论记录，覆盖死因分析 / 诊疗是否合理 / 经验教训 | 存在性 + 内容要素 |
| 疑难病例讨论 | CR-DX-02 | 疑难/复杂病例须有讨论记录，含发言要点和结论 | 同上 |

---

## 10. 跨文书质控（cross-document QC）

### 10.1 归入 cross-document 的规则（按时间粒度分 P1 / P2）

**规则按时间粒度分两层**：
- **P1 可做（文书级时间足够）**：只比对文书级时间或纯语义一致性，用 `chart_document.issued_at` 排序即可。
- **P2 必须先有 event_timeline**：依赖 **item/event 级时间戳**（如"危急值 10 分钟内处置"、"异常值 48h 内跟进"、"麻醉/手术起止时间"）——单纯文书 issued_at 无法表达"同一文书里有 5 个时间点"或"报告时间 ≠ 采样时间"。

| rule_code | 规则 | 涉及文书 | bundle_type | 阶段 | 时间粒度 |
|---|---|---|---|---|---|
| XD-DX-01 | 入院诊断 vs 出院诊断演变一致性 | admission_record + discharge_record + progress_notes | diagnosis_consistency | **P1** | 语义，无时间要求 |
| XD-OP-02 | 手术同意书 vs 手术记录 **内容一致**（术式、部位、预计方式） | surgery_consent + surgery_record + preop_discussion | surgery_consistency | **P1** | 语义 |
| XD-PA-01 | 病理诊断 vs 术后诊断一致性 | pathology_report + surgery_record + discharge_record | pathology_consistency | **P1** | 语义 |
| XD-BT-02 | 输血同意书 vs 输血医嘱 **存在性与一致性**（血型、成分）| transfusion_consent + transfusion_order | transfusion_consistency | **P1** | 语义 |
| XD-ABX-01 | 抗菌药使用 vs 诊断 vs 培养药敏 **语义合理性** | drug_orders(ABX) + admission_record + microbiology | antibiotic_stewardship | **P1** | 语义（不含疗程时间）|
| XD-NR-01 | 护理记录 vs 医嘱 **执行存在性** | nursing_records + orders | nursing_execution | **P1** | 语义 |
| ——以下 P2：需 event_timeline—— | | | | | |
| XD-OP-01 | 手术/麻醉起止时间自洽（start/end 顺序、交叉）| surgery_record + anesthesia_record | surgery_timing | **P2** | event 级（多时间戳）|
| XD-AE-01 | 麻醉同意书 vs 麻醉记录 vs 术前访视（时间覆盖）| anesthesia_consent + anesthesia_record + preanesthesia_visit | anesthesia_chain | **P2** | event 级 |
| XD-BT-01 | 输血全链路时序（医嘱→同意→配血→输血）| transfusion_order + consent + crossmatch + transfusion_record | transfusion_chain | **P2** | event 级（输血开始/结束时间）|
| XD-CV-01 | 危急值 10 分钟内接收/处置 | critical_value_log + orders + progress_notes | critical_value_chain | **P2** | event 级（分钟粒度）|
| XD-ER-01 | 检查异常值 48h 内病程跟进 | examination_report(abnormal) + progress_notes + orders | abnormal_followup | **P2** | event 级（item 时间戳）|
| XD-ABX-02 | 抗菌药疗程时序（用药起止 vs 培养/更换）| drug_orders(ABX) + microbiology + progress_notes | antibiotic_timing | **P2** | event 级 |

### 10.2 执行归属

cross-document QC **在执行路径上等价于 content QC 的 `bundle_type in {paired, timeline}`** —— 共享同一条 scout + verifier。区别仅在 bundle 构造器和 rule catalog 分组：

| 机制 | 实现 |
|---|---|
| Bundle 构造 | `qc_cross/bundles.py::build_cross_bundles(ctx: ChartContext)` 消费冻结的 ChartContext（**不再 by case_id 重查**）；与 `qc_semantic/bundles.py::build_content_bundles(ctx)` 共用 Bundle dataclass + `bundle_fingerprint` 计算逻辑 |
| 执行 | 走 content QC 的 `semantic_scout + verifier` 链路 |
| 规则 | `qc_type='cross_document_qc'` 的 `qc_rule`；`applicability_scope` 一般 `unscoped`（case 级）|
| finding | `subject_type='bundle'`；必写 `qc_finding_targets` 每个涉及文书 |

### 10.3 时间线事件抽取（cross-doc 前置）—— 文书级 vs event 级

**承认事实**：`chart_document.issued_at` **只支撑文书级时序**。下列现象让它无法表达时效规则：
- 同一文书内包含多个时间点（检查报告里的"采样时间 / 接收时间 / 报告时间"）。
- 同一文书包含多个 item（examination_report 可能列 20 个项目，每个一条异常）。
- 危急值/护理记录/输血过程这种**分钟粒度 + 多事件**场景。
- 部分文书根本没有可靠 issued_at（模板化文书、扫描件 OCR 丢时间）。

#### 10.3.1 P1 最小实现：文书级时序（**只服务 §10.1 标 P1 的规则**）

- 用 `SELECT chart_document.* WHERE document_type IN (...) ORDER BY issued_at` 即可。
- 只支持 6 条 P1 cross-doc 规则：诊断一致性、手术内容一致、病理一致、输血内容一致、抗菌语义合理、护理执行存在性。
- **不承诺**覆盖任何带"X 小时/分钟内"的规则。

#### 10.3.2 P2：真正的 `event_timeline` 表 + 事件抽取器

进入 P2 时才建立 `event_timeline(event_id, source_file_id, chart_document_id, chart_section_id, event_type, event_time, payload_json, anchor_page, anchor_quote)`：

- 事件抽取器（P2）：`qc_cross/event_extractor/` 按 document_type 分别实现
  - `surgery_event.py`: 抽 surgery_start / surgery_end / anesthesia_start / anesthesia_end
  - `transfusion_event.py`: 抽 order_time / consent_sign_time / crossmatch_time / transfusion_start / transfusion_end
  - `critical_value_event.py`: 抽 report_time / receive_time / action_time
  - `lab_event.py`: 抽 item-level (sample_time, abnormal_flag_time)
- event 抽取完成前，带 event 级时序的 cross-doc 规则一律 `is_active=false`；shadow 跑但不入 compiler。

#### 10.3.3 对上层的可预测性

- compiler 的 `summary.cross.total_pairs` 分母**只枚举 `is_active=true` 的规则**——P1 阶段就是那 6 条。不会出现"声称做了 12 条 cross-doc，其实靠 issued_at 误判了 6 条"的情况。
- P2 上线时通过 `rulebase_version` bump + YAML `is_active=true` 切流；前端自动看到新规则的 `summary/view`，无需改动。

### 10.4 Cross-doc 特有的 verifier 关注点

| verifier step | cross-doc 特殊处理 |
|---|---|
| quote_exact_match | 每条 evidence 必须指明来自哪个 chart_document（bundle 中 N 份文书任选）|
| rule applicability | 整个 bundle 所需文书**都必须存在**；缺一即 `status=blocked, suppressed_reason='missing_required_doc:<type>'` |
| hard_gate | cross-doc 少用 hard_gate；若有，通常检查时间线是否自洽（如 surgery_end > surgery_start）|
| negative_signal | 较少用 |
| confidence | 一般比单文书阈值稍高（cross 误判代价高），推荐 `confidence_threshold=0.7` |

---

## 11. 执行顺序与资源预算（参考）

一次 `qc_run` 在新链路的推荐顺序。**qc_run 走两段式生命周期：开跑前 claim，完成时 finalize**——否则 `qc_finding.qc_run_id` FK 会悬空、运行中无可观测性、失败恢复无锚点。

```
0. CLAIM qc_run (两段式的第一段)
   skill_run_router_service.create_skill_run(runner_scope='case', capability_type='chart_qc', applicable_review_type='chart_qc_case_review')
     → INSERT review_runs (status='running', started_at=now(), ...)      # 真相源
     → INSERT qc_run      (review_run_id, source_file_id, run_type,
                           parser_version, rulebase_version, prompt_version,
                           model_name, git_sha, branch, dirty_tree)
   返回 qc_run.id（后续所有 finding/evidence 写入的父键，已存在可 FK 引用）
   同时写 review_run_events 起始事件，前端可以立刻看到 run 开始

1. query_documents(selector) → ChartContext                              # 0.1s
   ChartContext 在 run 生命周期内视作冻结快照（见 §4.2 / §11b）

2. formal QC
   for (doc, rule) in applicable_pairs:
      run checker (deterministic)                                        # < 10ms / pair
      if fallback_llm: 1 LLM call                                        # 0.5s 平均
   写 qc_finding / qc_evidence（父键 = qc_run.id）
   每批完成推 review_run_events 进度事件

3. content QC
   bundles = build_content_bundles(ctx=ChartContext)                     # 不再 by case_id
   for bundle in bundles: 1 LLM scout                                    # 1.5s 平均
   verifier → 写 qc_finding / qc_evidence / qc_finding_targets           # 50ms / candidate

4. cross-doc QC
   bundles = build_cross_bundles(ctx=ChartContext)                       # 同样消费 ctx
   for bundle in bundles (仅 is_active=true 的规则): 1 LLM scout
   verifier → 写 qc_finding

5. report compiler                                                       # 0.2s
   compile_report(qc_run_id) → report_json / views_json
   project_to_review_runs(qc_run_id)   # §6.5 投影 + manifest 幂等

6. FINALIZE qc_run (两段式的第二段)
   UPDATE review_runs SET
     status='ok' | 'failed' | 'partial',
     ended_at=now(),
     duration_ms=...,
     aggregated_findings_json=compiler_output.report_json,
     derived_views_json=compiler_output.views_json,
     final_outcome=...,
     error_text=... (失败时)
   UPDATE qc_run SET ...（若有 tail-only 字段；当前 schema 可空跑）
   写 review_run_events 结束事件
```

**两段式的价值**：
- 子表（qc_finding/qc_evidence/qc_finding_targets）可以立刻 FK 引用已存在的 qc_run.id。
- 运行中可观测：前端从 `review_runs.status='running'` + `review_run_events` 看到实时进度。
- 失败恢复：中途崩溃时 `qc_run` 已有行，重跑可按 `review_run_id` 找到它并按 manifest 清理残留。

### 11a. 资源预算（deterministic bundler 契约生效后）

**预算**（50 页病历，20 form_qc rule + 10 content_qc rule + 5 cross-doc rule）：

| 阶段 | 调用数 | 预期耗时 |
|---|---|---|
| formal（20 rules × avg 30 apply pairs, 15% fallback_llm） | ~90 LLM calls | ~45s |
| content | 10 scout calls | ~15s |
| cross-doc | 5 scout calls | ~8s |
| **总计** | ~105 LLM calls | ~70s |

相比旧链路 12-37 分钟 **下降一个数量级**，因为：
- 去掉 fission / retry / merge loop
- 每 bundle 一次调用，不再 chunk
- formal 90% 规则 deterministic

---

## 12. 验收 Checklist

- [ ] 一次 qc_run 同时产 formal + content + cross 三类 finding，共享同一 `qc_run.id`
- [ ] `qc_finding` 表中 `qc_type IN ('content_qc','cross_document_qc')` 的行 `status` 只出现 `'fail'` 或 `'na'`（suppressed），**从不出现 `'pass'`**
- [ ] `qc_finding` 表中 `qc_type='form_qc'` 的行涵盖所有 formal `applicable_pairs`（每对至少一行）
- [ ] **formal 分母含 blocked**：`pass + fail + na + blocked == total_pairs`；`summary.formal.blocked` 独立字段；`coverage_gap_rate` 有值
- [ ] `summary.content` 和 `summary.cross` 的 `confirmed + needs_review + suppressed + pass == total_pairs`；`finding_rate <= 1` 在任何病历上都成立
- [ ] `summary.content` 的 `confirmed` 统计是 **pair 级**：同 `(bundle_fingerprint, rule_code)` 产生的多条 candidate 只计 1 次
- [ ] `views.content` / `views.cross` 不含 `suppressed` 条目；所有 suppressed 在 `views.audit` 中且仅存于 `qc_finding`（无 `qc_suppressed_log` 或 jsonl 旁路）
- [ ] `summary.cross` 是独立 bucket，不并入 `summary.content`；`qc_type='cross_document_qc'` 的 finding 只进 `views.cross`
- [ ] `qc_finding_targets` 仅在 `subject_type='bundle'` 时有行；单文书 finding 不落该表
- [ ] cross-doc bundle 缺必需文书时：`status=blocked, verifier_status=suppressed`，且记入 `summary.cross.missing_required_docs`
- [ ] P1 阶段 `summary.cross.total_pairs` 分母只包含 §10.1 标注 P1 的 6 条规则；event 级规则 `is_active=false`
- [ ] **qc_run 两段式**：步骤 0 CLAIM（`INSERT review_runs/qc_run`）发生在任何 `qc_finding` 写入之前；步骤 6 FINALIZE 只做 `UPDATE`。重启/崩溃重跑时按 `review_run_id` 找到既有 qc_run，不新建。
- [ ] **bundle 构造消费 ChartContext**：`build_content_bundles(ctx)` / `build_cross_bundles(ctx)` 签名不接收 `case_id`；三条 pipeline 使用同一 ChartContext 快照。
- [ ] **deterministic bundler**：任意 payload `total_chars <= 60000`；超限产 `status=blocked, suppressed_reason='bundle_over_budget'`；裁剪在应用层，LLM prompt 不做"请略读"。
- [ ] `bundle_fingerprint` 基于裁剪后 doc_ids + section_whitelist hash；replay 下同 run 同 bundle 的 fingerprint 恒等。
- [ ] compiler 投影：跑完 `qc_run` 后 `review_runs.aggregated_findings_json` / `derived_views_json` 被写入；老 `findings` / `evidence_links` 表按 §6.5.1 映射表更新
- [ ] **强幂等投影**：`qc_projection_manifest` 表存在；同一 `review_run_id` 连跑两次后，`findings` 行数不翻倍、且上次投影但本次不再投影的 finding 不残留
- [ ] Phase W1 验收：前端 `get_review_detail(run_id)` 读老真相源仍能正常显示新链路产出的 finding
- [ ] 同 `(chart_document, rule)` 在 formal fail + content confirmed 同时出现时，前端合并展示为同一行
- [ ] `time_extractor` / `signature_detector` 两个 LLM adapter 的调用都走 `_call_llm_raw_messages` + replay；CI 在 replay 模式下跑通
- [ ] 50 页病历全链路新 run 耗时 < 3 分钟（live 模式），< 30 秒（replay 模式）

---

## 13. 未来工作：rule_namespace 显式链接（次级风险记录）

reviewer 观察到 formal rule_code 与 content rule_code 现在是两套 namespace（例 `AR-01` vs `CR-AR-01`），合并 `(chart_document, rule)` 行时靠字符串碰撞。这在 rule_code 重命名时会悄悄断开链接。

**P2 改进方向**（不在本次 MVP 范围）：
- `qc_rule` 增加 `rule_family TEXT`（例 `'admission_record_diagnosis'`）。同一临床关切的 formal 规则和 content 规则共用一个 family。
- `qc_rule` 增加 `linked_formal_rule_code TEXT`（可选）。content 规则显式声明其对应的 formal 规则，compiler 合并行时走显式链接而非字符串匹配。
- Report compiler 的合并去重改为 `(chart_document_id, rule_family)` 而非 `(chart_document_id, rule_code)`。

P0/P1 继续用字符串前缀约定（`CR-{formal_code}` ↔ `{formal_code}`），在 compiler 侧做前缀规范化匹配，**同时输出 diagnostic warning**："detected formal/content rule link by prefix convention, consider adding explicit rule_family in P2"。Compiler warning 落到 `review_runs.warning_text`。
