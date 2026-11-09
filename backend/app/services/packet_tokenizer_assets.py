"""Admin-registered immutable tokenizer files in the existing platform storage.

Registration does not approve a model route. The registry's packet_v2 policy
must separately pin the returned reference. No skill bundle contains the file.
"""
import hashlib
import json
import os
import tempfile
from typing import Literal

from pydantic import Field

from app.core.storage import get_storage
from app.services.per_check_packet_contract import ContentModel, digest

COUNT_POLICY = 'packet-final-messages/v1'
MAX_TOKENIZER_BYTES = 32 * 1024 * 1024


class PlatformTokenizerReference(ContentModel):
    source: Literal['platform_asset/v1']
    asset_id: str = Field(pattern=r'^pta_[0-9a-f]{64}$')
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    count_policy: Literal['packet-final-messages/v1']
    chat_template_identity: str = Field(min_length=1, max_length=512, pattern=r'\S')


def _descriptor(sha256, chat_template_identity, count_policy):
    return dict(source='platform_asset/v1', sha256=sha256,
        count_policy=count_policy, chat_template_identity=chat_template_identity)


def _path(key):
    storage = get_storage()
    path = storage.local_path(key)
    # Do not follow namespace symlinks outside the active storage root.
    root = storage.local_path('platform').parent.resolve()
    if not path.resolve().is_relative_to(root):
        raise ValueError('packet_tokenizer_asset_path_invalid')
    return path


def _write_once(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Publish complete bytes atomically, without ever replacing an existing file.
    with tempfile.NamedTemporaryFile(dir=path.parent) as staged:
        staged.write(data)
        staged.flush()
        os.fchmod(staged.fileno(), 0o444)
        try:
            os.link(staged.name, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError('packet_tokenizer_asset_immutable')


def register_tokenizer_asset(data, *, sha256, chat_template_identity, registered_by, count_policy=COUNT_POLICY):
    """Called only by the admin API; accepts bytes, never an arbitrary host path."""
    if not data or len(data) > MAX_TOKENIZER_BYTES:
        raise ValueError('packet_tokenizer_asset_size_invalid')
    descriptor = _descriptor(sha256, chat_template_identity, count_policy)
    reference = PlatformTokenizerReference.model_validate(dict(descriptor, asset_id='pta_' + digest(descriptor))).model_dump()
    if hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError('packet_tokenizer_asset_hash_invalid')
    from tokenizers import Tokenizer
    try:
        Tokenizer.from_str(data.decode('utf-8'))
    except Exception as exc:
        raise ValueError('packet_tokenizer_asset_format_invalid') from exc
    _write_once(_path(f'platform/tokenizers/blobs/{sha256}.json'), data)
    manifest_path = _path(f'platform/tokenizers/registrations/{reference["asset_id"]}.json')
    # Re-registration is idempotent; retain the original administrator receipt.
    if not manifest_path.exists():
        manifest = dict(schema_version='platform-tokenizer-registration/v1',
            reference=reference, registered_by=registered_by)
        _write_once(manifest_path, json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode())
    resolve_tokenizer_asset(reference)
    return reference


def resolve_tokenizer_asset(reference):
    ref = PlatformTokenizerReference.model_validate(reference).model_dump()
    descriptor = {k:v for k,v in ref.items() if k != 'asset_id'}
    if ref['asset_id'] != 'pta_' + digest(descriptor):
        raise ValueError('packet_tokenizer_asset_identity_invalid')
    try:
        manifest = json.loads(_path(f'platform/tokenizers/registrations/{ref["asset_id"]}.json').read_bytes())
        if (not isinstance(manifest, dict) or manifest.get('schema_version') != 'platform-tokenizer-registration/v1'
                or manifest.get('reference') != ref or not manifest.get('registered_by')):
            raise ValueError('packet_tokenizer_asset_registration_invalid')
        path = _path(f'platform/tokenizers/blobs/{ref["sha256"]}.json')
        if hashlib.sha256(path.read_bytes()).hexdigest() != ref['sha256']:
            raise ValueError('packet_tokenizer_asset_hash_invalid')
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('packet_tokenizer_asset_unavailable_unapproved') from exc
    return dict(path=str(path), sha256=ref['sha256'], reference=ref)


def validate_capacity_asset(capacity):
    """Registry write gate; shape/template/default equality is owned by RoutePolicy."""
    reference = ((capacity or {}).get('packet_v2') or {}).get('platform_tokenizer')
    if reference is not None:
        resolve_tokenizer_asset(reference)
