# Finding 回原文三栏复核 UI 设计

> 日期：2026-04-22
> 范围：**仅三栏复核界面 + 医生反馈回流**。不重开 QC 执行/规则/数据模型讨论（见 `formal-vs-content-qc-execution-2026-04-22.md` 与 `chart-assets-db-model-2026-04-22.md`）。
> 定位：医生日常用的"看报告 → 点 finding → 看原文 → 给反馈"主路径。

---

## 0. 设计边界

1. **前置依赖**：`qc_evidence.page_number` NOT NULL（C5），并以 `(source_file_id, page_number)` 复合 FK 锚到 `pdf_page`；offset per-page；bbox 可选。
2. **读路径**：Phase W1 **hybrid read** —— finding/evidence 走 legacy 投影（`aggregated_findings_json` + `findings/evidence_links`），文书大纲/section/page_spans/unknown_documents/source_files 走新 `chart_*` 资产层（DB 或 JSON store）。Phase W3 才切到 qc_tables 直读。**禁止**在 W1 说"继续读 legacy"——legacy 表不承载三栏所需的结构化大纲。
3. **权限**：所有端点走现有 `review_access_policy.check_review_read_access`，不重造 ACL。
4. **"不丢 evidence 定位"** 是硬指标：bbox 缺失、offset 缺失、甚至 quote 与原文有微小差异时，都必须能至少跳页 + 给医生一个可见的降级提示，**绝不能给出 "找不到原文"这样的断链体验**。

---

## 1. 三栏布局与交互流程

```
┌──────────────────┬──────────────────────────┬──────────────────────┐
│ 左：PDF Viewer    │ 中：结构化病历大纲         │ 右：Finding 列表       │
│                  │                          │                      │
│  ┌───────┐       │  ▾ 入院记录 (p1-3)         │  ┌────────────┐      │
│  │       │       │    主诉 (p1)              │  │ ER-34 ●●●●●│      │
│  │  PDF  │       │    现病史 (p1-2)          │  │ 病理报告不全│      │
│  │       │       │    初步诊断 (p3)          │  │ confirmed  │      │
│  │ [高亮]│       │  ▾ 首次病程记录 (p4)        │  │ ⟳ 复核     │      │
│  │       │       │  ▾ CT 报告 (p12)           │  └────────────┘      │
│  └───────┘       │  ⚠ 未识别文书 (p45)        │  ┌────────────┐      │
│  ◀ 45 / 88 ▶     │                          │  │ AR-05 ●●●  │      │
│                  │                          │  │ needs_review│     │
│                  │                          │  └────────────┘      │
└──────────────────┴──────────────────────────┴──────────────────────┘
                                               ┌─ 反馈面板 ─────────┐
                                               │ ○ confirmed         │
                                               │ ○ false_positive    │
                                               │ ○ needs_edit        │
                                               │ ○ ignored           │
                                               │ [备注.........]     │
                                               │ [提交]              │
                                               └─────────────────────┘
```

### 1.1 主交互路径

1. 页面入口：`/chart-qc/reviews/:review_run_id`
2. 初始载入：三栏同时拉取（一次 API）；默认右栏选中项由 `pickDefaultFinding(detail.findings)` 决定（见 §1.2）——三级过滤：主候选 = `verifier_status IN {confirmed, needs_review}` ∧ `status != 'pass'` ∧ 有可定位 evidence，按 severity desc 取首项；次候选放宽定位；末位兜底。中栏和左栏按 `resolveAnchor(selected_finding)` 级联更新。**不允许**按朴素"severity 最高"直接选，否则 suppressed/blocked 会顶到首屏。
3. **右栏点 finding**：触发 `selectFinding(finding_id)`
   - 右栏：该卡片高亮；展开 evidence quote 列表
   - 中栏：跳转到对应 chart_document → chart_section；文本区内 quote 高亮
   - 左栏：跳 PDF 到 page_number；按降级策略画高亮（§5）
4. **中栏点 section**：不改右栏选中项，但左栏跳到该 section 的 `page_spans[0].page_number`。
5. **左栏翻页**：不改右栏选中项；中栏跟随滚动到该页包含的 section。
6. **右栏底部反馈面板**：选一种 verdict + 选填备注 → 提交 → finding 卡片右上角显示反馈状态徽标。

### 1.2 URL 与路由状态

```
/chart-qc/reviews/{review_run_id}
  ?finding={finding_id}                 # 深链到具体 finding
  &source_file={source_file_id}         # 左栏当前 PDF（多 PDF 场景下刷新可还原）
  &page={page_number}                   # 直接跳页（per-source-file 局部编号）
  &document={chart_document_id}         # 中栏展开
  &section={chart_section_id}           # 中栏选中 section
  &tab={formal|content|cross|audit}
```

**多 PDF 硬约束**：`page` 是 `source_file` 的局部编号，**不是**跨 PDF 全局编号。URL 中出现 `page` 时**必须**同时有 `source_file`，否则服务端/前端不得解释 `page` 值——直接忽略并回退到 `pickDefaultFinding` 选出的 anchor。

所有状态都在 query string，刷新不丢；分享链接即分享视图。rehydrate 顺序：`finding > (source_file, page) > document > section > tab`；任一解不开时降级到下一层。

---

## 2. 前端数据结构

全部 TypeScript，位于 `frontend/src/lib/types/chart-qc-review.ts`。

```typescript
// -------- 顶层视图 --------
export interface ChartQcReviewDetail {
  schema_version: "v1";                    // 响应 schema 版本（与 phase/读源无关，仅 breaking change 时 bump）
  read_source: "hybrid_w1" | "qc_tables";  // 后端显式告知本次 detail 从哪套真相源组装；
                                            // 前端分支逻辑（如 evidence_origin 推断、backfill UI、diff 打点）以此字段为准，
                                            // **禁止**用 schema_version 推断 phase
  review_run_id: string;
  qc_run_id: string;
  case_id: string;                         // 来自 review_runs.case_id；case-level subject 和 fallback 需用到
  source_files: SourceFileDescriptor[];    // 通常 1 个；支持多 PDF
  documents: ChartDocumentOutlineNode[];   // 中栏大纲
  findings: FindingRow[];                  // 右栏；三类混合，带 qc_type
  unknown_documents: UnknownDocRef[];      // 中栏底部"未识别文书"
  summary: ReviewSummary;                  // 顶部标签页计数
  viewer_token?: string;                   // 若 PDF 需临时签名 URL
}

// -------- 左栏 --------
export interface SourceFileDescriptor {
  source_file_id: string;
  storage_file_id: string;                 // = files.file_id
  original_filename: string;
  page_count: number;
  pdf_url: string;                         // per-run：/api/v1/chart-qc/reviews/{review_run_id}/source-files/{source_file_id}
                                            // 由后端在 detail 聚合阶段生成（见 §3.2.3），前端直接消费，不拼接
  text_layer_available: boolean;
}

// -------- 中栏 --------
export interface ChartDocumentOutlineNode {
  chart_document_id: string;
  source_file_id: string;
  document_type: string;
  document_subtype: string | null;          // 'unknown_report' 要前端高亮
  document_title: string;
  start_page: number;
  end_page: number;
  page_spans: PageSpan[];                   // 跨页切片
  sections: ChartSectionNode[];
  finding_count_by_severity: { critical: number; major: number; minor: number };
  has_unresolved_feedback_for_current_user: boolean;   // 大纲红点：当前登录用户视角
  has_unresolved_feedback_global: boolean;             // P1：本 document 下至少有 1 条 finding 全医生都没覆盖（P0 可恒 false）
}

export interface ChartSectionNode {
  chart_section_id: string;
  section_type: string | null;
  section_name: string | null;
  section_order: number;
  page_spans: PageSpan[];
  text_preview: string;                     // 前 80 字
}

export interface PageSpan {
  page_number: number;
  start_offset: number;
  end_offset: number;
}

// -------- 右栏 --------
export interface FindingRow {
  finding_id: string;
  qc_type: "form_qc" | "content_qc" | "cross_document_qc";
  rule_code: string;
  rule_name: string;
  rule_summary: string;                     // 给医生看的规则说明
  severity: "critical" | "major" | "minor";
  status: "fail" | "pass" | "na" | "blocked";
  verifier_status: "confirmed" | "needs_review" | "suppressed";
  subject: FindingSubject;                  // 见下
  evidence: EvidenceItem[];
  recommended_action: string | null;
  confidence: number | null;
  created_at: string;
  feedback?: FindingFeedbackLatest;         // 医生反馈，最近一条
}

export type FindingSubject =
  | { type: "document"; chart_document_id: string; document_title: string }
  | { type: "section";  chart_document_id: string; chart_section_id: string;
                        section_type: string | null; document_title: string }
  | { type: "bundle";   bundle_name: string;
                        targets: { chart_document_id: string; document_title: string;
                                   role: "primary" | "related" | "contradicting" | "context" }[] }
  | { type: "case";     case_id: string };

export interface EvidenceItem {
  evidence_id: string;
  evidence_origin: "legacy" | "qc";         // W1 → 'legacy'（id 空间 = evidence_links.evidence_id）
                                            // W3 → 'qc'（id 空间 = qc_evidence.id）
                                            // 前端把 evidence_id 带回 anchor-miss 端点时必须一起回传 origin
  source_file_id: string | null;            // 多 PDF 反查失败时可为 null（见 §3.1.1c）
  page_number: number;                      // NOT NULL（C5）
  start_offset: number | null;              // per-page，相对 pdf_page.raw_text
  end_offset: number | null;
  bbox: { x1: number; y1: number; x2: number; y2: number } | null;
  quote_text: string;                       // 始终有
  chart_document_id: string | null;
  chart_section_id: string | null;
  evidence_type: "positive" | "negative" | "context";
  // locate_quality 是后端 canonical 字段（由 §4.3 judge_locate_quality 单一入口计算）
  // 前端只**消费不重算**——不允许在组件里按 "if bbox → bbox, elif offset → offset, ..." 重新推断
  // 唯一例外：E2E 测试或开发调试环境可临时用 judge-locate-quality.ts 的等价实现做 fallback
  locate_quality: "bbox" | "offset" | "quote_on_page" | "quote_global" | "degraded";
}

// -------- 反馈 --------
export type FeedbackVerdict =
  | "confirmed"         // 医生确认是真实问题
  | "false_positive"    // 医生认为是误报
  | "needs_edit"        // 医生需要修改报告措辞/严重度
  | "ignored";          // 本次忽略（非正式结论，不回流训练）

export interface FindingFeedbackLatest {
  feedback_id: string;
  verdict: FeedbackVerdict;
  comment: string | null;
  reviewer_user_id: string;
  reviewer_display_name: string;
  created_at: string;
  supersedes_feedback_id: string | null;
}

export interface FindingFeedbackDraft {
  finding_id: string;
  verdict: FeedbackVerdict;
  comment: string;
  suggested_severity?: "critical" | "major" | "minor";
  suggested_rule_adjustment?: string;       // 自由文本，后台不强 schema
}

// -------- 摘要 --------
export interface ReviewSummary {
  formal: { total_pairs: number; fail: number; pass: number; na: number;
            blocked: number; coverage_gap_rate: number; fail_rate: number };
  content: { total_pairs: number; confirmed: number; needs_review: number;
             suppressed: number; pass: number; finding_rate: number };
  cross: { total_pairs: number; confirmed: number; needs_review: number;
           suppressed: number; pass: number; finding_rate: number;
           missing_required_docs: { bundle_name: string; missing: string[] }[] };
  audit: {                                    // 对应顶部 audit tab 的 badge 计数
    total_suppressed: number;                 // 跨三类聚合：verifier_status='suppressed'
    by_qc_type: {
      formal: number;
      content: number;
      cross: number;
    };
  };
  unknown_documents_count: number;
  feedback_progress: {
    for_current_user: { reviewed: number; total: number };   // 默认口径；进度条用这个
    global: { any_reviewer_reviewed: number; total: number } | null;  // P1；P0 可为 null
  };
}

// -------- 未识别文书 --------
export interface UnknownDocRef {
  chart_document_id: string;
  document_title: string | null;
  start_page: number;
  end_page: number;
  reason: string;                           // 'title_conflict(pathology,imaging)' 等
  suggested_subtypes: string[];
}
```

