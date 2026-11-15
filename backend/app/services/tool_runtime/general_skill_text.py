"""Opt-in delivery and citation policy for ordinary skill text only."""
import re
import json
from copy import deepcopy

from app.services.tool_runtime.document_delivery import DocumentDelivery, nodes


SOURCE_TOOLS = frozenset({'search_skill_kb', 'read_skill_kb_section', 'read_drug_label'})


def declared_source_tools(version, names=SOURCE_TOOLS):
    from app.services.tool_runtime.tool_authority import load_tool_runtime_tools
    declaration = load_tool_runtime_tools(version.get('tool_runtime_tools_json')) or {}
    return names.intersection(declaration.get('enabled_tools') or [])


def source_correction(audit):
    """Only the failing local units get a single repair request, never siblings' evidence."""
    paragraphs = []
    for index, finding in enumerate(audit['findings'], 1):
        if ('answer_source_missing' in finding['gap_reasons']
                or any(r.get('reason') == 'child_quote_not_delivered'
                    for r in finding.get('rejected_citations', []))):
            paragraphs.append(dict(paragraph=index,
                start=re.sub(r'\s+', ' ', finding['reason']).strip()[:20]))
    if not paragraphs:
        return None
    locations = '；'.join(f"第{p['paragraph']}段（开头：{json.dumps(p['start'], ensure_ascii=False)}）" for p in paragraphs)
    return dict(paragraphs=paragraphs, prompt=(
        '[宿主出处纠正] '+locations+'没有可核对出处。'
        '请把支持该段的本次实际读到的原文放在该段后：依据：《文件名》第N页，下一行原文：“逐字原文”，'
        '或在该段末保留完整[[source:ref]]。找不到就把该段改成“未找到支持该结论的原文，需人工核实”。'
        '每段分别附出处，不用一段原文替代后面所有结论的出处。保留已有正确内容，重新输出完整答案。'
        '没有出处的开头引导语、结尾提醒，请删掉或并入有出处的段落，不要单独成段。'
        '这次只纠正一次，之后仍按原有规则核对。'))


class GeneralSkillTextDelivery(DocumentDelivery):
    def __init__(self, registry, budget, steps):
        super().__init__(registry, budget, steps)
        self.read_windows = []
        self._section_batches = {}
        self._sent_sections = set()

    def returned(self, name, payload, args=None):
        super().returned(name, payload, args)
        if name == 'read_skill_kb_section' and payload.get('ok') and payload.get('results'):
            from app.services.tool_runtime.general_skill_payload import project_section_result
            # Recognize both the host result and its lossless model projection.
            # A reduced/changed payload is not authority to join separate units.
            for body in (payload, project_section_result(payload)):
                self._section_batches[self.digest(body)] = deepcopy(payload['results'])

    def input_sent(self, messages):
        super().input_sent(messages)
        for message in messages:
            if message.get('role') != 'tool':
                continue
            try:
                payload = json.loads(message.get('content') or '')
            except (ValueError, TypeError):
                continue
            digest = self.digest(payload)
            if digest in self._sent_sections or digest not in self._section_batches:
                continue
            self._sent_sections.add(digest)
            sent = {s['source_ref']: s for s in actually_sent_sources(self.registry)}
            window, identity = [], None
            for hit in self._section_batches[digest]:
                source = sent.get(hit.get('source_ref')) if isinstance(hit, dict) else None
                current = (tuple(source.get(k) for k in
                    ('document_id', 'parse_run_id', 'projection_id', 'page_no')) if source else None)
                valid = (source and hit.get('doc_title') == source['document_name']
                    and hit.get('page_no') == source['page_no'] and hit.get('content') == source['excerpt'])
                if not valid or current != identity:
                    if window:
                        self.read_windows.append(window)
                    window, identity = [], current
                if valid:
                    window.append(deepcopy(source))
            if window:
                self.read_windows.append(window)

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
