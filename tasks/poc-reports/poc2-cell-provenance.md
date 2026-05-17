# PoC-2：Cell Provenance 报告

> 日期：2026-05-08
> 验证 v2 P0-3：parse_table 复用 `data_table_service` 是否能满足 cell evidence
> 数据来源：`/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx`（27.0 KB，真实医院 Q1 PPI 处方点评表）
> 脚本：`scripts/poc/poc2_cell_provenance.py`

## §0 codex 二轮修正记录（2026-05-08）

codex 实测 PoC 脚本 + 代码核对，确认主体结论成立但发现以下薄弱事实：

### 修正 1：还原算法局限（§3.1 / §6 v3 实施指南）

`scripts/poc/poc2_cell_provenance.py:164-175` 的 `fill_down_merged_cells()` 把 anchor 复制到整个矩形合并区——对以下场景**会把"标题/分组名"误当字段值**：
- banner 行（如第 1 行"处方点评工作表"跨整 18 列）
- 横向分组表头（"患者维度" / "药品维度" 跨多列的二级分组）
- 跳列语义（如"若属于本科室合并到下一行"）
- 嵌套视觉表头（双行表头 + 内嵌分组）

虽然 Excel 真正交叉合并通常不允许，但**视觉交叉/跳列合并的语义失败仍存在**。v3 实施时还原算法必须区分"数据合并"（向下还原）vs "标题/分组合并"（保留为 header_only，不进数据区）。

### 修正 2：双行表头算法乐观（§4 / §5）

`scripts/poc/poc2_cell_provenance.py:86-125,213-239` 的检测：
- 仅扫前 6 行
- score >= 0.5 阈值
- 对**其他医院 PPI 表过于乐观**

v3 实施时需要更鲁棒检测：基于 cell 格式 / 字体 / 边框 / 单元格背景色等可视属性，而不只是中文密度 + 数字密度打分。

### 修正 3：ppi_prescription_facts_v1 字段补加严重不足（§6.3）

PoC-2 只补了"表格原列字段"（prescription_serial_no / medication_grade / specification 等），**没有覆盖 PPI 判定所需的"判定事实"**。v3 必须额外补加：

- `drug_class_normalized`：PPI / P-CAB / H2RA / 其他（核心，五维点评依据）
- `dose_value` + `dose_unit`：数值 + 单位归一（实测列 O 是"10.0 mg"形态，必须切分）
- `frequency_normalized`：qd / bid / tid / qn / prn 等归一（实测列 P 是"qd"形态）
- `route_normalized`：口服 / 静脉 / 肌注 / 外用 等归一（实测列 Q 是"口服(口服)"，含括号冗余）
- `duration_days`：从"7d"或"七天"等抽取整数
- `indication_tags`：从 diagnoses 抽取 PPI 适应证标签（消化性溃疡 / GERD / 应激性溃疡 / Hp根除）—— 这一项可能需要 LLM

**仅有原列字段 → PPI 五维点评（适应证 / 药物选择 / 重复用药 / 用法用量 / DDI）无法运行**。这是 v3 §5.5 / §5.4 必须正视的事实。

### 修正 4：patient_id VARCHAR 判断成立 ✓

实测：`backend/app/core/database_pg.py:493` `review_cases.patient_id_masked` 是 String 列，不是 INTEGER。PoC-2 §4 结论成立。

---

## §1 真实 Excel 形态实测

### 1.1 全局
- 文件大小：27.0 KB
- Sheet 数：1（"处方点评工作表"）
- 维度：125 行 × 18 列

### 1.2 合并单元格统计（震撼数据）

- **合并单元格区数：317 个**
- 跨行 > 1 区数：**315 个**（最大 5 行）
- 跨列 > 1 区数：2 个（其中 1 个是第 1 行 banner "处方点评工作表"跨整行）

意味着：**这是一份高度结构化、患者级 + 药品级双层维度的表格**——单纯按行扫描会丢失患者维度。

### 1.3 双行表头（v2 假设 1 行表头错）

第 1 行：banner "处方点评工作表"（跨整行合并）
**第 2 行**（9 非空，100% 中文）：序号 | 处方日期 | 处方号 | 患者ID | 性别 | 年龄 | 科室 | 医生工号 | 诊断
**第 3 行**（9 非空，100% 中文）：通用名称 | 抗菌药等级 | 规格 | 数量 | 包装 | 剂量 | 给药频次 | 给药途径 | 金额（元）

**18 列 = 患者维度 9 列（A-I）+ 药品维度 9 列（J-R）**，错位互补。

