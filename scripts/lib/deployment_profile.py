"""Offline deployment expectations, selected by the shipped content release."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
import zipfile

PROFILE_ID = "content-release"
VALID_REQUIREDNESS = {"required", "optional"}
MISSING_CONTENT = "未找到内容发布清单；本次未验收任何技能。请在部署包中附带内容发布包及 content_release 元数据后重跑。"


class DeploymentProfileError(ValueError):
    """Invalid or inconsistent deployment content metadata."""


def default_deployment_profile() -> dict[str, Any]:
    return {"profile_id": PROFILE_ID, "skills": [], "external_skills": []}


def normalize_deployment_profile(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate a derived profile. No built-in business skill defaults."""
    raw = (manifest or {}).get("deployment_profile")
    if raw is None:
        return {**default_deployment_profile(), "expected_external_skill_ids": [], "warnings": [MISSING_CONTENT]}
    if not isinstance(raw, Mapping):
        raise DeploymentProfileError("deployment_profile 必须是对象")
    profile = {"profile_id": str(raw.get("profile_id") or PROFILE_ID)}
    for field in ("skills", "external_skills"):
        values = raw.get(field, [])
        if not isinstance(values, list):
            raise DeploymentProfileError(f"deployment_profile.{field} 必须是列表")
        seen: set[str] = set()
        result = []
        for item in values:
            if not isinstance(item, Mapping):
                raise DeploymentProfileError(f"deployment_profile.{field} 项必须是对象")
            value = {key: str(item.get(key) or "").strip() for key in ("skill_code", "display_name", "requiredness")}
            if field == "external_skills":
                value["external_skill_id"] = str(item.get("external_skill_id") or "").strip()
            for key, data in value.items():
                if not data:
                    raise DeploymentProfileError(f"deployment_profile.{field}.{key} 缺失")
            if value["requiredness"] not in VALID_REQUIREDNESS:
                raise DeploymentProfileError(f"deployment_profile.{field}.requiredness 必须为 required 或 optional")
            identity = value.get("external_skill_id", value["skill_code"])
            if identity in seen:
                raise DeploymentProfileError(f"deployment_profile.{field} 编号重复")
            seen.add(identity)
            result.append(value)
        profile[field] = result
    profile["expected_external_skill_ids"] = [item["external_skill_id"] for item in profile["external_skills"] if item["requiredness"] == "required"]
    profile["warnings"] = list(raw.get("warnings") or [])
    return profile


def load_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise DeploymentProfileError("部署清单必须是对象")
    return value


def load_profile_from_manifest(path: Path) -> dict[str, Any]:
    outer = load_manifest(path)
    content = outer.get("content_release")
    if content is None:
        return normalize_deployment_profile(None)
    if not isinstance(content, Mapping):
        raise DeploymentProfileError("content_release 必须是对象")
    root = path.parent.resolve()
    relative = Path(str(content.get("package") or ""))
    archive = (root / relative).resolve()
    if relative.is_absolute() or root not in archive.parents or not archive.is_file():
        raise DeploymentProfileError("内容发布包路径无效或文件不存在")
    expected_hash = str(content.get("package_sha256") or "").removeprefix("sha256:")
    if expected_hash and hashlib.sha256(archive.read_bytes()).hexdigest() != expected_hash:
        raise DeploymentProfileError("内容发布包校验和不一致")
    try:
        with zipfile.ZipFile(archive) as package:
            if package.namelist().count("manifest.json") != 1 or package.getinfo("manifest.json").file_size > 50 * 1024 * 1024:
                raise DeploymentProfileError("内容发布清单缺失、重复或过大")
            manifest = json.loads(package.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
        raise DeploymentProfileError("无法读取内容发布包中的 manifest.json") from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "yxdp2_content_release/v1":
        raise DeploymentProfileError("内容发布清单格式不支持")
    assets = manifest.get("assets")
    if not isinstance(assets, list) or not assets:
        raise DeploymentProfileError("内容发布清单 assets 缺失或为空")
    profile = default_deployment_profile()
    for asset in assets:
        if not isinstance(asset, dict):
            raise DeploymentProfileError("内容发布清单 assets 项必须是对象")
        if asset.get("asset_type") not in {"skill", "workflow"}:
            continue
        key = str(asset.get("asset_key") or "")
        if not key.startswith("skill:") or not key[6:].strip():
            raise DeploymentProfileError("内容发布清单技能 asset_key 无效")
        required = asset.get("required", True)
        if not isinstance(required, bool):
            raise DeploymentProfileError("内容发布清单 required 必须为布尔值")
        profile["skills"].append({"skill_code": key[6:], "display_name": key[6:],
                                  "requiredness": "required" if required else "optional"})
    # External IDs cannot be inferred from skill codes. Only explicit declarations
    # for skills actually in the content package may be checked as external APIs.
    declared = outer.get("deployment_profile") or {}
    if not isinstance(declared, Mapping):
        raise DeploymentProfileError("deployment_profile 必须是对象")
    codes = {item["skill_code"] for item in profile["skills"]}
    external = declared.get("external_skills", [])
    if not isinstance(external, list) or any(not isinstance(item, Mapping) for item in external):
        raise DeploymentProfileError("deployment_profile.external_skills 必须是对象列表")
    profile["external_skills"] = [item for item in external if item.get("skill_code") in codes]
    if not profile["skills"]:
        profile["warnings"] = ["内容发布清单不含技能或工作流；本次仅验收所附资料。"]
    return normalize_deployment_profile({"deployment_profile": profile})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="读取部署包内容发布清单中的待验技能")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--pretty", action="store_true")
    parser.add_argument("--external-ids", action="store_true", help="仅输出明确声明的外部接口编号")
    args = parser.parse_args(argv)
    try:
        profile = load_profile_from_manifest(args.manifest)
    except (DeploymentProfileError, OSError, ValueError) as exc:
        # Do not echo source payloads or arbitrary configuration values.
        print("内容发布清单校验失败：" + (str(exc) if isinstance(exc, DeploymentProfileError) else "文件不可读或 JSON 无效"), file=__import__('sys').stderr)
        return 1
    if args.external_ids:
        for item in profile["external_skills"]:
            print(item["external_skill_id"])
    else:
        print(json.dumps(profile, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
