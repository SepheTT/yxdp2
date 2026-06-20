#!/usr/bin/env python3
from __future__ import annotations
import sqlite3
from pathlib import Path

ENC_ID = "ENC-IP-FIXTURE0001"
RULE_EXPORT_ALIGNED_ENC_ID = "ENC-RULE-EXPORT-FIXTURE0001"
RULE_EXPORT_DAILY_FEE_CODE = "011102030020000"
RULE_EXPORT_DAILY_FEE_NAME = "住院诊查费（临床药学）"
RULE_EXPORT_DAILY_RULE_ID = "MI-371500-011102030020000-FREQ-DAILY-1"


def build_enc(path: Path) -> None:
    Path(path).unlink(missing_ok=True)
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE patient(patient_id TEXT, gender TEXT, age INTEGER);
        CREATE TABLE encounter(encounter_id TEXT, patient_id TEXT, encounter_type TEXT);
        CREATE TABLE fee_item(fee_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
            unit_price REAL, quantity REAL, amount REAL, occurrence_time TEXT, refund_flag INTEGER);
        CREATE TABLE order_item(order_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
            order_time TEXT, status TEXT);
        CREATE TABLE evidence_chunk(chunk_id TEXT, evidence_id TEXT, encounter_id TEXT,
            chunk_type TEXT, chunk_title TEXT, chunk_text TEXT, source_table TEXT);
        """
    )
    c.execute("INSERT INTO patient VALUES('PAT-FX','男',40)")
    c.execute("INSERT INTO encounter VALUES(?, 'PAT-FX','IP')", (ENC_ID,))
    rows = [
        ("F1", ENC_ID, "P-OK", "彩超心脏", 240.0, 1, 240.0, "2026-03-28 10:00:00", 0),
        ("F2", ENC_ID, "P-OVER", "超限检查项目", 300.0, 1, 300.0, "2026-03-28 11:00:00", 0),
        ("F3", ENC_ID, "G-FEM", "产前常规检查", 50.0, 1, 50.0, "2026-03-28 12:00:00", 0),
        ("F4a", ENC_ID, "R-DUP", "重复收费项目", 5.0, 1, 5.0, "2026-03-29 08:00:00", 0),
        ("F4b", ENC_ID, "R-DUP", "重复收费项目", 5.0, 1, 5.0, "2026-03-29 09:00:00", 0),
        ("F4c", ENC_ID, "R-DUP", "重复收费项目", 5.0, 1, 5.0, "2026-03-29 10:00:00", 0),
        ("F5", ENC_ID, "C-CLIN", "C-反应蛋白测定", 9.0, 1, 9.0, "2026-03-28 13:00:00", 0),
        ("F6", ENC_ID, "P-MULTI", "多阈值项目", 6.0, 1, 6.0, "2026-03-28 14:00:00", 0),  # 兄弟规则案例
        ("F7", ENC_ID, "A-CHILD", "儿童专用项目", 20.0, 1, 20.0, "2026-03-28 15:00:00", 0),  # 年龄降级案例
        ("F8a", ENC_ID, "S-ADDON", "加收重复项目", 8.0, 1, 8.0, "2026-03-30 08:00:00", 0),
        ("F8b", ENC_ID, "S-ADDON", "加收重复项目", 8.0, 1, 8.0, "2026-03-30 09:00:00", 0),
    ]
    c.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        ("CHK1", "EV-FEE-FX-POVER", ENC_ID, "fee_item", "超限检查项目", "费用；超限检查项目；检查费；300", "fee_item"),
        ("CHK2", "EV-NOTE-FX-CRP", ENC_ID, "note_section", "现病史",
         "患者入院，行C-反应蛋白测定，无感染或炎症性疾病普查指征。", "note_section"),
        ("CHK3", "EV-FEE-FX-RDUP", ENC_ID, "fee_item", "重复收费项目", "费用；重复收费项目；治疗费；5", "fee_item"),
        ("CHK4", "EV-NOTE-FX-SEX", ENC_ID, "note_section", "体格检查", "男性患者，产前常规检查与病情不符。", "note_section"),
        ("CHK5", "EV-FEE-FX-MULTI", ENC_ID, "fee_item", "多阈值项目", "费用；多阈值项目；检查费；6", "fee_item"),
    ]
    c.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    c.commit(); c.close()


def build_rule_export_aligned_enc(path: Path) -> None:
    """Build a tiny ENC fixture that is aligned to the bundled rule_export.db.

    The standard test fixture intentionally uses a synthetic rule database. This
    fixture exercises the production-like bundled rule export by using an item
    code that exists there and deterministically triggers one daily-repeat rule.
    """
    Path(path).unlink(missing_ok=True)
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE patient(patient_id TEXT, gender TEXT, age INTEGER);
        CREATE TABLE encounter(encounter_id TEXT, patient_id TEXT, encounter_type TEXT);
        CREATE TABLE fee_item(fee_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
            unit_price REAL, quantity REAL, amount REAL, occurrence_time TEXT, refund_flag INTEGER);
        CREATE TABLE order_item(order_item_id TEXT, encounter_id TEXT, mi_code TEXT, item_name TEXT,
            order_time TEXT, status TEXT);
        CREATE TABLE evidence_chunk(chunk_id TEXT, evidence_id TEXT, encounter_id TEXT,
            chunk_type TEXT, chunk_title TEXT, chunk_text TEXT, source_table TEXT);
        """
    )
    c.execute("INSERT INTO patient VALUES('PAT-RULE-FX','男',40)")
    c.execute("INSERT INTO encounter VALUES(?, 'PAT-RULE-FX','IP')", (RULE_EXPORT_ALIGNED_ENC_ID,))
    rows = [
        (
            "F-RULE-DAILY-1",
            RULE_EXPORT_ALIGNED_ENC_ID,
            RULE_EXPORT_DAILY_FEE_CODE,
            RULE_EXPORT_DAILY_FEE_NAME,
            10.0,
            1,
            10.0,
            "2026-03-28 09:00:00",
            0,
        ),
        (
            "F-RULE-DAILY-2",
            RULE_EXPORT_ALIGNED_ENC_ID,
            RULE_EXPORT_DAILY_FEE_CODE,
            RULE_EXPORT_DAILY_FEE_NAME,
            10.0,
            1,
            10.0,
            "2026-03-28 10:00:00",
            0,
        ),
    ]
    c.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        (
            "CHK-RULE-DAILY-FEE",
            "EV-RULE-EXPORT-DAILY-FEE",
            RULE_EXPORT_ALIGNED_ENC_ID,
            "fee_item",
            RULE_EXPORT_DAILY_FEE_NAME,
            f"费用；{RULE_EXPORT_DAILY_FEE_NAME}；编码{RULE_EXPORT_DAILY_FEE_CODE}；2026-03-28 当日两次收费",
            "fee_item",
        ),
    ]
    c.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    c.commit(); c.close()


