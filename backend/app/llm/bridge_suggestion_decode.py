"""Normalize Bridge model replies before the canonical authoring validators.

The tool schemas and author-submitted inputs stay strict. This layer only
recovers representations. Source, quote and membership authority stays with
the respective Bridge and sample ledger owners.
"""

import json
import re

from pydantic import ValidationError

from app.schemas.authoring_assist import (
    MaterialGapSuggestion, MaterialItemSuggestion, MaterialQuote,
    MaterialSuggestionOutput, ReferenceSuggestionAspect, ReferenceSuggestionItem,
    ReferenceSuggestionOutput,
)


REFERENCE_TOOL = 'submit_reference_scope_v1'
MATERIAL_TOOL = 'submit_material_preparation_v1'
TARGET_TOOL = 'submit_target_scope_v1'
SAMPLE_TOOL = 'submit_target_scope_sample_v1'
TOOLS = frozenset((REFERENCE_TOOL, MATERIAL_TOOL, TARGET_TOOL, SAMPLE_TOOL))


def _container(value):
    """Use the same container decoding as the authoring response schemas."""
    if isinstance(value, str) and value.lstrip()[:1] in ('[', '{'):
        try:
            decoded = json.loads(value)
        except ValueError:
            return value
        if isinstance(decoded, (list, dict)):
            return decoded
    return value


def _single_id(value):
    value = _container(value)
    return [value] if isinstance(value, str) and value.strip() else value


class _AliasConflict(ValueError):
    pass


