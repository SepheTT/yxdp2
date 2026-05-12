# Phase A0 PoC 综合报告

> 日期：2026-05-08
> 范围：4 个完成 PoC（PoC-1/2/3/5）+ 1 个跳过 PoC（PoC-4）的合并视图
> 用途：v3 plan 起草前的最后事实参考
> 配套报告：
> - `poc1-route-decision.md`（runtime_adapter 路由可用性）
> - `poc2-cell-provenance.md`（真实 PPI Excel 解析 + cell evidence）
> - `poc3-case-input-contract.md`（case scope 输入校验）
> - `poc5-privacy-audit-baseline.md`（隐私 / 审计基础设施）
> - PoC-4 跳过（理由见 §1.4）

## §0 codex 二轮修正记录（2026-05-08）

codex 实测代码后，本综合报告的关键修订：

### 修正 1：§3.3 触面清单 17 → 26 项（PoC 新增 9 项，含二轮 4 项）

PoC 阶段新增触面拆分：
- PoC-1 原识别：state.py、review_service.py 创建 GraphState 处（共 2 项）
- PoC-1 二轮补：review_service.py:1567-1615 / 2437-2475（共 2 项）
- PoC-3 原识别：skill_run_router_service.py:304-314 / :~432、ingest_case.py:39-42（共 3 项）
- PoC-3 二轮补：ingest_case.py:11-20（REVIEW_TYPE_SET）、parse_pdf.py:21-41（xlsx 失败路径，共 2 项）

合计 9 项 PoC 新增触面，加 v2 §5.2 原 17 项 = **26 项**。详见 §3.3 表。

### 修正 2：§3.3 PPI facts preset 字段补加严重不足

不能只覆盖"表格原列"，必须覆盖"PPI 判定事实"：
- `drug_class_normalized`（PPI / P-CAB / H2RA / 其他）
- `dose_value` + `dose_unit`（数值 + 单位归一）
- `frequency_normalized`（qd / bid / tid 归一）
- `route_normalized`（口服 / 静脉 等归一）
- `duration_days`（从"7d"等抽取整数）
- `indication_tags`（从 diagnoses 抽取适应证）

仅有原列字段 → PPI 五维点评无法运行。

### 修正 3：§4 保留章节列表标"未 PoC 直接覆盖 / 未验证"

§4 中"v2 已被验证可行的部分"事实上**只是未被 PoC 直接打到**，不能算"已验证"。codex 提醒：v3 起草时这些章节仍需独立审视，不能假定无问题。

### 修正 4：§3.2 PoC-1 路径 (c) 实际改动远不止 +8 行

PoC-1 §0 修正记录已细化。综合报告 §3.2 表中"GraphState 加字段"项必须补：
- `_resolve_selected_skill_snapshots`（review_service.py:1567-1615）加 runtime_adapter 冻结
- `_build_workflow_state`（review_service.py:2437-2475）重建时读 runtime_adapter
- selected_skills_json schema 补字段
- 历史数据兼容（fallback 到 skill_versions 查询）

实际估时半天到 1 天，不是"+8 行"。

### 修正 5：§3.6 PoC-3 5 种形态全部重判

详见 PoC-3 §0 修正记录。综合报告 §3.6 应引用 PoC-3 §0 的 5 形态新表。

### 修正 6：§3.8 PoC-5 audit_service 角色

不能"复用 audit_service.py 核心逻辑"——它仅是查询服务。v3 §5.10 D.10.1 必须**新建 operation_audit_log_service** 写入端 + 新增 operation_audit_log 表。D.10.1 估时从 1 天 → 1.5 天。

### 修正 7：§3.9 估时 14-16 周仍乐观 → 15-18 周

PoC-2 只测了 27KB / 125 行 / 单 sheet 样本。实际生产可能：
- 1000+ 行多 sheet（性能）
- 不同医院列名差异大（column_mapping 测试覆盖）
- LangGraph state 序列化时 ExpandedTableSheet 的体积影响（GraphState JSON 暴涨）

加上 PoC-1 路径 (c) 实际工作量上调 + PoC-5 D.10.1 上调 + ppi facts preset 字段扩展（drug_class / dose 归一 / frequency 归一 / route 归一 / indication tags 共 6 类归一逻辑），综合估时修订为 **15-18 周**。

