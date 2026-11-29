"""Adapt module inputs and the host reader to shared label-library delivery."""
from copy import deepcopy
from threading import RLock

from app.services import label_library
from app.services.check_runner.tools import get
from app.services.label_package_fallback import ocr_notices, package_query, PRODUCT_CONFIRMATION_NOTICE
from app.services.material_blocks import label_catalog
from app.services.material_blocks.label_sections import LabelReader


def row(inputs):
    return dict(name=inputs.get('name'), route=inputs.get('route'),
                specification=inputs.get('spec'), approval_number=inputs.get('approval_number'))


def hospital_reader(host_conn, *, run_id, actor, registry, rows) -> LabelReader:
    # The caller supplies all adapted rows once, before splitting into batches.
    label_catalog.freeze(host_conn, run_id, actor, rows)
    return LabelReader(host_conn, run_id, actor, registry)


def provider(*, hospital=None, package=None):
    cache, lock = {}, RLock()

    def provide(inputs, options):
        sections = options.get('sections', get('drug_label').default_options['sections'])
        key = (tuple(sorted(inputs.items())), tuple(sections))
        with lock:
            if key in cache:
                return deepcopy(cache[key])
            product = row(inputs)
            local = hospital(product, sections) if hospital is not None else dict(results=[], reason_codes=[])
            reasons = list(local.get('reason_codes') or [])
            results = []
            notices = ocr_notices(local, sections)
            for hit in local['results']:
                metadata = {key: hit[key] for key in ('section_complete', 'excluded_page_numbers') if key in hit}
                results.append(dict(title=label_library.format_title(hit['doc_title'], 'hospital'),
                    section=hit.get('section_name'), page_no=hit.get('page_no'), text=hit['content'],
                    source_ref=hit['source_ref'], locator=dict(provider='hospital', level='hospital',
                        doc_id=hit['doc_id'], **metadata), **metadata))
            query = package_query(local, product, sections)
            if query:
                query_product, query_sections, exact = query
                found = dict(results=[], reason_codes=['label_package_unavailable'])
                if package is not None:
                    found = package.find(query_product, query_sections, **({'exact_approval': True} if exact else {}))
                supplements = deepcopy(found['results'])
                for hit in supplements:
                    hit['locator']['fallback_reasons'] = list(dict.fromkeys(reasons))
                    if exact:
                        hit['locator']['notice'] = notices[hit['section']]
                results.extend(supplements)
                reasons = [*(reasons if exact or not supplements else []), *(found.get('reason_codes') or [])]
            answer = dict(results=results, reason_codes=list(dict.fromkeys(reasons)))
            if notices:
                answer['ocr_notices'] = list(notices.values())
            if 'needs_product_confirmation' in reasons:
                answer['notice'] = PRODUCT_CONFIRMATION_NOTICE
            cache[key] = deepcopy(answer)
            return answer

    return provide
