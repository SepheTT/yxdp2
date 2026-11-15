"""Patient-record complete transcription, without DB, jobs or model calls.

Contract / strategy v1.1. Native geometry is unrotated PyMuPDF points; OCR
geometry is retained verbatim and mapped as a *candidate* from normalized display
coordinates. Provider auto-rotation is not verifiable from the current adapter.
"""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, dataclass, field
from contextlib import nullcontext
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
from typing import Any, Literal

import fitz
from app.core.config import get_settings
from app.parsing.types import ParseResult
from app.parsing.vlm_ocr_parser import BATCH_MAX_PAGES, BATCH_MAX_SIZE_MB
from app.services.patient_record_identity import _authorize_transmission

VERSION = 'patient_record_pages/1.1'
BBox = list[float]


@dataclass
class Geometry:
    width: float
    height: float
    display_width: float
    display_height: float
    rotation: int
    rotation_matrix: list[float]
    derotation_matrix: list[float]
    transformation_matrix: list[float]
    cropbox: BBox
    mediabox: BBox
    coordinate_space: str = 'pymupdf_unrotated_points'


@dataclass
class QualitySignal:
    code: str
    value: Any
    triggered: bool
    reason: str
    severity: Literal['info', 'review', 'low', 'failed'] = 'info'
    rule_version: str = VERSION
    affects_grade: bool = False


@dataclass
class Block:
    block_id: str
    type: str
    order: int
    text: str
    bbox: BBox | None
    visual_bbox: BBox | None
    source: Literal['text_layer', 'ocr']
    raw: dict = field(default_factory=dict)
    coordinate_space: str = 'pymupdf_unrotated_points'
    location_quality: str = 'native'
    transcription_status: str = 'transcribed'
    structure_quality: str = 'not_applicable'
    raw_response_ref: str | None = None


@dataclass
class Table:
    table_id: str
    source: str
    bbox: BBox | None
    raw_structure: dict
    structure_issues: list[str] = field(default_factory=list)
    # HTML keeps rowspan/colspan verbatim; no invented cell coordinates.
    numeric_alignment: str = 'not_aligned'


@dataclass
class Region:
    bbox: BBox | None
    source: str
    reason: str
    raw: dict = field(default_factory=dict)


@dataclass
class PageResult:
    page_no: int
    file_hash: str
    geometry: Geometry
    schema_version: str = VERSION
    strategy_version: str = VERSION
    parser_versions: dict = field(default_factory=lambda: {'pymupdf': fitz.VersionBind})
    page_kind: str = 'electronic_body'
    status: Literal['success', 'low_confidence', 'suspected_blank', 'failed'] = 'success'
    recognition_method: str = 'text_layer'
    needs_ocr: bool = False
    table_detected: bool = False
    text_layer_raw: str = ''
    ocr_raw: str = ''
    selected_text: str = ''
    selected_source: str = 'text_layer'
    selection_reason: str = '使用文字层原值，按位置重排'
    blocks: list[Block] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    image_regions: list[Region] = field(default_factory=list)
    unrecognized_regions: list[Region] = field(default_factory=list)
    quality_signals: list[QualitySignal] = field(default_factory=list)
    quality_grade: str = '较可靠'
    quality_reasons: list[str] = field(default_factory=list)
    failure_reason: str | None = None
    inline_images: dict = field(default_factory=dict)
    native_response_hash: str = ''
    raw_response_hash: str | None = None
    raw_response_ref: str | None = None
    raw_response_page_no: int | None = None


@dataclass
class DocumentResult:
    file_hash: str
    total_pages: int
    pages: list[PageResult]
    raw_responses: dict[str, dict] = field(default_factory=dict)
    schema_version: str = VERSION
    mode: str = 'complete_transcription'
    location_metadata: dict = field(default_factory=dict)


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode()).hexdigest()


def _signal(page, code, value, triggered, reason, severity='info', *, affects_grade=None):
    if affects_grade is None:
        affects_grade = severity != 'info'
    page.quality_signals.append(QualitySignal(code, value, bool(triggered), reason, severity,
                                             affects_grade=affects_grade))


