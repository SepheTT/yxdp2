"""Independent consistency review of saved conclusions against the skill's own rules.

A long tool loop can cite a rule and then conclude against it. A short, fresh call
that sees only the skill rules, the cited originals and the saved conclusions flags
such contradictions. It never decides anything itself: a flagged conclusion goes
back to the checking loop for one correction, otherwise it stays needs-manual.
Nothing here knows any business domain.
"""
import hashlib
import json
import re
import unicodedata

PROMPT = ('你是复核员，只核对一致性，不重新做检查。下面是技能规则原文、可选结论，以及已保存的各项结论、理由和所引原文。'
          '对每一项：先在技能规则里找出直接决定这一项结论的那一句（理由里引用或适用的规则优先；规则没写到这种情形就留空），逐字摘录；'
          '再写出按这句规则、结合理由里已查明的事实，这一项应得的结论（从可选结论中选）。'
          '规则写有例外时，只有理由指出了对象原文或所引原文中符合例外的具体内容，才算适用例外；泛泛的"可能""无法排除"不算。'
          '只用规则和理由里已查明的事实，不重新检查，不补充推测。'
          '按 answer_template 逐项填写：每个 key 都必须保留并填 rule_conclusion，相同的项也不能省略；'
          '与已保存结论不同的项再补 deciding_rule 和 why（一句话）。只输出 JSON：{"items":[...]}')
INCOMPLETE_WARNING = 'consistency_review_incomplete'
# One call sees a bounded slice, so thousands of conclusions cost proportionally, not one huge prompt.
CHUNK_CHARS, CHUNK_ITEMS = 16000, 12  # only differing answers quote rules; bounded within 3000 output tokens


def _plain(text):
    """Compare quotes by their words: whitespace, Markdown emphasis and quote marks do not count."""
    return re.sub(r"""[\s*_`#>"'“”‘’「」]+""", '', unicodedata.normalize('NFKC', str(text or '')))


# A reviewer may name where a rule sits ("本院口径第6条："); the sentence after it must be verbatim.
_LOCATOR = re.compile(r'^[^:。；;]{1,20}:')


def _quote_forms(text):
    plain = _plain(text)
    return {plain, _LOCATOR.sub('', plain, count=1)}


# A reviewer may join two rule sentences or elide with "……"; every piece must still be verbatim.
_PIECES = re.compile(r'[。;…]+|\.{3,}')


def _verbatim(text, sources):
    for form in _quote_forms(text):
        pieces = [p for p in _PIECES.split(form) if p]
        if (pieces and max(map(len, pieces)) >= 6  # a clause, not a fragment
                and all(any(p in source for source in sources) for p in pieces)):
            return True
    return False


def _json(text):
    text = re.sub(r'^```(?:json)?|```$', '', str(text or '').strip(), flags=re.M).strip()
    start, end = text.find('{'), text.rfind('}')
    try:
        return json.loads(text[start:end + 1]) if start >= 0 and end > start else {}
    except ValueError:
        return {}


def _chunks(conclusions):
    chunk, size = [], 0
    for item in conclusions:
        cost = len(json.dumps({k:v for k,v in item.items() if k != 'limit_hits'}, ensure_ascii=False))
        if chunk and (size + cost > CHUNK_CHARS or len(chunk) >= CHUNK_ITEMS):
            yield chunk
            chunk, size = [], 0
        chunk.append(item)
        size += cost
    if chunk:
        yield chunk