### 2.1 前端状态管理

使用 Zustand 或 React Context（项目已有 Zustand，沿用）：

```typescript
// 当前锚点：显式可空。"无可用锚点" 用 null 表达，不发明 page=0 / sfId='' 这种哨兵
export interface CurrentAnchor {
  source_file_id: string;        // 非空才代表 PDF viewer 可渲染
  page_number: number;           // >= 1 才代表可跳页
  chart_document_id: string | null;
  chart_section_id: string | null;
  highlight_mode: "bbox" | "offset" | "quote_on_page" | "quote_global" | "none";
}

interface ReviewStore {
  detail: ChartQcReviewDetail | null;
  selectedFindingId: string | null;
  selectedDocumentId: string | null;
  selectedSectionId: string | null;          // 随 selectFinding 写；URL 同步 ?section=
  currentAnchor: CurrentAnchor | null;       // null ⇒ 左栏显示 "无可用锚点" 占位，不自动跳 PDF
  feedbackDrafts: Record<string, FindingFeedbackDraft>;   // finding_id → draft

  selectFinding(id: string): void;           // 级联更新三栏
  selectSection(sectionId: string): void;
  setPage(n: number): void;                  // n >= 1；n < 1 视作参数非法直接忽略
  saveDraft(draft: FindingFeedbackDraft): void;
  submitFeedback(findingId: string): Promise<void>;
}
```

**URL 同步**（与 §1.2 路由契约保持一致）：
- 完整形态：`?finding=<id>&source_file=<sf_id>&page=<n>&document=<cd_id>&section=<cs_id>&tab=<bucket>`
- `currentAnchor !== null` 时：`source_file` 与 `page` **必须成对**写入 URL；缺其一另一也不写。
- `currentAnchor === null` 时：**既不写 `page` 也不写 `source_file`**；`?finding=<id>` 仍保留便于刷新后恢复选中。
- 参数缺省规则：任何字段空值都从 URL 中省略，不写 `&source_file=`。
- `?page` 永远是**对应 `source_file` 的局部页码**，不存在无 `source_file` 的独立 `page`。

**rehydrate**：刷新时按 URL query 还原 `selectedFindingId / selectedDocumentId / selectedSectionId / currentAnchor`（其中 `currentAnchor` 由 `source_file + page + section + document` 联合构造）。解析优先级：`finding > (source_file, page) > document > section > tab`；任一解不开时降级到下一层。`selectedFindingId` 存在但 detail 中找不到 → 回退到 `pickDefaultFinding(detail.findings)`。

`selectFinding` 的级联逻辑（关键）：**不能假设每条 finding 都有 evidence**。formal QC 的 `status='pass' / 'na' / 'blocked'` 行受 `evidence_policy='preferred'|'optional'` 允许没有 evidence；content QC 的 `verifier_status='suppressed'` 行也可能 evidence 残缺。必须走显式三级降级：

```typescript
function selectFinding(fid: string) {
  const finding = detail.findings.find(f => f.finding_id === fid);
  if (!finding) return;

  // 降级链：evidence → section → document/bundle；返回显式可空 anchor，不发明哨兵值
  const anchor: CurrentAnchor | null = resolveAnchor(finding);
  setState({
    selectedFindingId:   fid,
    selectedDocumentId:  anchor?.chart_document_id ?? null,
    selectedSectionId:   anchor?.chart_section_id ?? null,
    currentAnchor:       anchor,        // null ⇒ 左栏 "无可用锚点" 占位，不跳 PDF
  });
}

// 返回 CurrentAnchor | null；null = "所有降级层都无法定位" 的诚实表达
// **关键**：任一层失败只 fall through 到下一层，**禁止**evidence 残缺时直接 return null。
function resolveAnchor(finding: FindingRow): CurrentAnchor | null {
  // L_A: 有 evidence —— 用 primary evidence
  if (finding.evidence.length > 0) {
    const primary = pickPrimaryEvidence(finding.evidence);
    // evidence 锚点可用才落 L_A；否则**继续尝试 L_B/L_C**（而不是 return null）
    if (primary.source_file_id && primary.page_number >= 1) {
      return {
        source_file_id:    primary.source_file_id,
        page_number:       primary.page_number,
        chart_document_id: primary.chart_document_id ?? deriveFromSubject(finding.subject),
        chart_section_id:  primary.chart_section_id,
        highlight_mode:    resolveHighlightMode(primary),   // bbox/offset/quote_on_page/quote_global
      };
    }
    // evidence 自己没 source_file_id（多 PDF 反查失败等）→ 不返回 null，跌落到 L_B/L_C
  }

  // L_B: subject 是 section —— 跳 section.page_spans[0].page_number
  //      （subject='document/bundle/case' 则跳过本层）
  if (finding.subject.type === 'section') {
    const sec = lookupSection(finding.subject.chart_section_id);
    const sfId = lookupDocSourceFile(finding.subject.chart_document_id);
    const page = sec?.page_spans[0]?.page_number;
    if (sfId && page && page >= 1) {
      return {
        source_file_id:    sfId,
        page_number:       page,
        chart_document_id: finding.subject.chart_document_id,
        chart_section_id:  finding.subject.chart_section_id,
        highlight_mode:    'none',   // 只跳，不高亮
      };
    }
    // L_B 不可用 → 继续尝试 L_C（用 subject.chart_document_id 做文档级 fallback）
  }

  // L_C: 用 subject 里能拿到的文档 id 做文档级 fallback
  //      覆盖：subject='document'、subject='bundle'（按 role 排序）、以及 L_A/L_B 跌落下来但 subject 还有 document 线索的情况
  const docIdFromSubject = extractDocumentIdFromSubject(finding.subject);
  if (docIdFromSubject) {
    const doc = lookupDocument(docIdFromSubject);
    if (doc) {
      // source_file 只在单 PDF case 允许兜底；多 PDF 反查失败直接跌到 null（§3.1.1c）
      const sfId = doc.source_file_id
                ?? (detail.source_files.length === 1 ? detail.source_files[0].source_file_id : null);
      if (sfId) {
        return {
          source_file_id:    sfId,
          page_number:       doc.start_page ?? 1,
          chart_document_id: doc.chart_document_id,
          chart_section_id:  null,
          highlight_mode:    'none',
        };
      }
    }
  }

  // 所有层都失败 → 诚实返回 null（L5c anchorless）
  return null;
}

// 从 subject 抽最合理的 chart_document_id（section > document > bundle.primary > null）
function extractDocumentIdFromSubject(subject: FindingSubject): string | null {
  switch (subject.type) {
    case 'section':  return subject.chart_document_id;          // L_B 跌落时仍可用 document 层 fallback
    case 'document': return subject.chart_document_id;
    case 'bundle':   return pickBundlePrimary(subject.targets); // 按 role 优先级，非数组顺序
    case 'case':     return null;                               // case-level 无 document
  }
}

// Bundle 角色优先级：primary > related > contradicting > context
function pickBundlePrimary(targets: BundleTarget[]): string | null {
  const order = ['primary', 'related', 'contradicting', 'context'] as const;
  for (const role of order) {
    const hit = targets.find(t => t.role === role);
    if (hit) return hit.chart_document_id;
  }
  return null;
}
```

**左栏对 `currentAnchor === null` 的渲染 —— 单一行为（强制卸载旧 PDF）**：
- `<PdfViewer>` 不接收 `source_file_id` / `page`；**强制卸载**上一条 finding 的 `<Document>` 实例。
- 左栏显示灰色占位面板："该 finding 无法定位到具体 PDF 页"；占位面板提供 "手动打开 PDF"（列表）入口，医生可自行选文件——**但这时医生看到的是主动打开的文件，不是被自动当作当前 finding 证据的文件**。
- **禁止**"保留上一条 finding 的 PDF 作为 fallback 显示" 的任何实现变体——在医疗场景下会被医生误认为当前 finding 的原文，风险太高。
- 右栏显示"反馈定位失败"按钮；L5c 自动触发 anchor-miss 上报（见 §5.4.0 幂等）；按钮 payload 根据 L_A/L_B/L_C 路径携带不同 subject_mode（见 §5.4.2）。

**P0 默认选中策略**（避免打开就落在"suppressed / audit / pass / 无法定位" 的 finding 上）：

```typescript
// 初始载入时的 default findingId
const ACTIONABLE_VERIFIER = new Set(['confirmed', 'needs_review'] as const);
const NON_ACTIONABLE_STATUS = new Set(['pass', 'blocked'] as const);   // blocked 是覆盖缺口，不是待复核项

function isActionable(f: FindingRow): boolean {
  return ACTIONABLE_VERIFIER.has(f.verifier_status as any)
      && !NON_ACTIONABLE_STATUS.has(f.status as any);
}

function pickDefaultFinding(findings: FindingRow[]): string | null {
  // 主候选：actionable + 可定位
  const primary = findings.filter(f =>
    isActionable(f) && f.evidence.some(e => e.locate_quality !== 'degraded')
  );
  if (primary.length) return primary.sort(bySeverityDesc)[0].finding_id;

  // 次候选：actionable 但定位可能降级到 L_B/L_C
  const secondary = findings.filter(isActionable);
  if (secondary.length) return secondary.sort(bySeverityDesc)[0].finding_id;

  // 末位兜底：全空；UI 弹"本次 QC 没有待复核项"横幅
  return findings[0]?.finding_id ?? null;
}
```

**三级过滤（用同一个 `isActionable` 谓词，避免代码与规则说明分叉）**：
1. 主候选 = `isActionable(f)` ∧ 有可定位 evidence；
2. 次候选 = `isActionable(f)`；
3. 末位 = 任意 finding。

**`isActionable` 的显式排除**（同时作用于 primary 和 secondary，**不再分开写**）：
- `verifier_status='suppressed'`（audit tab 专属，不默认进入主视图）；
- `status='pass'`（formal QC 的 pass 行不是复核重点）；
- `status='blocked'`（覆盖缺口行，不该是首屏焦点）；
- `status='na'` 仅当 `verifier_status='suppressed'` 时已被第一条排除；`status='na' + verifier_status='confirmed'` 视为合法待展示但非首选（通常不进主候选，由 secondary 兜）。

---

## 3. 后端 API

新增路由前缀：`/api/v1/chart-qc/`。所有端点走 `review_access_policy.check_review_read_access`；失败返回 404（复用现有行为）。

### 3.1 `GET /api/v1/chart-qc/reviews/{review_run_id}` —— 详情聚合

返回 `ChartQcReviewDetail`（§2 顶层）。

**关键事实**：legacy `aggregated_findings_json + findings/evidence_links` 只承载 finding / evidence；**完全不包含** `source_files / documents / sections / page_spans / unknown_documents`。所以 W1 读路径**必须 hybrid**，不能描述成"继续读 legacy"。

#### 3.1.1 Phase W1：Hybrid Read（P0 采用）

**关键前提（不可破）**：W1 **只支持"已完成新投影"的 run**。legacy `findings` 表的列只有 `finding_type / risk_level / trigger_conditions_json / reasoning_path / recommendation / confidence_score / blocked` 等；**完全不承载** `qc_type / status / verifier_status / rule_code / rule_summary / severity(分级)` 这些新 UI 必需字段。只有 compiler 投影时写入的 `derived_views_json.chart_qc_review` 才能补齐。

##### 3.1.1.0 "已投影 run" 的判定与未投影的处置

```python
def is_projected(review_run_id) -> bool:
    # 唯一权威判定：compiler 投影产生的 manifest 存在，且 derived_views_json 有新侧车
    manifest = fetch_one("SELECT 1 FROM qc_projection_manifest WHERE review_run_id=%s", (review_run_id,))
    views = fetch_one("SELECT derived_views_json->'chart_qc_review' AS v FROM review_runs WHERE run_id=%s", (review_run_id,))
    return bool(manifest) and bool(views and views['v'])
```

| 入口 | 已投影 run | 未投影历史 run（legacy-only）|
|---|---|---|
| `GET /api/v1/chart-qc/reviews/{id}` | 返回完整 `ChartQcReviewDetail` | **返回 409 Conflict**，body 带能力位，见下 |
| 老 `GET /api/v1/reviews/{id}`（旧详情页）| 照常工作 | 照常工作（老链路不变）|

