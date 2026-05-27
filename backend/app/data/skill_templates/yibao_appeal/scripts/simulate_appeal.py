#!/usr/bin/env python3
from __future__ import annotations

from typing import Any

LABEL = "模拟申诉理由，仅供医生训练/参考，不代表已核实事实"


def _text(value: Any) -> str:
    return str(value or "").replace("\n", " ").strip()


def _haystack(*values: Any) -> str:
    return " ".join(_text(value) for value in values if _text(value))


def _existing_simulated_argument(item: dict[str, Any]) -> dict[str, Any] | None:
    raw = item.get("simulated_argument")
    if isinstance(raw, dict):
        text = _text(raw.get("text"))
        if text:
            materials = raw.get("materials")
            return {
                "label": _text(raw.get("label")) or LABEL,
                "template_type": _text(raw.get("template_type")) or "model_supplied",
                "text": text,
                "materials": materials if isinstance(materials, list) else [],
            }
    if isinstance(raw, str) and _text(raw):
        return {"label": LABEL, "template_type": "model_supplied", "text": _text(raw), "materials": []}
    return None


def should_generate_for(item: dict[str, Any]) -> bool:
    support = _text(item.get("support_status"))
    evidence = item.get("evidence") if isinstance(item.get("evidence"), list) else []
    return support == "insufficient_info" and not evidence


def simulated_argument_for_item(
    item: dict[str, Any],
    notice_point: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Generate a clearly labeled training-only appeal draft for no-evidence points."""
    if not should_generate_for(item):
        return None
    existing = _existing_simulated_argument(item)
    if existing:
        return existing

    point = notice_point or {}
    alleged_item = _text(item.get("alleged_item") or point.get("alleged_item") or item.get("target_item") or "该项目")
    raw_notice = _text(point.get("raw_text") or item.get("violation_point") or item.get("alleged_reason"))
    violation_type = _text(point.get("alleged_violation_type") or item.get("violation_type") or item.get("rule_name"))
    text = _haystack(alleged_item, raw_notice, violation_type)

    if any(k in text for k in ("追溯码", "上传", "未上传", "超时", "及时性", "完整性", "规范性")):
        return {
            "label": LABEL,
            "template_type": "trace_code_upload",
            "text": (
                f"可按以下方向核实：若院端能够补充{alleged_item}相关追溯码扫码记录、上传流水、补传记录或接口异常记录，"
                "可主张初审认定的未上传或上传超时可能系平台数据同步延迟、接口回传异常或上传系统报错导致，"
                "并申请对追溯码采集及补传情况予以复核。"
            ),
            "materials": ["模拟医保平台追溯码查询截图", "模拟上传流水截图", "模拟系统报错记录"],
        }

    if "儿童" in text and any(k in text for k in ("耗材", "导尿", "尿管", "导尿管", "润滑")):
        return {
            "label": LABEL,
            "template_type": "child_device_special_need",
            "text": (
                f"可按以下方向核实：若病程记录、护理记录或操作记录能够证明患者存在特殊操作需要，且常规成人规格{alleged_item}无法满足实际操作，"
                f"可主张医师基于患者个体情况选择规格较小的{alleged_item}具有诊疗合理性，"
                "并申请对耗材规格选择与实际操作需要予以复核。"
            ),
            "materials": ["模拟病程记录截图", "模拟手术/护理记录截图", "模拟耗材规格说明"],
        }

    if "儿童" in text and any(k in text for k in ("药", "禁用", "处方", "说明书")):
        return {
            "label": LABEL,
            "template_type": "child_drug_age_boundary",
            "text": (
                f"可按以下方向核实：若{alleged_item}药品说明书、患者年龄信息及病情评估材料能够支持该用药并非明确禁忌，"
                "可主张儿童禁用或慎用表述的适用年龄范围仍需结合说明书和临床风险收益进一步核对，"
                "并申请对患者实际年龄、病情需要及用药合理性予以复核。"
            ),
            "materials": ["模拟药品说明书截图", "模拟患者年龄信息截图", "模拟病程/医嘱记录截图"],
        }

    if any(k in text for k in ("超7天", "超量", "长期处方", "处方量", "盒", "最小包装")):
        return {
            "label": LABEL,
            "template_type": "minimum_package_or_long_prescription",
            "text": (
                f"可按以下方向核实：若处方明细、药品最小包装规格、规格换算记录或长期用药评估能够说明{alleged_item}发药数量的形成原因，"
                "可主张实际数量与患者治疗周期、最小包装单位或长期处方管理要求存在对应关系，"
                "并申请对是否属于无依据超量开药予以复核。"
            ),
            "materials": ["模拟处方明细截图", "模拟药品包装规格截图", "模拟病程及长期用药评估记录"],
        }

    if any(k in text for k in ("重复", "频次", "多次", "次数")):
        return {
            "label": LABEL,
            "template_type": "repeat_or_frequency",
            "text": (
                f"可按以下方向核实：若医嘱执行记录、检查/治疗记录或费用明细能够区分{alleged_item}的不同部位、不同操作环节或不同执行时点，"
                "可主张相关收费并非同一项目无依据重复计费，"
                "并申请对是否构成重复收费或超频次收费予以复核。"
            ),
            "materials": ["模拟费用明细截图", "模拟医嘱执行记录截图", "模拟检查/治疗记录截图"],
        }

    if any(k in text for k in ("超标准", "单价", "限价", "金额", "收费标准")):
        return {
            "label": LABEL,
            "template_type": "price_or_coding_mismatch",
            "text": (
                f"可按以下方向核实：若费用明细、收费项目目录、编码映射或实际执行记录能够说明{alleged_item}的计价口径，"
                "可主张初审认定的超标准收费可能与项目编码、收费口径或匹配规则差异有关，"
                "并申请对收费标准适用及项目编码归属予以复核。"
            ),
            "materials": ["模拟费用明细截图", "模拟收费项目目录截图", "模拟检查/治疗记录截图"],
        }

    if any(k in text for k in ("适应症", "无适应症", "过度检查", "限适应", "诊断", "病情")):
        return {
            "label": LABEL,
            "template_type": "clinical_indication",
            "text": (
                f"可按以下方向核实：若病程记录、诊断、医嘱、检查/治疗记录能够体现患者存在使用{alleged_item}的临床需要，"
                "可主张医师系结合患者病情、诊断及既往治疗情况开具该项目，"
                "并申请对是否属于无指征使用或过度检查予以复核。"
            ),
            "materials": ["模拟病程记录截图", "模拟诊断及医嘱截图", "模拟检查/治疗报告截图"],
        }

    return {
        "label": LABEL,
        "template_type": "generic_hospital_appeal",
        "text": (
            f"可按以下方向核实：若病程记录、医嘱明细或费用清单能够证明患者本次诊疗过程中存在使用{alleged_item}的实际需要，"
            "可主张该项目与患者病情、诊疗经过及费用发生过程存在对应关系，"
            "并申请对是否属于无依据使用、重复收费或主观违规收费予以复核。"
        ),
        "materials": ["模拟病程记录截图", "模拟医嘱明细截图", "模拟费用清单截图"],
    }
