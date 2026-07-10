from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar


@dataclass(frozen=True)
class RunToolContext:
    """Stable platform context for a single tool-runtime run.

    `supports_field()` means the field is declared by this first-cut contract.
    It does not imply the corresponding platform capability is available for
    the current run; use `has_context_value()` for that.
    """

    run_id: str
    user_id: str
    is_admin: bool
    department_id: str | None = None
    case_id: str | None = None
    review_run_id: str | None = None
    kb_scope: dict[str, Any] | None = None
    data_scope: dict[str, Any] | None = None
    rule_scope: dict[str, Any] | None = None
    case_context_snapshot: dict[str, Any] | None = None
    audit_source_context: dict[str, Any] | None = None
    model_override: str | None = None
    cancellation: dict[str, Any] | None = None

    _SUPPORTED_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "run_id",
            "user_id",
            "is_admin",
            "department_id",
            "case_id",
            "review_run_id",
            "kb_scope",
            "data_scope",
            "rule_scope",
            "case_context_snapshot",
            "audit_source_context",
            "model_override",
            "cancellation",
        }
    )

    @classmethod
    def from_run(
        cls,
        *,
        run_id: str,
        user_id: str | None,
        is_admin: bool = False,
        department_id: str | None = None,
        **kwargs: Any,
    ) -> "RunToolContext":
        normalized_user = str(user_id or "").strip() or "system"
        return cls(
            run_id=run_id,
            user_id=normalized_user,
            is_admin=bool(is_admin),
            department_id=department_id,
            **kwargs,
        )

    def supports_field(self, name: str) -> bool:
        return name in self._SUPPORTED_FIELDS

    def has_context_value(self, name: str) -> bool:
        if not self.supports_field(name):
            return False
        return getattr(self, name) is not None