def build_rules(path: Path) -> None:
    Path(path).unlink(missing_ok=True)
    c = sqlite3.connect(path)
    c.executescript(
        """
        CREATE TABLE medical_item(item_code TEXT, item_name TEXT, surcharge_type INTEGER,
            level3_price REAL, level2_price REAL, level1_price REAL, pricing_unit TEXT,
            region_code TEXT, status INTEGER);
        CREATE TABLE medical_item_rule(id TEXT, medical_item_code TEXT, medical_item_name TEXT,
            rule_name TEXT, violation_type TEXT, rule_content TEXT, basis TEXT,
            violation_message TEXT, region_code TEXT, ref_rule_id TEXT, status INTEGER);
        CREATE TABLE drug_rule(id TEXT, rule_name TEXT, drug_code TEXT, drug_name TEXT,
            version TEXT, object_type TEXT, rule_type TEXT, rule_category TEXT,
            region_type TEXT, region_code TEXT, violation_type TEXT, violation_strategy TEXT,
            rule_content TEXT, basis TEXT, violation_message TEXT, effective_date TEXT,
            expiry_date TEXT, drl_file_path TEXT, ref_rule_id TEXT, pre_phase_available TEXT,
            status TEXT, created_at TEXT, updated_at TEXT, prompt TEXT, flag TEXT, batch_no TEXT);
        """
    )
    items = [
        ("P-OK", "彩超心脏", 0, 240.0, 210.0, 190.0, "次", "371500", 1),
        ("P-OK", "彩超心脏(重复码变体)", 0, 999.0, 999.0, 999.0, "次", "371500", 1),  # 非唯一
        ("P-OVER", "超限检查项目", 0, 240.0, 210.0, 190.0, "次", "371500", 1),
        ("G-FEM", "产前常规检查", 0, 50.0, 45.0, 40.0, "次", "371500", 1),
        ("R-DUP", "重复收费项目", 0, 5.0, 5.0, 5.0, "次", "371500", 1),
        ("C-CLIN", "C-反应蛋白测定", 0, 9.0, 9.0, 9.0, "项", "371500", 1),
        ("P-MULTI", "多阈值项目", 0, 4.0, 4.0, 4.0, "项", "371500", 1),
        ("A-CHILD", "儿童专用项目", 0, 20.0, 20.0, 20.0, "次", "371500", 1),
        ("S-ADDON", "加收重复项目", 2, 8.0, 8.0, 8.0, "次", "371500", 1),
    ]
    c.executemany("INSERT INTO medical_item VALUES(?,?,?,?,?,?,?,?,?)", items)
    rules = [
        ("R-POK", "P-OK", "彩超心脏", "限价", "医疗服务项目限定单价收费", "聊城市限价：240元/次", "依据A", "超限", "371500", "", 1),
        ("R-POVER", "P-OVER", "超限检查项目", "限价", "医疗服务项目限定单价收费", "聊城市限价：240元/次", "依据A", "超限", "371500", "", 1),
        ("R-GFEM", "G-FEM", "产前常规检查", "限性别", "医疗服务项目限性别使用", "限女性使用", "依据B", "性别不符", "371500", "MI-0-GENDER-F", 1),
        ("R-RDUP", "R-DUP", "重复收费项目", "重复", "一天内重复收费", "同日不可重复收费", "依据C", "重复", "000000", "MI-0-000000-REPEAT-6H", 1),
        ("R-CLIN", "C-CLIN", "C-反应蛋白测定", "过度检查", "过度检查", "无指征普查", "依据D", "过度检查", "371500", "", 1),
        # 兄弟规则：同项目同违规类型、阈值不同（4 vs 8.4），用于验证 validate 必须按精确 rule_id 复算
        ("R-PM-A", "P-MULTI", "多阈值项目", "限价A", "医疗服务项目限定单价收费", "聊城市限价：4元", "依据E", "超限", "371500", "", 1),
        ("R-PM-B", "P-MULTI", "多阈值项目", "限价B", "医疗服务项目限定单价收费", "聊城市限价：8.4元", "依据E", "超限", "371500", "", 1),
        ("R-CHILD", "A-CHILD", "儿童专用项目", "限儿童", "医疗服务项目限儿童使用", "仅适用于7周岁以下儿童", "依据F", "非儿童使用儿童项目", "371500", "", 1),
        ("R-ADDON", "S-ADDON", "加收重复项目", "重复", "一天内重复收费", "同日不可重复收费", "依据G", "重复", "371500", "", 1),
    ]
    c.executemany("INSERT INTO medical_item_rule VALUES(?,?,?,?,?,?,?,?,?,?,?)", rules)
    c.commit(); c.close()


