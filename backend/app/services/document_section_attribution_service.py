"""Host checks exact named-section membership; Review still owns fact support.

The inventory is navigation metadata, never unread evidence. It is frozen with
new requests from the hash-verified IR/annotation and exact canonical projection.
"""
from __future__ import annotations

import copy
import json
import re
from typing import Any

KEY = 'section_attribution_requirements'
POLICY = (
    'For explicitly named document sections answer ONLY their own original content, including every item, '
    'list and table note. A reference such as 见【用法用量】项 is itself the answer; never automatically '
    'supplement the referenced section. section_attribution is Host-owned membership and read coverage, '
    'not semantic approval. Only in_section units support body facts; heading_only supplies no body facts. '
    'outside_section cannot supply this section content; undetermined means 未能确定, never inferred membership. '
    'Assess every clause with its own segment citations. For multiple parts apply each document/section separately. '
    'Complete requires all section body units read AND every requested item explained. If incomplete, return '
    'partial and explicitly say 只交付了部分. Read coverage alone never proves answer completeness.'
)


def _json(value, default):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return default
    return value if isinstance(value, type(default)) else default


def requested_document_parts(question: str, documents: list[dict]) -> list[tuple[dict, list[str]]]:
    """Resolve each literal title operand independently using existing title tiers."""
    from app.services.agent_composable_delivery_service import _title, _title_subject
    mentions = list(re.finditer(r'《([^》]+)》', question))
    result = []
    for i, mention in enumerate(mentions):
        title = _title(mention[1])
        matches = [d for d in documents if _title(d.get('document_title', '')) == title]
        if not matches:
            matches = [d for d in documents if _title_subject(_title(d.get('document_title', ''))) == _title_subject(title)]
        if len(matches) != 1:
            continue
        clause = question[mention.end():mentions[i + 1].start() if i + 1 < len(mentions) else len(question)]
        # Require an explicit section operand, not a bracketed cross-reference in quoted data.
        labels = re.findall(r'【([^】\n]+)】\s*(?:章节|一节|部分)', clause)
        result.append((matches[0], [label.strip() for label in labels]))
    return result


def requested_sections(question: str, documents: list[dict]) -> list[tuple[dict, str]]:
    result = []
    for doc, labels in requested_document_parts(question, documents):
        for label in labels:
            if (doc, label) not in result:
                result.append((doc, label))
    return result