def _grade(page):
    active = [s for s in page.quality_signals if s.triggered and s.affects_grade]
    page.quality_reasons = [s.reason for s in active if s.severity != 'info']
    if page.failure_reason or any(s.severity == 'failed' for s in active):
        page.status, page.quality_grade = 'failed', '识别失败'
    elif any(s.severity == 'low' for s in active):
        page.status, page.quality_grade = 'low_confidence', '低可信度'
    elif page.page_kind == 'suspected_blank' and not any(s.code == 'uncovered_content' for s in active):
        page.status, page.quality_grade = 'suspected_blank', '疑似空白'
    elif any(s.severity == 'review' for s in active):
        page.status, page.quality_grade = 'success', '需核对'
    else:
        page.status, page.quality_grade = 'success', '较可靠'


def _watermark(text):
    # Repetition, not a character-count cutoff. Image paths are not body text.
    cleaned = re.sub(r'images/\S+', '', text)
    lines = [re.sub(r'\s+', '', line) for line in cleaned.splitlines() if line.strip()]
    from collections import Counter
    counts = Counter(lines)
    repeated_chars = sum(len(line) * count for line, count in counts.items() if count >= 3)
    total = sum(map(len, lines))
    ratio = repeated_chars / max(total, 1)
    return {'repeated_fraction': ratio, 'unique_fragments': len(counts),
            'nonspace_chars': total, 'only_repeated': ratio >= .8 and len(counts) <= 4}


def _union_area(boxes):
    xs = sorted({x for b in boxes for x in (b[0], b[2])})
    area = 0.
    for left, right in zip(xs, xs[1:]):
        intervals = sorted((b[1], b[3]) for b in boxes if b[0] < right and b[2] > left)
        end, height = -math.inf, 0.
        for lo, hi in intervals:
            height += max(0., hi - max(lo, end))
            end = max(end, hi)
        area += (right-left) * height
    return area


def _reading_order(blocks, width):
    """Recursive whitespace cuts: spanning headers first, columns left-to-right.

    Native rows are split at wide gutters before cuts. Tables retain row order;
    their detected regions are ordered as single units by the caller.
    """
    if len(blocks) < 2:
        return blocks
    def gaps(axis):
        intervals = sorted((b['bbox'][axis], b['bbox'][axis+2]) for b in blocks)
        end, out = intervals[0][1], []
        for lo, hi in intervals[1:]:
            if lo > end:
                out.append((lo-end, (lo+end)/2))
            end = max(end, hi)
        return out
    for gap, cut in sorted(gaps(0), reverse=True):
        if gap < width * .04:
            continue
        left = [b for b in blocks if b['bbox'][2] < cut]
        right = [b for b in blocks if b['bbox'][0] > cut]
        if len(left) >= 2 and len(right) >= 2:
            return _reading_order(left, width) + _reading_order(right, width)
    # Horizontal whitespace removes spanning titles before considering columns.
    horizontal = gaps(1)
    if horizontal:
        _, cut = max(horizontal)
        top = [b for b in blocks if b['bbox'][3] < cut]
        bottom = [b for b in blocks if b['bbox'][1] > cut]
        return _reading_order(top, width) + _reading_order(bottom, width)
    return sorted(blocks, key=lambda b: (b['bbox'][1], b['bbox'][0]))