NOTICE_TEXT = """医保违规认定通知
1. 重复收费项目（项目编码：R-DUP）于2026-03-29当日收费10次，超合理频次，不予支付。
2. CT平扫检查无适应症，属过度检查，应予扣款。
3. 彩超心脏（编码P-OK）单价超标准收费。"""

SAME_INCISION_NOTICE = (
    "患者本次住院【2025-11-26】同时开具【肠粘连松解术,胆囊切除术,"
    "肠粘连松解术,胆囊切除术/肠粘连松解术,胆囊切除术,"
    "肠粘连松解术(上浮10%),胆囊切除术(上浮10%)】属同切口手术，"
    "同台进行应折价收费。"
)

SAME_TYPE_NURSING_NOTICE = "违规描述：〖会阴护理/会阴护理〗与〖一级护理/一级护理〗属同类型项目，已构成项目重复使用。"
CHILD_SURCHARGE_ALIAS_NOTICE = "违规描述：患者的实际年龄为13岁9月3日，但开具了0~7岁使用的Ⅰ级护理-儿童（加收）"


def add_same_type_nursing_reversal_case(enc_path: Path) -> None:
    c = sqlite3.connect(enc_path)
    rows = [
        ("FN1", ENC_ID, "N-PERINEAL", "会阴护理", 10.0, 1, 10.0, "2025-08-24 08:00:00", 0),
        ("FN2", ENC_ID, "N-PERINEAL", "会阴护理", 10.0, 1, 10.0, "2025-08-25 08:00:00", 0),
        ("FN3", ENC_ID, "N-PERINEAL", "会阴护理", 10.0, -2, -20.0, "2025-09-03 15:00:00", 0),
        ("FN4", ENC_ID, "N-LEVEL1", "一级护理", 63.0, 1, 63.0, "2025-08-24 09:00:00", 0),
        ("FN5", ENC_ID, "N-LEVEL1", "一级护理", 63.0, 1, 63.0, "2025-08-25 09:00:00", 0),
    ]
    c.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        ("CHKN1", "EV-FEE-PERINEAL", ENC_ID, "fee_item", "会阴护理",
         "费用；会阴护理；护理费；金额10；后续负向冲销", "fee_item"),
        ("CHKN2", "EV-FEE-LEVEL1", ENC_ID, "fee_item", "一级护理",
         "费用；一级护理；护理费；金额63", "fee_item"),
    ]
    c.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    c.commit(); c.close()


