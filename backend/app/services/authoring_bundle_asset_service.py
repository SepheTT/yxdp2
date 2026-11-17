"""Host-only binary inheritance helpers and frozen session state.

Callers must resolve the exact version and authorize/require active library files
before freezing them. These dataclasses are not model or public request schemas;
file_id is provenance, never authorization. Persistence remains the existing
LocalPackageUpload/import owner. SKILL.md bytes come from that caller's serializer.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
from typing import Any, Mapping, Sequence
import unicodedata

from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed
from app.services.authoring_form_assembler import safe_asset_path
from app.services.compatibility_scanner import MAX_BUNDLE_TOTAL_BYTES, MAX_SINGLE_FILE_BYTES, scan_bundle
from app.services.portable_method_package_contract import build_checksums_manifest, validate_checksums_manifest
from app.skills_runtime.skillmd_parser import parse_skill_md

SCHEMA_VERSION = 'authoring_bundle_assets/v1'
MAX_PACKAGE_FILES = 256  # Same complete-package limit as local_skill_package_service.
MAX_TEXT_FILES, MAX_TEXT_BYTES, MAX_TEXT_TOTAL = 32, 262144, 1048576
CONTROL_FILES = frozenset({'SKILL.md', 'skill.pkg.json', 'checksums.json'})
TEXT_SUFFIXES = frozenset({'.md', '.txt', '.csv', '.tsv', '.json', '.yaml', '.yml', '.py', '.js',
                           '.mjs', '.cjs', '.ts', '.html', '.css', '.sh', '.sql', '.xml', '.toml'})
_SECRET_STEMS = {'secret', 'secrets', 'credential', 'credentials', 'token', 'tokens', 'id_rsa', 'id_ed25519'}
_CACHE_PARTS = {'__pycache__', 'node_modules'}
_ROLES = frozenset({'input_sample', 'output_sample', 'template', 'reference', 'script', 'readme'})


class BundleAssetError(ValueError):
    def __init__(self, code: str, path: str = ''):
        self.code, self.path = code, path
        super().__init__(f'{code}: {path}' if path else code)


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _key(path: str) -> str:
    return unicodedata.normalize('NFC', path).casefold()


def validate_paths(paths: Sequence[str]) -> None:
    """Validate raw paths without normalizing away unsafe input or collisions."""
    seen: set[str] = set()
    for path in paths:
        if (not isinstance(path, str) or not path or path.strip() != path or '\\' in path
                or ':' in path or path.startswith('/') or any(unicodedata.category(c).startswith('C') for c in path)):
            raise BundleAssetError('asset_path_invalid', str(path))
        parts = path.split('/')
        if any(p in {'', '.', '..'} or p.strip() != p or p.startswith('.')
               or _key(p) in _CACHE_PARTS or _key(PurePosixPath(p).stem) in _SECRET_STEMS for p in parts):
            raise BundleAssetError('asset_path_invalid', path)
        for part in parts:
            if _key(part) in {_key(p) for p in CONTROL_FILES} and path not in CONTROL_FILES:
                raise BundleAssetError('asset_reserved_path', path)
        key = _key(path)
        if key in seen:
            raise BundleAssetError('asset_path_collision', path)
        seen.add(key)
    for key in seen:
        if any('/'.join(key.split('/')[:i]) in seen for i in range(1, len(key.split('/')))):
            raise BundleAssetError('asset_path_prefix_collision', key)


def _quotas(files: Mapping[str, bytes]) -> None:
    validate_paths(list(files))
    if len(files) > MAX_PACKAGE_FILES:
        raise BundleAssetError('asset_file_count_exceeded')
    for path, payload in files.items():
        if not isinstance(payload, bytes):
            raise BundleAssetError('asset_bytes_required', path)
        if len(payload) > MAX_SINGLE_FILE_BYTES:
            raise BundleAssetError('asset_single_file_exceeded', path)
    if sum(map(len, files.values())) > MAX_BUNDLE_TOTAL_BYTES:
        raise BundleAssetError('asset_total_bytes_exceeded')


def _open_directory(path: Path) -> int:
    # Walk from / using dir_fd; even an ancestor symlink is never followed.
    absolute = Path(os.path.abspath(path))
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in absolute.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except OSError as exc:
        os.close(fd)
        raise BundleAssetError('asset_source_unreadable', str(path)) from exc


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _read_regular(root: Path, path: str) -> tuple[bytes, tuple[int, int]]:
    validate_paths([path])
    parent = _open_directory(root / PurePosixPath(path).parent)
    try:
        fd = os.open(PurePosixPath(path).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or not before.st_mode & 0o444:
                raise BundleAssetError('asset_not_readable_regular_file', path)
            if before.st_size > MAX_SINGLE_FILE_BYTES:
                raise BundleAssetError('asset_single_file_exceeded', path)
            # One extra byte detects growth/incorrect stat before allocating beyond the limit.
            with os.fdopen(os.dup(fd), 'rb') as stream:
                payload = stream.read(MAX_SINGLE_FILE_BYTES + 1)
            if len(payload) > MAX_SINGLE_FILE_BYTES:
                raise BundleAssetError('asset_single_file_exceeded', path)
            after = os.fstat(fd)
            stable_fields = ('st_dev', 'st_ino', 'st_mode', 'st_size', 'st_mtime_ns', 'st_ctime_ns')
            if (any(getattr(before, k) != getattr(after, k) for k in stable_fields)
                    or len(payload) != before.st_size):
                raise BundleAssetError('asset_source_drift', path)
            return payload, _identity(before)
        finally:
            os.close(fd)
    except OSError as exc:
        raise BundleAssetError('asset_source_unreadable', path) from exc
    finally:
        os.close(parent)


def enumerate_bundle(root: Path) -> tuple[dict[str, bytes], dict[str, tuple[int, int]], tuple[int, int]]:
    """Bounded regular-file enumeration; symlink/unsafe empty directories also fail."""
    files: dict[str, bytes] = {}
    identities: dict[str, tuple[int, int]] = {}
    total = 0
    fd = _open_directory(Path(root))
    root_identity = _identity(os.fstat(fd))

    def walk(directory_fd: int, prefix: str = '') -> None:
        nonlocal total
        with os.scandir(directory_fd) as scan:
            entries = sorted(scan, key=lambda e: e.name)
        for entry in entries:
            path = prefix + entry.name
            validate_paths([path])
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
                try:
                    if _identity(os.fstat(child)) != _identity(info):
                        raise BundleAssetError('asset_source_drift', path)
                    walk(child, path + '/')
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode):
                if len(files) >= MAX_PACKAGE_FILES:
                    raise BundleAssetError('asset_file_count_exceeded')
                if total + info.st_size > MAX_BUNDLE_TOTAL_BYTES:
                    raise BundleAssetError('asset_total_bytes_exceeded')
                payload, identity = _read_regular(Path(root), path)
                if identity != _identity(info):
                    raise BundleAssetError('asset_source_drift', path)
                total += len(payload)
                if total > MAX_BUNDLE_TOTAL_BYTES:
                    raise BundleAssetError('asset_total_bytes_exceeded')
                files[path], identities[path] = payload, identity
            else:
                raise BundleAssetError('asset_not_regular_file', path)
    try:
        walk(fd)
    except OSError as exc:
        raise BundleAssetError('asset_source_unreadable') from exc
    finally:
        os.close(fd)
    _quotas(files)
    return files, identities, root_identity


def _controls(files: Mapping[str, bytes], declarations: Mapping[str, Any]) -> None:
    if 'SKILL.md' not in files:
        raise BundleAssetError('asset_skill_md_missing')
    try:
        parsed = parse_skill_md(files['SKILL.md'].decode('utf-8-sig'))
        manifest = json.loads(files['skill.pkg.json']) if 'skill.pkg.json' in files else {}
    except (ValueError, UnicodeError) as exc:
        raise BundleAssetError('asset_control_invalid') from exc
    if (not parsed.body.strip() or parsed.is_pharma_skill
            or parsed.frontmatter.get('runtime_mode', 'deep_agent') != 'deep_agent'
            or parsed.overrides.get('execution_profile', 'general_flexible') != 'general_flexible'):
        raise BundleAssetError('asset_skill_format_unsupported')
    if not isinstance(manifest, dict):
        raise BundleAssetError('asset_manifest_invalid')
    if (manifest.get('schema_version') or any(k in manifest for k in ('signature', 'signatures', 'compiled', 'signoff'))
            or manifest.get('pack_format', 'deep_agent_bundle') not in
            {'deep_agent_bundle', 'script_bundle', 'prompt_bundle', 'prompt_md'}
            or any(p.split('/')[0] in {'compiled', 'workflow'} for p in files)):
        raise BundleAssetError('asset_manifest_format_unsupported')
    if manifest.get('package_hash') and 'checksums.json' not in files:
        raise BundleAssetError('asset_manifest_hash_format_unsupported')
    expected = {**parsed.frontmatter, **declarations, 'runtime_mode': 'deep_agent', 'execution_profile': 'general_flexible'}
    # The importer also reads suggested_* and contract/policy objects. Missing
    # caller facts are a gap, not permission for a manifest to override them.
    for key, actual_key in (('suggested_runtime_mode', 'runtime_mode'),
                            ('suggested_execution_protocol', 'execution_protocol')):
        if key in manifest and manifest[key] != expected.get(actual_key):
            raise BundleAssetError('asset_manifest_conflict', key)
    for key in ('execution_protocol', 'agent_policy', 'input_schema', 'output_schema', 'tool_runtime_tools',
                'skill_config', 'template', 'material_plan', 'evidence_required'):
        if key in manifest and key not in expected:
            raise BundleAssetError('asset_manifest_declarations_required', key)
    for key, value in expected.items():
        if key == 'agent_policy' and isinstance(manifest.get(key), dict) and isinstance(value, dict):
            # The importer stores a partial manifest policy merged into host defaults
            # (whitelisted, clamped); compare the declared fields by that same rule.
            from app.services.github_import_service import IMPORT_POLICY_OVERRIDABLE, _build_agent_policy
            declared = _build_agent_policy(has_scripts=False, runtime_mode='deep_agent', frontmatter_policy=manifest[key])
            if any(k in manifest[key] and declared[k] != value.get(k) for k in IMPORT_POLICY_OVERRIDABLE):
                raise BundleAssetError('asset_manifest_conflict', key)
        elif key in manifest and manifest[key] != value:
            comparable = value
            if key == 'output_schema' and isinstance(manifest[key], dict) and manifest[key].get('decision_rules') and isinstance(value, dict):
                comparable = dict(value)
                if 'skill_meta' not in manifest[key] and not (value.get('skill_meta') or {}).get('declared_patterns'):
                    comparable.pop('skill_meta', None)
            if manifest[key] != comparable:
                raise BundleAssetError('asset_manifest_conflict', key)
    # Reuse the ban owner; never copy a prohibited runtime declaration silently.
    def check_policy(value: Any, key: str = '') -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                check_policy(v, k)
        elif isinstance(value, list):
            for v in value:
                check_policy(v, key)
        else:
            if 'model' in key:
                assert_model_allowed(value, where='authoring bundle declaration')
            if key in {'api_base', 'base_url', 'endpoint', 'llm_api_base'}:
                assert_api_base_allowed(value, where='authoring bundle declaration')
    check_policy(manifest)
    check_policy(expected)
    if 'checksums.json' in files:
        try:
            checksums = json.loads(files['checksums.json'])
            issues = validate_checksums_manifest(checksums, files)
        except (ValueError, UnicodeError) as exc:
            raise BundleAssetError('asset_checksums_invalid') from exc
        if issues:
            raise BundleAssetError('asset_checksums_invalid', ','.join(i.code for i in issues))
        if (set(checksums) != {'schema_version', 'files'}
                or any(set(entry) != {'path', 'sha256'} for entry in checksums['files'])):
            raise BundleAssetError('asset_checksums_format_unsupported')
    report = scan_bundle(parsed.full_content,
                         [dict(path=p, type='blob', size=len(b)) for p, b in files.items()],
                         script_contents={p: b.decode('utf-8') for p, b in files.items()
                                          if p.startswith('scripts/') and _editable_text(p, b) is not None},
                         required_packages=parsed.frontmatter.get('required-packages'))
    if report.status == 'incompatible':
        raise BundleAssetError('asset_package_incompatible', ','.join(report.unsupported_capabilities))


def _editable_text(path: str, payload: bytes) -> str | None:
    if path in CONTROL_FILES or PurePosixPath(path).suffix.casefold() not in TEXT_SUFFIXES:
        return None
    if (len(payload) > MAX_TEXT_BYTES or b'\0' in payload
            or payload.startswith((b'%PDF-', b'PK\x03\x04', b'\x89PNG', b'GIF87a', b'GIF89a', b'\xff\xd8\xff'))):
        return None
    try:
        text = payload.decode('utf-8')  # Preserve BOM and CRLF; no fallback encoding.
    except UnicodeError:
        return None
    if any(unicodedata.category(c) == 'Cc' and c not in '\t\r\n' for c in text):
        return None
    return text


@dataclass(frozen=True)
class BundleAsset:
    asset_ref: str
    path: str
    size_bytes: int
    sha256: str
    editable: bool
    source_kind: str
    source_file_id: str | None = None
    source_identity: tuple[int, int] | None = None

    def summary(self) -> dict[str, Any]:
        result = {k: getattr(self, k) for k in ('asset_ref', 'path', 'size_bytes', 'sha256', 'editable', 'source_kind')}
        if self.source_file_id is not None:
            result['source_file_id'] = self.source_file_id
        return result


def _asset(path: str, payload: bytes, kind: str, *, ref: str, editable: bool = False,
           file_id: str | None = None, identity: tuple[int, int] | None = None) -> BundleAsset:
    return BundleAsset(ref, path, len(payload), hashlib.sha256(payload).hexdigest(), editable, kind, file_id, identity)


@dataclass(frozen=True)
class FrozenBundle:
    root: Path | None
    root_identity: tuple[int, int]
    skill_id: str
    version_id: str
    source_kind: str
    files: tuple[BundleAsset, ...]
    text_projection: tuple[tuple[str, str], ...]
    manifest_digest: str
    asset_revision: int = 0

    def summary(self) -> dict[str, Any]:
        return dict(schema_version=SCHEMA_VERSION, asset_revision=self.asset_revision,
                    baseline=dict(skill_id=self.skill_id, version_id=self.version_id, source_kind=self.source_kind,
                    manifest_digest=self.manifest_digest), files=[f.summary() for f in self.files])

    def state(self) -> dict[str, Any]:
        """Private Redis state, never part of a candidate or public response."""
        return json.loads(json.dumps({**asdict(self), 'root': str(self.root) if self.root else None, 'schema_version': SCHEMA_VERSION}))


def restore_bundle(state: Mapping[str, Any]) -> FrozenBundle:
    if state.get('schema_version') != SCHEMA_VERSION:
        raise BundleAssetError('asset_session_reopen_required')
    return FrozenBundle(Path(state['root']) if state['root'] else None, tuple(state['root_identity']), state['skill_id'], state['version_id'],
                        state['source_kind'], tuple(BundleAsset(**{**f, 'source_identity': tuple(f['source_identity']) if f.get('source_identity') else None})
                                                   for f in state['files']),
                        tuple(tuple(f) for f in state['text_projection']), state['manifest_digest'], state['asset_revision'])


def validate_text_candidate(summary: Mapping[str, Any], candidate: Mapping[str, Any]) -> None:
    """Same host path guard for manual PUT, agent tools and final apply."""
    spec = candidate.get('skill_spec') or {}
    if spec.get('runtime_mode') != 'deep_agent':
        raise BundleAssetError('asset_runtime_change_requires_new_session')
    entries = {f['path']: f for f in summary['files']}
    text_files = spec.get('bundle_files') or []
    validate_paths([f['path'] for f in text_files])
    for f in text_files:
        path = f['path']
        if path in CONTROL_FILES or (path in entries and not entries[path]['editable']):
            raise BundleAssetError('asset_candidate_readonly', path)
        if _editable_text(path, f['content'].encode('utf-8')) is None:
            raise BundleAssetError('asset_candidate_text_invalid', path)
    if any(_key(f['path']) in {_key(p) for p in summary.get('deleted_paths', [])} for f in text_files):
        raise BundleAssetError('asset_candidate_deleted_path')
    validate_paths(list(set(entries) | {f['path'] for f in text_files}))


def freeze_bundle(root: Path, *, skill_id: str, version_id: str, source_kind: str = 'exact_version_bundle',
                  declarations: Mapping[str, Any] | None = None,
                  snapshot_files: Sequence[Mapping[str, Any]] | None = None) -> FrozenBundle:
    """Freeze trusted exact root; declarations supply selected-version policy/contracts.

    exact_snapshot requires the existing snapshot's bundle_files (path/size/sha256),
    never its combined source+compiled+bundle content_digest. Roots must be physical
    paths: resolve trusted OS aliases before calling, never an untrusted symlink.
    """
    if not skill_id or not version_id or source_kind not in {'exact_version_bundle', 'exact_snapshot'}:
        raise BundleAssetError('asset_baseline_identity_required')
    files, identities, root_identity = enumerate_bundle(Path(root))
    if source_kind == 'exact_snapshot':
        if snapshot_files is None:
            raise BundleAssetError('asset_snapshot_manifest_required')
        try:
            paths = [f['path'] for f in snapshot_files]
            validate_paths(paths)
            expected = {f['path']: (f['size'], f['sha256']) for f in snapshot_files}
            actual = {p: (len(b), hashlib.sha256(b).hexdigest()) for p, b in files.items()}
            if expected != actual:
                raise BundleAssetError('asset_snapshot_manifest_mismatch')
        except (KeyError, TypeError) as exc:
            raise BundleAssetError('asset_snapshot_manifest_invalid') from exc
    elif snapshot_files is not None:
        raise BundleAssetError('asset_snapshot_source_kind_required')
    _controls(files, declarations or {})
    projection: list[tuple[str, str]] = []
    entries: list[BundleAsset] = []
    total = 0
    for path, payload in sorted(files.items()):
        text = _editable_text(path, payload)
        editable = text is not None and len(projection) < MAX_TEXT_FILES and total + len(payload) <= MAX_TEXT_TOTAL
        if editable:
            projection.append((path, text))
            total += len(payload)
        entries.append(_asset(path, payload, source_kind, ref=_digest([skill_id, version_id, path]),
                              editable=editable, identity=identities[path]))
    digest = _digest(dict(skill_id=skill_id, version_id=version_id, source_kind=source_kind,
                          files=[dict(path=f.path, size_bytes=f.size_bytes, sha256=f.sha256) for f in entries]))
    return FrozenBundle(Path(os.path.abspath(root)), root_identity, skill_id, version_id, source_kind,
                        tuple(entries), tuple(projection), digest)


@dataclass(frozen=True)
class FrozenUpload:
    source: Path
    file_id: str
    role: str
    path: str
    size_bytes: int
    sha256: str
    source_identity: tuple[int, int]


def freeze_upload(source: Path, *, file_id: str, original_name: str, role: str) -> FrozenUpload:
    if not file_id or role not in _ROLES or '/' in original_name or original_name in CONTROL_FILES:
        raise BundleAssetError('asset_upload_invalid')
    validate_paths([original_name])
    try:
        path = safe_asset_path(original_name, role)
    except ValueError as exc:
        raise BundleAssetError('asset_upload_name_invalid', original_name) from exc
    validate_paths([path])
    source = Path(os.path.abspath(source))
    payload, identity = _read_regular(source.parent, source.name)
    if role in {'script', 'readme'}:
        from app.api.v1.library import _ALLOWED_SCRIPT_EXTENSIONS
        if role == 'script' and PurePosixPath(original_name).suffix.lower() not in _ALLOWED_SCRIPT_EXTENSIONS:
            raise BundleAssetError('asset_script_extension_invalid')
        if (role == 'readme' and PurePosixPath(original_name).suffix.lower() not in TEXT_SUFFIXES
                or _editable_text(path, payload) is None):
            raise BundleAssetError('asset_upload_text_required', path)
    return FrozenUpload(source, file_id, role, path, len(payload), hashlib.sha256(payload).hexdigest(), identity)


@dataclass(frozen=True)
class AssetOperation:
    operation_id: str
    action: str
    actor: str
    revision: int
    target_ref: str | None = None
    before_sha256: str | None = None
    upload: FrozenUpload | None = None
    confirmed: bool = False


def validate_operations(baseline: FrozenBundle, operations: Sequence[AssetOperation]) -> None:
    entries = {f.asset_ref: f for f in baseline.files}
    ids = set()
    deleted = set()
    for i, op in enumerate(operations, baseline.asset_revision + 1):
        if not op.actor or not op.operation_id or op.operation_id in ids or op.revision != i:
            raise BundleAssetError('asset_operation_identity_revision_invalid')
        ids.add(op.operation_id)
        if op.action == 'add':
            if op.target_ref or op.before_sha256 or op.upload is None:
                raise BundleAssetError('asset_add_invalid')
            if _key(op.upload.path) in deleted:
                raise BundleAssetError('asset_candidate_deleted_path', op.upload.path)
            path, ref = op.upload.path, _digest([op.operation_id, op.upload.path])
            validate_paths([f.path for f in entries.values()] + [path])
        elif op.action in {'replace', 'delete'}:
            target = entries.get(op.target_ref)
            if target is None or target.path in CONTROL_FILES or target.sha256 != op.before_sha256:
                raise BundleAssetError('asset_operation_target_hash_invalid')
            if (op.action == 'replace' and op.upload is None
                    or op.action == 'delete' and (op.upload is not None or not op.confirmed)):
                raise BundleAssetError('asset_operation_confirmation_invalid')
            path, ref = target.path, target.asset_ref
            if op.action == 'delete':
                del entries[ref]
                deleted.add(_key(path))
                continue
        else:
            raise BundleAssetError('asset_operation_unsupported')
        entries[ref] = BundleAsset(ref, path, op.upload.size_bytes, op.upload.sha256, False, 'library_file', op.upload.file_id)


def _load_baseline(baseline: FrozenBundle) -> dict[str, bytes]:
    if baseline.root is None and baseline.source_kind == 'form_files' and not baseline.files:
        return {}
    files, identities, root_identity = enumerate_bundle(baseline.root)
    if root_identity != baseline.root_identity or set(files) != {f.path for f in baseline.files}:
        raise BundleAssetError('asset_baseline_drift')
    for f in baseline.files:
        if (len(files[f.path]) != f.size_bytes or hashlib.sha256(files[f.path]).hexdigest() != f.sha256
                or identities[f.path] != f.source_identity):
            raise BundleAssetError('asset_baseline_drift', f.path)
    return files


def _load_upload(upload: FrozenUpload) -> bytes:
    payload, identity = _read_regular(upload.source.parent, upload.source.name)
    if (len(payload) != upload.size_bytes or hashlib.sha256(payload).hexdigest() != upload.sha256
            or identity != upload.source_identity):
        raise BundleAssetError('asset_upload_drift', upload.file_id)
    return payload


@dataclass(frozen=True)
class ComposedBundle:
    files: dict[str, bytes]
    result_files: tuple[BundleAsset, ...]
    result_digest: str
    asset_revision: int
    operations: tuple[dict[str, Any], ...]
    baseline: dict[str, Any]
    prepared_asset_digest: str

    def summary(self) -> dict[str, Any]:
        return dict(schema_version=SCHEMA_VERSION, asset_revision=self.asset_revision, baseline=dict(self.baseline),
                    operations=[dict(op) for op in self.operations], prepared_asset_digest=self.prepared_asset_digest,
                    result_files=[f.summary() for f in self.result_files], result_digest=self.result_digest)


def compose_bundle(baseline: FrozenBundle, *, skill_md: bytes, text_files: Mapping[str, str] | None = None,
                   operations: Sequence[AssetOperation] = (), declarations: Mapping[str, Any] | None = None) -> ComposedBundle:
    files = _load_baseline(baseline)
    validate_operations(baseline, operations)
    origins = {f.path: f for f in baseline.files}
    refs = {f.asset_ref: f for f in baseline.files}
    deleted, operation_paths = set(), set()
    audit = []
    for op in operations:
        target = refs.get(op.target_ref)
        path = target.path if target else op.upload.path
        if op.action == 'add' and path in files:
            raise BundleAssetError('asset_path_collision', path)
        operation_paths.add(path)
        if op.action == 'delete':
            files.pop(path)
            origins.pop(path)
            deleted.add(path)
            refs.pop(op.target_ref)
        else:
            if len(files) + (path not in files) > MAX_PACKAGE_FILES:
                raise BundleAssetError('asset_file_count_exceeded')
            if sum(map(len, files.values())) - len(files.get(path, b'')) + op.upload.size_bytes > MAX_BUNDLE_TOTAL_BYTES:
                raise BundleAssetError('asset_total_bytes_exceeded')
            payload = _load_upload(op.upload)
            files[path] = payload
            origins[path] = _asset(path, payload, 'library_file', ref=target.asset_ref if target else _digest([op.operation_id, path]),
                                   file_id=op.upload.file_id)
            refs[origins[path].asset_ref] = origins[path]
        audit.append(dict(operation_id=op.operation_id, action=op.action, target_ref=op.target_ref, path=path,
                          file_id=op.upload.file_id if op.upload else None, role=op.upload.role if op.upload else None,
                          before_sha256=op.before_sha256, after_sha256=origins[path].sha256 if path in origins else None,
                          actor=op.actor, revision=op.revision))
    from app.services.decision_rules_lifecycle import RULE_PATH, declaration, verify_file
    if declarations is not None and declaration(declarations) is None:
        files.pop(RULE_PATH, None)
        origins.pop(RULE_PATH, None)
    text_files = text_files or {}
    validate_paths(list(text_files))
    if len(text_files) > MAX_TEXT_FILES:
        raise BundleAssetError('asset_text_file_count_exceeded')
    total = 0
    for path, text in text_files.items():
        if _key(path) in {_key(p) for p in deleted}:
            raise BundleAssetError('asset_candidate_deleted_path', path)
        if path in operation_paths or path in CONTROL_FILES or (path in origins and not origins[path].editable):
            raise BundleAssetError('asset_candidate_readonly', path)
        if not isinstance(text, str):
            raise BundleAssetError('asset_candidate_text_required', path)
        payload = text.encode('utf-8')
        if _editable_text(path, payload) is None:
            raise BundleAssetError('asset_candidate_text_invalid', path)
        total += len(payload)
        if total > MAX_TEXT_TOTAL:
            raise BundleAssetError('asset_text_total_exceeded')
        if files.get(path) != payload:
            files[path] = payload
            origins[path] = _asset(path, payload, 'candidate_text', ref=origins[path].asset_ref if path in origins else _digest(['text', path]),
                                   editable=True)
    if files.get('SKILL.md') != skill_md:
        files['SKILL.md'] = skill_md
        origins['SKILL.md'] = _asset('SKILL.md', skill_md, 'host_generated', ref=origins['SKILL.md'].asset_ref if 'SKILL.md' in origins else _digest(['host', baseline.version_id, 'SKILL.md']))
    if declarations is not None:
        old_manifest = json.loads(files.get('skill.pkg.json', b'{}'))
        old_rule = (old_manifest.get('output_schema') or {}).get('decision_rules')
        from app.services.material_blocks.record_writing import has_declaration, declaration as writing_declaration
        writing = has_declaration(declarations)
        if writing:
            writing_declaration(dict(declarations, runtime_mode='deep_agent'), complete=True)
            old_manifest.update(deepcopy(dict(declarations)))
        if writing or declaration(declarations) or old_rule:
            old_manifest.update(pack_format=old_manifest.get('pack_format', 'deep_agent_bundle'),
                runtime_mode='deep_agent', execution_protocol=declarations.get('execution_protocol', 'tool_runtime_v1'),
                output_schema=declarations.get('output_schema') or {})
            files['skill.pkg.json'] = json.dumps(old_manifest, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
            origins['skill.pkg.json'] = _asset('skill.pkg.json', files['skill.pkg.json'], 'host_generated', ref=_digest(['host', baseline.version_id, 'skill.pkg.json']))
        verify_file(declarations, files.get(RULE_PATH))
    if 'checksums.json' in files:
        checksums = build_checksums_manifest(files)
        if checksums != json.loads(files['checksums.json']):
            files['checksums.json'] = json.dumps(checksums, ensure_ascii=False, sort_keys=True,
                                                 separators=(',', ':')).encode('utf-8')
            origins['checksums.json'] = _asset('checksums.json', files['checksums.json'], 'host_generated',
                                              ref=origins['checksums.json'].asset_ref)
    _quotas(files)
    _controls(files, declarations or {})
    # Catch source writes/removals after the bytes used for composition were read.
    _load_baseline(baseline)
    for op in operations:
        if op.upload:
            _load_upload(op.upload)
    results = tuple(replace(origins[p], source_identity=None) for p in sorted(files))
    facts = [dict(path=f.path, size_bytes=f.size_bytes, sha256=f.sha256) for f in results]
    revision = baseline.asset_revision + len(operations)
    baseline_summary = baseline.summary()['baseline']
    semantic_ops = [{k: op[k] for k in ('action', 'target_ref', 'path', 'file_id', 'role', 'before_sha256', 'after_sha256')}
                    for op in audit]
    prepared = _digest(dict(baseline=baseline_summary, files=facts, operations=semantic_ops, asset_revision=revision))
    return ComposedBundle(dict(sorted(files.items())), results, _digest(facts), revision, tuple(audit), baseline_summary, prepared)


def verify_readback(root: Path, expected: ComposedBundle) -> None:
    """Verify the persisted complete set by raw bytes hash, independent of provenance."""
    try:
        files, _, _ = enumerate_bundle(Path(root))
        facts = [dict(path=p, size_bytes=len(b), sha256=hashlib.sha256(b).hexdigest()) for p, b in sorted(files.items())]
        if _digest(facts) != expected.result_digest:
            raise BundleAssetError('asset_readback_mismatch')
    except BundleAssetError as exc:
        raise BundleAssetError('asset_readback_mismatch', str(exc)) from exc


def result_file_facts(metadata: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Validate persisted file facts, without consulting source file IDs."""
    try:
        if metadata['schema_version'] != SCHEMA_VERSION:
            raise ValueError('schema')
        entries = metadata['result_files']
        validate_paths([f['path'] for f in entries])
        facts = sorted([dict(path=f['path'], size_bytes=f['size_bytes'], sha256=f['sha256'])
                        for f in entries], key=lambda f: f['path'])
        for f in facts:
            if (type(f['size_bytes']) is not int or f['size_bytes'] < 0
                    or not isinstance(f['sha256'], str) or len(f['sha256']) != 64
                    or any(c not in '0123456789abcdef' for c in f['sha256'])):
                raise ValueError('facts')
        if _digest(facts) != metadata['result_digest'] or 'SKILL.md' not in {f['path'] for f in facts}:
            raise ValueError('digest')
        return facts
    except (KeyError, TypeError, ValueError) as exc:
        raise BundleAssetError('asset_result_manifest_invalid') from exc