def _native_blocks(page, table_boxes):
    # Unlike the identity matcher, transcription retains explicit whitespace glyphs.
    chars = [c for b in page.get_text('rawdict')['blocks'] for line in b.get('lines', [])
             for span in line['spans'] for c in span['chars']]
    glyph_rows = []
    for char in sorted(chars, key=lambda c: (c['bbox'][1], c['bbox'][0])):
        x0, y0, x1, y1 = char['bbox']
        matches = [row for row in glyph_rows
                   if min(y1, row[0]['bbox'][3])-max(y0, row[0]['bbox'][1])
                   >= .5*min(y1-y0, row[0]['bbox'][3]-row[0]['bbox'][1])]
        if matches:
            min(matches, key=lambda row: abs(y1-row[0]['bbox'][3])).append(char)
        else:
            glyph_rows.append([char])
    rows = []
    for glyphs in glyph_rows:
        glyphs.sort(key=lambda c: c['bbox'][0])
        text, char_boxes, previous = '', [], None
        for char in glyphs:
            box = list(char['bbox'])
            if previous:
                last = previous['bbox']
                gap = box[0]-last[2]
                cjk = bool(re.fullmatch(r'[\u4e00-\u9fff]', previous['c'])) and bool(
                    re.fullmatch(r'[\u4e00-\u9fff]', char['c']))
                threshold = (1.0 if cjk else .45)*min(box[3]-box[1], last[3]-last[1])
                if gap > threshold:
                    text += ' '
                    char_boxes.append([last[2], box[1], box[0], box[3]])
            text += char['c']
            char_boxes.extend([box]*len(char['c']))
            previous = char
        bbox = [min(b[0] for b in char_boxes), min(b[1] for b in char_boxes),
                max(b[2] for b in char_boxes), max(b[3] for b in char_boxes)]
        rows.append({'text': text, 'bbox': bbox, 'char_boxes': char_boxes})
    segments = []
    for row in rows:
        # A table's columns are related cells, not independent prose columns.
        in_table = any(fitz.Rect(row['bbox']).intersects(fitz.Rect(b)) for b in table_boxes)
        cuts = [i for i, (char, box) in enumerate(zip(row['text'], row['char_boxes']))
                if not in_table and char == ' ' and box[2]-box[0] > page.cropbox.width*.04]
        start = 0
        for stop in cuts + [len(row['text'])]:
            text = row['text'][start:stop]
            boxes = row['char_boxes'][start:stop]
            start = stop+1
            if not text.strip() or not boxes:
                continue
            bbox = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes)]
            segments.append({'text': text, 'bbox': bbox})
    # Keep tables atomic for column detection while preserving every row.
    groups, remaining = [], list(segments)
    for bbox in table_boxes:
        inside = [b for b in remaining if fitz.Rect(b['bbox']).intersects(fitz.Rect(bbox))]
        if inside:
            groups.append({'bbox': bbox, 'children': sorted(inside, key=lambda b: (b['bbox'][1], b['bbox'][0]))})
            remaining = [b for b in remaining if b not in inside]
    ordered = _reading_order(remaining + groups, page.cropbox.width)
    flattened = [child for b in ordered for child in b.get('children', [b])]
    return [Block(f'native:{i}', 'text', i, b['text'], b['bbox'],
                  list(fitz.Rect(b['bbox']) * page.rotation_matrix), 'text_layer')
            for i, b in enumerate(flattened)]


_CJK = re.compile(r'[\u4e00-\u9fff]')
_CONTROL_CHARS = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]')


def _text_layer_unusable(page, raw):
    """Why a present text layer cannot be read as text, or None.

    Fonts without a Unicode mapping extract as code garbage (control characters,
    stray Latin letters) in every extractor; the page must be transcribed by OCR.
    """
    from app.parsing.text_layer_audit import page_text_unmappable
    try:
        if page_text_unmappable(page.parent, page):
            return 'font_unmappable'
    except Exception:
        pass
    visible = len(re.sub(r'\s', '', raw))
    if visible >= 20 and len(_CONTROL_CHARS.findall(raw)) / visible >= .05:
        return 'control_characters'
    return None


def inspect_page(page, page_no, file_hash):
    geometry = Geometry(page.cropbox.width, page.cropbox.height, page.rect.width,
                        page.rect.height, page.rotation, list(page.rotation_matrix),
                        list(page.derotation_matrix), list(page.transformation_matrix),
                        list(page.cropbox), list(page.mediabox))
    result = PageResult(page_no, file_hash, geometry)
    result.text_layer_raw = page.get_text('text')  # Never threshold or rewrite raw.
    native_rect = fitz.Rect(0, 0, geometry.width, geometry.height)
    boxes = []
    for info in page.get_image_info():
        bbox = list(fitz.Rect(info['bbox']) & native_rect)
        if not fitz.Rect(bbox).is_empty:
            boxes.append(bbox)
            result.image_regions.append(Region(bbox, 'text_layer', 'PDF 嵌入图片', dict(info)))
    coverage = _union_area(boxes) / max(geometry.width*geometry.height, 1)
    watermark = _watermark(result.text_layer_raw)
    text_boxes = [list(b[:4]) for b in page.get_text('blocks') if b[6] == 0]
    text_coverage = _union_area(text_boxes) / max(geometry.width*geometry.height, 1)
    scan = coverage >= .35 and (watermark['repeated_fraction'] >= .65 or text_coverage < .08)
    no_text = not result.text_layer_raw.strip()
    vectors = bool(page.get_drawings())
    confirmed_blank = no_text and not boxes and not vectors
    unusable = None if no_text or scan else _text_layer_unusable(page, result.text_layer_raw)
    _signal(result, 'native_layout', {'image_coverage': coverage, 'text_coverage': text_coverage,
                                    'watermark': watermark, 'vector_content': vectors}, True,
            '综合图片覆盖、文字空间覆盖与重复片段选择逐页策略')
    if confirmed_blank:
        result.page_kind = 'suspected_blank'
        _signal(result, 'blank_native', True, True, '没有文字、图片或矢量内容，疑似空白', 'review')
    elif scan or no_text:
        result.page_kind, result.needs_ocr = 'scan', True
    elif unusable:
        # The raw text layer is kept for audit; OCR becomes the page text.
        result.page_kind, result.needs_ocr = 'scan', True
        _signal(result, 'text_layer_unusable', unusable, True,
                '文字层是乱码（字体无法映射为文字），本页改用 OCR 转录', 'review', affects_grade=False)
    table_boxes = []
    if not scan and not no_text and not unusable:
        try:
            for i, table in enumerate(page.find_tables().tables):
                # Exclude decorative single-cell boxes.
                if table.row_count < 2 or table.col_count < 2:
                    continue
                bbox = list(table.bbox)
                table_boxes.append(bbox)
                result.tables.append(Table(f'native:{i}', 'text_layer', bbox,
                    {'rows': table.extract(), 'cells': table.cells,
                     'row_count': table.row_count, 'col_count': table.col_count},
                    ['原生几何表格候选；行列和合并关系尚未核对']))
        except Exception:
            _signal(result, 'table_detection_failed', True, True, '文字层表格检测失败，需补 OCR 核对', 'review', affects_grade=False)
            result.needs_ocr = True
        result.table_detected = bool(table_boxes)
        # Small icons/signatures do not require a page OCR; body images do.
        body_image = coverage >= .08
        if result.table_detected or body_image:
            result.page_kind, result.needs_ocr = 'electronic_mixed', True
    result.blocks = [] if unusable else _native_blocks(page, table_boxes)
    result.selected_text = '\n'.join(b.text for b in result.blocks)
    result.native_response_hash = _hash({'raw': result.text_layer_raw,
                                        'blocks': [asdict(b) for b in result.blocks]})
    _grade(result)
    from app.services.patient_record_inline_images import annotate_page
    annotate_page(result, page)
    return result


