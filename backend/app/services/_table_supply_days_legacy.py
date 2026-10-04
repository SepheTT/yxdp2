"""Host arithmetic for prescribed supply days; never infer actual adherence."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_CEILING

NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
UNITS = {"mg": ("mass", Decimal(1)), "毫克": ("mass", Decimal(1)),
         "g": ("mass", Decimal(1000)), "克": ("mass", Decimal(1000)),
         "μg": ("mass", Decimal(".001")), "ug": ("mass", Decimal(".001")),
         "微克": ("mass", Decimal(".001")),
         "ml": ("volume", Decimal(1)), "毫升": ("volume", Decimal(1)),
         "l": ("volume", Decimal(1000)), "升": ("volume", Decimal(1000))}
COUNTS = {"片", "粒", "支", "袋", "丸", "瓶", "枚"}
FREQUENCIES = {"qd": "1", "qn": "1", "qm": "1", "qod": "0.5", "bid": "2", "tid": "3", "qid": "4",
               "q24h": "1", "q12h": "2", "q8h": "3", "q6h": "4",
               "每日一次": "1", "每日两次": "2", "每日三次": "3", "每日四次": "4",
               "每天一次": "1", "每天两次": "2", "一天一次": "1"}


def _text(value: object) -> str:
    return re.sub(r"\s+", "", str(value if value is not None else "")).casefold()


def _amount(text: str) -> tuple[Decimal, str] | None:
    match = re.fullmatch(f"({NUMBER})([a-zμ]+|[\u4e00-\u9fff]+)?", text)
    if not match:
        return None
    return Decimal(match[1]), match[2] or ""


def _daily(text: str) -> Decimal | None:
    if text in FREQUENCIES:
        return Decimal(FREQUENCIES[text])
    for pattern in (r"(?:每日|每天|一天)(" + NUMBER + r")次", r"(" + NUMBER + r")次/(?:日|天|d)"):
        match = re.fullmatch(pattern, text)
        if match:
            return Decimal(match[1])
    match = re.fullmatch(r"q(" + NUMBER + r")h", text)
    if match and Decimal(match[1]) > 0:
        return Decimal(24) / Decimal(match[1])
    return None


def compute_supply_days(fields: dict, cell_refs: dict | None = None) -> dict:
    refs = cell_refs or {}
    inputs = {key: fields.get(key, "") for key in ("specification", "quantity", "dose", "frequency")}
    result = {"version": "supply-days/v1", "status": "gap", "days": None,
              "reason": "", "formula": "specification * quantity / (single_dose * doses_per_day)",
              "input_refs": [refs[k]["ref_id"] for k in inputs if k in refs],
              "normalized": {}, "meaning": "本处方供药天数，不代表实际服药或总疗程"}

    def gap(reason: str) -> dict:
        result["reason"] = reason
        return result

    if any(not _text(value) for value in inputs.values()):
        return gap("missing_input")
    spec = _text(inputs["specification"]).replace("×", "*").replace("ｘ", "*")
    # Exported strength*count is pack strength; the 包装 column declares the
    # quantity unit. Without that declaration a bare quantity is ambiguous.
    pack = re.fullmatch(f"({NUMBER}[a-zμ\u4e00-\u9fff]+)\*({NUMBER})([片粒支袋丸瓶枚])?(?:/([盒瓶袋板]))?", spec)
    quantity = _amount(_text(inputs["quantity"]))
    dose = _amount(_text(inputs["dose"]))
    amount = _amount(pack[1] if pack else spec)
    # Explicit total volume:total mass presentations may be checked in the
    # dose's dimension; never infer a concentration from a lone strength.
    if amount is None and dose and len(re.split("[:：]", spec)) == 2:
        components = [_amount(part) for part in re.split("[:：]", spec)]
        if all(part and part[1] in UNITS for part in components):
            dimensions = [UNITS[part[1]][0] for part in components]
            if len(set(dimensions)) == 2 and dose[1] in UNITS:
                amount = next((part for part in components if UNITS[part[1]][0] == UNITS[dose[1]][0]), None)
    daily = _daily(_text(inputs["frequency"]))
    if amount is None:
        return gap("specification_ambiguous_or_unsupported")
    if quantity is None or dose is None:
        return gap("quantity_or_dose_ambiguous")
    if daily is None:
        return gap("frequency_not_fixed_or_unsupported")
    strength, strength_unit = amount
    qty, qty_unit = quantity
    single, dose_unit = dose
    if min(strength, qty, single, daily) <= 0:
        return gap("nonpositive_input")
    if strength_unit not in UNITS:
        return gap("specification_unit_unsupported")
    pack_factor = Decimal(1)
    packaging = _text(fields.get("packaging", ""))
    if packaging and qty_unit and qty_unit != packaging:
        return gap("quantity_packaging_unit_conflict")
    if not qty_unit and packaging:
        qty_unit = packaging
        if "packaging" in refs:
            result["input_refs"].append(refs["packaging"]["ref_id"])
    count_unit = (pack[3] or "") if pack else ""
    if pack:
        if Decimal(pack[2]) <= 0:
            return gap("nonpositive_input")
        if (qty_unit and pack[4] and qty_unit == pack[4]) or (
                not pack[4] and qty_unit in {"盒", "瓶", "袋", "板"}
                and (not count_unit or qty_unit != count_unit)):
            pack_factor = Decimal(pack[2])
        elif qty_unit and (qty_unit == count_unit or (not count_unit and qty_unit in COUNTS)):
            count_unit = qty_unit
        else:
            return gap("quantity_pack_unit_ambiguous")
    elif qty_unit and qty_unit not in COUNTS:
        return gap("quantity_unit_unsupported")
    injection = (bool(re.search(r"静脉|静滴|静推|肌[肉内]|肌注|皮下|注射|输注|^(?:iv|ivgtt|im|ih|sc)$", _text(fields.get("route")).replace(".", "")))
                 or bool(re.search(r"注射|针剂", _text(fields.get("raw_name")) + _text(fields.get("dosage_form")))))
    container = count_unit or qty_unit
    if dose_unit in COUNTS:
        # A bare strength does not prove whether one dose unit is a pill or vial.
        if (not count_unit or count_unit != dose_unit) and not (injection and dose_unit == container and container in {"支", "瓶"}):
            return gap("dose_count_unit_unverified")
        normalized_dose = strength * UNITS[strength_unit][1] * single
    elif dose_unit in UNITS and UNITS[dose_unit][0] == UNITS[strength_unit][0]:
        normalized_dose = single * UNITS[dose_unit][1]
    else:
        return gap("dose_specification_unit_mismatch")
    try:
        normalized_strength = strength * UNITS[strength_unit][1]
        if injection and container in {"支", "瓶"}:
            containers_per_dose = (normalized_dose / normalized_strength).to_integral_value(rounding=ROUND_CEILING)
            days = qty * pack_factor / (containers_per_dose * daily)
            result["formula"] = "containers / (ceil(single_dose / container_strength) * doses_per_day)"
            result["container_rule"] = "注射支/瓶一次性使用；每次用量按整容器向上取整，余量不跨次使用"
            for field in ("route", "raw_name"):
                if field in refs and refs[field]["ref_id"] not in result["input_refs"]:
                    result["input_refs"].append(refs[field]["ref_id"])
        else:
            days = normalized_strength * qty * pack_factor / (normalized_dose * daily)
    except (InvalidOperation, ZeroDivisionError):
        return gap("arithmetic_invalid")
    result.update(status="computed", days=format(days.normalize(), "f"),
                  normalized={"strength": str(normalized_strength), "quantity": str(qty),
                              "pack_factor": str(pack_factor), "single_dose": str(normalized_dose),
                              "doses_per_day": str(daily), "dimension": UNITS[strength_unit][0],
                              "quantity_unit": qty_unit})
    return result