def add_child_surcharge_reversal_case(enc_path: Path, rule_path: Path) -> None:
    enc = sqlite3.connect(enc_path)
    rows = [
        ("FNC1", ENC_ID, "N-CHILD-SUR", "一级护理-儿童（加收）", 12.0, 1, 12.0, "2025-08-07 13:00:00", 0),
        ("FNC2", ENC_ID, "N-CHILD-SUR", "一级护理-儿童（加收）", 12.0, 1, 12.0, "2025-08-08 09:00:00", 0),
        ("FNC3", ENC_ID, "N-CHILD-SUR", "一级护理-儿童（加收）", 12.0, -1, -12.0, "2025-08-09 09:00:00", 0),
        ("FNC4", ENC_ID, "N-CHILD-SUR", "一级护理-儿童（加收）", 12.0, -1, -12.0, "2025-08-09 09:05:00", 0),
    ]
    enc.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        ("CHKC1", "EV-FEE-CHILD-SUR-POS", ENC_ID, "fee_item", "一级护理-儿童（加收）",
         "费用；一级护理-儿童（加收）；护理级别；12", "fee_item"),
        ("CHKC2", "EV-FEE-CHILD-SUR-NEG", ENC_ID, "fee_item", "一级护理-儿童（加收）",
         "费用；一级护理-儿童（加收）；护理级别；-12", "fee_item"),
    ]
    enc.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    enc.commit(); enc.close()

    rule = sqlite3.connect(rule_path)
    rule.execute(
        "INSERT INTO medical_item VALUES(?,?,?,?,?,?,?,?,?)",
        ("N-CHILD-SUR", "一级护理-儿童（加收）", 0, 12.0, 12.0, 12.0, "次", "371500", 1),
    )
    rule.execute(
        "INSERT INTO medical_item_rule VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            "R-CHILD-SUR",
            "N-CHILD-SUR",
            "一级护理-儿童（加收）",
            "儿童护理加收",
            "医疗服务项目限儿童使用",
            "仅适用于7周岁以下儿童",
            "聊城市护理类医疗服务价格项目表",
            "非7周岁以下儿童使用儿童护理加收",
            "371500",
            "",
            1,
        ),
    )
    rule.commit(); rule.close()