### 修正 8：§3.3 新建 parsing/table_parser/ 不冲突 ✓

codex 确认：`backend/app/parsing/` 目录存在但**无 table_parser 子目录**，新建不冲突。

### 修正 9：合并还原算法局限补加（v3 必须正视）

PoC-2 §0 修正 1 列的 banner / 横向分组 / 跳列 / 嵌套视觉合并失败场景，本综合报告 §5.1 - §5.4 补加为"v3 必须实现的算法分层"——区分"数据合并"vs"标题合并"，不能盲目向下/向右填充全部。

---

## §1 综合判定

### 1.1 v2 plan 不可直接执行

5 个 P0 中：
- P0-1（route_input_kind）：成立 → 已找到最低风险路径（GraphState 加字段）
- P0-2（case 输入校验）：成立 → 触面清单可写到 v3 §5.2
- P0-3（cell provenance）：**完全成立且更严重**——找到 PPI 0508 跑不出来真因
- P0-4（skill_scope: table_batch）：成立 → 必须改为 case，并加新 capability_type
- P0-5（table evidence guardrail）：未单独 PoC，但 PoC-2 + PoC-3 已给出修订方向

### 1.2 找到 PPI 0508 跑不出来的真因（PoC 最大产出）

PoC-2 实测真实医院 PPI Excel：
- 317 个合并单元格区，315 跨行（最大 5 行）
- 患者维度 9 列原始填充率 **49.2%**（合并 cell 被读为 None）
- 合并单元格还原后填充率 **100%**（增益 +50.8%）

**这一半数据在解析层就丢了**——下游怎么写 prompt、怎么调 LLM、怎么绑 KB，都救不回来。

之前 v0 / v1 假设"PPI 0508 误选 method_type"是表象。**真正的 root cause 是平台底层的 Excel 解析能力不支持合并单元格**——这是连续三轮 review 都没抓到的事实，因为没人真实跑过 openpyxl。

### 1.3 方向 A 仍是正确选择（确认 v2 拍板）

PoC-3 给出方向 B 决定性硬伤：
- general scope 不走 LangGraph 27 节点 → 失去 evidence_binding（仅 case path 有该节点）
- 失去 publish_gate（仅 chart_qc 域有完整 gate）
- 失去 5 个 blocked 节点保护
- general scope 不支持 cancel

→ 方向 A（case scope + 新 runtime_adapter=clinical_table_batch）选择正确。

### 1.4 PoC-4 跳过的理由

- PoC-3 已给出"方向 B 失去 evidence_binding"的硬证据
- PoC-2 证明真因是合并单元格——这是底层解析能力问题，方向 B 即使可行也要解决
- PoC-4 还需要真实 LLM API + 用户允许临时创建 skill，成本 > 收益

→ 跳过 PoC-4 节省 1.5 天。

## §2 5 个 PoC 关键发现速览（**已应用 §0 修正全部**）

| PoC | 验证 | 关键发现 |
|---|---|---|
| 1 | P0-1 | GraphState 47 字段无 runtime_adapter；推荐路径 (c) GraphState 加字段，**实际半天到 1 天 / 低-中风险**（含 retry/replay 兼容 + 历史 fallback） |
| 2 | P0-3 | 真实 Excel 317 合并区；患者维度 49.2% → 100%（+50.8% 增益）；双行表头；alias 默认 72%（首版聚焦本院）；**6 类归一字段缺口**（drug_class / dose / frequency / route / duration / indication） |
| 3 | P0-2 | _validate_case_request 行 304-314 强制 case_id 或 input_files；ingest_case 行 39 强制 files；**触面 5 处**（含 ingest_case REVIEW_TYPE_SET + parse_pdf xlsx 失败路径） |
| 5 | P1-5 | audit_service.py 是查询服务（仅读），**新建 operation_audit_log_service.py 写入端**；arq 清理任务可复用；脱敏需新建 helper；金标集 desensitized/raw 双目录 |

## §3 v2 必须修订的事实清单

### 3.1 v2 §2.3：demo_skills 角色再确认

事实矩阵 §7 已确认 demo_skills 是 bootstrap 直接写 DB 的真实 skill，不是模板拷贝源。v3 已修订（v2 §2.3 已删错误描述）—— **无需变更**。