def freeze_requirements(conn: Any, question: str, documents: list[dict], *, bound_sections=None) -> list[dict]:
    from app.core.database import fetch_all, fetch_one
    from app.services.document_ir_repository_service import load_document_ir_view
    from app.services.document_structure_annotation_repository_service import load_structure_annotation
    from app.services.document_label_heading_service import structural_ir_blocks
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    result = []
    requested = [(doc, path[-1], path) for doc, path in bound_sections] if bound_sections is not None else [
        (doc, label, None) for doc, label in requested_sections(question, documents)]
    for doc, label, requested_path in requested:
        doc_id, parse_id, projection_id = (doc['source_document_id'], doc['parse_run_id'], doc['retrieval_projection_id'])
        record = fetch_one(conn, '''SELECT a.* FROM document_structure_annotations a
            JOIN document_retrieval_projections p ON p.structure_annotation_id=a.annotation_id
            WHERE p.source_document_id=%s AND p.parse_run_id=%s AND p.projection_id=%s
              AND p.status='active' AND a.status='verified' ''', (doc_id, parse_id, projection_id))
        if not record:
            continue
        ir = load_document_ir_view(conn, parse_id)['document_ir']
        if ir.get('ir_hash') != doc.get('document_ir_hash') or ir.get('source_file_sha256') != doc.get('source_file_sha256'):
            raise ValueError('section_attribution_source_identity_invalid')
        raw_ir = load_document_ir_view(conn, parse_id, include_unreliable=True)['document_ir'] if ir.get(EXCLUDED_PAGES) else ir
        annotation = load_structure_annotation(record, document_ir=raw_ir)
        nodes = annotation['structure_nodes']
        targets = [n for n in nodes if n.get('node_kind') == 'section' and n.get('label') == label
                   and (requested_path is None or n.get('path_json') == requested_path)]
        if len(targets) != 1:
            continue
        node = targets[0]
        blocks = {b['block_id']: b for b in structural_ir_blocks(ir, repair_reference_headings=True, strict_context=True)}
        heading = blocks.get(node.get('heading_block_id'), {})
        if ir.get(EXCLUDED_PAGES) and not heading:
            continue
        # A parser/OCR guess alone is not a boundary. Reuse the existing strict heading split.
        original_heading = heading.get('source_heading_label') or (
            requested_path is not None and heading.get('role_hint') == 'heading'
            and str(heading.get('text') or '').strip() == label)
        certain = (node.get('eligibility') != 'unresolved' and not node.get('conflict_reason')
                   and not node.get('span_conflict_reasons') and original_heading)
        owned = {node['structure_node_id']}
        for _ in nodes:
            expanded = owned | {n['structure_node_id'] for n in nodes if n.get('parent_node_id') in owned}
            if expanded == owned:
                break
            owned = expanded
        anns = [a for a in annotation['unit_annotations'] if a.get('section_node_id') in owned
                or a.get('semantic_group_node_id') in owned
                or node['start_unit_order'] <= a['unit_order'] <= node['end_unit_order']]
        rows = fetch_all(conn, '''SELECT kb_chunk_id,source_unit_id,section_path_json,
            source_ref_json,evidence_text_hash,evidence_text FROM kb_chunks
            WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s AND retrieval_tier='canonical'
            ORDER BY chunk_order,kb_chunk_id''', (doc_id, parse_id, projection_id))
        by_source = {}
        for row in rows:
            by_source.setdefault(row['source_unit_id'], []).append(row)
        members, complete = [], bool(certain and anns)
        for a in anns:
            block = blocks.get(a.get('unit_id'), {}) if a.get('unit_kind') == 'block' else {}
            if block.get('retrieval_exclusion_reason') or block.get('role_hint') in {'footer', 'header', 'page_number'}:
                continue
            matching = (by_source.get(a['source_unit_id'], []) if a['unit_kind'] == 'block' else
                        [r for r in rows if _json(r['source_ref_json'], {}).get('table_id') == a['unit_id']])
            if a['unit_kind'] == 'table':
                table = next((t for t in ir.get('tables', []) if t['table_id'] == a['unit_id']), {})
                expected = {('table_row', r['row_id']) for r in ir.get('table_rows', []) if r['table_id'] == a['unit_id']}
                expected |= {('table_caption', i) for i, text in enumerate(table.get('caption', []), 1) if str(text).strip()}
                expected |= {('table_footnote', i) for i, text in enumerate(table.get('footnote', []), 1) if str(text).strip()}
                actual = set()
                for r in matching:
                    ref = _json(r['source_ref_json'], {})
                    actual.add((ref.get('unit_kind'), ref.get('row_id') or ref.get('caption_index') or ref.get('footnote_index')))
                if not expected or not expected <= actual:
                    complete = False
            grouped = {}
            for r in matching:
                grouped.setdefault(r['source_unit_id'], []).append(_json(r['source_ref_json'], {}))
            for refs in grouped.values():
                count = refs[0].get('window_count')
                if type(count) is not int or {r.get('window_index') for r in refs} != set(range(1, count + 1)):
                    complete = False
            if not matching or a.get('resolution_status') != 'resolved' or a.get('source_fragment_coverage_status') == 'partial':
                complete = False
            for row in matching:
                ref = _json(row['source_ref_json'], {})
                path = _json(row['section_path_json'], [])
                confirmed = bool(certain and (a['unit_kind'] != 'block' or block)
                                 and path and path == a.get('section_path_json')
                                 and a.get('resolution_status') == 'resolved'
                                 and ref.get('source_unit_id') == row['source_unit_id'])
                if not confirmed:
                    complete = False
                # Cross-reference bodies may be mislabelled headings by OCR; trust strict IR splitting.
                text = str(row.get('evidence_text') or '').strip()
                heading_only = bool(block and block.get('block_kind') in {'heading', 'section_heading', 'title'}
                                    and text == str(block.get('text') or '').strip())
                members.append({'chunk_id': row['kb_chunk_id'], 'source_unit_id': row['source_unit_id'],
                    'content_hash': row['evidence_text_hash'], 'path': path,
                    'heading_only': heading_only, 'confirmed': confirmed})
        result.append({'document_id': doc_id, 'document_title': doc['document_title'], 'parse_run_id': parse_id,
            'projection_id': projection_id, 'document_ir_hash': doc['document_ir_hash'],
            'annotation_hash': annotation['annotation_hash'], 'section_label': label,
            'section_node_id': node['structure_node_id'], 'heading_block_id': node['heading_block_id'],
            'start_unit_order': node['start_unit_order'], 'end_unit_order': node['end_unit_order'],
            'inventory_complete': complete, 'members': members})
    return result