**严禁**在 `chart_qc_review_service` 里为未投影 run 伪造字段（例如把 `finding_type` 硬当 `rule_code`、默认 `qc_type='form_qc'`、默认 `verifier_status='confirmed'`）——这会把指标口径污染成不可信状态。宁可拒绝访问，也不伪装。

##### 3.1.1.1 409 响应 —— 带能力位，避免诱导不可用动作

409 响应由后端判断当前能力并下发，前端不自行推断：

```json
// 情况 A：P0 阶段 OR backfill 能力未上线
HTTP/1.1 409 Conflict
{
  "error": "needs_backfill",
  "reason": "review run 未经过新 QC projection",
  "backfill_available": false,
  "backfill_endpoint": null,
  "legacy_detail_url": "/reviews/{review_run_id}"    // 指向现有旧详情页
}

// 情况 B：P1 且该 run 有 qc_run overlay（可 backfill）
HTTP/1.1 409 Conflict
{
  "error": "needs_backfill",
  "reason": "review run 未经过新 QC projection，但 qc_run overlay 存在，可回填",
  "backfill_available": true,
  "backfill_endpoint": "/api/v1/chart-qc/reviews/{review_run_id}/backfill",
  "legacy_detail_url": "/reviews/{review_run_id}"
}

// 情况 C：P1 且连 qc_run overlay 都没有（纯老链路 run）
HTTP/1.1 409 Conflict
{
  "error": "needs_backfill",
  "reason": "该 run 使用旧链路产出，没有 qc_run overlay，无法 backfill",
  "backfill_available": false,
  "backfill_endpoint": null,
  "legacy_detail_url": "/reviews/{review_run_id}"
}
```

**前端行为**：
- `backfill_available === false` → **不渲染**"立即回填"按钮；只显示说明文字 + "在旧详情页查看"链接（链到 `legacy_detail_url`）。
- `backfill_available === true` → 渲染"立即回填"按钮，点击调 `backfill_endpoint`。
- 文本始终附一个"在旧详情页查看"链接，无论 backfill 是否可用。

##### 3.1.1.2 Backfill 端点（仅 P1；P0 不存在）

```
POST /api/v1/chart-qc/reviews/{review_run_id}/backfill
→ 202 Accepted  { "job_id": "..." }     # 异步：重跑 compiler.project_to_review_runs(existing qc_run)
→ 400           { "error": "no_qc_run_for_this_review_run" }
→ 501           { "error": "backfill_not_enabled" }     # P0 阶段 backfill 未启用；前端不应走到这里
```

**P0 阶段**：`backfill_available` 永远为 `false`，前端压根不会拿到 `backfill_endpoint`，也就不会调 backfill 端点。这样 P0 用户看不到诱导性按钮；P1 启用后按能力位自然切换。

##### 3.1.1.3 Hybrid 拼装规则

服务 `chart_qc_review_service.get_review_detail(review_run_id)` 分两路拼装（已投影 run）：

| `ChartQcReviewDetail` 字段 | W1 来源 |
|---|---|
| `findings[].{rule_code, rule_name, rule_summary, qc_type, severity, status, verifier_status, confidence, finding_title, finding_detail, recommended_action, created_at}` | **权威来源 = `derived_views_json.chart_qc_review.findings_index[finding_id]` sidecar map**（见 §3.1.1e）。legacy `findings / aggregated_findings_json` 只承载 `finding_type / risk_level / reasoning_path / recommendation / confidence_score / blocked`，**不**承载 `qc_type / status / verifier_status / rule_code / rule_summary`；试图从 legacy 推断这些字段是不可行的 |
| `findings[].evidence[].{page_number, quote_text, ...}` | legacy `evidence_links.page_no` / `.quote_text`；缺的资产锚点（`source_file_id` / `chart_document_id` / `chart_section_id`）按 §3.1.1a 旁路 map 取 |
| `findings[].subject`（document/section/bundle/case 的**完整 payload**）| **权威来源 = `derived_views_json.chart_qc_review.findings_subject[finding_id]` sidecar map**（见 §3.1.1d）。legacy `evidence_links` 无法表达 `bundle.targets[].role / bundle_name / case_id` 这些 richer 字段，**禁止**从 evidence_anchors 反推 subject |
| **`source_files[]`** | 新资产层 `source_file` 表（或 JSON store `chart_assets/<storage_file_id>/source_file.json`）|
| **`documents[]`** + `sections` + `page_spans` | 新资产层 `chart_document` + `chart_section`（或 JSON store `documents/*.json` + `sections/*.json`）|
| **`unknown_documents`** | `chart_document WHERE document_subtype='unknown_report'` + `document_subtype_audit.suppressed_reason` |
| `feedback`（医生反馈）| 新表 `qc_finding_feedback` |
| `summary.formal/content/cross` | 优先读 `review_runs.derived_views_json.chart_qc_review.summary`（见 §3.7 兼容约定）；缺失则现场聚合 |

> **依赖**：W1 要能跑起来，**必须**先让 parser 把当前 review 的 PDF 走新 `chart_*` 资产层落盘（即使只 JSON store 过渡版）。`formal-vs-content-qc-execution §6.5` Phase W1 的"投影回 review_runs"已是前置，本文档不额外要求，但需在派工顺序上**先跑资产层入库、再开 UI**。

#### 3.1.1a W1 下 legacy evidence → 资产锚点旁路映射（不污染 legacy 枚举）

**关键兼容约束**：legacy `evidence_links.source_kind` 当前只允许 `kb | case`；`review_evidence_preview_service.resolve_review_document_source` 的类型签名 `Literal["kb", "case"]`、现有详情页与审计页的徽标/"打开原文"按钮全部按这个二态枚举写。**W1 绝不能**把第三个枚举值 `'chart_document'` 塞进 legacy 表——那会退化旧详情页、旧证据预览、旧分享安全视图。

W1 投影契约（**修订** `formal-vs-content-qc-execution §6.5.1` 的相关映射行）：

| 旧真相源字段 | 投影规则 |
|---|---|
| `evidence_links.source_kind` | **保持 `'case'`**（与现有 kb/case 枚举完全兼容）|
| `evidence_links.source_id`   | **保持 `files.file_id`**（现有 preview service 消费的值）|
| `evidence_links.page_no`     | 直接从 `qc_evidence.page_number` 拷贝 |
| `evidence_links.quote_text`  | 直接从 `qc_evidence.quote_text` 拷贝 |
| `evidence_links.doc_title`   | 从 `chart_document.document_title` 拷贝 |

资产锚点（`source_file_id / chart_document_id / chart_section_id`）**不进 legacy 列**，以**旁路 map** 形式下发到新 UI：

```json
// review_runs.derived_views_json.chart_qc_review.evidence_anchors
{
  "<evidence_links.evidence_id>": {
    "source_file_id": "sf-uuid",
    "chart_document_id": "cd-uuid",
    "chart_section_id": "cs-uuid-or-null",
    "page_number": 45,
    "start_offset": null,
    "end_offset": null,
    "locate_quality": "quote_on_page"
  },
  ...
}
```

- 该 map 在 compiler 投影时同批写入（见 `formal-vs-content-qc-execution §6.5.2b` manifest 流程）。
- W1 `chart_qc_review_service.get_review_detail` 组装时：逐条 legacy evidence 先拿 `evidence_id`，再从 `evidence_anchors[evidence_id]` 补齐资产锚点；map 里没有的按 §3.1.1b 反查兜底。
- 旧详情页/旧预览/旧分享安全**完全不读**这个 map；旧枚举 `kb|case` 语义零变化。

#### 3.1.1a' 兜底反查（当 evidence_anchors map 缺条目时）

偶发情况：历史 run 没经过新投影、或投影时 chart_* 资产层还没入库。按以下路径兜底：

| 目标字段 | 反查路径 |
|---|---|
| `chart_document_id` | `SELECT cd.id FROM chart_document cd JOIN source_file sf ON cd.source_file_id=sf.id WHERE sf.storage_file_id=$evidence_links.source_id AND $page_no BETWEEN cd.start_page AND cd.end_page LIMIT 1` |
| `source_file_id`    | `SELECT id FROM source_file WHERE storage_file_id=$evidence_links.source_id LIMIT 1`（`source_id` 已经是 `files.file_id`，一次命中）|
| `chart_section_id`  | `SELECT cs.id FROM chart_section cs WHERE cs.chart_document_id=$cd AND cs.page_spans @> '[{"page_number": $pn}]'::jsonb ORDER BY ... LIMIT 1` |
| `locate_quality`    | **不在此处判定**。反查完所有其他字段后，把 evidence 结构体（含补齐或为 null 的 `source_file_id`）传给 §4.3 `judge_locate_quality(ev)` 函数，由其统一计算。禁止在兜底反查路径里复制一份简化规则，否则会与 canonical 函数漂移 |

**单次反查成本**：`source_file_id` 是 `storage_file_id` unique index 直查，1 IO；`chart_document_id` 是 source_file 内按 page 范围查，带 `(source_file_id, document_type)` 索引加 page 过滤；`chart_section_id` 走 JSONB `@>`。W1 一个 run 通常 <200 条 evidence，批量预加载即可。

#### 3.1.1b 反查失败的统一处理

- `chart_document_id` 反查失败 → `EvidenceItem.locate_quality='degraded'`，前端走 L5。
- `source_file_id` 反查失败 → 见 §3.1.1c 严格规则（**不**无脑兜底到首份 PDF）。
- 统计 W1 期间反查失败率（`chart_qc_review_service` 上打点），超过 5% 意味着投影或资产入库没对齐，应中止发布。

#### 3.1.1c 多 PDF 场景下的安全兜底（严格）

"回退到 `detail.source_files[0]`" 在多 PDF case 上是**危险**兜底——医生会看到看似成功的跳转，实际跳错 PDF 却意识不到。修订为：

| `detail.source_files.length` | `source_file_id` 反查失败时 |
|---|---|
| `== 1` | 可兜底到唯一的 `source_files[0].source_file_id`（不会跳错，只会跳到"对的文件但不一定对的页"）|
| `> 1`  | **禁止**兜底。`source_file_id = null`，`locate_quality = 'degraded'`，前端必须 L5 降级，并自动写一条 anchor-miss（见 §5.4）。**不自动跳 PDF**；右栏明示"无法确定 PDF 来源，请人工指定" + 按钮触发人工选 PDF（P1 再做 UI，P0 只显示提示）|

**单 PDF case 不写 anchor-miss**；多 PDF 的兜底场景一律写 anchor-miss，便于后续补映射表。

#### 3.1.1d FindingSubject sidecar map（bundle/case 权威来源）

Legacy `findings` / `evidence_links` 表**没有**承载以下 richer 字段：

- `bundle_name`（例 `transfusion_chain`）
- `bundle.targets[].role`（`primary | related | contradicting | context`）
- `case_id`（case-level finding 的主体标识）

试图从 `evidence_anchors` 或 legacy `evidence_links` 反推这些字段是**无解**的——它们在 legacy schema 里根本不存在。因此 W1 **必须**走独立的 sidecar map，由 compiler 投影时权威写入：

```json
// review_runs.derived_views_json.chart_qc_review.findings_subject
{
  "<finding_id>": {
    "type": "document",
    "chart_document_id": "cd-uuid",
    "document_title": "入院记录"
  },
  "<finding_id>": {
    "type": "section",
    "chart_document_id": "cd-uuid",
    "chart_section_id": "cs-uuid",
    "section_type": "chief_complaint",
    "document_title": "入院记录"
  },
  "<finding_id>": {
    "type": "bundle",
    "bundle_name": "transfusion_chain",
    "targets": [
      {"chart_document_id": "cd-1", "document_title": "输血医嘱", "role": "primary"},
      {"chart_document_id": "cd-2", "document_title": "输血同意书", "role": "related"},
      {"chart_document_id": "cd-3", "document_title": "配血记录",   "role": "related"},
      {"chart_document_id": "cd-4", "document_title": "输血记录",   "role": "contradicting"}
    ]
  },
  "<finding_id>": {
    "type": "case",
    "case_id": "CASE-2026-00123"
  }
}
```

