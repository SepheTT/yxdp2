from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CapabilityDecisionState:
    """Per-parent-run state for the Default Agent capability decision protocol.

    Discovery is intentionally two phase. A successful ``list_skills`` call
    records a pending snapshot, but that snapshot is not executable until the
    next LLM request begins and therefore already contains the matching tool
    result in its message history.
    """

    enabled: bool = False
    phase: str = "none"
    current_round: int = 0
    pending_round: int | None = None
    delivered_round: int | None = None
    pending_candidates: dict[str, dict[str, Any]] = field(default_factory=dict)
    delivered_candidates: dict[str, dict[str, Any]] = field(default_factory=dict)
    frozen_target: dict[str, str] | None = None
    terminal: bool = False
    terminal_reason: str | None = None
    decision_path_committed: bool = False

    def set_current_round(self, round_number: int) -> None:
        self.current_round = max(0, int(round_number or 0))

    def set_frozen_target(self, target: Any) -> None:
        if not isinstance(target, dict):
            return
        source = str(target.get("source") or "").strip()
        skill_id = str(target.get("skill_id") or "").strip()
        version_id = str(target.get("skill_version_id") or "").strip()
        if source not in {"requested", "default"} or not skill_id or not version_id:
            return
        frozen = {
            "source": source,
            "skill_id": skill_id,
            "skill_version_id": version_id,
        }
        skill_name = str(target.get("skill_name") or "").strip()
        description = str(target.get("description") or "").strip()
        if skill_name:
            frozen["skill_name"] = skill_name[:200]
        if description:
            frozen["description"] = description[:800]
        self.frozen_target = frozen

    def requested_target(self) -> dict[str, str] | None:
        target = self.frozen_target
        if not isinstance(target, dict) or target.get("source") != "requested":
            return None
        return dict(target)

    def requested_target_guard_payload(self) -> dict[str, Any] | None:
        target = self.requested_target()
        if not self.enabled or target is None:
            return None
        return {
            "ok": False,
            "code": "requested_skill_target_required",
            "error": "This turn is bound to the capability explicitly selected by the user.",
            "skill_id": target["skill_id"],
            "display_title": "需要执行已选择的能力",
            "display_summary": "本轮不能改用其他执行路径",
        }

    def record_pending(self, candidates: list[dict[str, Any]]) -> None:
        snapshot: dict[str, dict[str, Any]] = {}
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            skill_id = str(candidate.get("skill_id") or "").strip()
            version_id = str(candidate.get("resolved_version_id") or "").strip()
            if not skill_id or not version_id:
                continue
            snapshot[skill_id] = dict(candidate)
        if self.phase == "pending" and self.pending_round == self.current_round:
            snapshot = {**self.pending_candidates, **snapshot}
        self.pending_candidates = snapshot
        self.pending_round = self.current_round
        self.delivered_candidates = {}
        self.delivered_round = None
        self.phase = "pending"

    def record_discovery_failure(self) -> None:
        self.pending_candidates = {}
        self.delivered_candidates = {}
        self.pending_round = None
        self.delivered_round = None
        self.phase = "failed"

    def deliver_pending_for_round(self, round_number: int) -> bool:
        round_number = max(0, int(round_number or 0))
        self.current_round = round_number
        if self.phase != "pending" or self.pending_round is None:
            return False
        if round_number <= self.pending_round:
            return False
        self.delivered_candidates = {
            skill_id: dict(candidate)
            for skill_id, candidate in self.pending_candidates.items()
        }
        self.delivered_round = round_number
        self.phase = "delivered"
        return True

    def delivered_candidate(self, skill_id: str) -> dict[str, Any] | None:
        if self.phase != "delivered":
            return None
        candidate = self.delivered_candidates.get(str(skill_id or "").strip())
        return dict(candidate) if candidate else None

    def discovery_guard_payload(self) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        if self.phase == "delivered":
            return None
        failed = self.phase == "failed"
        return {
            "ok": False,
            "code": "capability_discovery_required",
            "error": (
                "Discovery is incomplete. Call list_skills once more with a focused keyword before protected execution."
                if failed
                else "Protected execution requires a completed list_skills result delivered in a prior LLM round."
            ),
            "display_title": "需要先完成能力发现",
            "display_summary": (
                "上次结果不完整，请用更聚焦的关键词重试"
                if failed
                else "请先调用 list_skills，并在下一轮选择能力或执行原生工具"
            ),
        }

    def commit_native_path(self) -> None:
        """Record that delivered discovery was resolved through native execution."""
        if self.enabled and self.phase == "delivered":
            self.decision_path_committed = True

    def native_path_guard_payload(self) -> dict[str, Any] | None:
        """Keep native execution closed while a delivered capability is available.

        A non-empty discovery result belongs to the user's capability decision:
        the model may execute an eligible unique candidate or ask the user to
        choose, but it may not silently replace those candidates with an
        implementation of its own. Native execution is available only after a
        complete discovery proves that there is no capability to choose.
        """
        if not self.enabled:
            return None
        blocked = self.discovery_guard_payload()
        if blocked is not None:
            return blocked
        if self.phase == "delivered" and self.delivered_candidates:
            return {
                "ok": False,
                "code": "capability_discovery_required",
                "error": (
                    "Discovery delivered available capabilities. Resolve them with "
                    "run_skill or request_skill_selection before native execution."
                ),
                "display_title": "需要先确认使用的能力",
                "display_summary": "已有可用能力，请先选择后继续",
            }
        return None

    def execution_path_resolved(self) -> bool:
        """Whether this turn no longer owes the user a capability decision.

        Delivering discovery is not a decision: it only puts the candidates in
        front of the model while the user may still have to choose one. The path
        is settled when the turn commits to native execution, when the user
        already bound the turn to one capability, or when discovery delivered an
        empty set — with nothing to choose, native is the only path left.
        """
        if not self.enabled:
            return True
        if self.decision_path_committed or self.requested_target() is not None:
            return True
        return self.phase == "delivered" and not self.delivered_candidates

    def execution_path_guard_payload(self) -> dict[str, Any] | None:
        """Guard for tools that presuppose an execution path but never pick one.

        Task records and sandbox sessions are observable work: they persist run
        state and boot a container before anyone has decided how this turn runs.
        Discovery delivery does not lift that, otherwise the user is asked to
        choose a capability only after tasks were already written. The block
        reuses ``capability_discovery_required`` so the host keeps treating it as
        one bounded control transfer instead of a tool failure.
        """
        if not self.enabled:
            return None
        blocked = self.discovery_guard_payload()
        if blocked is not None:
            return blocked
        if self.execution_path_resolved():
            return None
        return {
            "ok": False,
            "code": "capability_discovery_required",
            "error": (
                "Discovery is delivered but this turn has no execution path yet. "
                "Commit one first: run_skill or request_skill_selection for a delivered "
                "candidate."
            ),
            "display_title": "需要先确定执行方式",
            "display_summary": "请先选择一个能力",
        }

    def terminalize(self, reason: str) -> None:
        if not self.enabled:
            return
        self.terminal = True
        self.terminal_reason = str(reason or "capability_terminal")

    def terminal_payload(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": "capability_terminal_locked",
            "error": "Capability decision is terminal; no more tools may execute in this parent run.",
            "terminal_reason": self.terminal_reason,
            "display_title": "本轮能力决策已结束",
            "display_summary": "其余工具调用已阻止",
        }