def classify_unit(target: dict, unit: dict) -> str:
    if (unit.get('doc_id'), unit.get('parse_run_id'), unit.get('projection_id')) != (
            target['document_id'], target['parse_run_id'], target['projection_id']):
        return 'undetermined' if unit.get('doc_id') == target['document_id'] else 'outside_section'
    path = (unit.get('source_identity') or {}).get('section_path_json')
    if not isinstance(path, list) or not path or any(not isinstance(p, str) for p in path):
        return 'undetermined'
    member = next((m for m in target['members'] if m['chunk_id'] == unit.get('chunk_id')), None)
    if member is None:
        return 'outside_section' if target['section_label'] not in path else 'undetermined'
    if (member.get('confirmed', True) is not True or member['path'] != path
            or member['source_unit_id'] != unit.get('source_unit_id')
            or member['content_hash'] != (unit.get('projection_evidence_text_hash') or unit.get('evidence_text_hash'))):
        return 'undetermined'
    return 'heading_only' if member['heading_only'] else 'in_section'


def coverage(target: dict, units: list[dict]) -> dict:
    read_ids = {u.get('chunk_id') for u in units if classify_unit(target, u) == 'in_section'}
    required = {m['chunk_id'] for m in target['members'] if not m['heading_only']}
    return {'complete': bool(target['inventory_complete'] and required and required <= read_ids),
            'required_body_units': len(required), 'read_body_units': len(required & read_ids),
            'missing_body_units': len(required - read_ids), 'inventory_complete': target['inventory_complete']}


def review_attribution(context: dict, question: str, units: list[dict]) -> list[dict]:
    # Local subquestions may use a subset of the original operands; never apply A's chapter to B.
    from app.services.supplemental_answer_source_service import source_contexts
    documents = context.get('documents') or ([] if 'documents' in context else [context])
    documents = [*documents, *source_contexts(context)]
    requested = {(d['source_document_id'], s) for d, s in requested_sections(question, documents)}
    frozen_keys = {(t['document_id'], t['section_label']) for t in context.get(KEY, [])} & requested
    unscoped_documents = {d['source_document_id'] for d, labels in requested_document_parts(question, documents)
                          if not labels or not any((d['source_document_id'], label) in frozen_keys for label in labels)}
    unscoped_refs = [u['candidate_id'] for u in units if u.get('doc_id') in unscoped_documents]
    return [{**{k: copy.deepcopy(t[k]) for k in t if k != 'members'},
             'coverage': coverage(t, units),
             **({'unscoped_unit_refs': unscoped_refs,
                 'unscoped_documents': [{'source_document_id': d['source_document_id'], 'document_title': d['document_title']} for d in documents if d['source_document_id'] in unscoped_documents],
                 'unscoped_unit_policy': 'These delivered refs belong to other requested parts without this section constraint. Review their facts normally; never use them as this named section content.'} if unscoped_refs else {}),
             'units': [{'unit_ref': u['candidate_id'], 'membership': classify_unit(t, u)} for u in units]}
            for t in context.get(KEY, []) if (t['document_id'], t['section_label']) in requested]