def add_same_incision_discount_case(enc_path: Path) -> None:
    c = sqlite3.connect(enc_path)
    rows = [
        ("FS1", ENC_ID, "SURG-GB", "胆囊切除术", 1560.0, 1.0, 1560.0, "2025-11-26 10:00:00", 0),
        ("FS2", ENC_ID, "SURG-GB-UP", "胆囊切除术(上浮10%)", 156.0, 1.0, 156.0, "2025-11-26 10:01:00", 0),
        ("FS3", ENC_ID, "SURG-ADH", "肠粘连松解术", 1730.0, 0.5, 865.0, "2025-11-26 10:02:00", 0),
        ("FS4", ENC_ID, "SURG-ADH-UP", "肠粘连松解术(上浮10%)", 173.0, 0.5, 86.5, "2025-11-26 10:03:00", 0),
    ]
    c.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        ("CHKS1", "EV-FEE-SURG-GB", ENC_ID, "fee_item", "胆囊切除术",
         "费用；胆囊切除术；手术费；数量1；单价1560；金额1560", "fee_item"),
        ("CHKS2", "EV-FEE-SURG-ADH", ENC_ID, "fee_item", "肠粘连松解术",
         "费用；肠粘连松解术；手术费；数量0.5；单价1730；金额865", "fee_item"),
        ("CHKS3", "EV-FEE-SURG-ADH-UP", ENC_ID, "fee_item", "肠粘连松解术(上浮10%)",
         "费用；肠粘连松解术(上浮10%)；数量0.5；单价173；金额86.5", "fee_item"),
    ]
    c.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    c.commit(); c.close()


def add_same_incision_full_price_case(enc_path: Path) -> None:
    c = sqlite3.connect(enc_path)
    rows = [
        ("FSF1", ENC_ID, "SURG-GB", "胆囊切除术", 1560.0, 1.0, 1560.0, "2025-11-26 10:00:00", 0),
        ("FSF2", ENC_ID, "SURG-GB-UP", "胆囊切除术(上浮10%)", 156.0, 1.0, 156.0, "2025-11-26 10:01:00", 0),
        ("FSF3", ENC_ID, "SURG-ADH", "肠粘连松解术", 1730.0, 1.0, 1730.0, "2025-11-26 10:02:00", 0),
        ("FSF4", ENC_ID, "SURG-ADH-UP", "肠粘连松解术(上浮10%)", 173.0, 1.0, 173.0, "2025-11-26 10:03:00", 0),
    ]
    c.executemany("INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)", rows)
    chunks = [
        ("CHKFS1", "EV-FEE-SURG-FULL-GB", ENC_ID, "fee_item", "胆囊切除术",
         "费用；胆囊切除术；手术费；数量1；单价1560；金额1560", "fee_item"),
        ("CHKFS2", "EV-FEE-SURG-FULL-ADH", ENC_ID, "fee_item", "肠粘连松解术",
         "费用；肠粘连松解术；手术费；数量1；单价1730；金额1730", "fee_item"),
    ]
    c.executemany("INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)", chunks)
    c.commit(); c.close()


def write_notice(work_dir, text: str = NOTICE_TEXT) -> None:
    from pathlib import Path
    p = Path(work_dir) / "notice_from_user.txt"
    p.write_text(text, encoding="utf-8")


DRUG_INDICATION_NOTICE = (
    "违规描述：根据《国家基本医疗保险、工伤保险和生育保险药品目录》，"
    "重组人碱性成纤维细胞生长因子限Ⅱ度烧伤。"
    "现开具的药品超出医保限定支付范围。\n"
    "违规类型说明：药品限适应症2026_异地-事中"
)