def _batch_indices(indices, limit):
    return [indices[i:i+limit] for i in range(0, len(indices), limit)]


def parse_ocr_batch(path: Path, *, physical_pages: list[int]) -> ParseResult:
    """Use existing adapter transport, no router fallback or total-file limit."""
    from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm
    settings = get_settings()
    if not settings.vlm_ocr_enabled or not settings.vlm_ocr_internal_token:
        raise ValueError('OCR_NOT_CONFIGURED')
    return _parse_pdf_batch_with_vlm(path, on_page_limit='fail', preserve_raw_response=True,
        trace_context={'source_kind': 'patient_record_pages', 'physical_pages': physical_pages})


def _fail(page, reason, *, mapping=False):
    page.failure_reason = reason
    _signal(page, 'page_mapping_anomaly' if mapping else 'ocr_failed', reason, True, reason, 'failed')
    page.unrecognized_regions.append(Region([0, 0, page.geometry.width, page.geometry.height],
                                            'ocr', reason))
    _grade(page)


def _ocr_bbox(page, raw):
    if (not isinstance(raw, (list, tuple)) or len(raw) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in raw)
            or not 0 <= raw[0] < raw[2] <= 1000 or not 0 <= raw[1] < raw[3] <= 1000):
        return None, None
    g = page.geometry
    visual = [raw[0]*g.display_width/1000, raw[1]*g.display_height/1000,
              raw[2]*g.display_width/1000, raw[3]*g.display_height/1000]
    native = list(fitz.Rect(visual) * fitz.Matrix(g.derotation_matrix))
    return native, visual