**写入时机**：compiler 投影（`qc_report/projection.py`）在批量写 legacy `findings / evidence_links` 的同一事务中，按 `qc_finding.subject_type + subject_ref` + JOIN `qc_finding_targets` 构建 map，塞入 `derived_views_json.chart_qc_review.findings_subject`。

**读取时机**：`chart_qc_review_service.get_review_detail`（仅在 `is_projected=true` 时走本节，未投影 run 在 §3.1.1.0 阶段已被拒绝）

```python
sub_map = derived_views_json['chart_qc_review']['findings_subject']
case_id = review_run['case_id']        # 来自 review_runs.case_id；也会填入 ChartQcReviewDetail.case_id
for f in legacy_findings:
    f.subject = sub_map.get(f.finding_id) or fallback_subject(f, case_id=case_id)

def fallback_subject(f, *, case_id: str):
    # 极少数边界情况：sidecar 被部分覆写导致个别 finding 缺条目
    # evidence_anchors 里有 chart_document_id 时退到 document；否则退到 case
    derived_cd_id = lookup_chart_document_from_anchors(f.finding_id)
    if derived_cd_id:
        return {"type": "document", "chart_document_id": derived_cd_id}
    return {"type": "case", "case_id": case_id}   # case_id 由本函数显式参数传入，
                                                  # 对应 ChartQcReviewDetail.case_id 字段（见 §2.1）
```

- `case_id` **不**从隐式 `detail` 全局变量读；显式参数传入，与顶层契约 `ChartQcReviewDetail.case_id` 一致。
- **禁止**伪造 bundle：sidecar 缺条目时只能 fallback 到 `document` 或 `case`。

**硬规则**：
- W1 下 **bundle / case subject 永远只从 sidecar map 取**。没有就是没有，不编造。
- 没有 sidecar 的 finding，`subject.type` **只能**是 `'document'` 或 `'case'`；**禁止**构造假的 bundle。
- W3 切读后，`findings_subject` sidecar 不再需要（`qc_finding.subject_ref + qc_finding_targets` 直查就有）；但保留 map 作为兼容快照，不立即清理。

#### 3.1.1e FindingRow rich 字段 sidecar map（W1 canonical source）

legacy `findings / aggregated_findings_json / evidence_links` 的字段空间**不承载** `qc_type / status / verifier_status / rule_code / rule_name / rule_summary`。W1 三栏 UI 要的 `FindingRow` 必须从独立 sidecar 读；伪装成 legacy 投影是不可行的。

```json
// review_runs.derived_views_json.chart_qc_review.findings_index
{
  "<finding_id>": {
    "qc_type": "form_qc",                  // form_qc | content_qc | cross_document_qc
    "rule_code": "ER-34",
    "rule_name": "病理诊断报告单完整性",
    "rule_summary": "病理报告需包含 标本名称 / 镜下所见 / 病理诊断 / 病理号 / 病理医师签名",
    "severity": "major",                   // critical | major | minor
    "status": "fail",                      // fail | pass | na | blocked
    "verifier_status": "confirmed",        // confirmed | needs_review | suppressed
    "confidence": 0.92,
    "finding_title": "病理诊断报告单缺少病理号",
    "finding_detail": "...",
    "recommended_action": "补录病理号",
    "created_at": "2026-04-22T10:23:00Z"
  },
  ...
}
```

**写入时机**：compiler 投影（`qc_report/projection.py`）在同一事务中，按 `qc_finding` 各字段直接构造 map 塞入 `derived_views_json.chart_qc_review.findings_index`。

**读取时机**：`chart_qc_review_service.get_review_detail` 在拼 `FindingRow` 时：

```python
index = derived_views_json['chart_qc_review']['findings_index']
for legacy_f in legacy_findings:
    rich = index.get(legacy_f.finding_id)
    if rich is None:
        # 已投影 run 本不该缺条目；若出现视为投影 bug
        raise ProjectionIntegrityError(
            f"findings_index missing for finding {legacy_f.finding_id}")
    row = FindingRow(
        finding_id=legacy_f.finding_id,
        qc_type=rich['qc_type'],
        rule_code=rich['rule_code'],
        ...,
        # 以下仍从 legacy 兼容读取（pure cosmetic）
        confidence=rich['confidence'] or legacy_f.confidence_score,
    )
```

**硬规则**：
- `findings_index` 是 W1 下 `FindingRow` **所有**新 UI 必需字段的**唯一权威来源**。
- Legacy `findings.finding_type` 不再映射到 `rule_code`；legacy `risk_level` 不再映射到 `severity`。两边语义空间不同，不允许隐式转换。
- `findings_index` 缺条目的已投影 run 视为投影 bug，后端抛 500 并打警报；**不回退到伪造字段**（与 §3.1.1.0 拒绝访问一致）。
- W3 切读后 `findings_index` 不再需要（`qc_finding` 直查即有），但保留作为兼容快照。

#### 3.1.2 Phase W3：qc_tables 直读

全部字段直读 `qc_finding / qc_evidence / qc_finding_targets / chart_document / chart_section / source_file / document_subtype_audit / qc_finding_feedback`。

#### 3.1.3 切换

- env `QC_READ_SOURCE=hybrid_w1|qc_tables`（默认 `hybrid_w1`）。
- 接口协议跨两种模式恒定；前端无感。
- Phase W2 双读校验阶段，`get_review_detail` 先走 hybrid_w1 返回给前端，同时后台异步按 qc_tables 组装一份并 diff 打点——只上报不影响响应。

### 3.2 PDF 接口契约 —— per-run 作用域，对齐 `resolve_review_document_source`

**现状**：仓库的 PDF 预览走 `review_evidence_preview_service.resolve_review_document_source(run_id, source_kind ∈ {kb, case}, source_id, user_id, role, department, ...)`。单独一个 `source_file_id` **不足以**表达"该 review_run 是否允许看这个文件"——若同一 PDF 被多个 run 复用，权限/审计都会含糊。

**契约修订**：所有 PDF 相关端点都挂在 `review_run_id` 下，权限通过 `resolve_review_document_source` 复用，不另起 ACL。

#### 3.2.1 `GET /api/v1/chart-qc/reviews/{review_run_id}/source-files/{source_file_id}` —— PDF 二进制

```
GET /reviews/{review_run_id}/source-files/{source_file_id}
→ 后端:
    # 1. 用现有 ACL
    resolved = resolve_review_document_source(
        conn,
        run_id=review_run_id,
        source_kind='case',                   # chart_qc 的 PDF 永远来自 case 附件
        source_id=source_file.storage_file_id, # 向下映射到现有 files.file_id
        user_id=..., role=..., department=...,
    )
    # 2. 拿到 resolved['resolved_path'] → stream PDF
```

- `source_file → files` 通过 `source_file.storage_file_id = files.file_id` 关联（见 `chart-assets-db-model` §2.1 A 表）。
- **没有新增 ACL 规则**；所有权限判断都在 `resolve_review_document_source` 内部完成，与现有详情页/证据预览一致。

#### 3.2.2 `GET /api/v1/chart-qc/reviews/{review_run_id}/source-files/{source_file_id}/pages/{page_number}/text` —— 页文本（降级用）

同样 per-run 作用域，后端链路同 3.2.1；读取 `pdf_page(source_file_id, page_number).raw_text / ocr_text / width / height`。PDF.js text layer 不可用时客户端用这份文本做 quote 定位。

#### 3.2.3 `SourceFileDescriptor.pdf_url` 的生成

`ChartQcReviewDetail.source_files[].pdf_url` 在 detail 聚合时由后端生成：

```python
descriptor.pdf_url = f"/api/v1/chart-qc/reviews/{review_run_id}/source-files/{source_file.id}"
```

**URL 自带 `review_run_id`**，前端不需要知道 ACL 规则；刷新/分享链接时权限语义仍正确。`viewer_token` 字段保留为可选（用于下发 signed URL 绕过 cookie auth 的场景，P1 再考虑）。

### 3.4 `POST /api/v1/chart-qc/reviews/{review_run_id}/resolve-anchor` —— 服务端定位兜底

当客户端 5 级降级（§5）仍无法定位时，调这个端点，服务端用 chart repository 做更强的文本搜索。

**per-run + origin-aware**（与 anchor-miss 端点一致；裸 `evidence_id` 在 W1/W3 双 ID 空间下不可解）：

```json
POST /api/v1/chart-qc/reviews/{review_run_id}/resolve-anchor
{
  "evidence_origin": "legacy",            // legacy | qc
  "evidence_id": "ev-abc-123"             // 对应 origin 的 id
}

→ 200 { "source_file_id": "sf-uuid",
        "page_number": 46,
        "start_offset": 120,
        "end_offset": 180,
        "chart_document_id": "cd-uuid",
        "chart_section_id": "cs-uuid-or-null",
        "locate_quality": "quote_on_page" }
→ 200 null                                // 仍无法定位
→ 404                                    // ACL 或 evidence 不存在
→ 501 { "detail": "not_implemented_in_p0" }  // P0 阶段
```

- 端点 URL 自带 `review_run_id`，走 `resolve_review_document_source` 现有 ACL 适配层（同 §3.2）。
- 后端按 `evidence_origin` 分路读：`legacy` → `evidence_links` JOIN `derived_views_json.chart_qc_review.evidence_anchors`；`qc` → `qc_evidence` 直读。
- **P0 返回 501**，前端仅在 L5 按钮附近显示"服务端定位功能尚未上线"即可；P1 正式实现。

### 3.5 `POST /api/v1/chart-qc/findings/{finding_id}/feedback` —— 提交反馈

**请求**：

```json
{
  "verdict": "confirmed",
  "comment": "规则说对了，病理报告确实缺病理号",
  "suggested_severity": null,
  "suggested_rule_adjustment": null
}
```

**响应**：新建的 `FindingFeedbackLatest` 对象。

**语义**：
- 同一医生 + 同一 finding 可多次提交。后一次自动把前一次标为 `superseded`；`supersedes_feedback_id` 链起来。
- `finding.feedback` 在 detail 中返回当前用户的最新一条。
- 写入 `qc_finding_feedback` 表（见 §6）。

### 3.6 `GET /api/v1/chart-qc/findings/{finding_id}/feedback` —— 反馈历史

返回该 finding 的全部反馈（含不同医生、历史版本），按 `created_at` 降序。用于"反馈历史"抽屉。

### 3.7 导出兼容 —— 现有 `export_report` 的语义不能破

**现状**：`backend/app/services/report_service.py::export_report(conn, run_id, fmt)` 内部调 `get_review_detail(run_id)`，再把 `detail["aggregated_findings_json"]` 和 `detail["findings"]` 当成 **legacy flat findings 列表** 消费；`export_doctor_markdown` / shared-safe 模式都按这个语义渲染。

**如果三栏 payload（`summary.formal/content/cross` + `views.*`）直接覆写 `aggregated_findings_json`，现有导出会渲染错误甚至退化。**

#### 3.7.1 字段分层兼容约定

`review_runs` 两个 JSON 字段分工明确：

| 字段 | P0 W1 承载 | 消费方 |
|---|---|---|
| `aggregated_findings_json` | **保持 legacy 语义**：flat findings 列表（post-dedup + cap）| 现有 `get_review_detail` / `export_report` / `export_doctor_markdown` / shared-safe |
| `derived_views_json.chart_qc_review` | **新三栏 payload**：`{summary, views, unknown_documents, source_files, documents, sections, ...}` | 新 `/api/v1/chart-qc/reviews/{id}` 端点；新前端 `/chart-qc/reviews/[id]` |

> `formal-vs-content-qc-execution §6.5.1` 里曾写"compiler 产出的 `report_json` → `review_runs.aggregated_findings_json`（整份 JSONB overwrite）"——**本文档修订这一点**：compiler 要同时写两个字段：
> - 扁平兼容版 → `aggregated_findings_json`（仅 fail / needs_review 列表，字段对齐旧 finding shape）
> - 完整三栏版 → `derived_views_json.chart_qc_review`
>
> 投影 manifest（§6.5.2b）记录两份都写了哪些 id，同批幂等。

#### 3.7.2 新 `GET /chart-qc/reviews/{id}/export`（P1 再做）

