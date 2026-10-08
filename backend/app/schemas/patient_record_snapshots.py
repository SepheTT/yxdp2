"""Frozen MDA row envelope and Unicode source coordinates (no invented pages)."""
from __future__ import annotations
import json
from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAPPING_VERSION = 'mda-rows/v1'
SEGMENT_VERSION = 'mda-segments/v1'


def decode_json(value):
    if value is None:
        return None, 'missing'
    if isinstance(value, dict):
        return value, 'decoded_object'
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return None, 'invalid'
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, TypeError):
                return None, 'invalid'
        if isinstance(value, dict):
            return value, 'decoded_object'
    return None, 'unsupported'


def normalized_rows(raw: dict) -> tuple[dict, list[dict]]:
    info = raw['info']
    if not isinstance(info, dict) or not info.get('id') or not info.get('instid'):
        raise ValueError('SOURCE_IDENTITY_MISSING')
    header = {k: info.get(k) for k in ('id','mc_code','visit_type','visit_number','visit_date','patient_name','patient_code')}
    header.update(id=str(info['id']), inst_id=str(info['instid']))
    rows = []
    seen = set()
    for order, row in enumerate(raw['data']):
        if not isinstance(row, dict) or not row.get('id') or str(row.get('mcid')) != header['id']:
            raise ValueError('DETAIL_ASSOCIATION_INVALID')
        if row.get('instid') is not None and str(row['instid']) != header['inst_id']:
            raise ValueError('DETAIL_INSTITUTION_INVALID')
        key = str(row['id'])
        if key in seen:
            raise ValueError('DETAIL_DUPLICATE')
        seen.add(key)
        if any(not isinstance(row.get(k), str) or not row[k] for k in ('data_source','data_type')):
            raise ValueError('DETAIL_TYPE_INVALID')
        if not isinstance(row.get('data_content'), str):
            raise ValueError('DETAIL_BODY_INVALID')
        decoded, status = decode_json(row.get('data_json'))
        rows.append({'id':key, 'mcid':header['id'], 'source_order':order,
                     **{k:row.get(k) for k in ('data_source','data_type','visit_date','data_content')},
                     'data_json':decoded, 'decode_status':status})
    return header, rows


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class SnapshotSource(Strict):
    kind: Literal['mda_medcase'] = 'mda_medcase'
    inst_id: str
    source_record_key: str
    mc_code: str | None
    association_mode: Literal['info_id'] = 'info_id'
    source_read_started_at: str
    source_read_completed_at: str
    business_as_of: None = None
    as_of_basis: Literal['unknown'] = 'unknown'
    consistency: Literal['repeatable_read'] = 'repeatable_read'
    completeness: Literal['source_rows_only'] = 'source_rows_only'


class SnapshotPayload(Strict):
    schema_version: Literal['patient_record_snapshot/v1'] = 'patient_record_snapshot/v1'
    mapping_version: Literal['mda-rows/v1'] = MAPPING_VERSION
    source: SnapshotSource
    info: dict[str, Any]
    data: list[dict[str, Any]]
    raw: dict[str, Any]

    @model_validator(mode='after')
    def correspondence(self):
        if set(self.raw) != {'info','data'}:
            raise ValueError('RAW_ENVELOPE_INVALID')
        header, rows = normalized_rows(self.raw)
        if self.info != header or self.data != rows:
            raise ValueError('NORMALIZED_RAW_MISMATCH')
        if (self.source.inst_id != header['inst_id'] or self.source.source_record_key != header['id']
                or self.source.mc_code != header['mc_code']):
            raise ValueError('SOURCE_RAW_MISMATCH')
        if self.source.source_read_completed_at < self.source.source_read_started_at:
            raise ValueError('READ_INTERVAL_INVALID')
        return self


class SourceLocator(Strict):
    kind: Literal['snapshot_detail'] = 'snapshot_detail'
    version_id: str = Field(min_length=1)
    parse_run_id: str = Field(min_length=1)
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    manifest_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    record_document_id: str | None = None  # directory belongs to batch 2
    detail_id: str = Field(min_length=1)
    unit_id: str = Field(min_length=1)
    segment_index: int = Field(ge=0)
    field: Literal['data_content'] = 'data_content'
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    detail_start: int = Field(ge=0)
    detail_end: int = Field(ge=1)
    json_pointer: None = None

    @model_validator(mode='after')
    def ranges(self):
        if self.end <= self.start or self.detail_end <= self.detail_start or self.end-self.start > self.detail_end-self.detail_start:
            raise ValueError('LOCATOR_RANGE_INVALID')
        return self