def review(call, *, rules, conclusions, allowed, unreviewed=None):
    """conclusions: [{key, label, conclusion, reason, quotes}] -> {key: finding} for contradictions only.

    The reviewer derives every conclusion and quotes the deciding rule for
    differences; the host compares. Missing answers are appended to `unreviewed` when supplied. A contradiction counts only when that sentence is
    verbatim in the skill rules or the item's cited originals, so the reviewer cannot
    invent a standard, and its conclusion is one of `allowed` and differs.
    """
    if not str(rules or '').strip() or not conclusions:
        return {}
    by_key, plain_rules = {c['key']: c for c in conclusions}, _plain(rules)
    findings = {}
    for chunk in _chunks(conclusions):
        messages = [dict(role='system', content=PROMPT), dict(role='user', content=json.dumps(
            # Only listing the differing items made the model omit agreeing ones, often all of them.
            dict(skill_rules=rules, allowed_conclusions=list(allowed),
                 saved_items=[{k:v for k,v in c.items() if k != 'limit_hits'} for c in chunk],
                 answer_template=dict(items=[dict(key=c['key'], rule_conclusion='') for c in chunk])), ensure_ascii=False))]
        answered = set()
        response = _json((call(messages) or {}).get('content'))
        items = response.get('items') if isinstance(response, dict) else None
        chunk_keys = {c['key'] for c in chunk}
        for item in items if isinstance(items, list) else []:
            if (not isinstance(item, dict) or not isinstance(item.get('key'), str)
                    or item['key'] not in chunk_keys or not isinstance(item.get('rule_conclusion'), str)):
                continue
            answered.add(item['key'])
            entry, expected = by_key[item['key']], item.get('rule_conclusion')
            sources = [plain_rules, *(_plain(q) for q in entry.get('quotes') or [])]
            if (expected not in allowed or expected == entry['conclusion']
                    or not _verbatim(item.get('deciding_rule'), sources)):
                continue
            findings[item['key']] = dict(rule_quote=str(item['deciding_rule'])[:500], why=str(item.get('why') or '')[:500],
                                         expected_conclusion=expected)
        if unreviewed is not None:
            unreviewed.extend(c['key'] for c in chunk if c['key'] not in answered)
    return findings


def checked(call, *, rules, conclusions, allowed, warnings=None):
    """review() plus its trace step; a failing reviewer is visible but never blocks the run."""
    unreviewed = []
    try:
        findings = review(call, rules=rules, conclusions=conclusions, allowed=allowed, unreviewed=unreviewed)
        step = dict(tool='consistency_review', status='partial' if unreviewed else 'done',
                    checked=len(conclusions) - len(unreviewed), contradictions=len(findings))
        if unreviewed:
            step['unreviewed'] = len(unreviewed)
    except Exception as exc:  # noqa: BLE001 - an extra guard, not a gate
        findings, step = {}, dict(tool='consistency_review', status='skipped', error_type=type(exc).__name__)
    if step['status'] in ('partial', 'skipped') and warnings is not None and INCOMPLETE_WARNING not in warnings:
        warnings.append(INCOMPLETE_WARNING)
    entries = [entry for item in conclusions for entry in item.get('limit_hits') or []]
    if entries:
        step.update(limit_hits=entries, scope='sampled_cited_quotes')
    return findings, step


def reason(finding):
    return '复核发现与规则或原文矛盾：' + finding['rule_quote']


def _digest(conclusion):
    body = {k: v for k, v in conclusion.items() if k not in ('key', 'limit_hits')}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class ReportReview:
    """Whole-report outputs: challenge contradicting entries once.

    `conclusions(report)`, `flag(report, entries)` and `allowed` adapt one report format. The
    model's resubmission is its re-judgement; an entry resubmitted unchanged after
    the challenge stays needs-manual instead of silently passing.
    """

    def __init__(self, call, rules, *, conclusions, flag, allowed, warnings=None):
        self.call, self.rules, self.conclusions, self.flag, self.allowed = call, rules, conclusions, flag, allowed
        self.flagged, self.step = {}, None
        self.warnings = warnings if warnings is not None else []

    def challenge(self, report):
        """Findings to send back once, or None."""
        if self.step is not None:
            return None
        conclusions = self.conclusions(report)
        findings, self.step = checked(self.call, rules=self.rules, conclusions=conclusions, allowed=self.allowed,
                                      warnings=self.warnings)
        by_key = {c['key']: c for c in conclusions}
        self.flagged = {_digest(by_key[k]): f for k, f in findings.items()}
        return [dict(key=k, label=by_key[k].get('label'), **f) for k, f in findings.items()] or None

    def settle(self, report):
        """Mark entries left unchanged after the challenge; returns how many.

        A report that never reached a challenge (e.g. closed by the budget) is
        reviewed here, and every contradiction stays needs-manual.
        """
        if self.step is None:
            self.challenge(report)
        if not self.flagged:
            return 0
        kept = {c['key']: self.flagged[_digest(c)] for c in self.conclusions(report) if _digest(c) in self.flagged}
        if kept:
            self.flag(report, kept)
        self.step['kept_after_challenge'] = len(kept)
        return len(kept)