P0 **不新增导出端点**。医生照常用现有 `/api/v1/reviews/{run_id}/export?fmt=doctor_markdown`，行为与今天完全一致，拿到的是 legacy flat 导出。

P1 启动后：新增 `GET /api/v1/chart-qc/reviews/{review_run_id}/export?fmt=...` 基于 `derived_views_json.chart_qc_review` 渲染带三视图 + 医生反馈的增强版；老端点不动。

#### 3.7.3 Phase 切换与风险

- P0 W1：写两份 JSON；老导出走老字段，新 UI 走新字段；**两条路完全隔离**。
- W3 切读后：老 `aggregated_findings_json` 仍保留（作为兼容快照），但 `get_review_detail` 内部改走 qc_tables；`export_report` 在 W4 前保持现行为。
- W5 老表归档时：确认 `export_report` 已迁完（或弃用）才能删老字段。

---

## 4. `qc_evidence` 如何支持定位

### 4.1 字段优先级（从强到弱）

| 层 | 字段 | 精度 | 后端保障 |
|---|---|---|---|
| L1 bbox | `bbox: {x1,y1,x2,y2}` | 像素级矩形 | P2 填（依赖 ocr_span）|
| L2 page + offset | `page_number` + `start_offset/end_offset` | 字符级，相对 `pdf_page.raw_text` | P0/P1 保证；verifier 填 |
| L3 page + quote | `page_number` + `quote_text` | 页内文本搜索 | P0 必保；quote 来自 LLM/checker，verifier exact match 验证过 |
| L4 quote only | `quote_text` | 全文搜索 | 极少见；通常 L2 失败时用 |
| L5 document only | `chart_document_id` | 文档级跳转 | 永远兜底 |

### 4.2 DB 约束回顾

- `page_number NOT NULL`（C5）→ L1-L3 永远可用。
- `(source_file_id, page_number)` 复合 FK 到 `pdf_page` → 跳页不会 404。
- `quote_text` 非空 NOT NULL → L3/L4 永远有内容可搜。
- `chart_document_id` 可空但 `subject_type IN (document, section)` 时必填 → L5 对单文书 finding 永远可用。

### 4.3 服务端响应带 `locate_quality` 提示

`EvidenceItem.locate_quality` 由后端组装时判定：

```python
# locate_quality 由后端 canonical 计算；前端只消费不重算（见 §2 EvidenceItem）
def judge_locate_quality(ev) -> Literal['bbox','offset','quote_on_page','quote_global','degraded']:
    # source_file_id 缺失 → 一律 'degraded'
    # 理由：quote_global 的 UX 语义是"单 PDF 内跨页搜首次命中"（见 §5.2 L4），
    #   必须先知道是哪个 PDF；没有 source_file_id 时连 L4 都走不了，只能 L5 占位。
    if not ev.source_file_id:
        return "degraded"
    if ev.bbox:                             return "bbox"
    if ev.start_offset is not None:         return "offset"
    if ev.page_number and ev.quote_text:    return "quote_on_page"
    if ev.quote_text:                       return "quote_global"   # source_file_id 已确认非空，L4 可跨页搜
    return "degraded"
```

**判定优先级说明（单一真相源口径）**：
- `source_file_id` 缺失 **压倒一切** → `'degraded'`（L5）。
- `source_file_id` 非空后，依次按 `bbox > offset > (page+quote) > quote` 的强度降级。
- `bbox` / `offset` 存在但 `page_number` 缺失的情况被数据层约束 C5 排除（`page_number NOT NULL`），不必在此处特判。
- 该函数是 locate_quality 的**唯一**计算入口；§3.1.1a' 兜底反查表、§3.1.1c 多 PDF 安全兜底、§8.3 验收的口径都必须与之严格一致。

前端根据 `locate_quality` 决定降级渲染策略（§5）。

---

## 5. 高亮降级方案（5 级）

### 5.1 pickPrimaryEvidence

一条 finding 有多条 evidence 时，按优先级挑一条"主 evidence"驱动三栏联动：

```
primary = argmax(evidence, key=(
    locate_quality_rank,           # bbox > offset > quote_on_page > quote_global > degraded
    -page_number,                  # 前面的页优先
    evidence_type == 'positive',   # positive 优先
))
```

其余 evidence 在右栏卡片内以列表形式展示，点击任一条可切 primary。

### 5.2 五级降级渲染

| 级别 | 触发 | PDF 渲染 | 中栏渲染 | UI 提示 |
|---|---|---|---|---|
| **L1 bbox** | `bbox` 非空 | PDF.js annotation layer 画矩形 + 黄色半透明填充 | 在 chart_section 文本中用 quote 做文本高亮 | 无特殊提示 |
| **L2 offset** | `bbox` 缺 + `start_offset/end_offset` 非空 | PDF.js text layer 把 page 文本 offset 映射到 DOM span，给 `<span class="qc-highlight">` | 按 quote 定位到 section 内 offset 高亮 | 徽标"文本定位" |
| **L3 quote_on_page** | `bbox` / `offset` 都缺 + `quote_text` + `page_number` | 客户端用 `document.querySelector('.textLayer')` 拿页文本做 exact match；找到则 DOM span 高亮；找不到则只跳页不高亮 | 同上 | 徽标"按文本匹配" |
| **L4 quote_global** | 只有 `quote_text`（`page_number` 对不上）| 从 page 1 扫到 page N，找到首个匹配页并跳转；DOM 高亮 | 同上 | 徽标"跨页匹配"，背景微黄 |
| **L5a section-backed degraded** | 以上全失败，但 `chart_section_id` 非空 | 跳到 `chart_document.start_page`；不高亮 | 展开对应 `chart_section` 文本块；quote 做 DOM 内高亮 | 黄底警示："无法在 PDF 精准定位，请在结构化文本中查看" + "反馈定位失败"按钮 |
| **L5b sectionless degraded** | 以上全失败，且 `chart_section_id = null`（bundle/case finding 无 evidence 常见）| 跳到 `chart_document.start_page`（若 `chart_document_id` 可用）；无 document 时**不跳**、左栏占位 | 只展开 `chart_document` 摘要 + 首个 section 预览（前 80 字）；**不承诺** quote 内高亮 | 橙底警示："该 finding 无精确文本锚点，请在文书列表中检索" + "反馈定位失败"按钮 |
| **L5c anchorless**（新）| `currentAnchor === null`（见 §1.2 resolveAnchor）| **强制卸载**旧 `<Document>`，显示灰色占位面板；**不**保留上一条 finding 的 PDF（见 §1.2 左栏 null 行为）| 右栏卡片直接弹 `quote_text`；中栏不展开 | 红底警示："该 finding 无法定位，仅显示 quote；请人工指定 PDF/文书"，自动触发 anchor-miss 记录（miss_kind ∈ {multi_pdf_ambiguous, case_level_no_anchor, bundle_level_no_anchor}，客户端 session 幂等）|

### 5.3 PDF.js text layer 映射实现要点

- 用 `pdf.js` 官方 text layer，每个 `<span>` 自带 `data-char-index`（PDF.js 5.0+）或可由自定义 renderer 注入。
- 把 `start_offset/end_offset` 映射到跨多个 `<span>` 的 `Range`，用 `CSS.highlights` API（Chrome 105+、Safari 17.2+）一次性打高亮；不支持的浏览器回退到 DOM `<mark>` 包裹。
- Range 跨多行不拆：浏览器自动画出多行矩形。
- 浏览器没有 text layer（扫描件无文本层 & OCR 也没喂到 PDF）时，直接走 L5。

### 5.4 L5a / L5b / L5c 的"反馈定位失败"按钮

L5 任一子级都在右栏显示"反馈定位失败"按钮，点击触发 `POST /api/v1/chart-qc/reviews/{review_run_id}/anchor-miss`。L5c（anchorless）由前端在渲染时自动触发一次，不需医生点击；L5a / L5b 仍由医生主动点击提交，确保信号真实。

#### 5.4.0 L5c 自动上报的幂等契约

React 重渲染、页面刷新、tab 切换回来、同 finding 反复被选中，都可能让 UI 把同一条 L5c 记录反复刷进 JSONL/表。**必须**在客户端 + 服务端两层做幂等：

**客户端 session 级 one-shot**：

```typescript
// 幂等 key：review_run_id + finding_id + miss_kind + reviewer_user_id
function autoReportL5cMiss(findingId: string, missKind: MissKind) {
  const key = `anchor-miss:${reviewRunId}:${findingId}:${missKind}:${userId}`;
  if (sessionStorage.getItem(key)) return;      // 本次浏览会话内已报过
  sessionStorage.setItem(key, '1');
  // POST anchor-miss ... subject_mode='finding'
}
```

- **session 粒度**（不是 localStorage）：避免"昨天看过今天不再提醒后端"——会话过期后应允许重报一次，保证跨会话的信号仍可采集。
- 跨 tab/iframe 共享 sessionStorage 默认不共享，这是期望行为：同一浏览器不同 tab 视作独立会话。

**服务端窗口幂等**：

```sql
-- P1 DDL 补：24h 滚动窗口内同 (review_run_id, finding_id, miss_kind, reviewer_user_id, subject_mode='finding') 只保一条
CREATE UNIQUE INDEX ux_anchor_miss_finding_window
  ON qc_evidence_anchor_miss (review_run_id, finding_id, miss_kind, reviewer_user_id)
  WHERE subject_mode = 'finding'
    AND created_at > (now() - interval '24 hours');   -- PG partial index with now() 不支持；改为触发器或应用层判重
```

> **注**：partial index 条件不能用 `now()`，上述 SQL 仅表达意图。实际实现：应用层在 INSERT 前执行 `SELECT 1 FROM qc_evidence_anchor_miss WHERE ... AND created_at > now() - interval '24 hours' LIMIT 1`，命中则跳过。或用触发器 + 表级锁。

- 24h 窗口选取理由：医生在一天之内反复打开同一个 run 看同一个 finding 是常见行为；真正的反复失败（24h 后）仍应新增一条，便于统计趋势。
- 手动点击（L5a / L5b）**不**走此窗口幂等——那是医生主动 verdict，医生要连点两次也是合法信号。

**P0 JSONL 存储期的幂等**：
- JSONL 不能加索引；`chart_qc_review_service.record_anchor_miss` 在 append 前先读末 100 行（或维护一个内存 LRU set），命中同 key 则 skip。
- 虽非严格去重（进程重启会丢内存 set），但足以挡住 UI 抖动级别的重复；正式 P1 上 DB 后再完全靠表约束。

**严格与医生业务反馈分离**——anchor-miss 是 UI 定位链路问题，不是 finding 真实性的 verdict。混入 `qc_finding_feedback` 会污染 feedback_progress、大纲红点、假阳率统计，P0 也绝不允许。

**关键事实：W1 和 W3 的 evidence id 不同一**。W1 前端拿到的 `evidence_id` 来自 `evidence_links.evidence_id`（legacy），W3 才是 `qc_evidence.id`。两者 UUID 空间不同、不能互换。端点和表必须支持**两段式引用**。

#### 5.4.1 存储 —— 独立真相源

| 阶段 | 存储位置 |
|---|---|
| **P0（72h 内）**：JSONL 旁路 | `storage/qc_anchor_miss/<review_run_id>.jsonl`，每行一条记录；服务 `chart_qc_review_service.record_anchor_miss(...)` 写入 |
| **P1**：独立表 | 见下 DDL；从 JSONL 一次性迁入 |

