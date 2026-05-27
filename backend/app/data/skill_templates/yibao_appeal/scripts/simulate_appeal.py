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
                f"经核实，{alleged_item}相关追溯码已在医院端完成扫码上传。初审认定未上传或上传超时，"
                "可能系平台数据同步延迟、接口回传异常或上传系统报错导致，医院端实际已按要求完成追溯码采集及补传，"
                "不属于主观漏传或未传，故申请予以复核。"
            ),
            "materials": ["模拟医保平台追溯码查询截图", "模拟上传流水截图", "模拟系统报错记录"],
        }

    if "儿童" in text and any(k in text for k in ("耗材", "导尿", "尿管", "导尿管", "润滑")):
        return {
            "label": LABEL,
            "template_type": "child_device_special_need",
            "text": (
                f"经与临床医师核实，患者本次诊疗过程中存在特殊操作需要，常规成人规格{alleged_item}无法满足实际操作，"
                f"医师根据患者个体情况选择规格较小的{alleged_item}后操作成功。该耗材使用系基于患者特殊情况及诊疗需要，"
                "不属于无依据使用儿童专用耗材，故申请复核。"
            ),
            "materials": ["模拟病程记录截图", "模拟手术/护理记录截图", "模拟耗材规格说明"],
        }

    if "儿童" in text and any(k in text for k in ("药", "禁用", "处方", "说明书")):
        return {
            "label": LABEL,
            "template_type": "child_drug_age_boundary",
            "text": (
                f"经核实，查阅{alleged_item}药品说明书及相关用药资料，儿童禁用或慎用表述对年龄范围存在进一步核实空间。"
                "医师结合患者实际年龄、病情需要及用药风险收益后开具该药品，且用药过程未见明显不合理情形，"
                "故申请予以复核。"
            ),
            "materials": ["模拟药品说明书截图", "模拟患者年龄信息截图", "模拟病程/医嘱记录截图"],
        }

    if any(k in text for k in ("超7天", "超量", "长期处方", "处方量", "盒", "最小包装")):
        return {
            "label": LABEL,
            "template_type": "minimum_package_or_long_prescription",
            "text": (
                f"经核实，医师开具{alleged_item}时已结合患者病情及实际用药周期进行评估。"
                "因药品最小包装单位、规格换算或长期处方管理要求，实际发药数量与患者治疗需要相匹配，"
                "不属于搭车开药或无依据超量开药，故申请复核。"
            ),
            "materials": ["模拟处方明细截图", "模拟药品包装规格截图", "模拟病程及长期用药评估记录"],
        }

    if any(k in text for k in ("重复", "频次", "多次", "次数")):
        return {
            "label": LABEL,
            "template_type": "repeat_or_frequency",
            "text": (
                f"经核实，{alleged_item}并非同一项目无依据重复收费。患者本次诊疗过程中存在不同部位、不同操作环节或不同执行时点，"
                "相关收费与医嘱执行、检查/治疗记录及费用明细能够对应，实际不属于重复收费或超频次收费，故申请复核。"
            ),
            "materials": ["模拟费用明细截图", "模拟医嘱执行记录截图", "模拟检查/治疗记录截图"],
        }

    if any(k in text for k in ("超标准", "单价", "限价", "金额", "收费标准")):
        return {
            "label": LABEL,
            "template_type": "price_or_coding_mismatch",
            "text": (
                f"经核实，{alleged_item}收费金额与医院实际执行收费标准及项目计价口径一致。"
                "初审认定超标准收费可能系项目编码、收费口径或匹配规则差异导致，费用明细与实际诊疗记录能够相互印证，"
                "实际不存在超标准收费情形，故申请复核。"
            ),
            "materials": ["模拟费用明细截图", "模拟收费项目目录截图", "模拟检查/治疗记录截图"],
        }

    if any(k in text for k in ("适应症", "无适应症", "过度检查", "限适应", "诊断", "病情")):
        return {
            "label": LABEL,
            "template_type": "clinical_indication",
            "text": (
                f"经核实，患者本次就诊过程中存在使用{alleged_item}的实际诊疗需要。"
                "医师结合患者病情、诊断及既往治疗情况开具该项目，相关病程记录、医嘱及检查/治疗记录能够体现临床依据，"
                "不属于无指征使用或过度检查，故申请予以复核。"
            ),
            "materials": ["模拟病程记录截图", "模拟诊断及医嘱截图", "模拟检查/治疗报告截图"],
        }

    return {
        "label": LABEL,
        "template_type": "generic_hospital_appeal",
        "text": (
            f"经核实，患者本次诊疗过程中确有使用{alleged_item}的实际需要。"
            "该项目系医师结合患者病情、诊疗经过及费用明细综合判断后开具，费用发生与实际诊疗过程一致，"
            "不属于无依据使用、重复收费或主观违规收费，故申请予以复核。"
        ),
        "materials": ["模拟病程记录截图", "模拟医嘱明细截图", "模拟费用清单截图"],
    }
