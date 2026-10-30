"""Opt-in delivery and citation policy for ordinary skill text only."""
import re

from app.services.tool_runtime.document_delivery import DocumentDelivery, nodes


class GeneralSkillTextDelivery(DocumentDelivery):
    def prepared(self, payload):
        # Legacy search/label receipts have no delivery window. Observe their
        # frozen excerpt too, without minting another receipt or changing get().
        for item in nodes(payload):
            receipt = self.registry.get(item.get('source_ref'))
            if (receipt is None or not receipt.excerpt
                    or receipt.origin_run_id != self.registry.run_id
                    or receipt.registry_id != self.registry.registry_id):
                continue
            if receipt.source_ref not in self.registry.delivery_windows:
                start = (receipt.delivery_window or (0, 0))[0]
                self.registry.prepare_window(receipt.source_ref, start=start,
                    end=start + len(receipt.excerpt), text=receipt.excerpt,
                    source={**receipt.to_public(), 'source_role': 'reference'})


def actually_sent_sources(registry):
    """Only complete, current-run receipt windows observed in transport."""
    if registry is None:
        return []
    return [{**r.to_public(), 'actually_sent': True} for r in registry.receipts
            if r.excerpt and r.origin_run_id == registry.run_id
            and r.registry_id == registry.registry_id
            and (w := registry.delivery_windows.get(r.source_ref))
            and w['actually_sent'] and registry.window_allows(r.source_ref, w['start'], w['end'])]


def normalize_short_source_markers(text, sources):
    """Expand only a whole numeric head with exactly one delivered owner."""
    by_head = {}
    for source in sources:
        ref = source['source_ref']
        if match := re.fullmatch(r'(src[1-9][0-9]*)-[A-Za-z0-9]{1,32}', ref):
            by_head.setdefault(match[1], set()).add(ref)
    mapping = {}
    def replace(match):
        short = match[1]
        owners = by_head.get(short, set()) if re.fullmatch(r'src[1-9][0-9]*', short) else set()
        if len(owners) != 1:
            return match[0]
        mapping[short] = next(iter(owners))
        return '[[source:' + mapping[short] + ']]'
    return re.sub(r'\[\[source:([^\]]+)\]\]', replace, text), mapping