```sql
-- P1 DDL —— subject_mode 双模式：evidence-ref（L5a/L5b + 正常失败）或 finding-ref（L5c 无 evidence）
CREATE TABLE qc_evidence_anchor_miss (
  miss_id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  review_run_id    TEXT NOT NULL REFERENCES review_runs(run_id) ON DELETE CASCADE,
  subject_mode     TEXT NOT NULL,       -- 'evidence' | 'finding'
  -- 若 subject_mode='evidence'：恰有一个 evidence id 非空
  legacy_evidence_id TEXT REFERENCES evidence_links(evidence_id) ON DELETE SET NULL,
  qc_evidence_id   UUID REFERENCES qc_evidence(id) ON DELETE SET NULL,
  -- 若 subject_mode='finding'：只填 finding_id（L5c 无 evidence 的 case-level / bundle-level miss）
  finding_id       UUID REFERENCES qc_finding(id) ON DELETE SET NULL,
  reviewer_user_id TEXT NOT NULL,
  miss_kind        TEXT NOT NULL,       -- quote_not_found | page_mismatch | document_reflow |
                                        -- multi_pdf_ambiguous | case_level_no_anchor |
                                        -- bundle_level_no_anchor | other
  client_note      TEXT,
  client_locate_quality TEXT,           -- bbox | offset | quote_on_page | quote_global | degraded
  client_user_agent TEXT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_anchor_miss_mode_ck CHECK (subject_mode IN ('evidence','finding')),
  CONSTRAINT qc_anchor_miss_kind_ck CHECK (miss_kind IN
    ('quote_not_found','page_mismatch','document_reflow','multi_pdf_ambiguous',
     'case_level_no_anchor','bundle_level_no_anchor','other')),
  -- 模式约束：evidence 模式恰一个 evidence id 非空且 finding_id 可选；finding 模式只有 finding_id
  CONSTRAINT qc_anchor_miss_ref_shape CHECK (
    (subject_mode = 'evidence'
        AND ((legacy_evidence_id IS NOT NULL AND qc_evidence_id IS NULL)
          OR (legacy_evidence_id IS NULL AND qc_evidence_id IS NOT NULL)))
    OR
    (subject_mode = 'finding'
        AND legacy_evidence_id IS NULL AND qc_evidence_id IS NULL AND finding_id IS NOT NULL)
  )
);
CREATE INDEX idx_anchor_miss_run      ON qc_evidence_anchor_miss(review_run_id);
CREATE INDEX idx_anchor_miss_legacy   ON qc_evidence_anchor_miss(legacy_evidence_id) WHERE legacy_evidence_id IS NOT NULL;
CREATE INDEX idx_anchor_miss_qc       ON qc_evidence_anchor_miss(qc_evidence_id)     WHERE qc_evidence_id IS NOT NULL;
CREATE INDEX idx_anchor_miss_finding  ON qc_evidence_anchor_miss(finding_id)         WHERE finding_id IS NOT NULL;
CREATE INDEX idx_anchor_miss_created  ON qc_evidence_anchor_miss(created_at DESC);
```

**ID 同一性约定（硬规则）**：
- W1：前端手持的 `evidence_id` 一律视为 legacy id（即 `evidence_links.evidence_id`）。
- W3：前端手持的 `evidence_id` 一律视为 qc id（即 `qc_evidence.id`）。
- 切换 Phase（W1→W3）时，前端依据 `ChartQcReviewDetail.read_source ∈ {hybrid_w1, qc_tables}` 和每条 evidence 的 `evidence_origin` 感知读路径；`schema_version` 固定 `"v1"`，不承担 phase 判别。
- 绝**不**假设两者同一；两者也不互相映射（若 P2 真的需要反查，走 `qc_projection_manifest.projected_evidence_ids` 这一权威来源）。

#### 5.4.2 前端请求 shape —— subject_mode 双模式

```json
// 模式 A：evidence 维度（L5a / L5b / offset 命中失败等）
POST /api/v1/chart-qc/reviews/{review_run_id}/anchor-miss
{
  "subject_mode": "evidence",
  "evidence_origin": "legacy",          // legacy | qc
  "evidence_id": "ev-abc-123",
  "miss_kind": "quote_not_found",
  "client_note": "这段病理诊断在第 46 页，不在接口说的第 45 页",
  "client_locate_quality": "degraded"
}

// 模式 B：finding 维度（L5c：currentAnchor=null，通常是 case-level / bundle-level 无 evidence）
POST /api/v1/chart-qc/reviews/{review_run_id}/anchor-miss
{
  "subject_mode": "finding",
  "finding_id": "fd-uuid",
  "miss_kind": "case_level_no_anchor"    // 或 bundle_level_no_anchor / multi_pdf_ambiguous / other
  // 不传 evidence_origin / evidence_id
}
```

- 端点 URL 带 `review_run_id`，与 §3.2 per-run ACL 一致；端点路径统一命名为 `/anchor-miss`（不再带 `evidence-` 前缀，因为支持 finding 维度）。
- 后端按 `subject_mode` 分路落库：`evidence` → 填 `legacy_evidence_id` 或 `qc_evidence_id`；`finding` → 填 `finding_id`。CHECK 约束 `qc_anchor_miss_ref_shape` 保证形态一致。
- 多 PDF 兜底场景（§3.1.1c）后端自动生成记录，`subject_mode` 视情况：evidence 已生成时走 `evidence` + `miss_kind='multi_pdf_ambiguous'`；只拿到 finding_id 时走 `finding` + 同 miss_kind。
- L5c 自动触发（见 §5.4）的请求体永远是 `subject_mode='finding' + miss_kind IN {case_level_no_anchor, bundle_level_no_anchor}`。

#### 5.4.3 与 `qc_finding_feedback` 的边界（硬规则）

- anchor-miss **绝不**进 `qc_finding_feedback`。任何"前缀 `[anchor-miss]`"的临时方案都禁止。
- `qc_finding_feedback.verdict` 语义空间只有 4 个业务 verdict（confirmed / false_positive / needs_edit / ignored），不扩容。
- 统计：`feedback_progress`、`has_unresolved_feedback_for_current_user`、`qc_rule_feedback_stats` 材化视图只读 `qc_finding_feedback`，不读 anchor-miss。

### 5.5 quote 的 fuzzy 策略

- **禁止**编辑距离 fuzzy。`quote` 和 `pdf_page.raw_text` 在 verifier 阶段已经 exact match 过。
- 但**允许**空白归并：UI 匹配前对两侧都做 `str.replace(/\s+/g, ' ').trim()` 统一。解决换行/全半角空格不一致问题。
- Unicode normalize NFC/NFKC 客户端也做一下，匹配 verifier 阶段的规则。

---

## 6. 医生反馈表 `qc_finding_feedback`

### 6.1 DDL

```sql
-- 不冗余 review_run_id：避免"反馈挂错 run"的数据一致性缺口
-- 按 run 聚合时走 JOIN qc_finding(finding_id) → qc_run(review_run_id)
CREATE TABLE qc_finding_feedback (
  feedback_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  finding_id              UUID NOT NULL REFERENCES qc_finding(id) ON DELETE CASCADE,
  reviewer_user_id        TEXT NOT NULL,
  reviewer_display_name   TEXT,
  verdict                 TEXT NOT NULL,       -- confirmed | false_positive | needs_edit | ignored
  comment                 TEXT,
  suggested_severity      TEXT,                -- critical | major | minor | NULL
  suggested_rule_adjustment TEXT,              -- 自由文本
  supersedes_feedback_id  UUID REFERENCES qc_finding_feedback(feedback_id) ON DELETE SET NULL,
  is_latest_by_user       BOOLEAN NOT NULL DEFAULT true,   -- 同 (finding_id, reviewer_user_id) 只有一条 true
  created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_fb_verdict_ck CHECK (verdict IN ('confirmed','false_positive','needs_edit','ignored')),
  CONSTRAINT qc_fb_severity_ck CHECK (suggested_severity IS NULL
                                      OR suggested_severity IN ('critical','major','minor'))
);
CREATE INDEX idx_qc_fb_finding ON qc_finding_feedback(finding_id);
CREATE INDEX idx_qc_fb_reviewer ON qc_finding_feedback(reviewer_user_id, created_at DESC);
CREATE UNIQUE INDEX ux_qc_fb_latest_per_user
  ON qc_finding_feedback(finding_id, reviewer_user_id)
  WHERE is_latest_by_user = true;

-- "按 run 查反馈" 的规范查询：
--   SELECT fb.* FROM qc_finding_feedback fb
--   JOIN qc_finding f ON f.id = fb.finding_id
--   JOIN qc_run r ON r.id = f.qc_run_id
--   WHERE r.review_run_id = $1;
-- 若热点查询需索引加速：在 qc_finding(qc_run_id) 上已有 idx_finding_run（见 chart-assets-db-model §2.4），JOIN 代价可接受。
```

**决策记录**：曾考虑保留 `review_run_id` 作冗余字段 + trigger 保一致。但触发器会把隐性依赖埋深，P0 阶段运维成本高；JOIN 路径两跳，索引已覆盖，直接删冗余列更干净。

### 6.2 写入协议

- 同一 `(finding_id, reviewer_user_id)` 只能有一条 `is_latest_by_user=true`。
- 新反馈写入 = 事务：
  1. `UPDATE qc_finding_feedback SET is_latest_by_user=false WHERE finding_id=$1 AND reviewer_user_id=$2`
  2. `INSERT ... VALUES (..., supersedes_feedback_id=$prev_latest_id, is_latest_by_user=true)`
- 这样"最新反馈"查询永远是 `WHERE is_latest_by_user=true AND reviewer_user_id=?`，无需 `ORDER BY created_at DESC LIMIT 1` 的子查询。

### 6.3 读取

- `FindingRow.feedback` 字段只携带**当前登录用户的最新反馈**；其他人的反馈通过 `GET /findings/{id}/feedback` 全量查。

#### 6.3.1 `feedback_required_scope` —— 什么 finding 才算"需反馈"

pass / blocked / suppressed 都**不算**需反馈，否则红点/进度条永远清不掉。P0 定义：

```
feedback_required_scope(f) ≡
     f.verifier_status IN ('confirmed', 'needs_review')
  AND f.status NOT IN ('pass', 'blocked')
```

- `pass`：合规行，无需人工复核。
- `suppressed`：audit tab 专属，不计。
- `blocked`：覆盖缺口，医生无法给 verdict（要么补数据、要么改规则），不纳入医生反馈口径。
- `na + confirmed`：视为需反馈（通常是 hard_gate suppressed 的 na 会被 verifier 标 suppressed 排除；剩下 `na + confirmed` 的极少数确实需要医生知情）。

分子分母口径均以 `feedback_required_scope` 为过滤前提：

| 字段 | 定义 |
|---|---|
| `feedback_progress.for_current_user.total` | `COUNT(findings WHERE feedback_required_scope)` |
| `feedback_progress.for_current_user.reviewed` | 上述子集中 **当前登录用户**已提交 `is_latest_by_user=true` 反馈的数量 |
| `has_unresolved_feedback_for_current_user`（document 级聚合）| 本 document 内 `feedback_required_scope` 子集中，当前用户有任一尚未反馈 |
| `feedback_progress.global.any_reviewer_reviewed` | `feedback_required_scope` 子集中任一医生已提交反馈的数量（P1）|
| `has_unresolved_feedback_global`（document 级聚合）| 本 document 内 `feedback_required_scope` 子集中，全体医生都没提交反馈的至少一条（P1）|

**反馈状态字段显式标角度**，避免红点/进度条口径漂移：
- `has_unresolved_feedback_for_current_user`（P0 驱动大纲红点）：按 §6.3.1 当前用户视角；
- `has_unresolved_feedback_global`（P1）：按 §6.3.1 全体医生视角；一个医生提交后对 `global` 口径视为 covered，但对其他医生的 `for_current_user` 仍未 covered——两个口径**独立计算，不互相消减**。
- P0 所有 UI 元素只用 `*_for_current_user` 字段；`*_global` 字段 P0 后端可返回 `null`，前端忽略。

**不变式**（验收必验）：
- `feedback_progress.for_current_user.reviewed <= total`；
- 对 `feedback_required_scope=false` 的 finding（pass/blocked/suppressed）提交反馈是**可以**的（医生主动想记录），但**不纳入**进度条分子分母；
- 代码中任何地方出现"finding 总数"作为反馈分母时，都必须显式过滤 `feedback_required_scope`，禁止用 `findings.length`。

### 6.4 JSON 过渡期

P0 阶段若 `qc_finding_feedback` 表没上，用 `storage/qc_feedback/<review_run_id>.jsonl` 旁路存储；schema 与表字段一致。上 DDL 后一次性导入（同 `qc_projection_manifest` 的路数）。

---

## 7. 反馈数据回流用于规则优化

### 7.1 聚合 view

建 materialized view（P1 起启用）：