def _apply_ocr(page, parsed_page, items, response_hash, structured):
    page.raw_response_hash = response_hash
    page.raw_response_ref = f'raw_responses/{response_hash}'
    page.ocr_raw = str(parsed_page.get('text') or '')
    page.parser_versions['ocr'] = structured.get('schema_version', 'adapter/unknown')
    if page.page_kind != 'scan' and len(_CJK.findall(page.ocr_raw)) >= 20 and not _CJK.search(page.text_layer_raw):
        # OCR reads Chinese where the text layer has none: the layer is not this page's text.
        page.page_kind = 'scan'
        page.blocks = [b for b in page.blocks if b.source != 'text_layer']
        page.tables = [t for t in page.tables if t.source != 'text_layer']
        _signal(page, 'text_layer_unusable', 'no_chinese_in_text_layer', True,
                '文字层是乱码（字体无法映射为文字），本页改用 OCR 转录', 'review', affects_grade=False)
    page.recognition_method = 'ocr' if page.page_kind == 'scan' else 'text_layer+ocr'
    if parsed_page.get('source') == 'ocr_failed':
        _fail(page, 'OCR 页面识别失败')
        return
    for i, item in enumerate(items):
        content = item.get('content') or {}
        if not isinstance(content, dict):
            content = {'text': str(content)}
        text = str(content.get('text') or content.get('html') or '')
        bbox, visual = _ocr_bbox(page, item.get('bbox'))
        block = Block(f'ocr:{i}', str(item.get('type') or 'unknown'), i, text, bbox, visual,
                      'ocr', copy.deepcopy(item), 'pymupdf_unrotated_points_candidate',
                      'needs_review' if bbox else 'unavailable', raw_response_ref=page.raw_response_ref)
        page.blocks.append(block)
        if bbox is None:
            _signal(page, 'invalid_or_missing_bbox', item.get('bbox'), True, 'OCR 块坐标缺失或越界', 'review', affects_grade=False)
        if block.type == 'table':
            issues = ['结构来自 OCR、数值尚未对齐']
            html = content.get('html') or ''
            if not re.search(r'<t[dh]\b', html, re.I):
                issues.append('表格没有 HTML 单元格，保留原始草稿')
                _signal(page, 'table_structure_missing', content, True, issues[-1], 'low', affects_grade=False)
            block.structure_quality = 'needs_review'
            page.tables.append(Table(block.block_id, 'ocr', bbox, copy.deepcopy(content), issues))
            page.table_detected = True
        if block.type in {'image', 'chart'}:
            page.image_regions.append(Region(bbox, 'ocr', 'OCR 图片区域', copy.deepcopy(item)))
            page.unrecognized_regions.append(Region(bbox, 'ocr', '图片内部正文未保证完整转录', copy.deepcopy(item)))
            # A path-only image is not evidence of text. Large scan remnants
            # with little body text are conservative coverage risks; small marks
            # and plotted charts remain recorded without grading the text.
            area = ((visual[2]-visual[0])*(visual[3]-visual[1]) /
                    max(page.geometry.display_width*page.geometry.display_height, 1)) if visual else 0
            in_body = bool(visual and .1*page.geometry.display_height <
                           (visual[1]+visual[3])/2 < .9*page.geometry.display_height)
            description = re.sub(r'images/\S+', '', ' '.join(str(v) for v in content.values()))
            text_cue = bool(re.search(r'正文|文字|文本|记录|报告|text|document', description, re.I))
            likely_text = text_cue or (area >= .35 and _watermark(page.ocr_raw)['nonspace_chars'] < 100)
            affects = area >= .08 and in_body and likely_text
            _signal(page, 'untranscribed_image', item.get('bbox'), True,
                    '较大正文图片疑似含未转录文字' if affects else '图片区域保留供查阅，未发现正文文字缺失证据',
                    'review', affects_grade=affects)
        if block.type in {'unknown', 'unrecognized'}:
            block.transcription_status = 'needs_review'
            page.unrecognized_regions.append(Region(bbox, 'ocr', '未知或未识别内容类型', copy.deepcopy(item)))
    if not items:
        _signal(page, 'structured_content_missing', 0, True, 'OCR 未返回块结构，原文仍保留', 'review', affects_grade=False)
    _signal(page, 'ocr_coordinate_frame_unverified', {'assumed': 'normalized_1000_display',
                'pdf_rotation': page.geometry.rotation}, True,
            '当前适配器未报告 OCR 内部旋转；坐标仅为候选，需对照原页', 'review', affects_grade=False)
    if page.geometry.rotation or page.geometry.display_width > page.geometry.display_height:
        _signal(page, 'page_location_unverified', page.geometry.rotation, True,
                '横向或旋转页的 OCR 定位映射未确认', 'review', affects_grade=False)
    if page.page_kind == 'scan':
        page.selected_text, page.selected_source = page.ocr_raw, 'ocr'
        page.selection_reason = '扫描正文由 OCR 转录；文字层原文单独保留'
    else:
        page.selection_reason = '文字层为权威数值；结构来自 OCR、数值尚未对齐'
    wm = _watermark(page.ocr_raw)
    _signal(page, 'watermark_only', wm, wm['only_repeated'], 'OCR 只识别到重复水印，不能视为正文', 'low', affects_grade=page.page_kind == 'scan')
    native_layout = next(s.value for s in page.quality_signals if s.code == 'native_layout')
    sparse = native_layout['image_coverage'] >= .35 and wm['nonspace_chars'] < 100
    _signal(page, 'large_image_sparse_text', {'image_coverage': native_layout['image_coverage'],
            'ocr_nonspace_chars': wm['nonspace_chars']}, sparse, '正文图片面积大但识别文字很少', 'low')
    if sparse or wm['only_repeated']:
        page.unrecognized_regions.append(Region([0, 0, page.geometry.width, page.geometry.height],
            'ocr', '大图正文未完整识别或仅识别到水印，需对照整页'))
    # Clinical table form is a risk cue, not proof of handwritten glyphs.
    cues = re.findall(r'护理记录|护理措施|护士签名|病情观察|handwrit\w*|手写',
                      page.ocr_raw + json.dumps(items, ensure_ascii=False), re.I)
    # Printed instructions such as 手写“我同意” and a signature column
    # alone do not show that the body was handwritten. Retain the raw cues.
    cue_text = page.ocr_raw + str(items)
    cue_text = re.sub(r'手写\s*[“\"「].*?[”\"」]', '', cue_text)
    body_cues = re.findall(r'护理记录|护理措施|病情观察|handwrit\w*|手写', cue_text, re.I)
    handwriting = page.page_kind == 'scan' and bool(body_cues)
    _signal(page, 'suspected_handwriting', {'cues': sorted(set(cues)), 'basis': 'scanned_nursing_form_or_provider'},
            page.page_kind == 'scan' and bool(cues),
            '扫描护理表单或 OCR 手写特征：疑似手写，需核对（可能误报打印表单）', 'review',
            affects_grade=handwriting)
    if page.text_layer_raw.strip() and page.ocr_raw.strip() and page.page_kind != 'scan':
        from collections import Counter
        native = Counter(re.findall(r'\d+(?:\.\d+)?', page.selected_text))
        ocr = Counter(re.findall(r'\d+(?:\.\d+)?', page.ocr_raw))
        conflict = native != ocr
        _signal(page, 'numeric_conflict', {'native_only': dict(native-ocr), 'ocr_only': dict(ocr-native)},
                conflict, '文字层与 OCR 数字多重集不同：可能漏识别或数字冲突，尚未对齐', 'low',
                affects_grade=False)
        if conflict:
            for table in page.tables:
                table.structure_issues.append('表格结构与原文数值尚未对齐')
    if page.page_kind == 'scan':
        # Compare only an identical labeled value occurring once in each source.
        # Whole-page number bags cannot establish identity of a clinical value.
        def labeled_values(text):
            pairs = re.findall(r'^\s*([^\d\n:：]{2,30})[:：]\s*(\d+(?:\.\d+)?)\s*([^\n]*)$', text, re.M)
            values = {}
            for label, value, unit in pairs:
                values.setdefault((label.strip(), unit.strip()), []).append(value)
            return values
        native_values, ocr_values = labeled_values(page.text_layer_raw), labeled_values(page.ocr_raw)
        conflicts = [{'label': key[0], 'unit': key[1], 'native': native_values[key][0], 'ocr': ocr_values[key][0]}
                     for key in sorted(native_values.keys() & ocr_values.keys())
                     if len(native_values[key]) == len(ocr_values[key]) == 1
                     and Decimal(native_values[key][0]) != Decimal(ocr_values[key][0])]
        _signal(page, 'numeric_conflict', conflicts, bool(conflicts),
                '同名同单位数值在文字层与 OCR 两个来源中冲突，需对照原页', 'low')
        garbled = len(re.findall(r'\ufffd|[\x00-\x08\x0b\x0c\x0e-\x1f]', page.ocr_raw))
        _signal(page, 'ocr_garbled_text', garbled, garbled >= 3,
                'OCR 正文含多个乱码或异常控制字符', 'low')
        _signal(page, 'ocr_abnormal_repetition', wm, wm['repeated_fraction'] >= .8 and not wm['only_repeated'],
                'OCR 正文大部分为异常重复片段', 'review')
    if not page.ocr_raw.strip():
        _fail(page, 'OCR 返回空正文，无法确认页面内容')
    _grade(page)