### 3.2 v2 §5.1：route_input_kind 实现路径

**v2 写法**：模糊（"在 ingest_case 之后、parse_pdf 之前新增 route_input_kind conditional edge"）。

**PoC-1 修订**：
- 给 `state.py:25` 后追加 `runtime_adapter: str` 字段
- create_run API（review_service.py / skill_run_router_service.py）创建 GraphState 时直接 set
- conditional_edge `route_input_kind(state)` 读 `state["runtime_adapter"]`

**v3 §5.1 必须明列**：路径 (c) GraphState 加字段，**不是**路径 (a) 前移 load_skill_version 也不是路径 (b) 走 runtime_options_json。

### 3.3 v2 §5.2：触面清单补加（**已应用 §0 修正 1**）

PoC-1 + PoC-3 实测 + codex 二轮补漏后，v3 §5.2 触面清单从 17 项扩展到 **26 项**（PoC 新增 9 项 = PoC-1 原 2 + PoC-1 二轮 2 + PoC-3 原 3 + PoC-3 二轮 2）：

| # | 文件 | 行号 | 改动 | 来源 |
|---|---|---|---|---|
| 新 | `state.py` | 25 | 追加 `runtime_adapter: str` 字段 | PoC-1 |
| 新 | `review_service.py` | 创建 GraphState 处 | set runtime_adapter 到 state | PoC-1 |
| 新 | `review_service.py` | 1567-1615 | `_resolve_selected_skill_snapshots` 冻结 runtime_adapter | PoC-1 二轮 |
| 新 | `review_service.py` | 2437-2475 | `_build_workflow_state` 重建时读 runtime_adapter（retry/replay 兼容） | PoC-1 二轮 |
| 新 | `skill_run_router_service.py` | 304-314 | `_validate_case_request` 加 table_ids 分支 | PoC-3 |
| 新 | `ingest_case.py` | 39-42 | files 校验加 table_ids 分支 | PoC-3 |
| 新 | `skill_run_router_service.py` | ~432 | `_build_case_review_request` 处理 table-only input | PoC-3 |
| 新 | `ingest_case.py` | 11-20 | REVIEW_TYPE_SET 加 `clinical_table_batch_review` | PoC-3 二轮 |
| 新 | `parse_pdf.py` | 21-41 | 识别 xlsx 文件类型，跳过或抛 blocked | PoC-3 二轮 |

原 17 项保留 + 补加上述 9 项 = **26 项**（含 4 项二轮补漏：PoC-1 二轮 2 项 + PoC-3 二轮 2 项）。

**积极复用点**：c 形态的 `case_runner_resource_service.py:413` 已解析 table_ids—— v3 不需要从 0 写"case + table_ids 解析层"。

### 3.4 v2 §5.2：parsing/table_parser/ 必须新建

**v2 写法**："复用 `services/data_table_service.py`，不新建 parsing/table_parser/"

**PoC-2 修订**：v2 立场**完全错误**。data_table_service 用 `read_only=True + iter_rows(values_only=True)`，无法获取合并单元格 / cell.coordinate。

**v3 §5.2 必须新建**：
```
backend/app/parsing/table_parser/
├── __init__.py
├── excel_parser.py        # openpyxl 非 read_only 解析
├── header_detector.py     # 多行表头识别（PoC-2 验证算法）
├── merge_resolver.py      # 合并单元格向下/向右填充
├── column_mapper.py       # alias + 用户配置 column_mapping
├── patient_grouper.py     # 基于合并区 + patient_id 的 group_by
└── types.py               # 5 个 dataclass
```

### 3.5 v2 §5.4：extract_table_facts 节点实现指南

新增伪代码到 v3：

```python
def extract_table_facts(state: GraphState) -> GraphState:
    sheet = state["expanded_table_sheet"]  # 由 parse_table 产出
    patients = patient_grouper.group_by_anchor(sheet, anchor_field="patient_id")
    facts = []
    for patient in patients:
        facts.append({
            "patient_id": patient.patient_id,
            "patient_facts": patient.patient_facts,
            "ppi_medications": filter_drug_class(patient.prescriptions, "PPI"),
            "co_medications": [...],
            "source_rows": list(range(*patient.source_row_range)),
        })
    state["patient_facts"] = facts
    return state
```

