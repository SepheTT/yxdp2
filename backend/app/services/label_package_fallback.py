"""One package-lookup rule for an already authorized hospital-label read."""
from app.services.label_library import section_aliases


PRODUCT_CONFIRMATION_NOTICE = '本院有候选说明书，请先确认产品（剂型、规格、厂家或批准文号）。'


def classification_catalog_choice(row, docs, prefs, hospital, complete, *, allow_variants=False, incomplete=()):
    """Prefer the hospital within each tier, with original-name matches first."""
    from app.services.material_blocks import label_catalog as cards

    choice = cards.catalog_choice(row, docs, prefs, hospital, complete)
    if not allow_variants or choice['reason_codes'] not in (['no_drug_label'], ['no_exact_product_label']):
        return choice
    variant = cards.classification_variant(row, docs, prefs, hospital, incomplete)
    if variant is None:
        return choice
    from app.services.tool_runtime.reference_data_tools import label_package

    package, _ = label_package()
    if package is not None:
        original = package.find(row, [])
        if (original['selection'].get('level') in ('approval', 'name_spec', 'name')
                or 'needs_product_confirmation' in original['reason_codes']):
            return choice
    return variant


def affected_sections(hospital, sections):
    excluded = hospital.get('ocr_excluded_sections') or {}
    return {name: pages for name in sections
            if (pages := sorted({page for alias in section_aliases(name) for page in excluded.get(alias, ())}))}


def ocr_location_limits(located, excluded_pages):
    affected = {}
    for section in located:
        pages = section.get('excluded_page_numbers')
        if pages and section.get('fragments'):
            affected.setdefault(section['section_name'], set()).update(pages)
    attributed = {page for pages in affected.values() for page in pages}
    return ({name: sorted(pages) for name, pages in affected.items()}, sorted(set(excluded_pages) - attributed))


def ocr_notices(hospital, sections, *, document='本院说明书'):
    repair = '请核对原件或上传清晰版。'
    excluded = affected_sections(hospital, sections)
    notices = {section: f'{document}第 {"、".join(map(str, pages))} 页识别不可靠，影响「{section}」。{repair}'
               for section, pages in excluded.items()}
    if pages := hospital.get('ocr_unattributed_pages'):
        notices[None] = f'{document}第 {"、".join(map(str, pages))} 页识别不可靠，章节尚未核实。{repair}'
    return notices


def package_query(hospital, product, sections, *, allow_unmatched=True):
    """Return product, sections and exact-match flag, or no authorized lookup."""
    selection = hospital.get('selection') or {}
    if 'needs_product_confirmation' in hospital.get('reason_codes', ()):
        return None
    matched = hospital.get('matched_doc_ids') or []
    if not (matched or selection.get('selection_reason') or hospital.get('results')):
        return (product, sections, False) if allow_unmatched and sections else None
    if not (matched or selection.get('selection_reason')):
        return None
    affected = affected_sections(hospital, sections)
    if not affected:
        return None
    candidates = [c for c in selection.get('candidates', []) if not matched or c['doc_id'] in matched]
    selected = candidates[0]['product'] if len(candidates) == 1 else {}
    if selected.get('generic_name') and selected.get('approval_number'):
        return dict(name=selected['generic_name'], approval_number=selected['approval_number']), list(affected), True
    return None