def _consume_batch(result, indices, parsed):
    # Keep the raw response even when its page map is unusable.
    metadata = parsed.metadata or {}
    raw = metadata.get('raw_response')
    scope = 'adapter_response_json'
    if raw is None:
        raw, scope = asdict(parsed), 'parser_result_replay'
    response_hash = _hash(raw)
    response = result.raw_responses.setdefault(response_hash, {'hash_scope': scope, 'payload': raw,
        'transport_sha256': metadata.get('raw_response_transport_sha256'),
        'batch_mappings': []})
    response['batch_mappings'].append([i+1 for i in indices])
    for local, idx in enumerate(indices):
        result.pages[idx].raw_response_hash = response_hash
        result.pages[idx].raw_response_ref = f'raw_responses/{response_hash}'
        result.pages[idx].raw_response_page_no = local+1
    structured = metadata.get('structured_content') or {}
    expected = set(range(1, len(indices)+1))
    page_numbers = [p.get('page_no') for p in parsed.pages]
    spages = structured.get('pages') or []
    snumbers = [p.get('page_idx') for p in spages]
    invalid = (any(type(n) is not int for n in page_numbers) or set(page_numbers) != expected
               or len(page_numbers) != len(expected) or parsed.skipped_pages
               or parsed.total_pages != len(indices)
               or metadata.get('ocr_backend_data_info', {}).get('num_pages', len(indices)) != len(indices)
               or structured.get('pagination_trusted') is False
               or any(type(n) is not int or n+1 not in expected for n in snumbers)
               or len(snumbers) != len(set(snumbers)))
    if invalid:
        for idx in indices:
            _fail(result.pages[idx], 'OCR 页号映射异常：缺页、重复、越界、截断或页数不符', mapping=True)
        return
    page_map = {p['page_no']: p for p in parsed.pages}
    structure_map = {p['page_idx']: p for p in spages}
    extra_tables = structured.get('tables') or []
    if any(type(t.get('page_idx')) is not int or t['page_idx']+1 not in expected for t in extra_tables):
        for idx in indices:
            _fail(result.pages[idx], 'OCR 页号映射异常：表格页号越界', mapping=True)
        return
    for local, idx in enumerate(indices):
        page = result.pages[idx]
        if spages and local not in structure_map:
            _fail(page, 'OCR 页号映射异常：结构旁路缺页', mapping=True)
            continue
        items = list(structure_map.get(local, {}).get('items') or [])
        if any(type(i.get('page_idx')) is not int or i['page_idx'] != local for i in items):
            _fail(page, 'OCR 页号映射异常：块与所属页不一致', mapping=True)
            continue
        # Preserve tables emitted only in the sidecar, avoiding alias duplicates.
        for table in extra_tables:
            if table['page_idx'] == local and not any(table == item for item in items):
                items.append(table)
        if all(type(item.get('order_index')) is int for item in items):
            items.sort(key=lambda item: item['order_index'])
        if parsed.parse_status == 'failed':
            _fail(page, 'OCR 批次识别失败')
            continue
        _apply_ocr(page, page_map[local+1], items, response_hash, structured)


