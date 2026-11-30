"""Thin adapter: the installed drug-label package as a reference lookup.

Reuses the existing owner unchanged: hospital-confirmed labels first, the
package only fills in (``reference_data_tools.label_sections`` and
``label_fallback``). As a check standard only same-product levels are used;
name variants and same-ingredient products are reported, never delivered.
"""
import json
from pathlib import Path
from urllib.parse import urlencode

from app.services import reference_lookup

KEY = 'drug-label'
PARAMETERS = ('name', 'route', 'spec', 'approval_number')
NOT_STANDARD_LEVELS = frozenset(('name_variant', 'form_variant', 'ingredient'))
REASONS = (
    ('needs_product_confirmation', '本院说明书有多个候选，需要先确认对应哪一个；这一项未作为标准引用。'),
    ('label_package_unavailable', '说明书数据包未安装或无法读取。'),
    ('label_package_hash_mismatch', '说明书数据包校验未通过，未使用。'),
    ('reference_package_unavailable', '说明书数据包未安装或无法读取。'),
    ('reference_identity_fields_missing', '这条记录缺药名，无法查说明书。'),
    ('not_same_product', '只找到同成分的其他产品，未作为标准引用。'),
    ('no_drug_label', '说明书数据包和本院说明书里都没有找到这个药；不能据此认定说明书没有相关规定。'),
    ('section_heading_missing', '说明书缺所选章节。'),
)


class LabelAdapter:
    key = KEY
    lookup_without_package = True

    def describe(self):
        from app.services.tool_runtime.reference_data_tools import label_package
        package, _ = label_package()
        return dict(self.declaration(), package_version=package.version if package else None)

    def declaration(self):
        from app.services.tool_runtime.reference_data_tools import MAX_SECTIONS
        return dict(label='说明书数据包', mode_label='按药名查说明书数据包',
                    parameters=[dict(key='name', label='药名', required=True),
                                dict(key='route', label='给药途径'), dict(key='spec', label='规格'),
                                dict(key='approval_number', label='批准文号')],
                    sections=_section_vocabulary(), max_sections=MAX_SECTIONS)

    def available(self, conn=None, actor=None):
        from app.services.tool_runtime.reference_data_tools import label_package
        package, reasons = label_package()
        return package is not None and not reasons

    def identity(self):
        from app.services.tool_runtime.reference_data_tools import label_package, package_identity
        package, reasons = label_package()
        if package is None or reasons:
            raise ValueError((reasons or ['label_package_unavailable'])[0])
        return package_identity(package)

    def bindings_for(self, source_id):
        asset = json.loads((Path(__file__).resolve().parents[1] / 'assets'
                            / 'record_material_capabilities.json').read_text(encoding='utf-8'))
        lookup = (asset['sources'].get(source_id) or {}).get('source_lookup') or {}
        if lookup.get('tool_name') != 'read_drug_label':
            return None
        bindings = {k: v for k, v in lookup.get('field_bindings', {}).items() if k in PARAMETERS}
        return bindings if 'name' in bindings else None

    def required_tools(self):
        # The hospital-confirmed catalogue is frozen per run only for versions
        # declaring this tool; without it confirmed labels would never be read.
        return ('read_drug_label',)

    def normalize(self, fields, bindings):
        return reference_lookup.normalized(fields, bindings, required=('name',))

    def reason_text(self, reasons):
        texts = [text for code, text in REASONS if code in reasons]
        return texts[0] if texts else ('没有取得所选章节的说明书原文；不能据此认定说明书没有相关规定。' if reasons else '')

    def review_entry(self, values):
        return dict(label='去说明书库核对', href='/library?' + urlencode(dict(label_action='search', q=values.get('name', ''))))

    def gap_notice(self, reasons, missing, incomplete):
        detail = []
        if incomplete:
            detail.append('章节未完整送达：' + '、'.join(incomplete) + '。')
        if absent := [section for section in missing if section not in incomplete]:
            detail.append('未取得章节：' + '、'.join(absent) + '。')
        detail.extend(text for code, text in REASONS if code in reasons and code != 'section_heading_missing')
        if not any('不能据此' in text for text in detail):
            detail.append('不能据此认定说明书没有相关规定。')
        detail.append('章节缺口不能作为判定该方面正常的依据，未核对的内容需人工核对。')
        return ''.join(detail)

    def receipt_current(self, receipt):
        # Receipts are minted on the existing label channels and checked there.
        return False

    def lookup(self, ctx, values, sections):
        from app.services.label_library import section_aliases
        from app.services.tool_runtime.reference_data_tools import label_sections
        ctx.checkpoint()
        answer = label_sections(dict(values, sections=list(sections)), ctx.registry,
                                conn=ctx.conn, run_id=ctx.run_id, actor=ctx.user_id, bind_package=True)
        reasons = [r for r in answer.get('reason_codes', []) if r != 'label_catalog_scope_unavailable']
        windows, dropped = [], False
        for hit in answer.get('results', []):
            level = (hit.get('locator') or {}).get('level')
            if hit.get('provider') == 'package' and (level in NOT_STANDARD_LEVELS or hit.get('variant_level')):
                dropped = True
                continue
            section = next((s for s in sections if hit['section_name'] in section_aliases(s)), hit['section_name'])
            window = dict(source_ref=hit['source_ref'], text=hit['content'], section=section,
                title=hit.get('title') or '本院说明书', level_text=hit.get('match_level') or '本院已确认说明书',
                provider=hit.get('provider') or 'hospital',
                complete=not hit.get('truncated') and hit.get('section_complete', True) is not False)
            if window['provider'] == 'hospital':
                candidate = next((c for c in (answer.get('selection') or {}).get('candidates', [])
                                  if c.get('doc_id') == hit.get('doc_id')), {})
                if file_id := (candidate.get('source_snapshot') or {}).get('source_file_id'):
                    window['review_entry'] = dict(label='查看本院说明书原文',
                        href='/library?' + urlencode(dict(file_id=file_id, reference_source='1')))
            windows.append(window)
        if dropped and not windows:
            reasons.append('not_same_product')
        if not windows and not reasons:
            reasons.append('no_drug_label')
        return dict(windows=windows, reasons=reasons, package=answer.get('package_pin'),
                    notice=self.reason_text(reasons) if not windows else '')


def _section_vocabulary():
    from app.services.material_blocks.label_sections import CHINESE
    return [s for s in CHINESE if s not in ('药品名称', '批准文号', '生产企业', '上市许可持有人', '修订日期')]


reference_lookup.register(LabelAdapter())