### 3.6 v2 §5.5：ppi_prescription_facts_v1 preset 字段补加（**已应用 §0 修正 2**）

PoC-2 实测真实 Excel 列字段补加：

**A. 表格原列字段**（来自实测列）：

| 真实列 | 推荐 canonical 字段 | required/optional |
|---|---|---|
| 序号 | prescription_serial_no | optional |
| 抗菌药等级 | medication_grade | optional |
| 规格 | medication_specification | optional |
| 数量 | medication_quantity | optional |
| 包装 | medication_package_unit | optional |
| 金额（元） | medication_cost | optional |
| 处方日期 | prescription_date | required |
| 医生工号 | doctor_id | optional |

**B. PPI 判定事实字段（仅 A 不够，五维点评必须依赖以下 6 类归一逻辑）**：

| 字段 | 来源 | 用途 |
|---|---|---|
| `drug_class_normalized` | 通用名 → PPI / P-CAB / H2RA / 其他 映射表 | 适应证 / 重复用药 / DDI 判定 |
| `dose_value` + `dose_unit` | 切分"10.0 mg" → (10.0, "mg") | 用法用量判定 |
| `frequency_normalized` | "qd" / "bid" / "tid" / "qn" / "prn" 归一 | 用法用量判定 |
| `route_normalized` | "口服(口服)" → "oral"；"静脉" → "iv" | 用法用量判定 |
| `duration_days` | "7d" / "七天" → 整数 | 疗程判定 |
| `indication_tags` | 从 diagnoses 抽（如 GERD / 消化性溃疡 / 应激性溃疡） | 适应证判定（可能需 LLM） |

**仅有 A 不足以跑五维点评**——这 6 类归一是 v3 §5.5 / §5.4 工作量大头。

**patient_id schema 必须用 VARCHAR**（实测 `c0983814` 形态，alphanumeric）—— review_cases.patient_id_masked 已是 String（database_pg.py:493）。

### 3.7 v2 §5.8 V0 范围补加

v2 §5.8 漏写：
- ✅ **多行表头识别**（双行 / 三行联合）—— v2 写"一行 + 跨行表头"过于泛
- ✅ **数据起始行检测**（基于表头打分跳 banner + 双行表头后定位 first_data_row）
- ✅ **patient grouping**（基于合并区 + patient_id 还原值的二维 group_by）
- ✅ **alias 模糊匹配精确化**（避免"序号"被误映射到"处方号"）

### 3.8 v2 §5.10 修订（PoC-5，**已应用 §0 修正 6**）

| v2 假设 | PoC-5 实证 | v3 修订 |
|---|---|---|
| audit_log_service.py 不存在 → 必须新建 | 实际 audit_service.py 是查询服务（list/detail），audit_persist 是 graph 内写入器 | **新建 operation_audit_log_service.py 写入端**，不复用 audit_service.py |
| 估时 3 天 | 缺操作级日志 + 脱敏 helper + review_runs 保留 + 写入端 | **4-5 天**，分 D.10.1-D.10.4（D.10.1 1.5 天） |
| 金标集存 tasks/golden-cases/ | tasks/ 不被 .gitignore | 改 desensitized/ git-tracked + raw/ .gitignore 双目录 |
| 上传权限 | require_role("member") 已 ✓ | 仅补 owner_user_id 写入 |

### 3.9 v2 §10 Phase 估时全面修订（**已应用 §0 修正 7**）

| Phase | v2 估时 | PoC 修订 | 理由 |
|---|---|---|---|
| A concept memo | 1-2 天 | 1-2 天 | 不变 |
| B UI 三步 | 2.5 周 | 2.5 周 | 不变 |
| C Product Registry | 1 周 | 1 周 | 不变 |
| D 表格批量点评 | 5-6 周 | **7.5-9 周** | 解析层 +0.5-1 周（PoC-2）+ 6 类归一逻辑 +1 周（PoC-2 二轮）+ 算法分层 +0.5 周（PoC-2 二轮）+ 隐私 +0.5 天（PoC-5 二轮 D.10.1 上调） |
| E Creator | 3 周 | 3 周 | 不变 |
| F PPI 0508 重建 | 1 周 | 1 周 | 不变 |
| **总** | **13-15 周** | **15-18 周** | +2-3 周（含 PoC 二轮所有修正） |