def verify_result_bundle(root: Path, metadata: Mapping[str, Any]) -> None:
    expected = result_file_facts(metadata)
    files, _, _ = enumerate_bundle(root)
    actual = [dict(path=p, size_bytes=len(b), sha256=hashlib.sha256(b).hexdigest())
              for p, b in sorted(files.items())]
    if actual != expected:
        raise BundleAssetError('asset_readback_mismatch')


def rebuild_imported_bundle_assets(root: Path, *, skill_id: str, version_id: str) -> dict[str, Any]:
    """Target-local facts from imported bytes; source IDs confer no authorization."""
    files, _, _ = enumerate_bundle(root)
    entries = [_asset(p, b, 'content_release_bundle', ref=_digest([skill_id, version_id, p]),
                      editable=_editable_text(p, b) is not None).summary() for p, b in sorted(files.items())]
    facts = [dict(path=f['path'], size_bytes=f['size_bytes'], sha256=f['sha256']) for f in entries]
    return dict(schema_version=SCHEMA_VERSION, asset_revision=0,
                baseline=dict(skill_id=skill_id, version_id=version_id, source_kind='content_release_bundle',
                              manifest_digest=_digest(facts)), operations=[], result_files=entries,
                result_digest=_digest(facts))


def empty_bundle(identity: str) -> FrozenBundle:
    """Form/create has no directory to inherit; identity is a host generation ID."""
    return FrozenBundle(None, (0, 0), '', identity, 'form_files', (), (), _digest(['form_files', identity]))


