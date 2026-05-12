from __future__ import annotations

from typing import Final

PPI_RULE_DIMENSIONS: Final[tuple[str, ...]] = (
    "indication",
    "drug_selection",
    "duplicate_medication",
    "dose_route_frequency",
    "ddi",
)

PPI_RULE_DIMENSION_LABELS_ZH: Final[dict[str, str]] = {
    "indication": "适应证评估",
    "drug_selection": "药物选择",
    "duplicate_medication": "重复用药",
    "dose_route_frequency": "用法用量",
    "ddi": "相互作用 DDI",
}

RULE_GROUP_BY_DIMENSION: Final[dict[str, str]] = {
    "indication": "indication_missing",
    "drug_selection": "drug_selection_review",
    "duplicate_medication": "duplicate_medication",
    "dose_route_frequency": "dose_out_of_range",
    "ddi": "ddi_pair_hit",
}

PPI_RULE_GROUPS: Final[tuple[str, ...]] = tuple(
    RULE_GROUP_BY_DIMENSION[dimension] for dimension in PPI_RULE_DIMENSIONS
)

PPI_RULE_GROUP_LABELS_ZH: Final[dict[str, str]] = {
    "indication_missing": PPI_RULE_DIMENSION_LABELS_ZH["indication"],
    "drug_selection_review": PPI_RULE_DIMENSION_LABELS_ZH["drug_selection"],
    "duplicate_medication": PPI_RULE_DIMENSION_LABELS_ZH["duplicate_medication"],
    "dose_out_of_range": PPI_RULE_DIMENSION_LABELS_ZH["dose_route_frequency"],
    "ddi_pair_hit": PPI_RULE_DIMENSION_LABELS_ZH["ddi"],
}


def ppi_dimension_label_zh(dimension: str) -> str:
    normalized = str(dimension or "").strip()
    return PPI_RULE_DIMENSION_LABELS_ZH.get(normalized, normalized or "未分组")


def ppi_rule_group_label_zh(group: str) -> str:
    normalized = str(group or "").strip()
    return PPI_RULE_GROUP_LABELS_ZH.get(normalized, normalized or "未分组")