def _assess_coverage(pdf, result):
    from app.services.patient_record_coverage import coverage_signal, render_coverage_image
    # Render an independent original: MuPDF repair/resource caches on a document
    # used for OCR batch extraction can change pixels with batch membership.
    # The backfill also renders directly from an untouched original handle.
    with (fitz.open(pdf.name) if pdf.name else nullcontext(pdf)) as original:
        for page in result.pages:
            signal = coverage_signal(render_coverage_image(original[page.page_no-1]), asdict(page))
            page.quality_signals = [s for s in page.quality_signals if s.code != 'uncovered_content']
            page.quality_signals.append(QualitySignal(**signal))
            _grade(page)


def parse_patient_record(path: Path, *, policy: dict) -> DocumentResult:
    """policy is patient_record_processing_policy supplied by caller, never DB-read here."""
    path = Path(path)
    hasher = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    with fitz.open(path) as pdf:
        result = DocumentResult(digest, len(pdf), [])
        for idx, page in enumerate(pdf):
            try:
                result.pages.append(inspect_page(page, idx+1, digest))
            except Exception:
                # Keep a physical-page record even on a native extraction error.
                g = Geometry(page.cropbox.width, page.cropbox.height, page.rect.width, page.rect.height,
                             page.rotation, list(page.rotation_matrix), list(page.derotation_matrix),
                             list(page.transformation_matrix), list(page.cropbox), list(page.mediabox))
                failed = PageResult(idx+1, digest, g)
                _fail(failed, '页面文字层或几何读取失败')
                result.pages.append(failed)
        indices = [i for i, p in enumerate(result.pages) if p.needs_ocr]
        if not indices:
            _assess_coverage(pdf, result)
            return result
        result.location_metadata = {'ocr_coordinate_frame_unverified': {
            'assumed': 'normalized_1000_display', 'affects_grade': False,
            'reason': '适配器不报告内部旋转；OCR 坐标仅为候选，不代表文字不可信'}}
        settings = get_settings()
        # This cap applies to each request, never the total document.
        limit = min(BATCH_MAX_PAGES, max(1, settings.vlm_ocr_max_pages))
        def execute(indices):
            try:
                _authorize_transmission(policy, 'ocr', settings.vlm_ocr_api_base)
            except ValueError:
                for idx in indices:
                    _fail(result.pages[idx], 'OCR 未授权')
                return
            with tempfile.TemporaryDirectory(prefix='patient-pages-') as directory:
                batch_path = Path(directory) / 'batch.pdf'
                with fitz.open() as batch:
                    for idx in indices:
                        batch.insert_pdf(pdf, from_page=idx, to_page=idx)
                    batch.save(batch_path, garbage=3, deflate=True)
                if len(indices) > 1 and batch_path.stat().st_size > BATCH_MAX_SIZE_MB*1024*1024:
                    middle = len(indices)//2
                    execute(indices[:middle])
                    execute(indices[middle:])
                    return
                try:
                    parsed = parse_ocr_batch(batch_path, physical_pages=[i+1 for i in indices])
                except Exception:
                    # A bad page must not prevent its batch peers from parsing.
                    # Binary isolation is bounded; a singleton is attempted once.
                    if len(indices) > 1:
                        middle = len(indices)//2
                        execute(indices[:middle])
                        execute(indices[middle:])
                        return
                    for idx in indices:
                        _fail(result.pages[idx], 'OCR 批次调用失败（服务异常或配置不可用）')
                    return
                try:
                    _consume_batch(result, indices, parsed)
                except (TypeError, ValueError, KeyError, AttributeError):
                    for idx in indices:
                        _fail(result.pages[idx], 'OCR 响应结构异常，保留原响应供核对', mapping=True)
        for batch_indices in _batch_indices(indices, limit):
            execute(batch_indices)
        _assess_coverage(pdf, result)
        return result