### 1.4 数据模式（关键洞察）

每个患者占 1-N 行：
- 首行（如第 4 行）：A-I 患者维度有值 + J-R 第 1 种药品
- 后续行（如第 5 行）：A-I 是 **合并单元格（None 但属于上面合并区）** + J-R 第 2 种药品

**未还原合并单元格时**：
- 患者维度 9 列原始填充率 = **49.2%**（因为只有第一行有值，后续行是合并的"空 cell"）
- 药品维度 9 列原始填充率 = **100%**

**还原合并单元格后**：
- 患者维度填充率 = **100%**（向下填充原值）
- 增益 = **+50.8%**

→ **PPI 0508 之前跑不出来的真因找到了**：现有 `data_table_service.py:import_excel_as_table()` 用 `read_only=True + iter_rows(values_only=True)`，**直接把合并单元格的非 anchor cell 读为空**——一半的患者维度 facts 在数据层就丢失了，下游怎么跑也跑不出 PPI 五维。

## §2 验证 P0-3：v2 §5.2 假设是否成立

### 2.1 P0-3 完全成立

reviewer 的判断：
> 现有 `data_table_service` 用 `load_workbook(..., read_only=True)` 和 `iter_rows(values_only=True)`，未保存原始坐标、合并区域、单元格级 provenance

**实测证据**：
- 真实 Excel 有 317 个合并单元格区
- 不还原合并单元格 → 患者维度数据 49.2% 缺失
- 不保存 `cell.coordinate / merged_from` → 无法做 cell evidence 跳回原表格

### 2.2 v2 §5.2 修订要求

v2 §5.2 写"复用 `services/data_table_service.py:import_excel_as_table()`"——**必须修订**。事实是：

| 现有 data_table_service 能做 | 不能做 |
|---|---|
| ✓ 把 xlsx/csv 行级数据导入 PG 动态表 | ✗ 保留 cell.coordinate |
| ✓ sheet_name 列 | ✗ 识别 merged_cells.ranges |
| ✓ column_names | ✗ 双行表头联合识别 |
| ✓ row_count | ✗ 合并单元格还原（向下/向右填充） |
| | ✗ 中文列名 alias 映射（用户面 column_mapping） |

→ **v3 必须新建 `backend/app/parsing/table_parser/`**（v2 §5.2 错误反对该结论）。现有 data_table_service 可作为最终 PG 落地层（保存还原后的扁平结构），**但解析层必须新写**。

## §3 推荐数据模型（基于 PoC 真实输出）

### 3.1 解析层数据结构

```python
@dataclass
class TableCellProvenance:
    """单 cell 的 provenance，用于 evidence anchor。"""
    sheet_name: str
    row_idx: int           # 1-based
    col_idx: int           # 1-based
    col_letter: str        # "A" / "B" / ...
    raw_value: Any
    merged_from: Optional[Tuple[int, int]] = None  # 若属于合并区，源 cell (anchor_row, anchor_col)
    canonical_field: Optional[str] = None  # ppi_prescription_facts_v1 字段名

@dataclass
class TableHeaderInfo:
    sheet_name: str
    header_row_indices: List[int]              # 实测 [2, 3]
    combined_column_text: Dict[int, str]       # col_idx → "处方日期" / "通用名称"
    column_mapping: Dict[int, str]             # col_idx → canonical_field（已映射）
    unmapped_columns: List[Tuple[int, str]]    # 未映射列，用户在 skill 配置补

@dataclass
class ExpandedTableSheet:
    sheet_name: str
    header: TableHeaderInfo
    merged_ranges: List[MergedRange]
    data_rows: List[List[TableCellProvenance]]   # 已合并还原后的扁平 cell
    raw_max_row: int
    raw_max_col: int
```

### 3.2 业务层（patient grouping）

```python
@dataclass
class TablePrescription:
    """单条药品记录（一行）。"""
    medication_raw_name: str
    drug_class: Optional[str]            # 用 alias 表归类
    dose: Optional[str]
    frequency: Optional[str]
    route: Optional[str]
    source_row_idx: int
    source_cells: List[TableCellProvenance]

@dataclass
class TablePatient:
    """患者级 facts，含 1-N 个处方。"""
    patient_id: str
    visit_id: Optional[str]
    patient_facts: Dict[str, Any]         # 患者维度（性别/年龄/科室/诊断 等，合并单元格还原后）
    prescriptions: List[TablePrescription]
    source_row_range: Tuple[int, int]     # (min_row, max_row)，覆盖该患者的所有原始行
```

### 3.3 持久化建议

