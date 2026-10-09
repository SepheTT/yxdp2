"""PR4 saved ability form adapter; PG input truth, Redis recomputable analysis.

Workflow cards have no saved form owner here. Sample sheet/header/mapping
confirmation is absent from FormInput, so it is never invented by this adapter.
"""
from __future__ import annotations

import hashlib
import json

from app.core.storage import resolve_file_reference_path
from app.schemas.authoring_analysis import TargetDependencies
from app.schemas.authoring_annotations import (
    AnalysisSnapshot, AnalysisTarget, SourceField, PlatformSnapshot, RuleCheck,
    RuleParam, Location, content_hash,
)
from app.schemas.authoring_dependencies import InputContractFact, InputFieldFact, SampleSelection, SampleStructure
from app.schemas.authoring_form import AuthoringFormInput
from app.services import authoring_form_compile_service as compile
from app.services import authoring_form_service as forms
from app.services.authoring_form_assembler import form_input_schema
from app.services.authoring_annotation_service import AuthoringAnnotationAnalysisService, ABILITY_CONTEXT_DEPENDENCIES
from app.services.authoring_dependency_service import read_sample_structure
from app.services.general_authoring_draft_store import DraftConflict
from app.services.library_file_service import get_file_or_raise


class AuthoringFormAnalysisService:
    def __init__(self, *, analysis=None):
        self.analysis = analysis or AuthoringAnnotationAnalysisService()

    @staticmethod
    def _row(conn, form_draft_id, user_id, expected_revision=None):
        row = forms._owned(conn, form_draft_id, user_id)
        if expected_revision is not None and row['revision'] != expected_revision:
            raise forms.AuthoringFormError('form_revision_conflict', 409)
        if row['state'] == 'archived':
            raise forms.AuthoringFormError('form_archived', 409)
        return row

    @staticmethod
    def _files(conn, form, *, user_id, is_admin):
        forms.validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
        facts = []
        for fid in dict.fromkeys([a.file_id for a in form.assets] + form.basis_file_ids):
            row = get_file_or_raise(conn, file_id=fid, user_id=user_id, is_admin=is_admin)
            try:
                file_hash = hashlib.sha256(resolve_file_reference_path(row).read_bytes()).hexdigest()
            except (OSError, ValueError) as exc:
                raise forms.AuthoringFormError('form_asset_unavailable', 503) from exc
            facts.append(dict(file_id=fid, title=row['original_name'], file_hash=file_hash))
        return facts

    def _snapshot(self, conn, row, *, user_id, is_admin):
        form = AuthoringFormInput.model_validate(row['form_json'])
        files = self._files(conn, form, user_id=user_id, is_admin=is_admin)
        try:
            catalog = compile.sessions._brief_catalog(conn, user_id=user_id, is_admin=is_admin)
        except Exception as exc:
            raise forms.AuthoringFormError('form_catalog_unavailable', 503) from exc
        resources = compile.apply_owner._resolve_resources(conn,
            resources=[dict(file_id=f, role='reference') for f in form.basis_file_ids],
            user_id=user_id, is_admin=is_admin)
        bundle, _, asset_errors = compile.read_assets(conn, form, user_id=user_id, is_admin=is_admin)
        generation = compile._generation(row, row['revision'])
        # Reuse saved checks; initialization never organizes checks via a model.
        checks = generation.get('checks', []) if generation else []
        issues, _, _, _ = compile.deterministic_form_checks(form, catalog, resources,
            bundle=bundle, asset_errors=asset_errors, checks=checks)
        fields = {k: SourceField(section=k, field_key=k, text=getattr(form, k)) for k, _ in compile.SECTIONS}
        extras = (
            SourceField(section='purpose', field_key='name', text=form.name),
            SourceField(section='input', field_key='processing', text=json.dumps(compile.form_choices(form), ensure_ascii=False, sort_keys=True)),
            SourceField(section='input', field_key='assets', text=json.dumps(dict(
                assets=[a.model_dump() for a in form.assets], basis_file_ids=form.basis_file_ids, files=files), ensure_ascii=False, sort_keys=True)),
        )
        targets = tuple(AnalysisTarget(target_id=k, fields=(fields[k],),
            context=tuple(fields[c] for c in ABILITY_CONTEXT_DEPENDENCIES[k]) + extras)
            for k in fields)
        rule_checks = []
        field_locations = {k: Location(section=k, field_key=k) for k in fields}
        field_locations.update(name=Location(section='purpose', field_key='name'),
            processing=Location(section='input', field_key='processing'), assets=Location(section='input', field_key='assets'))
        for item in issues:
            for key in item['field_keys']:
                # Fixed host templates consume the same actual form owner issue.
                rule_checks.append(RuleCheck(code=item['code'], owner_ref=item['owner_ref'],
                    location=field_locations[key], triggered=True,
                    params=(RuleParam(name='message', value=item['message_template']),)))
        schema = form_input_schema(form)
        contract = InputContractFact(processing_kind=form.processing, status='verified',
            owner_ref='authoring_form_assembler.form_input_schema',
            fields=tuple(InputFieldFact(key=f['key'], label=f.get('label', f['key']),
                type=f['type'], required=bool(f.get('required'))) for f in schema['fields']))
        samples = [a for a in form.assets if a.role == 'input_sample']
        sample = (read_sample_structure(conn, SampleSelection(file_id=samples[0].file_id, role='input_sample'),
                  user_id=user_id, is_admin=is_admin) if len(samples) == 1 else
                  SampleStructure(status='unconfirmed' if samples else 'not_selected'))
        deps = tuple(TargetDependencies(target_id=t.target_id, contract=contract, sample=sample) for t in targets)
        snapshot = AnalysisSnapshot(form_draft_id=str(row['form_draft_id']), revision=row['revision'], mode='ability',
            processing_kind=form.processing, targets=targets, dependency_hash=self.analysis.dependency_hash(deps),
            platform_snapshot=PlatformSnapshot(status='verified', catalog_revision=catalog['catalog_revision'], checks=tuple(rule_checks)))
        return snapshot, deps, content_hash(files), issues

    def begin(self, conn, *, form_draft_id, expected_revision, request_id, targets=None,
              mode='ability', user_id, is_admin=False):
        row = self._row(conn, form_draft_id, user_id, expected_revision)
        if mode != 'ability':
            raise forms.AuthoringFormError('form_workflow_analysis_not_connected')
        analysis_id = 'ana_' + content_hash(dict(owner=user_id, form=form_draft_id, request=request_id))[:32]
        # Idempotency binds request parameters, not mutable catalogs/routes/files.
        request_hash = content_hash(dict(revision=expected_revision, targets=targets, mode=mode))
        from app.services.general_authoring_draft_store import DraftNotFound
        try:
            saved = self.analysis.store.get_analysis(user_id=user_id, form_id=form_draft_id,
                analysis_id=analysis_id, now=self.analysis.clock())
        except DraftNotFound:
            saved = None
        if saved is not None:
            if saved.get('form_request_hash') != request_hash:
                raise DraftConflict('analysis_request_conflict')
            return self.get(conn, form_draft_id=form_draft_id, analysis_id=analysis_id, user_id=user_id, is_admin=is_admin)
        snapshot, deps, files_hash, issues = self._snapshot(conn, row, user_id=user_id, is_admin=is_admin)
        conn.commit()  # No PG transaction held during model work or Redis waits.
        state = self.analysis.begin(conn, user_id=user_id, request_id=request_id, snapshot=snapshot, dependencies=deps,
            targets=targets, form_metadata=dict(form_request_hash=request_hash,
                source_form_hash=content_hash(row['form_json']), files_hash=files_hash, platform_issues=issues))
        conn.commit()
        return self.get(conn, form_draft_id=form_draft_id, analysis_id=state.analysis_id, user_id=user_id, is_admin=is_admin)

    def _current(self, conn, row, saved, *, user_id, is_admin):
        current = row['state'] != 'archived' and row['revision'] == saved['revision'] and content_hash(row['form_json']) == saved['source_form_hash']
        if current:
            try:
                files = self._files(conn, AuthoringFormInput.model_validate(row['form_json']), user_id=user_id, is_admin=is_admin)
                current = content_hash(files) == saved['files_hash']
            except (forms.AuthoringFormError, ValueError):
                current = False
        conn.commit()
        if not current:
            self.analysis.stale(user_id=user_id, form_id=str(row['form_draft_id']), analysis_id=saved['analysis_id'])
        return current

    def _load(self, conn, *, form_draft_id, analysis_id, user_id, is_admin):
        # Owner check happens before touching Redis, including admin callers.
        row = forms._owned(conn, form_draft_id, user_id)
        saved = self.analysis.store.get_analysis(user_id=user_id, form_id=form_draft_id,
            analysis_id=analysis_id, now=self.analysis.clock())
        current = self._current(conn, row, saved, user_id=user_id, is_admin=is_admin)
        return saved, current

    @staticmethod
    def _public(state, saved):
        result = state.model_dump(mode='json')
        result.update(mode='ability', available_modes=['ability'], workflow_analysis_available=False,
                      platform_issues=saved.get('platform_issues', []))
        if state.status == 'stale':
            result['message'] = '待重新分析'
        return result

    def get(self, conn, *, form_draft_id, analysis_id, user_id, is_admin=False):
        saved, _ = self._load(conn, form_draft_id=form_draft_id, analysis_id=analysis_id, user_id=user_id, is_admin=is_admin)
        return self._public(self.analysis.get(user_id=user_id, form_id=form_draft_id, analysis_id=analysis_id), saved)

    def cancel(self, conn, *, form_draft_id, analysis_id, user_id, is_admin=False):
        saved, _ = self._load(conn, form_draft_id=form_draft_id, analysis_id=analysis_id, user_id=user_id, is_admin=is_admin)
        return self._public(self.analysis.cancel(user_id=user_id, form_id=form_draft_id, analysis_id=analysis_id), saved)

    def analyze_target(self, conn, *, form_draft_id, analysis_id, target_id, attempt_id, user_id, is_admin=False):
        saved, current = self._load(conn, form_draft_id=form_draft_id, analysis_id=analysis_id, user_id=user_id, is_admin=is_admin)
        if not current:
            raise DraftConflict('analysis_not_active')
        snapshot = AnalysisSnapshot.model_validate_json(json.dumps(saved['frozen_snapshot']))
        deps = tuple(TargetDependencies.model_validate_json(json.dumps(d)) for d in saved['frozen_dependencies'])
        def continuing():
            row = forms._owned(conn, form_draft_id, user_id)
            return self._current(conn, row, saved, user_id=user_id, is_admin=is_admin)
        try:
            state = self.analysis.analyze_target(conn, user_id=user_id, analysis_id=analysis_id,
                snapshot=snapshot, dependencies=deps, target_id=target_id, attempt_id=attempt_id, should_continue=continuing)
            return self.get(conn, form_draft_id=form_draft_id, analysis_id=state.analysis_id,
                user_id=user_id, is_admin=is_admin)
        finally:
            conn.commit()