class _Decode:
    def __init__(self):
        self.changes = []
        self.material_errors = []
        self.reference_ids = set()
        self.reference_unknown = False

    def note(self, path, code, **details):
        # All paths are caller-owned canonical names and numeric row indices.
        self.changes.append(dict(loc=list(path), type=code, **details))

    def record(self, raw, fields, path, *, aliases=None, scalar_ids=()):
        raw = _container(raw)
        if not isinstance(raw, dict):
            return raw
        result = {key: value for key, value in raw.items() if key in fields}
        extra_count = len(raw) - len(result)
        if extra_count:
            self.note(path, 'extra_fields_discarded', count=extra_count)
        for field in scalar_ids:
            if field in result:
                value = _single_id(result[field])
                if value != result[field]:
                    self.note((*path, field), 'id_list_normalized')
                    result[field] = value
        for field, alias in (aliases or {}).items():
            if alias not in raw:
                continue
            value = _single_id(raw[alias]) if field in scalar_ids else raw[alias]
            if field in result and result[field] != value:
                raise _AliasConflict(field)
            if field not in result:
                self.note((*path, field), 'alias_normalized')
                result[field] = value
        return result

    def rows(self, raw, path, normalize, model, *, max_rows, on_reject=None):
        raw = _container(raw)
        if isinstance(raw, dict):
            raw = [raw]
            self.note(path, 'single_item_normalized')
        if not isinstance(raw, list) or len(raw) > max_rows:
            return raw
        result = []
        for index, row in enumerate(raw):
            loc = (*path, index)
            try:
                value = normalize(row, loc)
                validated = model.model_validate(value)
            except (ValidationError, _AliasConflict) as exc:
                if isinstance(exc, ValidationError):
                    from app.llm.form_describe_diagnostics import bridge_validation_errors

                    issues = bridge_validation_errors(exc)
                else:
                    issues = [dict(loc=[exc.args[0]], type='alias_conflict')]
                for issue in issues:
                    self.note((*loc, *issue['loc']), issue['type'])
                if on_reject:
                    on_reject(row, loc, issues)
            else:
                result.append(validated.model_dump(mode='json'))
        return result

    def material(self, raw):
        result = self.record(raw, MaterialSuggestionOutput.model_fields, ())
        if not isinstance(result, dict):
            return result

        def item(value, loc):
            value = self.record(value, MaterialItemSuggestion.model_fields, loc,
                aliases=dict(aspect_ids='aspect_id', source_ids='source_id', guideline_ids='guideline_id'),
                scalar_ids=('aspect_ids', 'source_ids', 'guideline_ids'))
            if isinstance(value, dict) and 'definition_quote' in value:
                value['definition_quote'] = self.record(value['definition_quote'],
                    MaterialQuote.model_fields, (*loc, 'definition_quote'))
            return value

        def gap(value, loc):
            value = self.record(value, MaterialGapSuggestion.model_fields, loc)
            if isinstance(value, dict) and 'author_quote' in value:
                value['author_quote'] = self.record(value['author_quote'],
                    MaterialQuote.model_fields, (*loc, 'author_quote'))
            return value

        def rejected(_, loc, issues):
            self.material_errors.extend(dict(type=issue['type'], loc=[*loc, *issue['loc']])
                for issue in issues)

        for key, normalize, model in (
                ('items', item, MaterialItemSuggestion), ('gaps', gap, MaterialGapSuggestion)):
            if key in result:
                result[key] = self.rows(result[key], (key,), normalize, model,
                    max_rows=200, on_reject=rejected)
        return result

    def reference(self, raw):
        result = self.record(raw, ReferenceSuggestionOutput.model_fields, (), scalar_ids=('reviewed_ids',))
        if not isinstance(result, dict):
            return result
        aspects = _container(result.get('aspects'))
        if isinstance(aspects, dict):
            aspects = [aspects]
            self.note(('aspects',), 'single_item_normalized')
        if not isinstance(aspects, list) or len(aspects) > 100:
            return result

        def item(value, loc):
            # Keep #1468's reason/notes behavior in the canonical leaf class.
            fields = {*ReferenceSuggestionItem.model_fields, 'notes'}
            return self.record(value, fields, loc, aliases=dict(id='candidate_id'))

        def rejected(value, _, issues):
            value = _container(value)
            rid = value.get('id', value.get('candidate_id')) if isinstance(value, dict) else None
            ambiguous = any(issue['type'] == 'alias_conflict' for issue in issues)
            if not ambiguous and isinstance(rid, str) and re.fullmatch(r'R[0-9]{5}', rid):
                self.reference_ids.add(rid)
            else:
                self.reference_unknown = True

        groups = []
        for index, raw_aspect in enumerate(aspects):
            loc = ('aspects', index)
            group = self.record(raw_aspect, ReferenceSuggestionAspect.model_fields, loc)
            if isinstance(group, dict):
                for key in ('suggested', 'possible'):
                    if key in group:
                        group[key] = self.rows(group[key], (*loc, key), item, ReferenceSuggestionItem,
                            max_rows=10000, on_reject=rejected)
            groups.append(group)
        result['aspects'] = groups
        return result

    def target(self, raw, model):
        from app.services.authoring_target_scope import TargetClassOutput

        def fail_class(reason):
            raise ValidationError.from_exception_data(model.__name__, [
                dict(type='value_error', loc=('target_class',), input=None,
                     ctx={'error':ValueError(reason)}),
            ])

        raw = _container(raw)
        if isinstance(raw, dict):
            raw = {**raw}
            for key in ('target_class', 'targetClass'):
                if key in raw:
                    raw[key] = _container(raw[key])
        try:
            result = self.record(raw, model.model_fields, (), aliases=dict(target_class='targetClass'))
        except _AliasConflict:
            fail_class('conflicting_target_class')
        if not isinstance(result, dict):
            return result
        if result.get('target_class') is None and any(
                isinstance(value, dict) and {'class_name', 'author_quote'} <= value.keys()
                for value in (_container(value) for key, value in raw.items() if key not in model.model_fields)):
            fail_class('unmapped_target_class')
        if result.get('status') == 'suggested' and 'field_values' not in result:
            # The compatibility default of {} must not erase a misspelled
            # record constraint and turn it into an all-records suggestion.
            raise ValidationError.from_exception_data(model.__name__, [
                dict(type='missing', loc=('field_values',), input=None),
            ])
        fields = _container(result.get('field_values'))
        if isinstance(fields, dict):
            result['field_values'] = {key: _single_id(value) for key, value in fields.items()}
            count = sum(result['field_values'][key] != value for key, value in fields.items())
            if count:
                self.note(('field_values',), 'id_list_normalized', count=count)
        if result.get('target_class') is not None:
            result['target_class'] = self.record(result['target_class'],
                TargetClassOutput.model_fields, ('target_class',))
        if 'unsupported_conditions' in result:
            # Conditions are author prose, not identifiers. Accept one literal
            # string as one condition without splitting or changing it.
            value = _single_id(result['unsupported_conditions'])
            if value != result['unsupported_conditions']:
                self.note(('unsupported_conditions',), 'single_item_normalized')
                result['unsupported_conditions'] = value
        return result

    def sample(self, raw, model):
        result = self.record(raw, model.model_fields, ())
        if not isinstance(result, dict):
            return result
        items = _container(result.get('items'))
        if isinstance(items, dict):
            items = [items]
            self.note(('items',), 'single_item_normalized')
        if not isinstance(items, list):
            return result
        normalized = []
        for index, item in enumerate(items):
            loc = ('items', index)
            item = self.record(item, ('identity_id', 'class_id', 'state', 'reason', 'basis'), loc)
            if not isinstance(item, dict):
                self.note(loc, 'item_not_object')
                continue
            if 'basis' in item:
                basis = _container(item['basis'])
                if isinstance(basis, dict):
                    basis = [basis]
                    self.note((*loc, 'basis'), 'single_item_normalized')
                if isinstance(basis, list):
                    item['basis'] = [self.record(quote, ('source_id', 'quote'), (*loc, 'basis', i))
                        for i, quote in enumerate(basis)]
            # Do not drop a bad quote out of an otherwise positive decision.
            # The source-bound ledger rejects the entire affected cell.
            normalized.append(item)
        result['items'] = normalized
        return result


def decode_bridge_suggestion(raw, model, tool):
    decoder = _Decode()
    if tool == MATERIAL_TOOL:
        output = decoder.material(raw)
    elif tool == REFERENCE_TOOL:
        output = decoder.reference(raw)
    elif tool == TARGET_TOOL:
        output = decoder.target(raw, model)
    elif tool == SAMPLE_TOOL:
        output = decoder.sample(raw, model)
    else:
        raise ValueError('unknown_bridge_suggestion_tool')
    metadata = {}
    if decoder.material_errors:
        metadata['bridge_suggestion_material_errors'] = decoder.material_errors
    if decoder.reference_ids:
        metadata['bridge_suggestion_dropped_reference_ids'] = sorted(decoder.reference_ids)
    if decoder.reference_unknown:
        metadata['bridge_suggestion_unattributed_reference_drop'] = True
    return output, metadata, decoder.changes
