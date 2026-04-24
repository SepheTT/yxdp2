"""Action constants returned by qc verifier guard utilities."""

PASS_THROUGH = "pass_through"
SKIP_BINDING = "skip_binding"
ANNOTATE_HAS_EVIDENCE_SPANS = "annotate_has_evidence_spans"
APPLY_INSUFFICIENT_TEMPLATE = "apply_insufficient_template"
HARD_BLOCK = "hard_block"
HARD_BLOCK_WITH_WARNING = "hard_block_with_warning"
SOFT_DEGRADE_NO_KB = "soft_degrade_no_kb"
SOFT_DEGRADE_SOURCE_SINGLE = "soft_degrade_source_single"
UPGRADE_TO_ISSUE = "upgrade_to_issue"
DOWNGRADE_TO_NEEDS_PLAN = "downgrade_to_needs_plan"
SANITIZE_WORDING = "sanitize_wording"
SET_RISK_LEVEL = "set_risk_level"
CLAMP_CONFIDENCE_FLOOR = "clamp_confidence_floor"
SUPPRESS = "suppress"
TAG_INSUFFICIENT_INDICATOR = "tag_insufficient_indicator"

ALL_ACTIONS = frozenset(
    {
        PASS_THROUGH,
        SKIP_BINDING,
        ANNOTATE_HAS_EVIDENCE_SPANS,
        APPLY_INSUFFICIENT_TEMPLATE,
        HARD_BLOCK,
        HARD_BLOCK_WITH_WARNING,
        SOFT_DEGRADE_NO_KB,
        SOFT_DEGRADE_SOURCE_SINGLE,
        UPGRADE_TO_ISSUE,
        DOWNGRADE_TO_NEEDS_PLAN,
        SANITIZE_WORDING,
        SET_RISK_LEVEL,
        CLAMP_CONFIDENCE_FLOOR,
        SUPPRESS,
        TAG_INSUFFICIENT_INDICATOR,
    }
)