def add_drug_indication_case(enc_path: Path, rule_path: Path) -> None:
    enc = sqlite3.connect(enc_path)
    enc.execute(
        "INSERT INTO fee_item VALUES(?,?,?,?,?,?,?,?,?)",
        ("FD1", ENC_ID, "XD03-505-2025", "外用重组人碱性成纤维细胞生长因子", 82.35, 1, 82.35, "2026-01-07 09:50:00", 0),
    )
    enc.execute(
        "INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)",
        ("CHKD1", "EV-FEE-DRUG", ENC_ID, "fee_item", "外用重组人碱性成纤维细胞生长因子",
         "费用；外用重组人碱性成纤维细胞生长因子；数量1；单价82.35；金额82.35", "fee_item"),
    )
    enc.commit(); enc.close()

    rule = sqlite3.connect(rule_path)
    rule.execute(
        "INSERT INTO drug_rule VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "DR-IND-XD03-505-2025",
            "重组人碱性成纤维细胞生长因子-超适应症用药",
            "XD03-505-2025",
            "重组人碱性成纤维细胞生长因子",
            "2025",
            "1",
            "1",
            "限适应症",
            "1",
            "000000",
            "超适应症用药",
            "BLOCK",
            "限Ⅱ度烧伤。",
            "国家基本医疗保险、工伤保险和生育保险药品目录（2025年）",
            "限Ⅱ度烧伤。",
            "2026-01-01",
            "2026-12-31",
            "",
            "DR-IND-XD03-484",
            "1",
            "1",
            "2026-02-05",
            "2026-02-05",
            "限Ⅱ度烧伤。",
            "fixture",
            "fixture",
        ),
    )
    rule.commit(); rule.close()


DRUG_CHILD_NOTICE = "违规描述：当前患者信息显示属于儿童人群，处方中存在儿童禁用的药品氨糖美辛肠溶片/氨糖美辛肠溶片"


def add_drug_child_order_case(enc_path: Path, rule_path: Path | None = None, *, include_rule: bool = False) -> None:
    enc = sqlite3.connect(enc_path)
    enc.execute("UPDATE patient SET age = 17 WHERE patient_id = 'PAT-FX'")
    enc.execute(
        "INSERT INTO order_item VALUES(?,?,?,?,?,?)",
        ("OD1", ENC_ID, "DRUG-AMX", "氨糖美辛肠溶片", "2026-03-28 09:00:00", "已开立"),
    )
    enc.executemany(
        "INSERT INTO evidence_chunk VALUES(?,?,?,?,?,?,?)",
        [
            ("CHKDR1", "EV-ORDER-AMX", ENC_ID, "order_item", "医嘱",
             "医嘱；氨糖美辛肠溶片；口服；已开立", "order_item"),
            ("CHKDR2", "EV-NOTE-AGE17", ENC_ID, "note_section", "基本信息",
             "患者年龄17岁，儿童人群。", "note_section"),
        ],
    )
    enc.commit(); enc.close()

    if not include_rule or rule_path is None:
        return
    rule = sqlite3.connect(rule_path)
    rule.execute(
        "INSERT INTO drug_rule VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "DR-AGE-AMX",
            "氨糖美辛肠溶片-儿童禁用",
            "DRUG-AMX",
            "氨糖美辛肠溶片",
            "2025",
            "1",
            "1",
            "年龄禁忌",
            "1",
            "000000",
            "药品儿童禁用",
            "BLOCK",
            "儿童禁用，18岁以下禁用。",
            "氨糖美辛肠溶片药品说明书",
            "儿童禁用。",
            "2026-01-01",
            "2026-12-31",
            "",
            "DR-AGE-AMX",
            "1",
            "1",
            "2026-02-05",
            "2026-02-05",
            "儿童禁用，18岁以下禁用。",
            "fixture",
            "fixture",
        ),
    )
    rule.commit(); rule.close()


CASE_TEXT = """入院记录
现病史：患者因病情需要行重复收费项目相关监测，临床确有指征。
辅助检查：彩超心脏检查，结果未见明显异常。
诊断：待查。"""


def write_case_text(input_dir, text: str = CASE_TEXT) -> None:
    from pathlib import Path
    (Path(input_dir) / "case.parsed.txt").write_text(text, encoding="utf-8")