不动 `skill_data_tables` 表（保留作为 raw 入口）。新增：
- `table_cell_provenance` 表（独立存储 cell 级 provenance）：`run_id / sheet_name / row_idx / col_idx / col_letter / raw_value / merged_from_row / merged_from_col / canonical_field`
- 或者更简单：在 LangGraph state 里保留 ExpandedTableSheet JSON，不入库（每次跑重新解析）

## §4 列名 alias 映射实测

### 4.1 默认 alias 表覆盖率：72.2%（13/18 列）

**已映射**（13 列）：
| 列 | 表头 | canonical |
|---|---|---|
| B | 处方日期 | prescription_date |
| C | 处方号 | prescription_id |
| D | 患者ID | patient_id |
| E | 性别 | sex |
| F | 年龄 | age |
| G | 科室 | department |
| H | 医生工号 | doctor |
| I | 诊断 | diagnoses |
| J | 通用名称 | raw_name |
| O | 剂量 | dose |
| P | 给药频次 | frequency |
| Q | 给药途径 | route |
| A | 序号 | prescription_id（**误命中**，alias 模糊匹配 bug） |

**未映射**（5 列，需要 v3 alias 表扩展）：
- K: 抗菌药等级 → 推荐 alias `drug_class` 或新增 `drug_grade`
- L: 规格 → 新增 `specification` 或合并入 dose
- M: 数量 → 新增 `quantity` / `package_count`
- N: 包装 → 新增 `package_unit`
- R: 金额（元） → 新增 `price` / `cost`

### 4.2 alias 匹配 bug

"序号"被误映射到 `prescription_id`——因为 "号" 单字在 "处方号" alias 中。需精确化匹配（如要求完整 token 或最小长度阈值）。

### 4.3 v3 §5.5 ppi_prescription_facts_v1 preset 字段调整

基于实测，preset 应增加：
- `prescription_serial_no`（序号）
- `medication_grade`（抗菌药等级）
- `medication_specification`（规格）
- `medication_quantity`（数量）
- `medication_package_unit`（包装）
- `medication_cost`（金额）

且 `patient_id` 列实测是 `c0983814` 形态（8 字符 alphanumeric）——**schema 用 VARCHAR 不能用 INTEGER**。

## §5 v2 §5.8 V0 范围聚焦的实证

### 5.1 v2 V0 必交付能力 - 验证

| v2 §5.8 必交付 | PoC-2 实证 | 状态 |
|---|---|---|
| xlsx 双格式 | ✓ 真实 Excel 解析成功 | OK |
| 单 sheet | ✓ 该文件 1 sheet | OK |
| 一行表头 | ✗ **实际是双行表头** | **必须扩展为多行表头** |
| **合并单元格还原** | ✓ +50.8% 填充率增益证明必要 | OK（必交付，证实 v2 立场对） |
| 中文列名 alias | ✓ 默认 72.2%；扩展 alias 后可达 95%+ | OK |
| 空行过滤 | (未测) | 需补 |
| 患者多键分组 fallback | ✓ patient_id 是 c0983814 形态，需 fallback 到 prescription_id 时仍可分组 | OK |
| 三元组 evidence anchor | ✓ openpyxl 提供 row + col + sheet_name + cell.coordinate | OK |

### 5.2 v2 §5.8 漏写的必交付项

PoC-2 实测发现 v2 §5.8 必须补加：
- **跨行表头识别**（双行 / 三行联合）—— v2 §5.8 写"一行表头与跨行表头"过于泛
- **数据起始行检测**（基于表头打分跳过 banner + 双行表头后定位 first_data_row）
- **patient grouping 算法**：基于"合并单元格 + patient_id 还原值"的二维 group_by
- **alias 模糊匹配精确化**（避免"序号"→"处方号"这种 bug）

## §6 对 v3 的影响（修订建议）

### 6.1 v3 §5.2 触面清单必须修订

**删除**：`复用 services/data_table_service.py:import_excel_as_table()` 这个错误立场

**新增**：
- `backend/app/parsing/table_parser/__init__.py`（新建模块）
- `backend/app/parsing/table_parser/excel_parser.py`：openpyxl 非 read_only 解析
- `backend/app/parsing/table_parser/header_detector.py`：多行表头识别（PoC-2 验证的 detect_multi_row_header 算法）
- `backend/app/parsing/table_parser/merge_resolver.py`：合并单元格还原（向下/向右填充）
- `backend/app/parsing/table_parser/column_mapper.py`：alias + 用户配置 column_mapping
- `backend/app/parsing/table_parser/patient_grouper.py`：基于合并区 + patient_id 的 group_by
- `backend/app/parsing/table_parser/types.py`：4 个 dataclass（TableCellProvenance / TableHeaderInfo / ExpandedTableSheet / TablePatient / TablePrescription）

