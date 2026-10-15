"""Adapt module inputs and the host reader to shared label-library delivery."""
from copy import deepcopy
from threading import RLock

from app.services import label_library
from app.services.check_runner.tools import get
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
            if local['results']:
                answer = dict(results=[dict(
                    title=label_library.format_title(hit['doc_title'], 'hospital'),
                    section=hit.get('section_name'), page_no=hit.get('page_no'), text=hit['content'],
                    source_ref=hit['source_ref'],
                    locator=dict(provider='hospital', level='hospital', doc_id=hit['doc_id']))
                    for hit in local['results']], reason_codes=list(local.get('reason_codes') or []))
            else:
                fallback = list(dict.fromkeys(local.get('reason_codes') or []))
                found = package.find(product, sections) if package is not None else dict(
                    results=[], reason_codes=['label_package_unavailable'])
                results = deepcopy(found['results'])
                for hit in results:
                    hit['locator']['fallback_reasons'] = list(fallback)
                reasons = found.get('reason_codes') or []
                answer = dict(results=results, reason_codes=list(dict.fromkeys(
                    reasons if results else [*fallback, *reasons])))
            cache[key] = deepcopy(answer)
            return answer

    return provide