def restore_operations(state: Mapping[str, Any]) -> tuple[AssetOperation, ...]:
    operations = []
    for raw in state.get('operations', []):
        value = dict(raw)
        upload = value.get('upload')
        if upload:
            value['upload'] = FrozenUpload(**{**upload, 'source': Path(upload['source']),
                                             'source_identity': tuple(upload['source_identity'])})
        operations.append(AssetOperation(**value))
    return tuple(operations)


def with_operations(baseline: FrozenBundle, operations: Sequence[AssetOperation], composed: ComposedBundle | None = None) -> dict[str, Any]:
    state = baseline.state()
    state['operations'] = [dict(asdict(op), upload={**asdict(op.upload), 'source': str(op.upload.source)} if op.upload else None)
                           for op in operations]
    if composed is None:
        return state
    # A text candidate is not an applied file operation: target CAS binds the
    # source bytes that will actually be removed/replaced, not pending prose.
    baseline_refs = {f.asset_ref: f for f in baseline.files}
    state['effective_files'] = [(baseline_refs[f.asset_ref] if f.source_kind == 'candidate_text' and f.asset_ref in baseline_refs else f).summary()
                                for f in composed.result_files]
    state['deleted_paths'] = sorted({op['path'] for op in composed.operations if op['action'] == 'delete'})
    state['prepared_asset_digest'] = composed.prepared_asset_digest
    return state


