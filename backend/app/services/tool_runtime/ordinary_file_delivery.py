"""Serve bounded windows for the exact ordinary file authorized by the host."""
import hashlib
import hmac
import json

from app.services.knowledge_source_projection_service import (
    LOCATOR_KIND_FILE_UNIT, RUNTIME_OWNER_TOOL_RUNTIME, USAGE_CITATION, _receipt_seal_secret,
)

NAME = 'read_uploaded_file'


class OrdinaryFileDelivery:
    def __init__(self, material, frozen_manifest, registry, *, check_access):
        if not registry.run_id or frozen_manifest != material.manifest():
            raise ValueError('ordinary_file_material_changed')
        self.material = material
        self.manifest = frozen_manifest
        self.registry = registry
        self.check_access = check_access

    def _cursor(self, ordinal, start):
        address = f'{ordinal}.{start}'
        payload = f'{self.registry.run_id}:{self.manifest["material_revision"]}:{address}'
        signature = hmac.new(_receipt_seal_secret(), b'ordinary-file-continuation/v1\0' + payload.encode(),
            hashlib.sha256).hexdigest()
        return f'{address}.{signature}'

    def _position(self, cursor):
        if not isinstance(cursor, str) or len(cursor) > 100:
            raise ValueError('ordinary_file_cursor_invalid')
        try:
            index, start, _ = cursor.split('.')
            position = int(index), int(start)
        except ValueError as exc:
            raise ValueError('ordinary_file_cursor_invalid') from exc
        if not hmac.compare_digest(self._cursor(*position), cursor):
            raise ValueError('ordinary_file_cursor_invalid')
        return position

    def read(self, args, *, window_chars=None):
        if not isinstance(args, dict) or args.keys() - {'cursor'}:
            raise ValueError('ordinary_file_reader_args_invalid')
        self.check_access()
        if not self.material.units:
            return dict(tool=NAME, ok=True, windows=[], next_cursor=None, material_gaps=list(self.material.gaps))
        position = (1, 0) if args.get('cursor', '') == '' else self._position(args['cursor'])
        windows, delivered = [], 0
        while position:
            unit, start, end, following = self.material.slice(*position)
            text = unit.text[start:end]
            source = self._mint(unit, start, end, text)
            window = dict(unit_key=unit.key, ordinal=unit.ordinal, page_no=source.page_no,
                start=start, end=end, source_ref=source.source_ref, text=text)
            if window_chars is not None:
                # The window JSON sits inside the outer request's tool-message string.
                size = len(json.dumps(json.dumps(window, ensure_ascii=False), ensure_ascii=False)) - 2
                size += 2 if windows else 0  # JSON list separator
                if windows and delivered + size > window_chars:
                    break
                # Let transport admission report the real limit for a single oversized window.
                delivered += size
            windows.append(window)
            position = following
        return dict(tool=NAME, ok=True, windows=windows, next_cursor=self._cursor(*position) if position else None)

    def _mint(self, unit, start, end, text):
        evidence_hash = hashlib.sha256(text.encode()).hexdigest()
        kwargs = dict(document_name=self.material.name, usage=USAGE_CITATION, runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
            excerpt=text, delivery_window=(start, end), evidence_text_hash=evidence_hash,
            origin_run_id=self.registry.run_id, channel=NAME, window_role='object')
        exact = self.material.identity.get('exact')
        if exact:
            kwargs['evidence_text_hash'] = unit.locator['evidence_text_hash']
            return self.registry.mint(document_id=exact['doc_id'], chunk_id=unit.key, page_no=unit.locator['page_no'],
                exact_evidence_scope=exact, **kwargs)
        locator = {key: self.manifest[key] for key in ('file_id', 'file_sha256', 'material_revision', 'parser_revision')}
        locator.update(unit_key=unit.key, ordinal=unit.ordinal, start=start, end=end, window_hash=evidence_hash)
        return self.registry.mint(document_id=None, locator_kind=LOCATOR_KIND_FILE_UNIT, file_locator=locator, **kwargs)
