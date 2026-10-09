"""Pure PR1 host projection. No LLM, stores, API, lifecycle or business writes."""
from __future__ import annotations

from app.schemas.authoring_annotations import (
    AnalysisSnapshot, AnalysisTarget, Anchor, Annotation, AnnotationProjection,
    Location, ModelAnnotationOutput, RuleEvidence, Utf16Range, content_hash,
)
from app.services.authoring_annotation_rules import build_cannot_do_catalog, location_of, render_rule


def utf16_length(text: str) -> int:
    return len(text.encode('utf-16-le', errors='surrogatepass')) // 2


def utf16_slice(text: str, start: int, end: int) -> str:
    if start < 0 or end < start or end > utf16_length(text):
        raise ValueError('invalid UTF-16 range')
    return text.encode('utf-16-le', errors='surrogatepass')[start * 2:end * 2].decode('utf-16-le', errors='surrogatepass')


def locate_quote(text: str, quote: str, *, platform: bool = False) -> Anchor:
    if not quote:
        if platform:
            return Anchor(status='field_only')
        raise ValueError('model quote must not be empty')
    matches, start = [], 0
    while (index := text.find(quote, start)) != -1:
        a, b = utf16_length(text[:index]), utf16_length(text[:index + len(quote)])
        if utf16_slice(text, a, b) != quote:
            raise ValueError('UTF-16 quote round-trip failed')
        matches.append(Utf16Range(start_utf16=a, end_utf16=b))
        start = index + 1  # Include overlapping occurrences, never select first.
    if len(matches) == 1:
        return Anchor(status='unique', **matches[0].model_dump(), matches=tuple(matches))
    return Anchor(status='ambiguous' if matches else 'missing', matches=tuple(matches))


def merged_highlight_ranges(annotations) -> tuple[Utf16Range, ...]:
    """One field at a time; merge display intervals, preserve annotation identities.

    Ambiguous matches remain in anchor.matches for explicit user navigation;
    they are never represented as a unique highlight.
    """
    locations = {Location(**a.model_dump(include={'section', 'step_id', 'field_key'})) for a in annotations}
    if len(locations) > 1:
        raise ValueError('highlight ranges must belong to one field')
    ranges = sorted((a.anchor.start_utf16, a.anchor.end_utf16) for a in annotations if a.anchor.status == 'unique')
    merged = []
    for start, end in ranges:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return tuple(Utf16Range(start_utf16=a, end_utf16=b) for a, b in merged)


def _annotation_id(snapshot, values):
    return 'ann_' + content_hash(dict(snapshot_hash=snapshot.snapshot_hash, annotation=values))[:24]


def _platform_annotation(snapshot, item, field):
    problem, advice = render_rule(item)
    quote = item.check.span.quote if item.check.span else ''
    values = dict(**item.scope.model_dump(), quote=quote, kind='must_fix', category=item.category,
        problem=problem, advice=advice, source='platform', cannot_do_id=item.id,
        anchor=locate_quote(field.text, quote, platform=True),
        rule_evidence=RuleEvidence(code=item.check.code, owner_ref=item.predicate_ref, fact_hash=item.fact_hash))
    return Annotation(id=_annotation_id(snapshot, {k: v.model_dump() if hasattr(v, 'model_dump') else v for k, v in values.items()}), **values)


def _validate_model_locations(target: AnalysisTarget, output: ModelAnnotationOutput):
    fields = {location_of(f): f for f in target.fields}
    related = {location_of(f): f for f in (*target.fields, *target.context)}
    for annotation in output.annotations:
        if location_of(annotation) not in fields:
            raise ValueError('annotation location is outside requested target')
        for ref in annotation.related_locations:
            field = related.get(location_of(ref))
            if field is None or ref.quote not in field.text:
                raise ValueError('related quote is outside supplied original context')
    for info in output.required_information:
        field = fields.get(location_of(info))
        if field is None or info.quote not in field.text:
            raise ValueError('required information must cite requested original target')
    return fields


def _associated(item, model, field):
    # id+words are insufficient. Only the original owner requirement/span can
    # associate a model location/quote with a deterministic issue. Empty/unknown
    # spans cannot be upgraded; the independent field-only issue still survives.
    span = item.check.span
    return (model.kind == 'must_fix' and model.cannot_do_id == item.id and
            item.scope == location_of(model) and span is not None and
            model.quote == span.quote and field.text[span.start:span.end] == model.quote)


def deduplicate_annotations(annotations, *, rule_ids=None) -> tuple[Annotation, ...]:
    """Mechanical identity only; platform authority wins a same-key duplicate."""
    result = {}
    if rule_ids is None:
        rule_ids = [a.cannot_do_id for a in annotations]
    if len(rule_ids) != len(annotations):
        raise ValueError('dedup identity count mismatch')
    for annotation, rule_id in zip(annotations, rule_ids):
        key = (location_of(annotation), annotation.quote, annotation.category, rule_id)
        previous = result.get(key)
        if previous is None or (previous.source != 'platform' and annotation.source == 'platform'):
            result[key] = annotation
    return tuple(result.values())


def project_annotations(snapshot: AnalysisSnapshot, target_id: str,
                        model_output: str | ModelAnnotationOutput | None = None) -> AnnotationProjection:
    """Validate the whole target, project independent issues, then downgrade AI.

    JSON violations/foreign fields fail the target rather than returning a
    silently truncated success. Missing primary quotes stay visible suggestions.
    No result claims analysis success, lifecycle freshness or generation authority.
    """
    target = next((t for t in snapshot.targets if t.target_id == target_id), None)
    if target is None:
        raise ValueError('unknown analysis target')
    output = (ModelAnnotationOutput.model_validate_json(model_output) if isinstance(model_output, str)
              else model_output if model_output is not None else ModelAnnotationOutput())
    if not isinstance(output, ModelAnnotationOutput):
        raise TypeError('model_output must be strict JSON or ModelAnnotationOutput')
    fields = _validate_model_locations(target, output)
    catalog, unknown, unavailable = build_cannot_do_catalog(snapshot)
    items = [item for item in catalog if item.scope in fields]
    annotations = [_platform_annotation(snapshot, item, fields[item.scope]) for item in items]
    rule_ids = [item.id for item in items]
    for model in output.annotations:
        field = fields[location_of(model)]
        associated = next((item for item in items if _associated(item, model, field)), None)
        if associated:
            # Link to the existing issue. Model reasons/categories/advice never
            # appear on platform issues, including HIS id + an email reason.
            continue
        values = model.model_dump(exclude={'kind', 'cannot_do_id'})
        values.update(kind='suggestion', cannot_do_id=None, source='model', rule_evidence=None,
                      anchor=locate_quote(field.text, model.quote))
        annotations.append(Annotation(id=_annotation_id(snapshot, model.model_dump(mode='json')), **values))
        rule_ids.append(model.cannot_do_id if model.kind == 'must_fix' else None)
    return AnnotationProjection(form_draft_id=snapshot.form_draft_id, revision=snapshot.revision,
        form_hash=snapshot.form_hash, snapshot_hash=snapshot.snapshot_hash,
        dependency_hash=snapshot.dependency_hash, target_id=target_id,
        platform_snapshot=snapshot.platform_snapshot, route_provenance=snapshot.route_provenance,
        annotations=deduplicate_annotations(annotations, rule_ids=rule_ids), required_information=output.required_information,
        unprojected_checks=tuple(c for c in unknown if c.location in fields),
        unavailable_checks=tuple(c for c in unavailable if c.location in fields))
