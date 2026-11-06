"""Literal search-object provenance, never proof of a patient's absent condition.

Only successful, complete, actually sent host searches grant this authority.
The small grammar recognizes noun lists, not arbitrary sentences containing 未见.
"""
from copy import deepcopy
import hashlib
import json
import re


class SearchMentionEvidence:
    def __init__(self, run_id):
        self.run_id = run_id
        self.pending = {}
        self.receipts = []

    @staticmethod
    def digest(payload):
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()

    def returned(self, name, payload, args=None):
        if (name != 'patient_record_search' or not self.run_id or payload.get('ok') is not True
                or payload.get('general_run_id') != self.run_id or payload.get('status') != 'complete'
                or payload.get('has_more') is not False or payload.get('unsearched_pages')
                or not all(payload.get(k) for k in ('encounter_id', 'version_id', 'parse_run_id'))):
            return
        words = (args or {}).get('keywords')
        if not isinstance(words, list) or not words or any(not isinstance(w, str) or not w.strip() for w in words):
            return
        digest = self.digest(payload)
        self.pending[digest] = dict(tool=name, payload_hash=digest,
            **{k:payload[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
            keywords=list(dict.fromkeys(w.strip() for w in words)),
            search_scope=deepcopy(payload.get('search_scope', {})),
            zero_hits=payload.get('total') == 0 and not payload.get('items'))

    def sent(self, payload):
        receipt = self.pending.pop(self.digest(payload), None)
        if receipt and receipt not in self.receipts:
            self.receipts.append(receipt)
            return deepcopy(receipt)


def search_object_evidence(text, mention, receipts):
    """Return the host receipt only for this occurrence's explicit search object.

    An exact query spelling is required, not a drug alias/class expansion.
    Bare absence requires zero hits; a search-list narration merely says which
    names were searched. Neither path authorizes another affirmative occurrence.
    """
    words = sorted({w for r in receipts for w in r['keywords']}, key=len, reverse=True)
    if not words:
        return None
    from app.services.check_items_contract import LABELS
    marker = '(?:' + '|'.join(re.escape('【' + label + '】') for label in LABELS.values()) + ')'
    term = '(?:' + '|'.join(re.escape(w) for w in words) + ')'
    noun_list = term + r'(?:\s*(?:[、/／,，]|和|及|或)\s*' + term + ')*'
    patterns = (
        (False, r'(?:检索|搜索|查找|查询|排查|查)(?:了|过)?\s*(?P<objects>' + noun_list + r')'
         r'(?:等)?(?:关键词|关键字)?\s*(?:[，,：:]\s*(?:病历|记录|材料)?(?:中|内)?\s*)?'
         r'(?:仅命中|未见|未发现|未检索到|未查到|没有找到|没有(?=[。；;，,！!?？\n]|$))'),
        (True, r'(?:未见|未使用|未服用|未发现|未检索到|未查到|没有发现|没有找到|没有使用|没有服用|没有)\s*'
         r'(?P<objects>' + noun_list + r')'
         r'(?:的(?:用药目的|使用目的|原因)(?:或[^。；;，,\n]*?原因)?|用药|使用|服用)?'
         r'(?:记录|记载|医嘱)?\s*(?=[。；;，,！!?？\n]|$)'),
    )
    scope_names = {'病历', '记录', '材料', '病程', '医嘱', '用药清单', '摘要', '患者'}
    scope_names.update(t for r in receipts for t in r['search_scope'].get('document_types', []))
    scope = '(?:' + '|'.join(re.escape(t) for t in sorted(scope_names, key=len, reverse=True)) + ')'
    prefix_pattern = (r'\s*(?:' + marker + r')?\s*(?:且|在|本次|已查|已提供的)?\s*(?:' + scope
                      + r'(?:\s*(?:[、/／]|及|和)\s*' + scope + r')*(?:中|内)?)?(?:均|都|也|仍)?\s*')
    for zero_only, pattern in patterns:
        for match in re.finditer(pattern, text):
            # Accept only a neutral scope prefix. Arbitrary earlier prose can
            # bind this noun to a positive assertion, double negation or question.
            prefix = re.split(r'[。；;，,\n]', text[:match.start()])[-1]
            if not re.fullmatch(prefix_pattern, prefix):
                continue
            start, end = match.span('objects')
            if not start <= mention['start'] < mention['end'] <= end:
                continue
            literal = text[mention['start']:mention['end']]
            # The mention must be a whole queried noun, not a substring of a
            # queried positive assertion such as "患者服用阿司匹林".
            if literal not in words:
                continue
            # A scoped lookup can describe what was not retrieved there; it
            # cannot license a bare record-wide absence/unused assertion.
            lookup = match[0].startswith(('未检索到', '未查到'))
            return next((deepcopy(r) for r in receipts if literal in r['keywords']
                         and (not zero_only or r['zero_hits'])
                         and (not zero_only or lookup or r['search_scope'].get('kind') == 'whole_record')), None)
    return None