### 6.2 v3 §5.4 extract_table_facts 节点实现指南

```python
def extract_table_facts(state: GraphState) -> GraphState:
    # 1. 加载 ExpandedTableSheet（已由 parse_table 节点产出）
    sheet = state["expanded_table_sheet"]

    # 2. patient grouping
    patients = patient_grouper.group_by_anchor(
        sheet, anchor_field="patient_id"
    )

    # 3. 转 ppi_prescription_facts_v1 形态
    facts = []
    for patient in patients:
        facts.append({
            "patient_id": patient.patient_id,
            "patient_facts": patient.patient_facts,
            "ppi_medications": filter_drug_class(patient.prescriptions, "PPI"),
            "co_medications": [...],
            "source_rows": list(range(*patient.source_row_range)),
        })

    state["patient_facts"] = facts  # 复用现有 GraphState 字段
    return state
```

### 6.3 v3 §5.5 ppi_prescription_facts_v1 preset 字段补加（**已应用 §0 修正 3**）

manifest.json 的 required_facts / optional_facts / derived_facts 需补两组：

**A. 表格原列字段**（直接来自实测 Excel 列）：
- `prescription_serial_no`
- `medication_grade`
- `medication_specification`
- `medication_quantity`
- `medication_package_unit`
- `medication_cost`
- `prescription_date`
- `doctor_id`

**B. PPI 判定事实字段（6 类归一逻辑，PPI 五维点评依赖）**：
- `drug_class_normalized`：通用名 → PPI / P-CAB / H2RA / 其他（适应证 / 重复用药 / DDI 必需）
- `dose_value` + `dose_unit`：切分"10.0 mg" → (10.0, "mg")（用法用量必需）
- `frequency_normalized`：qd / bid / tid / qn / prn 归一（用法用量必需）
- `route_normalized`：口服 / 静脉 / 肌注 等归一（用法用量必需）
- `duration_days`：从"7d"/"七天"抽取整数（疗程必需）
- `indication_tags`：从 diagnoses 抽取适应证标签 GERD / 消化性溃疡 / 应激性溃疡 / Hp根除（适应证必需，可能需 LLM）

**仅有 A 不能跑 PPI 五维点评**——B 是 §5 估时大头（约 +1 周，含归一规则与 LLM prompt 工程）。

### 6.4 v3 §10 Phase D 估时修订

v2 D.4 parse_table 节点（含合并单元格还原 + 列映射）原估 **1.5 周**。
PoC-2 证明工作量更大：
- table_parser 新模块（6 个文件）
- 多行表头识别 + alias 精确化 + 合并还原 + patient grouping 各自要写
- 估时修订为 **2-2.5 周**

## §7 残留疑问（非 PoC-2 范围，但 v3 必须回答）

- 不同医院 Excel 列名差异如何兼容？是否每个 hospital_profile 一份 column_mapping？
- 跨 sheet 的患者数据合并（如不同科室分 sheet）如何处理？
- 抗菌药等级 ("无" / "限制使用" / "特殊使用") 的 enum 化对 PPI 五维点评是否必要？
- 诊断字段长度变化大（3 字符到 41 字符），如何切分多个 ICD？

## §8 PoC-2 结论速览

1. **P0-3 完全成立**：现有 importer 不能用作 v3 解析层
2. **真因找到**：PPI 0508 跑不出来 = 患者维度 49.2% 数据在合并单元格里被读成 None
3. **必须新建** `parsing/table_parser/`（v2 §5.2 立场错）
4. **双行表头是真实形态**，alias 默认 72.2% 命中率（首版聚焦本院表格族，跨医院鲁棒性未测）
5. **简单合并还原算法对"单层 patient 维度向下合并"已验证可用**；但对 banner / 横向分组表头 / 跳列语义 / 嵌套视觉表头**会把"标题/分组名"误当字段值**——v3 必须实现分层算法（详见 §0 修正 1）
6. **PPI 判定事实字段缺口（§0 修正 3）**：仅补"表格原列字段"不够，五维点评需要 drug_class / dose / frequency / route 归一 + duration_days + indication_tags 共 6 类归一逻辑，估时 +1 周
7. v3 §5 估时 **+1.5-2 周**（解析层 +0.5-1 周 + 6 类归一 +1 周 + 算法分层 +0.5 周）