def asset_summary(state: Mapping[str, Any]) -> dict[str, Any]:
    result = restore_bundle(state).summary()
    if 'effective_files' in state:
        result.update(files=state['effective_files'], deleted_paths=state.get('deleted_paths', []),
                      asset_revision=result['asset_revision'] + len(state.get('operations', [])),
                      prepared_asset_digest=state.get('prepared_asset_digest'))
    return result


def authorized_upload(conn, *, file_id: str, role: str, user_id: str, is_admin: bool = False) -> FrozenUpload:
    from app.services.library_file_service import get_file_or_raise
    from app.core.storage import resolve_file_reference_path
    try:
        row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
        if row.get('lifecycle_status') != 'active':
            raise ValueError('inactive')
        source = resolve_file_reference_path(row)
    except ValueError as exc:
        raise BundleAssetError('asset_file_not_accessible') from exc
    return freeze_upload(source, file_id=file_id, original_name=row['original_name'], role=role)


def verify_upload_sources(conn, state, *, user_id, is_admin):
    for op in restore_operations(state):
        if op.upload:
            live = authorized_upload(conn, file_id=op.upload.file_id, role=op.upload.role, user_id=user_id, is_admin=is_admin)
            if live != op.upload:
                raise BundleAssetError('asset_upload_drift', op.upload.file_id)
            _load_upload(op.upload)