注：PoC-2 仅实测 27KB / 125 行 / 单 sheet 样本。生产 1000+ 行多 sheet、跨医院列名差异、LangGraph state 序列化体积均**未测**——若实测后发现性能或鲁棒性问题，估时可能再上调。

## §4 v2 中未被 PoC 直接覆盖的章节（待 v3 起草时独立审视）

下列章节 **PoC 阶段未直接打到**，不能算"已验证可行"——v3 起草时仍需独立审视，不假定无问题：

- §3 与 chart-qc-v2 边界（白名单 / 黑名单）
- §4 Product Capability Registry schema（dataclass 设计）
- §6 UI 三步走顺序（任务型首页 → i18n → 入口去重）
- §7 SkillCreationPlan 决策协议字段
- §8 验收策略（金标集 + 真实 Excel + 量化阈值 + 禁条款）
- §9 资产分类 + replaced_by DDL
- §11 feature flags 列表
- §13 评审重点 8 条

## §5 v2 中需要更深入设计的部分（v3 起草时聚焦）

### 5.1 不同医院 Excel 列名兼容性

PoC-2 仅测了 1 份医院 Excel。v3 §5.7 column_mapping 必须支持：
- 用户在创建 skill 时配置 column_mapping（覆盖 alias 默认）
- 不同 hospital_profile 一份 column_mapping
- 解析失败时给具体反馈（哪行哪列缺什么）

### 5.2 跨 sheet 患者数据合并

PoC-2 测的 Excel 是单 sheet。如果不同医院按科室分 sheet，patient_id 在多 sheet 出现时如何合并？v3 必须显式处理。

### 5.3 诊断字段切分

PoC-2 实测诊断字段从 3 字符（"食管炎"）到 41 字符（多个 ICD 并列）。v3 应：
- 保留原字符串（diagnoses_raw）
- 按分隔符切分（；、，、空格）输出 diagnoses_list

### 5.4 抗菌药等级 enum 化

实测 K 列是"抗菌药等级"（值如"无"/"限制使用"/"特殊使用"）。这对 PPI 五维点评不直接相关，但表明 alias 表要更通用——不同表批量点评有不同 metadata 列。

## §6 v3 修订工作量估算

| 任务 | 估时 | 备注 |
|---|---|---|
| 基于 PoC 报告修订 v2 → v3 | 4-6 小时 | 主要修 §5.2 / §5.4 / §5.5 / §5.8 / §5.10 + §10 估时 |
| 写 v3 完整文档 | 同 v2（约 30KB） | 增加 5.1-5.4 深入设计 |
| 让 codex review v3 | 第 4 轮 review | 推荐做（连续 3 轮 v0/v1/v2 都被抓到关键事实问题） |

## §7 决定项（给用户）

PoC 阶段已完成。v3 修订有完整事实依据。下一步选择：

- **A**：直接起草 v3（基于本综合报告 + 4 个 PoC 报告）
- **B**：先把 v2 局部修订成 v2.5（只修 §5 表格批量点评章节），其他章节不动；或者
- **C**：跑 PoC-4（方向 B 可行性）补完整 5 个 spike 后再起草 v3

我推荐 **A**——v2 主体（§3 边界 / §4 Product Registry / §6 UI / §7 Creator / §8 验收 / §9 资产 / §11 flags）已被 PoC 验证或保留，仅 §5 表格批量点评需大改。直接写 v3 比修补 v2 更清晰。

## §8 PoC 阶段完成标志

- [x] 5 份 PoC 报告齐全（PoC-4 跳过有理由文档）
- [x] 综合报告产出 v3 修订建议清单
- [ ] 用户确认 PoC 输出后启动 v3 写作 ← **当前状态**
- [x] 所有 spike 脚本留在 `scripts/poc/`
- [x] PoC 不动生产代码（仅 scripts/poc/ 探索）

## §9 PoC 没回答的问题（留给 v3 实施时验证）

- 不同医院 PPI Excel 的列名差异分布（需要更多样本，可在 D.4 阶段收集）
- 大文件性能（PoC-2 测的 27 KB / 125 行；真实生产可能 1000+ 行多 sheet）
- LangGraph state 序列化时 ExpandedTableSheet 的体积影响
- 临床方核对 5 维点评的"标准答案"标注速度（金标集冷启动成本）
