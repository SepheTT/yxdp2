"""Consolidated medication constants.

Previously these keyword lists were duplicated across:
- extract_patient_facts.py
- retrieve_evidence.py
- assess_findings_with_llm.py
- rule_engine.py
- bind_evidence.py
- client.py

All modules should import from here instead of maintaining local copies.
"""
from __future__ import annotations

# ─── Medication Names ─────────────────────────────────────────────────
# Common Chinese generic drug names used for text matching in medical records.

ANTIPLATELET_MEDICATIONS = [
    "阿司匹林",
    "氯吡格雷",
    "替格瑞洛",
    "替罗非班",
    "依替巴肽",
    "双联抗血小板",
]

ANTICOAGULANT_MEDICATIONS = [
    "华法林",
    "利伐沙班",
    "达比加群",
    "依诺肝素",
    "肝素",
    "低分子肝素",
    "那屈肝素",
]

STATIN_MEDICATIONS = [
    "阿托伐他汀",
    "瑞舒伐他汀",
    "辛伐他汀",
    "普伐他汀",
    "匹伐他汀",
    "依洛尤单抗",
    "阿利西尤单抗",
]

PPI_MEDICATIONS = [
    "PPI",
    "ppi",
    "质子泵抑制剂",
    "泮托拉唑",
    "奥美拉唑",
    "兰索拉唑",
    "艾司奥美拉唑",
    "雷贝拉唑",
]

NEUROPROTECTIVE_MEDICATIONS = [
    "丁苯酞",
    "依达拉奉右莰醇",
    "依达拉奉右崁醇",
    "银杏叶提取物",
    "银杏注射液",
    "尤瑞克林",
    "依达拉奉",
]

ANTIBIOTIC_MEDICATIONS = [
    "头孢",
    "左氧氟沙星",
    "哌拉西林",
    "甲硝唑",
    "阿奇霉素",
    "万古霉素",
    "美罗培南",
    "亚胺培南",
    "莫西沙星",
]

CARDIOVASCULAR_MEDICATIONS = [
    "氨氯地平",
    "厄贝沙坦",
    "缬沙坦",
    "美托洛尔",
    "硝酸甘油",
    "阿托品",
    "比索洛尔",
    "沙库巴曲缬沙坦",
]

METABOLIC_MEDICATIONS = [
    "胰岛素",
    "二甲双胍",
    "格列美脲",
    "格列齐特",
    "达格列净",
    "恩格列净",
]

THROMBOLYTIC_MEDICATIONS = [
    "溶栓",
    "rt-pa",
    "rt-PA",
    "阿替普酶",
    "尿激酶",
    "替奈普酶",
]

# Unified keyword list for backward compatibility
MEDICATION_KEYWORDS = (
    ANTIPLATELET_MEDICATIONS
    + ANTICOAGULANT_MEDICATIONS
    + STATIN_MEDICATIONS
    + PPI_MEDICATIONS
    + NEUROPROTECTIVE_MEDICATIONS
    + ANTIBIOTIC_MEDICATIONS
    + CARDIOVASCULAR_MEDICATIONS
    + METABOLIC_MEDICATIONS
    + THROMBOLYTIC_MEDICATIONS
)


# ─── Lab Keywords ─────────────────────────────────────────────────────

LAB_KEYWORDS = [
    "wbc", "hgb", "hb", "plt", "crp", "pct", "inr", "pt", "aptt",
    "d-二聚体", "肌酐", "尿素", "egfr", "alt", "ast", "tbil", "alb",
    "na+", "k+", "血糖", "糖化", "ldl", "tc", "tg", "肌钙蛋白", "bnp",
    "降钙素原", "白细胞", "血红蛋白", "血小板",
]

VITAL_KEYWORDS = [
    "血压", "bp", "心率", "hr", "体温", "呼吸", "spo2", "氧饱和度", "脉搏",
]

IMAGING_KEYWORDS = [
    "ct", "mri", "mra", "cta", "dwi", "影像", "超声", "胸片", "头颅", "造影",
]

PROCEDURE_KEYWORDS = [
    "手术", "介入", "溶栓", "取栓", "机械通气", "透析", "穿刺", "置管", "支架", "插管",
]

COURSE_KEYWORDS = [
    "病程", "病情", "复查", "随访", "转归", "入院", "出院", "治疗", "调整", "医嘱",
]


# ─── Medication Alias Map ────────────────────────────────────────────
# Maps common medication names to their known aliases for search expansion.

MEDICATION_ALIASES: dict[str, list[str]] = {
    "阿司匹林": ["拜阿司匹灵", "乙酰水杨酸", "aspirin"],
    "氯吡格雷": ["波立维", "帅信", "clopidogrel"],
    "替格瑞洛": ["倍林达", "ticagrelor"],
    "阿托伐他汀": ["立普妥", "阿乐", "atorvastatin"],
    "瑞舒伐他汀": ["可定", "rosuvastatin"],
    "华法林": ["warfarin"],
    "利伐沙班": ["拜瑞妥", "rivaroxaban"],
    "达比加群": ["泰毕全", "dabigatran"],
    "泮托拉唑": ["潘妥洛克", "pantoprazole"],
    "奥美拉唑": ["洛赛克", "omeprazole"],
    "兰索拉唑": ["达克普隆", "lansoprazole"],
    "艾司奥美拉唑": ["耐信", "esomeprazole"],
    "依诺肝素": ["克赛", "enoxaparin"],
    "丁苯酞": ["恩必普", "butylphthalide"],
}