def enforce_review(review: dict, candidate: dict, attribution: list[dict]) -> dict:
    """Reject only unsafe segments; never use a correct heading to launder a body fact."""
    if not attribution:
        return review
    result = copy.deepcopy(review)
    issues = []
    for segment, row in zip(candidate['segments'], result['segment_reviews']):
        # A semantic reviewer may select a sufficient subset of the frozen citations.
        # Unused citations never veto otherwise supported content.
        refs = row['evidence_unit_refs'] if row['verdict'] == 'supported' else segment['evidence_unit_refs']
        # A chapter constraint applies to its own question part, not another
        # explicitly named document's ordinary question in this same workset.
        other_docs = [d for t in attribution for d in t.get('unscoped_documents', [])]
        named_docs = list({d['source_document_id']: d for d in [
            *[{'source_document_id': t['document_id'], 'document_title': t.get('document_title', '')} for t in attribution],
            *other_docs]}.values())
        declared = {(d['source_document_id'], label) for d, label in requested_sections(segment['text'], named_docs)}
        labels = set(re.findall(r'【([^】\n]+)】\s*章节', segment['text']))
        active = [t for t in attribution if (t['document_id'], t['section_label']) in declared] if declared else [t for t in attribution if t['section_label'] in labels] if labels else attribution
        unscoped_refs = set().union(*(set(t.get('unscoped_unit_refs', [])) for t in attribution))
        frozen_keys = {(t['document_id'], t['section_label']) for t in attribution}
        affinity = {d['source_document_id'] for d, _ in requested_document_parts(segment['text'], named_docs)}
        explicit_other_part = bool(affinity and affinity <= {d['source_document_id'] for d in other_docs})
        this_section = bool(re.search(r'本章|本章节|该章节', segment['text']))
        if this_section and affinity & {t['document_id'] for t in attribution}:
            explicit_other_part = False
        if (refs and set(refs) <= unscoped_refs and not declared & frozen_keys
                and (explicit_other_part or not declared and not labels and not this_section)):
            continue
        if not active:
            active = attribution
        statuses = []
        relevant = []
        for target in active:
            membership = {u['unit_ref']: u['membership'] for u in target['units']}
            if any(membership.get(r) in {'in_section', 'heading_only'} for r in refs):
                relevant.append(target)
        for ref in refs:
            choices = [next((u['membership'] for u in t['units'] if u['unit_ref'] == ref), 'undetermined') for t in active]
            statuses.append(next((v for v in ('in_section', 'heading_only', 'undetermined') if v in choices), 'outside_section'))
        if not refs and (candidate.get('host_notice') or candidate.get('host_status_binding')):
            continue
        reason = None
        if 'undetermined' in statuses:
            reason = '引用单元的章节归属未能确定；未能确定的内容不计入本章。'
        elif 'outside_section' in statuses:
            reason = '引用含不属目标章节的内容；该段不作为本章内容交付。'
        elif statuses and all(s == 'heading_only' for s in statuses):
            reason = '仅有章节标题，不能支持本章正文事实。'
        elif row['verdict'] != 'supported':
            reason = '该段正文断言未获独立复核支持；不作为本章原文交付。'
        if reason:
            row['verdict'] = 'conflict'  # Existing publication path omits this entire unsafe segment.
            issues.append({'segment_id': row['segment_id'], 'verdict': 'conflict', 'reason': reason, 'section_attribution': True,
                           'missing_evidence': '现有引用未能支持该断言为目标章节正文。'})
    incomplete = any(not t['coverage']['complete'] for t in attribution)
    if incomplete:
        issues.append({'segment_id': None, 'verdict': 'partial', 'reason': '只交付了部分：本章尚未完整读取或结构覆盖未能确定。',
                       'missing_evidence': '本章条目、列表或表注的覆盖尚未确认完整。'})
    if not incomplete and result.get('answer_support') == 'partial':
        issues.append({'segment_id': None, 'verdict': 'partial', 'reason': '只交付了部分：本章条目尚未全部交代。',
                       'missing_evidence': '本章正文已读全，回答尚未覆盖全部条目。'})
    if issues:
        result['section_attribution_issues'] = issues
        result['support_assessment'] = 'partial' if any(i['segment_id'] for i in issues) else result['support_assessment']
        if result.get('answer_support') == 'direct':
            result.update(answer_support='partial', task_completeness='partial')
    result['section_attribution'] = copy.deepcopy(attribution)
    return result
