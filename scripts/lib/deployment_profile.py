"""Deployment profile helpers for hospital offline delivery.

The profile is the single source for Phase 2 external API readiness:
which external skill ids are expected, which are required, and how they
map back to skill_code/display_name.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping


PROFILE_ID = "hospital-core-qc"
VALID_REQUIREDNESS = {"required", "optional"}

DEFAULT_EXTERNAL_SKILLS: tuple[dict[str, str], ...] = (
    {
        "external_skill_id": "chart_qc_0519.v1",
        "skill_code": "chart_qc_0519",
        "display_name": "病历质控0519",
        "requiredness": "required",
    },
    {
        "external_skill_id": "chart_qc_0603.v1",
        "skill_code": "chart_qc_0603",
        "display_name": "病历质控0603",
        "requiredness": "required",
    },
    {
        "external_skill_id": "insurance_appeal.v2",
        "skill_code": "insurance_appeal",
        "display_name": "医保申诉",
        "requiredness": "optional",
    },
)


class DeploymentProfileError(ValueError):
    """Raised when a manifest contains an invalid deployment profile."""


def default_deployment_profile() -> dict[str, Any]:
    return {
        "profile_id": PROFILE_ID,
        "external_skills": [dict(item) for item in DEFAULT_EXTERNAL_SKILLS],
    }


def normalize_deployment_profile(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    warnings: list[str] = []
    raw = (manifest or {}).get("deployment_profile") if isinstance(manifest, Mapping) else None
    if raw is None:
        profile = default_deployment_profile()
        warnings.append("manifest missing deployment_profile; using built-in hospital-core-qc defaults")
    elif not isinstance(raw, Mapping):
        raise DeploymentProfileError("deployment_profile must be an object")
    else:
        profile_id = str(raw.get("profile_id") or PROFILE_ID).strip()
        external_skills_raw = raw.get("external_skills")
        if not isinstance(external_skills_raw, list) or not external_skills_raw:
            raise DeploymentProfileError("deployment_profile.external_skills must be a non-empty list")
        external_skills: list[dict[str, str]] = []
        seen_external_ids: set[str] = set()
        for index, item in enumerate(external_skills_raw):
            if not isinstance(item, Mapping):
                raise DeploymentProfileError(f"deployment_profile.external_skills[{index}] must be an object")
            external_skill_id = str(item.get("external_skill_id") or "").strip()
            skill_code = str(item.get("skill_code") or "").strip()
            display_name = str(item.get("display_name") or "").strip()
            requiredness = str(item.get("requiredness") or "").strip().lower()
            if not external_skill_id:
                raise DeploymentProfileError(
                    f"deployment_profile.external_skills[{index}].external_skill_id missing"
                )
            if external_skill_id in seen_external_ids:
                raise DeploymentProfileError(f"duplicate external_skill_id in deployment_profile: {external_skill_id}")
            seen_external_ids.add(external_skill_id)
            if not skill_code:
                raise DeploymentProfileError(
                    f"deployment_profile.external_skills[{index}].skill_code missing"
                )
            if not display_name:
                raise DeploymentProfileError(
                    f"deployment_profile.external_skills[{index}].display_name missing"
                )
            if requiredness not in VALID_REQUIREDNESS:
                raise DeploymentProfileError(
                    f"deployment_profile.external_skills[{index}].requiredness must be required or optional"
                )
            external_skills.append(
                {
                    "external_skill_id": external_skill_id,
                    "skill_code": skill_code,
                    "display_name": display_name,
                    "requiredness": requiredness,
                }
            )
        profile = {"profile_id": profile_id, "external_skills": external_skills}

    # Legacy compatibility field: required external ids only. The complete
    # required/optional profile is deployment_profile.external_skills.
    expected = []
    for item in profile["external_skills"]:
        if item["requiredness"] == "required":
            expected.append(item["external_skill_id"])
    legacy_expected = (manifest or {}).get("expected_external_skill_ids") if isinstance(manifest, Mapping) else None
    if isinstance(legacy_expected, list):
        legacy_strings = [str(value) for value in legacy_expected]
        if set(legacy_strings) != set(expected):
            warnings.append("expected_external_skill_ids differs from deployment_profile required external skills")

    profile["expected_external_skill_ids"] = expected
    profile["warnings"] = warnings
    return profile


def load_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_profile_from_manifest(path: Path) -> dict[str, Any]:
    return normalize_deployment_profile(load_manifest(path))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize a hospital deployment profile from DEPLOYMENT_MANIFEST.json")
    parser.add_argument("manifest", type=Path, help="Path to DEPLOYMENT_MANIFEST.json")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    args = parser.parse_args(argv)
    profile = load_profile_from_manifest(args.manifest)
    print(json.dumps(profile, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
