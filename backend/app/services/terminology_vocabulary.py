"""Immutable seed/release snapshots and whole-cell semantics. No DB queries.

Callers supply one source cell, never joined rows/cells. Offsets address the
original cell; normalization cannot remove digits, punctuation or conditions.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from types import MappingProxyType

DATA_DIR = Path(__file__).resolve().parents[1] / 'data' / 'terminology'
MATCHER_V1 = 'whole-cell/v1'
MATCHER_V2 = 'whole-cell-pair/v2'
LEGACY_REF = {'mode': 'legacy', 'version': 'supply-days/v1'}
NUMBER = r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)'


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _plain(value):
    if isinstance(value, (dict, MappingProxyType)):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


def match_key(text: str) -> str:
    # Width-only conversion preserves every original character's position.
    text = ''.join(chr(ord(c) - 0xFEE0) if 0xFF01 <= ord(c) <= 0xFF5E
                   else ' ' if c == '\u3000' else c for c in text).casefold()
    text = re.sub(r'\s+', ' ', text).strip()
    return re.sub(r'(?<=[\u4e00-\u9fff]) (?=[\u4e00-\u9fff])', '', text)


@dataclass(frozen=True)
class VocabularySnapshot:
    payload: object
    content_hash: str
    release_id: str | None = None
    base_public_release_id: str | None = None

    @property
    def ref(self) -> dict:
        if self.release_id is not None:
            return {'mode': 'release', 'release_id': self.release_id,
                    'base_public_release_id': self.base_public_release_id,
                    'schema_version': self.payload['schema_version'],
                    'matcher_version': self.payload['matcher_version'],
                    'scope_id': self.payload['scope_id'], 'content_hash': self.content_hash}
        return {'mode': 'seed', 'schema_version': self.payload['schema_version'],
                'seed_version': self.payload['seed_version'],
                'matcher_version': self.payload['matcher_version'],
                'scope_id': self.payload['scope_id'], 'content_hash': self.content_hash}


def load_seed(ref: dict | None = None) -> VocabularySnapshot:
    """Resolve only the retained S1 seed; unknown versions/hashes fail closed."""
    manifest = json.loads((DATA_DIR / 'manifest.v1.json').read_text(encoding='utf-8'))
    data = (DATA_DIR / 'frequency-route.v1.json').read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != manifest['content_hash']:
        raise ValueError('terminology_seed_hash_mismatch')
    payload = json.loads(data)
    if (payload['schema_version'] != 'terminology/v1'
            or payload['matcher_version'] != 'whole-cell/v1'
            or payload['seed_version'] != manifest['seed_version']
            or payload['matcher_version'] != manifest['matcher_version']):
        raise ValueError('terminology_seed_version_unsupported')
    snapshot = VocabularySnapshot(_freeze(payload), digest)
    if ref is not None and ref != snapshot.ref:
        raise ValueError('terminology_ref_unavailable')
    return snapshot


def validate_legacy_ref(ref: dict) -> None:
    if ref != LEGACY_REF:
        raise ValueError('terminology_legacy_version_unsupported')


def match_term(raw_text: str | None, dimension: str, snapshot: VocabularySnapshot, *,
               matcher_version: str | None = None) -> dict:
    """Select matching behavior separately from the immutable vocabulary ref.

    v1 callers and retained release hashes stay unchanged. v2 first resolves
    the entire cell, then permits one non-nested annotation pair only when
    both complete sides are matched concepts. No substring/alias expansion.
    """
    version = snapshot.payload['matcher_version'] if matcher_version is None else matcher_version
    if version not in {MATCHER_V1, MATCHER_V2}:
        raise ValueError('terminology_matcher_version_unsupported')
    result = _match_whole_cell(raw_text, dimension, snapshot)
    if version == MATCHER_V1:
        return result
    result['matcher_version'] = version
    if result['status'] != 'unknown':
        return result
    pair = re.fullmatch(r'([^()（）]+)(?:\(([^()（）]+)\)|（([^()（）]+)）)', result['raw_text'].strip())
    if not pair:
        return result
    left = _match_whole_cell(pair[1].strip(), dimension, snapshot)
    right = _match_whole_cell((pair[2] or pair[3]).strip(), dimension, snapshot)
    if left['status'] != 'matched' or right['status'] != 'matched' or not left['concept_id'] or not right['concept_id']:
        return result
    result['source_refs'] = list(dict.fromkeys(left['source_refs'] + right['source_refs']))
    # Parameterized grammar concepts (e.g. count_per_day) also carry their
    # identity in timing. Equal generic IDs with different counts/events are
    # different meanings, never permission to silently select the left side.
    if left['concept_id'] != right['concept_id'] or left['timing'] != right['timing']:
        result.update(status='ambiguous', candidates=list(dict.fromkeys([left['concept_id'], right['concept_id']])))
        return result
    # Preserve the original whole-cell provenance and offsets; copy semantics.
    for key in ('status', 'recognized', 'concept_id', 'standard_mappings', 'timing', 'is_injection'):
        if key in left:
            result[key] = left[key]
    result['grammar_id'] = 'same-concept-annotation-pair'
    return result


def _match_whole_cell(raw_text: str | None, dimension: str, snapshot: VocabularySnapshot) -> dict:
    if dimension not in {'frequency', 'route'}:
        raise ValueError('terminology_dimension_unsupported')
    raw = '' if raw_text is None else str(raw_text)
    key = match_key(raw)
    result = {'raw_text': raw, 'dimension': dimension, 'status': 'unknown',
              'recognized': False, 'concept_id': None, 'standard_mappings': [],
              'terminology_ref': snapshot.ref, 'span': [0, len(raw)],
              'match_key': key, 'source_refs': [], 'timing': None}
    if not key:
        result['status'] = 'missing'
        return result
    concepts = {c['concept_id']: c for c in snapshot.payload['concepts']}
    hits = [a for a in snapshot.payload['aliases']
            if a['dimension'] == dimension and match_key(a['text']) == key]
    if hits:
        targets = {(a['concept_id'], a['status']) for a in hits}
        if len(targets) != 1:
            result['status'] = 'ambiguous'
            return result
        alias = hits[0]
        result.update(status=alias['status'], source_refs=list(alias['source_refs']))
        if alias['concept_id'] is None:
            result['candidates'] = list(alias.get('candidates', ()))
            return result
        concept = concepts[alias['concept_id']]
        result.update(concept_id=concept['concept_id'],
                      standard_mappings=_plain(concept['standard_mappings']),
                      timing=_plain(concept.get('timing')),
                      is_injection=bool(concept.get('is_injection', False)),
                      recognized=alias['status'] == 'matched')
        return result
    if dimension == 'frequency':
        grammars = snapshot.payload['grammars']
        timing, cid, grammar = None, None, None
        for name, pattern in (
            ('interval_q_hours', rf'q\s*({NUMBER})\s*h'),
            ('interval_chinese_hours', rf'每\s*({NUMBER})\s*小时(?:\s*(?:一次|1\s*次))?'),
            ('count_chinese_per_day', rf'(?:每日|每天|一天|一日)\s*({NUMBER})\s*次'),
            ('count_per_day', rf'({NUMBER})\s*(?:次\s*/\s*(?:日|天|d)|/\s*day)'),
        ):
            m = re.fullmatch(pattern, key) if name in grammars else None
            if not m or Decimal(m[1]) <= 0:
                continue
            number = format(Decimal(m[1]), 'f')
            if '.' in number:
                number = number.rstrip('0').rstrip('.')
            grammar = name
            if name.startswith('interval'):
                cid = f'q{number}h'
                timing = {'kind': 'interval_hours', 'hours': number}
            else:
                cid = {'1': 'qd', '2': 'bid', '3': 'tid', '4': 'qid'}.get(number, 'count_per_day')
                timing = {'kind': 'count_per_day', 'count': number}
            break
        if timing is None and 'preoperative_event' in grammars:
            m = re.fullmatch(rf'术前\s*({NUMBER})\s*(min|分钟|h|小时)', key)
            if m and Decimal(m[1]) > 0:
                cid, grammar = 'preoperative', 'preoperative_event'
                timing = {'kind': 'event', 'event': 'preoperative',
                          'offset_before': m[1], 'offset_unit': m[2]}
        if timing is not None:
            result.update(status='matched', recognized=True, concept_id=cid,
                          timing=timing, grammar_id=grammar, source_refs=['approved_plan'])
            if cid in concepts:
                result['standard_mappings'] = _plain(concepts[cid]['standard_mappings'])
            return result
    # Never return the first recognized part of a composite cell.
    parts = re.split(r'[,，;；+、/]|\s+(?:或|and)\s+', key)
    if len(parts) > 1 and sum(any(match_key(a['text']) == part.strip()
                                and a['dimension'] == dimension for a in snapshot.payload['aliases'])
                              for part in parts) > 1:
        result['status'] = 'ambiguous'
    return result


def project_per_day(match: dict, *, allow_cross_day_average: bool = False) -> dict:
    """Semantic projection only. Daily dose consumers must reject averages."""
    result = {'status': 'unsupported', 'doses_per_day': None, 'basis': None}
    if match['status'] != 'matched' or not match.get('timing'):
        return result
    timing = match['timing']
    kind = timing['kind']
    if kind in {'count_per_day', 'daily_event'}:
        count, basis = Decimal(timing['count']), 'fixed_per_day'
    elif kind == 'interval_hours':
        hours = Decimal(timing['hours'])
        count = Decimal(24) / hours
        basis = 'cross_day_average' if hours > 24 else 'interval_rate'
    elif kind == 'cross_day':
        count = Decimal(timing['count']) / Decimal(timing['period_days'])
        basis = 'cross_day_average'
    else:
        return result
    result['basis'] = basis
    if basis == 'cross_day_average' and not allow_cross_day_average:
        return result
    return dict(result, status='computed', doses_per_day=str(count))