```sql
CREATE MATERIALIZED VIEW qc_rule_feedback_stats AS
SELECT
  f.rule_code,
  f.qc_type,
  COUNT(*) FILTER (WHERE fb.verdict='confirmed')      AS confirmed_cnt,
  COUNT(*) FILTER (WHERE fb.verdict='false_positive') AS false_positive_cnt,
  COUNT(*) FILTER (WHERE fb.verdict='needs_edit')     AS needs_edit_cnt,
  COUNT(*) FILTER (WHERE fb.verdict='ignored')        AS ignored_cnt,
  COUNT(*)                                            AS total_feedback,
  ROUND(100.0 * COUNT(*) FILTER (WHERE fb.verdict='false_positive') / NULLIF(COUNT(*), 0), 2)
    AS false_positive_rate_pct
FROM qc_finding_feedback fb
JOIN qc_finding f ON f.id = fb.finding_id
WHERE fb.is_latest_by_user = true
GROUP BY f.rule_code, f.qc_type;

CREATE UNIQUE INDEX ux_qc_rule_fb_stats ON qc_rule_feedback_stats(rule_code, qc_type);
```

- 管理端可直接展示"每条规则的假阳率"，驱动规则调整。
- 日度 `REFRESH MATERIALIZED VIEW CONCURRENTLY qc_rule_feedback_stats`。

### 7.2 高假阳 rule 自动降级

- 若某 rule `false_positive_rate_pct > 40%` 且 `total_feedback >= 30`，自动把 `qc_rule.is_active=false` + 发告警（P2）。
- P0/P1 只做统计展示，不做自动降级（保留人工决策）。

---

## 8. P0 最小可实现版本（72h 内）

### 8.1 能力范围

| 能力 | P0 | P1 | P2 |
|---|---|---|---|
| 三栏布局 | ✅ | — | — |
| 左栏：跳页（无 bbox 高亮）| ✅ | — | — |
| 左栏：offset 高亮（L2）| — | ✅ | — |
| 左栏：quote 搜索高亮（L3）| ✅（简化版）| — | — |
| 左栏：跨页 quote 搜索（L4）| — | ✅ | — |
| 左栏：bbox 高亮（L1）| — | — | ✅ |
| 中栏：大纲 + 点击跳页 | ✅ | — | — |
| 中栏：section 文本高亮 | ✅ | — | — |
| 中栏：未识别文书 tab | ✅ | — | — |
| 右栏：finding 列表 + 过滤（formal/content/cross/audit）| ✅ | — | — |
| 右栏：反馈提交（4 verdict）| ✅ | — | — |
| 反馈历史抽屉 | — | ✅ | — |
| 反馈聚合 view | — | ✅ | — |
| 自动降级告警 | — | — | ✅ |
| URL 深链 | ✅ | — | — |
| 定位失败反馈按钮 | ✅ 写 `storage/qc_anchor_miss/<run>.jsonl`（独立真相源）| ✅ 迁到 `qc_evidence_anchor_miss` 表 | — |

### 8.2 P0 技术选型

- **PDF 渲染**：`react-pdf`（基于 pdf.js）；开 text layer。
- **高亮**：简单方案——text layer `<span>` 做 `document.createRange()` 找 quote，`<mark>` 包裹。不引入 CSS Highlights API（P1 再上）。
- **反馈存储**：`qc_finding_feedback` 表直接上 DDL（只一张表，低风险）；不走 JSON 过渡。
- **读路径**（Phase W1 hybrid read，**不**回退到纯 legacy）：
  - finding / evidence 侧 → legacy 投影：`review_runs.aggregated_findings_json` + `findings` + `evidence_links`。
  - 文书结构侧 → 新 `chart_*` 资产层 DB 或 JSON store（`chart_assets/<storage_file_id>/{source_file.json, documents/*, sections/*, subtype_audit/*}`）。
  - 聚合服务 `backend/app/services/chart_qc_review_service.py::get_review_detail(review_run_id)` 负责双源拼装 + 把 legacy evidence 反查到资产锚点（见 §3.1.1a）。
  - **禁止**：任何 P0 代码里只读 `aggregated_findings_json` 就直接返回给前端——这样三栏拼不全。
- **前端路由**：`frontend/src/app/(reviewer)/chart-qc/reviews/[id]/page.tsx`。

### 8.3 P0 验收 Checklist

- [ ] 打开一份完整病历的 QC run，三栏同时渲染在 2 秒内
- [ ] **点右栏 finding，分两路验证**：
  - 对 `resolveAnchor()` 返回非 null 的 finding（`currentAnchor !== null`）：1 秒内左栏跳到 `currentAnchor.page_number`，中栏展开对应 document；
  - 对 `resolveAnchor()` 返回 null 的 finding（case-level / 多 PDF 反查失败 / bundle 无文档解析 等 L5c 场景）：1 秒内左栏**强制卸载**旧 PDF 并显示灰色占位面板 + 红底告警，**不跳任何 PDF**，右栏自动触发 anchor-miss 上报（session 级幂等）。
- [ ] **`resolveAnchor` 降级链完整**：evidence 锚点缺失时不 short-circuit，继续尝试 L_B/L_C；单测覆盖"有 section 的 finding，primary evidence 反查失败"场景应落到 L_B 而非 null
- [ ] **`locate_quality` 单一真相源**：
  - 构造 `source_file_id=null, page_number=45, quote_text='...'` 的 evidence → 后端 `judge_locate_quality()` 返回 `'degraded'`（与 §3.1.1c 多 PDF 兜底、§5.2 L5c 口径完全一致；**不是** `'quote_on_page'`、**不是** `'quote_global'`）
  - §3.1.1a' 兜底反查表格不自行判定 `locate_quality`，反查完所有字段后**委托** `judge_locate_quality()` 统一计算
  - 前端代码 grep 不得出现独立推断 locate_quality 的分支（例 `if (ev.bbox) return 'bbox'; else if (ev.start_offset) return 'offset'; ...`）；消费方只读 `ev.locate_quality`
  - 同一份 detail 响应里，所有 evidence 的 `locate_quality` 值都由同一份 `judge_locate_quality` 计算，跨 API handler 不重复实现
- [ ] evidence quote 能在中栏文本中高亮
- [ ] evidence quote 能在 PDF text layer 中按页搜索并高亮（命中率 ≥ 85%；剩下 15% 走 L5）
- [ ] L5 状态给出明确视觉提示 + "反馈定位失败"入口
- [ ] 医生提交 confirmed / false_positive / needs_edit / ignored 四种反馈，`qc_finding_feedback` 表写入成功
- [ ] 同一 `(finding_id, reviewer_user_id)` 第二次提交反馈时，上一条 `is_latest_by_user` 翻成 false；`ux_qc_fb_latest_per_user` 没有冲突
- [ ] `qc_finding_feedback` 无 `review_run_id` 列；"按 run 查反馈"通过 `JOIN qc_finding → qc_run` 可行
- [ ] finding 卡片右上角显示当前用户最新反馈状态
- [ ] URL 深链 `?finding=xxx&source_file=sf-yyy&page=45` 完整刷新可还原左栏 PDF + 当前页；`page` 不与 `source_file` 配对出现时被忽略；多 PDF 场景下该深链正确跳到第 2 份 PDF 的第 45 页
- [ ] ACL：未授权用户访问 `/chart-qc/reviews/:id` 返回 404（复用 `check_review_read_access`）
- [ ] PDF 端点 `/chart-qc/reviews/{run_id}/source-files/{source_file_id}` 走 `resolve_review_document_source(run_id, source_kind='case', source_id=storage_file_id, ...)`；未授权返回 404
- [ ] 多 PDF case（`source_files[].length > 1`）：点 primary evidence 在第二份 PDF 的 finding，左栏程序化切换到第二份并跳页
- [ ] 现有 `/api/v1/reviews/{run_id}/export?fmt=doctor_markdown` 行为与今天**完全一致**，不受新 compiler 影响
- [ ] `review_runs.aggregated_findings_json` 仍是 legacy flat findings 列表；三栏 payload 落 `derived_views_json.chart_qc_review`
- [ ] W1 hybrid read：`ChartQcReviewDetail.documents/sections/unknown_documents/source_files` 字段全部有值（来源为 `chart_*` 表或 JSON store），非 legacy
- [ ] **W1 反查**：legacy `evidence_links` 的行经 §3.1.1a 反查后，95% 以上 `EvidenceItem.source_file_id / chart_document_id` 非空；反查失败率 < 5%；多 PDF case 反查失败自动写 `qc_anchor_miss` JSONL
- [ ] **selectFinding 降级链**（`currentAnchor` 模型）：没 evidence 的 formal pass/na/blocked 行点击后不崩；`subject='section'` → `currentAnchor = {source_file, page=section.page_spans[0].page_number, ...}`；`subject='document'` 或 `subject='bundle'` 且能解出文书 → `currentAnchor = {source_file, page=document.start_page, ...}`；`subject='case'` 或解不出文书 → `currentAnchor = null`，左栏显示占位面板不自动跳 PDF
- [ ] **默认选中**：首屏默认 finding 来自"可定位 + 非 pass" 子集的 severity 最高项；单测覆盖 `pickDefaultFinding` 所有降级分支
- [ ] **anchor-miss 隔离**：`qc_finding_feedback` 表中不存在 `verdict='anchor_miss'` 或 comment 前缀 `[anchor-miss]` 的行；anchor-miss 只在 `storage/qc_anchor_miss/<run>.jsonl` 中
- [ ] **反馈口径**：UI 大纲红点、进度条只消费 `*_for_current_user` 字段；单测覆盖"医生 A 提交后，医生 B 登录仍看到 unresolved"场景
- [ ] **legacy 枚举零污染**：`evidence_links.source_kind` 在 W1 投影后统计只出现 `kb|case` 两个值；SQL `SELECT DISTINCT source_kind FROM evidence_links` 不含 `chart_document` 或其他新值
- [ ] **资产锚点旁路**：`review_runs.derived_views_json.chart_qc_review.evidence_anchors` map 覆盖所有本 run 的 legacy evidence_id；缺条目走 §3.1.1a' 反查兜底成功率 ≥ 95%
- [ ] **evidence_id 两段式**：anchor-miss 端点请求体必带 `evidence_origin ∈ {legacy, qc}`；`qc_evidence_anchor_miss` 表 `qc_anchor_miss_ref_xor` CHECK 约束拒绝两个 id 同时非空或同时 NULL
- [ ] **bundle role 优先级**：bundle finding 无 evidence 时，降级跳转优先找 `role='primary'`，其次 related，再 contradicting，最后 context；单测覆盖 4 种 role 顺序打乱的 `targets` 输入
- [ ] **默认选中三级过滤**：`pickDefaultFinding` 单测必过——同一 run 含 `suppressed+confirmed+pass+blocked` 混合时，首选必为可定位的 confirmed/needs_review；audit-only run 返回首条且 UI 显示"无待复核项"横幅
- [ ] **多 PDF 安全兜底**：`source_files.length > 1` 且 `source_file_id` 反查失败的 evidence，`EvidenceItem.source_file_id=null` + `locate_quality='degraded'`；前端 `resolveAnchor` 返回 `null`，**不触发** PDF 跳转；后端自动记 `miss_kind='multi_pdf_ambiguous'` anchor-miss
- [ ] **无哨兵值**：`ReviewStore.currentAnchor` 要么 `null`，要么所有字段齐全且 `page_number >= 1`；代码 grep 不得出现 `page_number === 0` / `currentPage === 0` 的分支判断
- [ ] **selectedSectionId 在状态契约里**：`ReviewStore.selectedSectionId: string | null` 字段存在；URL `?section=<id>` 刷新可 rehydrate
- [ ] **Subject sidecar**：`derived_views_json.chart_qc_review.findings_subject` 对本 run 每条 finding 都有一条；bundle finding 的 `targets[].role` 完整非空；单测覆盖"缺 sidecar 的老 run 仍能 fallback 到 `subject.type='document'`，禁止构造假 bundle"
- [ ] **L5 三分支**：L5a 有 section → DOM 内 quote 高亮；L5b 无 section → document 摘要 + 首段预览，无 quote 高亮承诺；L5c `currentAnchor=null` → 不跳 PDF + 自动 anchor-miss
- [ ] **pdf_url per-run**：`SourceFileDescriptor.pdf_url` 所有示例/注释/测试桩全部指向 `/api/v1/chart-qc/reviews/{review_run_id}/source-files/{source_file_id}`；grep 不得出现 `/chart-qc/pdf/{source_file_id}` 的老路径
- [ ] **未投影 run 拒绝访问**：对 `qc_projection_manifest` 中无记录或 `derived_views_json.chart_qc_review` 为空的 review_run_id 调 `GET /api/v1/chart-qc/reviews/{id}` 返回 409 + `needs_backfill`；**禁止**伪造 `rule_code / qc_type / verifier_status` 等新字段
- [ ] **URL 含 source_file**：多 PDF case 下 URL `?source_file=sf-xxx&page=45` 刷新能还原左栏所在文件；缺 `source_file` 时 `page` 值被忽略
- [ ] **初始选中统一口径**：§1.1 与 `pickDefaultFinding` 行为一致；代码中没有"severity desc only" 的朴素默认选中逻辑
- [ ] **resolve-anchor 端点 per-run + origin-aware**：URL 含 `review_run_id`；body 必带 `evidence_origin ∈ {legacy, qc}`；P0 返回 501
- [ ] **summary.audit 存在**：`ReviewSummary.audit.total_suppressed` + `by_qc_type.{formal,content,cross}` 在 detail 中非空；前端 audit tab badge 直接读这个字段，不临时从 findings 重算
- [ ] **顶层 `case_id`**：`ChartQcReviewDetail.case_id` 非空，来自 `review_runs.case_id`；`fallback_subject` 通过显式参数传入，不依赖任何隐式全局变量
- [ ] **默认选中排除 blocked**：`pickDefaultFinding` 单测构造 `severity='critical'` 的 `status='blocked'` finding，不得被首选；`isActionable` 谓词同时作用于 primary / secondary / 反馈口径
- [ ] **anchor-miss 双模式**：DDL `qc_anchor_miss_ref_shape` CHECK 拒绝 `subject_mode='finding'` 但 `legacy_evidence_id/qc_evidence_id` 非空的行；L5c 自动触发的请求体 `subject_mode='finding' + miss_kind IN {case_level_no_anchor, bundle_level_no_anchor}` 能成功落库
- [ ] **反馈口径限定**：`feedback_progress.for_current_user.total` 等于 `feedback_required_scope=true` 的 finding 数；对 pass/blocked/suppressed finding 提交反馈不改变进度条分子分母；SQL `SELECT COUNT(*) FROM findings WHERE ...` 作为反馈分母的调用必带 `feedback_required_scope` 过滤
- [ ] **URL 同步 source_file**：切换选中后 URL 带 `?source_file=`；`currentAnchor=null` 时 URL 不写 `source_file / page`；代码 grep 不得出现"只写 page 不写 source_file" 的路径
- [ ] **术语统一 currentAnchor**：grep 全文不出现 `currentSourceFileId` / `currentPage` 作为 store 字段名的引用（§2.1 Store 接口 / §8.4b / 风险表同步）
- [ ] **未投影 run 严格 409**：`chart_qc_review_service.get_review_detail` 对未投影 run **不做字段级 default 填充**；单测构造一个 legacy-only run，期望 409 + `needs_backfill` 而非伪造 `rule_code='unknown' / qc_type='form_qc'` 等
- [ ] **findings_index canonical**：`derived_views_json.chart_qc_review.findings_index[finding_id]` 在已投影 run 中对每条 finding 存在；`FindingRow` 的 `qc_type / rule_code / rule_name / rule_summary / severity / status / verifier_status / finding_title / finding_detail / recommended_action` 均从该 map 读取；缺条目抛 `ProjectionIntegrityError` 500，**不**回退伪造
- [ ] **read_source 不用 schema_version**：顶层 `ChartQcReviewDetail.read_source ∈ {hybrid_w1, qc_tables}` 存在；前端分支 grep 不得出现 `detail.schema_version === ...` 作为 phase 判断依据
- [ ] **409 带能力位**：P0 阶段 409 响应体 `backfill_available === false` 且 `backfill_endpoint === null`；前端不渲染"立即回填"按钮；始终展示 `legacy_detail_url` 链接
- [ ] **L5c 幂等**：同一会话内重复选中同一 `(finding_id, miss_kind)` 的 L5c finding，sessionStorage 命中 → 不重复 POST；切 tab 返回 / React 重渲染不产生新记录；服务端 24h 窗口同 key 去重
- [ ] **currentAnchor=null 强制卸载**：选中 L5c finding 后 `<Document>` 实例被卸载；上一条 finding 的 PDF **不在左栏继续显示**；手动打开 PDF 入口可用但显示为"手动查看模式"而非当前证据

