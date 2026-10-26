"""Startup installs no persisted skills; all skills are administrator-owned."""
from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class SeedPolicy:
    runtime_references: tuple[str, ...] = ()

    @property
    def required(self) -> bool:
        return bool(self.runtime_references)


def seed_policy(skill_code: str | None) -> SeedPolicy | None:
    return None
