#!/usr/bin/env python3
"""Standalone safety checks for hospital-offline-import-seed.sh (Phase 1 PR3).

Deliberately stdlib-only: every subcommand runs on the HOST (outside the
backend container) where backend dependencies (psycopg etc.) are not
installed. Each subcommand prints exactly one JSON object to stdout and
exits 0 (pass) or 1 (fail), so the shell wrapper never assembles JSON itself.

Subcommands:
  verify-scope-audit       Anti-forgery binding of an operator-provided
                           replace-scope audit report to the current seed
                           package (sha256 + ok + manual sign-off + time
                           order). Time-order violations are warnings only:
                           hospital hosts have no NTP, clocks are untrusted.
  check-disk               Backup disk-space preflight. Pure arithmetic over
                           caller-provided byte counts so it is unit-testable
                           with fake du/df numbers.
  verify-backup-artifacts  Completeness check of a scripts/backup.sh output
                           directory (manifest + postgres/qdrant/redis/storage
                           artifacts exist and are non-empty).
  seed-modes               Read llm_key_mode / external_key_mode from the
                           runtime seed package manifest (options block) and
                           derive which keys require manual re-entry.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tarfile
from datetime import datetime
from pathlib import Path

SCOPE_AUDIT_SCHEMA = "runtime-seed-replace-scope-audit/v1"


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


# ---------------------------------------------------------------------------
# verify-scope-audit
# ---------------------------------------------------------------------------

def cmd_verify_scope_audit(args: argparse.Namespace) -> int:
    errors: list[str] = []
    warnings: list[str] = []
    checked: dict[str, object] = {}

    try:
        with open(args.audit, encoding="utf-8") as fh:
            audit = json.load(fh)
        if not isinstance(audit, dict):
            raise ValueError("audit report is not a JSON object")
    except Exception as exc:  # noqa: BLE001 - all parse problems are a hard reject
        _emit({
            "ok": False,
            "errors": [f"cannot read/parse scope audit report: {exc}"],
            "warnings": [],
            "checked": {},
        })
        return 1

    # 0) document kind: an arbitrary JSON with the right-looking fields must
    #    not pass; require the exact audit schema.
    schema = audit.get("schema_version")
    checked["schema_version"] = schema
    if schema != SCOPE_AUDIT_SCHEMA:
        errors.append(
            f"audit schema_version={schema!r} is not {SCOPE_AUDIT_SCHEMA!r}; "
            "this file is not a replace-scope audit report"
        )

    # 1) seed binding: the audit must have been generated for THIS package.
    audit_sha = str(audit.get("seed_package_sha256") or "").strip().lower()
    current_sha = str(args.seed_sha or "").strip().lower()
    sha_match = bool(audit_sha) and bool(current_sha) and audit_sha == current_sha
    checked["seed_sha_match"] = sha_match
    if not sha_match:
        errors.append(
            "seed_package_sha256 mismatch: the audit was generated for a different "
            f"seed package (audit={audit_sha or 'missing'}, current={current_sha or 'missing'})"
        )

    # 2) the audit itself must have completed without hard failures.
    if audit.get("ok") is not True:
        errors.append("audit ok != true: the audit reported hard failures; rerun it and resolve blockers")

    # 3) manual sign-off. --require-signoff lets the caller force the
    #    sign-off requirement from its OWN in-flight audit of the live DB,
    #    closing the bypass where an audit generated against an empty
    #    verification DB (requires_manual_confirmation=false) is replayed
    #    against the hospital DB.
    signoff_required = bool(audit.get("requires_manual_confirmation")) or bool(args.require_signoff)
    checked["signoff_required"] = signoff_required
    if signoff_required:
        confirmation = audit.get("manual_confirmation")
        confirmation = confirmation if isinstance(confirmation, dict) else {}
        confirmed_by = confirmation.get("confirmed_by")
        autosigned_validation_only = confirmation.get("autosigned_validation_only") is True
        checked["autosigned_validation_only"] = autosigned_validation_only
        if autosigned_validation_only and os.environ.get("OFFLINE_ACCEPTANCE_AUTOSIGN_OK") != "1":
            errors.append(
                "manual_confirmation is marked autosigned_validation_only=true; "
                "this validation-machine-only audit cannot authorize a normal hospital import"
            )
        if confirmation.get("accepted") is not True:
            errors.append(
                "manual sign-off required but manual_confirmation.accepted != true "
                "(a human must review confirmation_required and edit the audit report)"
            )
        if not (isinstance(confirmed_by, str) and confirmed_by.strip()):
            errors.append("manual sign-off required but manual_confirmation.confirmed_by is empty")

    # 4) time order: WARNING only. Hospital hosts have no NTP; clocks are
    #    untrusted, so an audit that appears older than the seed package must
    #    not hard-block the import.
    if args.seed_mtime_epoch is not None:
        created_raw = audit.get("created_at")
        try:
            created_dt = datetime.fromisoformat(str(created_raw))
            if created_dt.tzinfo is None:
                created_dt = created_dt.astimezone()
            checked["created_at_epoch"] = int(created_dt.timestamp())
            if created_dt.timestamp() < float(args.seed_mtime_epoch):
                warnings.append(
                    "audit created_at is earlier than the seed package mtime; verify the audit "
                    "really targets this package (offline clocks are untrusted: warning only)"
                )
        except Exception:  # noqa: BLE001 - unparsable timestamp is a soft problem
            warnings.append(f"cannot parse audit created_at ({created_raw!r}); time-order check skipped")

    ok = not errors
    _emit({"ok": ok, "errors": errors, "warnings": warnings, "checked": checked})
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# check-disk
# ---------------------------------------------------------------------------

def cmd_check_disk(args: argparse.Namespace) -> int:
    estimated = max(0, int(args.estimated_bytes))
    available = max(0, int(args.available_bytes))
    factor = float(args.safety_factor)
    required = int(math.ceil(estimated * factor))
    ok = available >= required
    _emit({
        "ok": ok,
        "estimated_bytes": estimated,
        "safety_factor": factor,
        "required_bytes": required,
        "available_bytes": available,
        "shortfall_bytes": max(0, required - available),
    })
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# verify-backup-artifacts
# ---------------------------------------------------------------------------

def _dir_stats(path: Path) -> tuple[int, int]:
    """(file_count, total_bytes) of a directory tree."""
    file_count = 0
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            file_count += 1
            try:
                total += child.stat().st_size
            except OSError:
                pass
    return file_count, total


def cmd_verify_backup_artifacts(args: argparse.Namespace) -> int:
    backup_dir = Path(args.backup_dir)
    errors: list[str] = []
    warnings: list[str] = []
    artifacts: dict[str, dict] = {}
    # full mode (pre-replace forced backup): all four artifacts are mandatory.
    # rollback mode (restore precheck): manifest + postgres are mandatory,
    # missing qdrant/redis/storage degrade to warnings (restore.sh skips them).
    mandatory = ("postgres", "qdrant", "redis", "storage") if args.mode == "full" else ("postgres",)

    if not backup_dir.is_dir():
        _emit({
            "ok": False,
            "mode": args.mode,
            "backup_dir": str(backup_dir),
            "errors": [f"backup dir does not exist: {backup_dir}"],
            "warnings": [],
            "artifacts": {},
        })
        return 1

    manifest = None
    manifest_path = backup_dir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("manifest.json is not a JSON object")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"manifest.json unparsable: {exc}")
            manifest = None
    else:
        errors.append(f"manifest.json missing in backup dir: {manifest_path}")

    # backup.sh writes the artifact map under the "files" key.
    files = (manifest or {}).get("files") or {}
    # A live DB with no Qdrant collections legitimately has no snapshot. Accept a
    # null qdrant artifact ONLY when the backup recorded an explicit skip reason
    # (no_collections / no_snapshots_created). A null qdrant with NO reason is an
    # unexplained gap and still blocks. Other artifacts are never skippable.
    _KNOWN_QDRANT_SKIP = {"no_collections", "no_snapshots_created"}
    qdrant_skip_reason = (manifest or {}).get("qdrant_skipped_reason")
    for name in ("postgres", "qdrant", "redis", "storage"):
        problem_sink = errors if name in mandatory else warnings
        rel = files.get(name)
        entry: dict[str, object] = {"manifest_value": rel}
        if not rel:
            if name == "qdrant" and qdrant_skip_reason in _KNOWN_QDRANT_SKIP:
                entry["exists"] = False
                entry["skipped_reason"] = qdrant_skip_reason
                warnings.append(
                    f"qdrant artifact absent but backup recorded an explicit skip "
                    f"reason '{qdrant_skip_reason}' (nothing to snapshot); accepted"
                )
            else:
                entry["exists"] = False
                problem_sink.append(f"backup manifest has no {name} artifact (files.{name} is null)")
        else:
            path = backup_dir / str(rel)
            if path.is_file():
                size = path.stat().st_size
                entry.update({"exists": True, "path": str(path), "size_bytes": size})
                if size == 0:
                    problem_sink.append(f"{name} artifact is empty: {path}")
            elif path.is_dir():
                file_count, total = _dir_stats(path)
                entry.update({
                    "exists": True,
                    "path": str(path),
                    "file_count": file_count,
                    "size_bytes": total,
                })
                if file_count == 0:
                    problem_sink.append(f"{name} artifact dir has no files: {path}")
            else:
                entry.update({"exists": False, "path": str(path)})
                problem_sink.append(f"{name} artifact missing on disk: {path}")
        artifacts[name] = entry

    if manifest is not None and manifest.get("db_only"):
        errors.append("backup manifest says db_only=true; a FULL backup is required before a replace import")

    ok = not errors
    _emit({
        "ok": ok,
        "mode": args.mode,
        "backup_dir": str(backup_dir),
        "errors": errors,
        "warnings": warnings,
        "artifacts": artifacts,
    })
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# seed-modes
# ---------------------------------------------------------------------------

def _load_seed_manifest(package: Path) -> dict:
    if package.is_dir():
        seed_file = package / "runtime_seed.json"
        return json.loads(seed_file.read_text(encoding="utf-8"))
    # runtime_seed.json is the FIRST member of the export tarball; walk
    # sequentially with tar.next() instead of getmember() so a multi-GB
    # package is not fully scanned just to read its manifest.
    def _strip_dot_slash(name: str) -> str:
        # NOT lstrip("./"): that strips any leading '.'/'/' chars and would
        # mangle names like "...foo".
        return name[2:] if name.startswith("./") else name

    with tarfile.open(package, "r:gz") as tar:
        member = tar.next()
        while member is not None and _strip_dot_slash(member.name) != "runtime_seed.json":
            member = tar.next()
        if member is None:
            raise RuntimeError("runtime_seed.json not found in package")
        fh = tar.extractfile(member)
        if fh is None:
            raise RuntimeError("runtime_seed.json not extractable from package")
        return json.load(fh)


def cmd_seed_modes(args: argparse.Namespace) -> int:
    try:
        manifest = _load_seed_manifest(Path(args.package))
    except Exception as exc:  # noqa: BLE001
        _emit({
            "llm_key_mode": None,
            "external_key_mode": None,
            "keys_requiring_manual_entry": [],
            "source": "unavailable",
            "error": f"cannot read seed manifest: {exc}",
        })
        return 1

    options = manifest.get("options") if isinstance(manifest.get("options"), dict) else {}
    llm_key_mode = options.get("llm_key_mode")
    external_key_mode = options.get("external_key_mode")
    keys: list[str] = []
    # Phrasing note: keep these hints clear of a "<field>: value" shape - the
    # status-API second-layer redaction masks the first token after a sensitive
    # "key:" and would mangle the message. Put the DB field ref in trailing
    # parentheses instead.
    if llm_key_mode == "skeleton":
        keys.append(
            "Re-enter all LLM provider API keys after import (seed exported in "
            "skeleton mode; providers shipped disabled without keys; DB field "
            "llm_provider.api_key)"
        )
    if external_key_mode == "metadata_only":
        keys.append(
            "Re-issue tenant API keys after import (external keys omitted from the "
            "seed in metadata_only mode; DB field external_api_keys)"
        )
    source = "seed_manifest_options" if (llm_key_mode or external_key_mode) else "unavailable"
    _emit({
        "llm_key_mode": llm_key_mode,
        "external_key_mode": external_key_mode,
        "keys_requiring_manual_entry": keys,
        "source": source,
    })
    return 0


# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("verify-scope-audit", help="verify an operator-provided replace-scope audit report")
    p_audit.add_argument("--audit", required=True, help="path to the replace-scope audit JSON")
    p_audit.add_argument("--seed-sha", required=True, help="sha256 of the seed package being imported")
    p_audit.add_argument("--seed-mtime-epoch", type=float, default=None, help="mtime (epoch) of the seed package")
    p_audit.add_argument(
        "--require-signoff",
        action="store_true",
        help="force the manual sign-off requirement regardless of the audit's own flag",
    )
    p_audit.set_defaults(func=cmd_verify_scope_audit)

    p_disk = sub.add_parser("check-disk", help="backup disk-space preflight (pure arithmetic)")
    p_disk.add_argument("--estimated-bytes", type=int, required=True)
    p_disk.add_argument("--available-bytes", type=int, required=True)
    p_disk.add_argument("--safety-factor", type=float, default=1.2)
    p_disk.set_defaults(func=cmd_check_disk)

    p_backup = sub.add_parser("verify-backup-artifacts", help="verify a scripts/backup.sh output directory")
    p_backup.add_argument("--backup-dir", required=True)
    p_backup.add_argument("--mode", choices=["full", "rollback"], default="full")
    p_backup.set_defaults(func=cmd_verify_backup_artifacts)

    p_modes = sub.add_parser("seed-modes", help="read key modes from the runtime seed manifest")
    p_modes.add_argument("--package", required=True, help="runtime-seed .tar.gz (or extracted dir)")
    p_modes.set_defaults(func=cmd_seed_modes)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