class ReplayOCR:
    """Offline captured ParseResult replay; only rebase page IDs, never transcribe."""
    def __init__(self, path: Path, *, reverse=False):
        self.data = json.loads(Path(path).read_text())
        self.reverse = reverse

    def __call__(self, path, *, physical_pages):
        with fitz.open(path) as pdf:
            if len(pdf) != len(physical_pages):
                raise ValueError('replay_batch_mismatch')
        data = copy.deepcopy(self.data)
        mapping = {physical-1: local for local, physical in enumerate(physical_pages)}
        pages = [p for p in data['pages'] if p['page_no']-1 in mapping]
        for p in pages:
            p['page_no'] = mapping[p['page_no']-1]+1
        source = data['metadata']['structured_content']
        structured = {k: v for k, v in source.items() if k in {'schema_version', 'content_list_version'}}
        structured['pages'] = [p for p in source['pages'] if p['page_idx'] in mapping]
        structured['tables'] = [t for t in source.get('tables', []) if t['page_idx'] in mapping]
        for p in structured['pages']:
            p['page_idx'] = mapping[p['page_idx']]
            for item in p['items']:
                item['page_idx'] = mapping[item['page_idx']]
        for table in structured['tables']:
            table['page_idx'] = mapping[table['page_idx']]
        if self.reverse:
            pages.reverse()
            structured['pages'].reverse()
        return ParseResult('\n'.join(p['text'] for p in pages), pages, len(physical_pages), len(physical_pages),
                           'success', metadata={'structured_content': structured})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--policy', type=Path, help='导出的 patient_record_processing_policy JSON；缺省禁止 OCR')
    parser.add_argument('--replay', type=Path, help='离线 ParseResult 回放；不发送网络请求')
    args = parser.parse_args()
    policy = json.loads(args.policy.read_text()) if args.policy else {}
    if args.replay:
        from unittest.mock import patch
        with patch(__name__ + '.parse_ocr_batch', side_effect=ReplayOCR(args.replay)):
            result = parse_patient_record(args.pdf, policy=policy)
    else:
        result = parse_patient_record(args.pdf, policy=policy)
    args.out.write_text(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    from collections import Counter
    print(json.dumps({'pages': result.total_pages, 'status': dict(Counter(p.status for p in result.pages)),
                      'quality': dict(Counter(p.quality_grade for p in result.pages))}, ensure_ascii=False))


if __name__ == '__main__':
    main()