### 8.4 P0 不做

- bbox 高亮（依赖 ocr_span，P2）
- 反馈数据回流看板（P1）
- 反馈历史时间线 UI（P1）
- 医生手动改文书 subtype 后触发复跑（P1；依赖 §10 unknown 文书仲裁）
- 导出含医生反馈（P1）
- **显式**多 PDF 切换条（P1 加 UI 下拉）

### 8.4b P0 多 PDF 的最小能力：程序化切换（必须做）

前面 §1.2 `selectFinding` 级联逻辑要求按 `resolveAnchor(finding).source_file_id` 更新 `ReviewStore.currentAnchor`——若 primary evidence 落在第二份 PDF 上，左栏必须能切过去；否则"点 finding 跳原文"这个核心交互在多 PDF case 上直接失效。所以 **P0 一定要做程序化切换**：

- `selectFinding(id)` 比较新旧 `currentAnchor.source_file_id`；不一致时替换 `<Document file={pdf_url}>` 的 `file` prop，**PDF.js 自动重挂载**到新文件。新旧 anchor 任一为 `null` 时也走该判断（`null → 非 null` 挂载新 PDF；`非 null → null` 卸载 PDF 显占位）。
- **不在 UI 上放切换条、不放 PDF 列表**。多 PDF 对医生是隐式的；视图焦点跟着 finding 走。
- 右栏 finding 卡片在多 PDF 场景下加一个小角标（例 `📄 病历1 / 2`），提示医生"当前跳的是第几份 PDF"。
- 只有单份 PDF 时角标不显示；绝大多数病历一份即可。

**界定清楚的 P0 范围**：`SourceFileDescriptor[]` 长度可以 >1；`selectFinding` 必须正确处理跨 PDF 跳转；但 UI 不出现"切 PDF"这样的主动操作入口——那是 P1 的事。

---

## 9. P1 / P2 扩展点

### 9.1 P1

- bbox 高亮尚未可用，但 text layer 的 offset 高亮（L2）上线，精度从"页级 + 文本搜索"升到"字符级 offset 命中"。
- 反馈历史抽屉：右栏卡片底部新增"查看全部反馈"，展开时间线，显示所有医生提交的所有版本。
- `qc_rule_feedback_stats` materialized view 上线；admin 后台有假阳率排行榜。
- 未识别文书 tab 支持"手动指派 subtype"按钮，触发该 source_file 的增量复跑（仅重跑 subtype_router + 相关规则，不全量重解析）。
- 多 PDF 显式切换 UI（`SourceFileDescriptor[]` 长度 >1 时左上角加下拉）。P0 的程序化切换（§8.4b）已能支撑所有跳转；P1 只是让医生主动切文件。

### 9.2 P2

- bbox 高亮（L1）：依赖 `ocr_span` 表建成，verifier 回填 bbox。
- 自动规则降级：高假阳率自动 `is_active=false` + 告警。
- 医生反馈驱动 prompt 调参：把 false_positive 样本喂给 content QC prompt 的 few-shot 负例。
- 共享安全视图：导出/分享模式隐藏病案敏感字段（复用现有 shared-safe markdown 机制，加入新 finding 结构）。

---

## 10. 风险与关键假设

| 风险 | 影响 | 缓解 |
|---|---|---|
| PDF.js text layer 对扫描件无效 | L2/L3/L4 全失效，全部退到 L5 | 扫描件走 OCR → `pdf_page.ocr_text` 注入 text layer；P0 若无 OCR 直接 L5 + 警告 |
| quote 和原文因换行/空白不一致导致搜索失败 | 假性 miss rate 高 | 客户端双侧 `\s+→' '` 归并 + NFC normalize |
| 同一 finding 多 evidence 时 primary 选择漂移 | UI 抖动 | `pickPrimaryEvidence` 排序 key 加 `evidence_id` asc 最后兜底，保证稳定 |
| 医生连续点多个 finding 导致 PDF 频繁重绘 | 卡顿 | 左栏 PDF 保持同一 `source_file_id` 时只做 `scrollToPage`，不销毁 Document 实例 |
| 反馈写入在双读期间 data race | 两份 DB 不一致 | 反馈永远只写新 `qc_finding_feedback` 表，与 legacy `findings` 投影无关，天然隔离 |
| Phase W1 读 `aggregated_findings_json` / 侧车字段缺失 | 前端报 undefined | **禁止做字段级 default 填充**。分两种情况处理（与 §3.1.1.0 一致）：(a) **未投影 run**（`qc_projection_manifest` 无记录 或 `derived_views_json.chart_qc_review` 为空）→ `get_review_detail` 一律返回 409 `needs_backfill`，不伪造任何新字段；(b) **已投影 run 但个别 optional 字段缺失**（如 `recommended_action / issued_at / chart_section_id`）→ 允许填 `null` 并前端按可空渲染；P0 预热 2-3 份真实 run 逐字段校验 |
| ACL 新端点漏挂 | 非授权看患者数据 | 所有端点强制过 `check_review_read_access`；单测覆盖未授权访问 → 404 |

---

## 11. 本文档与其他三份文档的映射

| 本文档章节 | 依赖/影响 |
|---|---|
| §3.1 hybrid read | **新增依赖**：chart_* 资产层 P0 必须先入库（至少 JSON store），否则 W1 拼不出三栏 |
| §3.2 PDF 端点契约 | 复用 `review_evidence_preview_service.resolve_review_document_source(run_id, 'case', source_id=storage_file_id, ...)`；不新起 ACL |
| §3.7 导出兼容 | **反向修订** `formal-vs-content-qc-execution §6.5.1`：compiler 写 `aggregated_findings_json`（legacy flat）+ `derived_views_json.chart_qc_review`（三栏）两份；老导出不动 |
| §4 qc_evidence 定位 | 依赖 `chart-assets-db-model §0 C5 + §3.1 J` 复合 FK |
| §5 五级降级 | 依赖 pdf_page NOT NULL 文本（C9）|
| §6 `qc_finding_feedback` DDL | 在 chart-assets-db-model 的 P1 扩展表中增补本表；**无冗余 `review_run_id` 列**；JSON 过渡可选 |
| `FindingRow.subject` + `qc_finding_targets` 展开 | 对齐 qc_finding `subject_type/subject_ref` + targets 表 |
| §7 反馈回流 | 长期给 `chart-qc-v2-foundation-redesign §14` A/B 指标"医生可读性评分/人工复核耗时"提供真实数据 |
| §8.4b 多 PDF 程序化切换 | 不依赖新基建，只要 store 正确处理 `currentAnchor.source_file_id` 切换（包括 `null ↔ 非 null` 的卸载 / 挂载）|

**派工顺序**（整体 P0 约 4-6 人日）：
1. **先行条件（不算本文档工程量）**：chart_* 资产层 P0 入库跑通——否则 hybrid read 拼不出大纲。
2. **Day 1**：§6 `qc_finding_feedback` DDL + §3.5/3.6 反馈 CRUD 端点 + §3.1 `get_review_detail` 后端 hybrid 拼装服务。
3. **Day 2**：§2 TS types + `/chart-qc/reviews/[id]/page.tsx` 三栏骨架 + §3.2.1/3.2.2 PDF per-run 端点。
4. **Day 3**：§5 L3 quote 搜索高亮 + L5 降级提示 + §8.4b 程序化多 PDF 切换 + URL 深链。
5. **Day 4**：§8.3 验收 + 反馈写入事务 + ACL 回归 + 现有导出端点回归测试（确保不受影响）。
6. **Day 5**（buffer）：bugfix / 真实病历联调 / 投影字段对齐。
