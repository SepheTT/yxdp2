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

PROMPT = ('你是复核员，只核对一致性，不重新做检查。下面是技能规则原文，以及已保存的各项结论、理由和所引原文。'
          '找出结论与技能规则写明的口径或所引原文相矛盾的项——例如理由引用了某条规则，结论却与该规则相反；'
          '或结论依据了所引原文中没有的推测。规则未覆盖的情形、或只是理由写得简略，都不算矛盾。'
          '只列矛盾项，没有就输出空列表。只输出 JSON：{"contradictions":[{"key":"",'
          '"rule_quote":"逐字摘录被违反的那句规则或原文","expected_conclusion":"","why":"一句话说明"}]}')
# One call sees a bounded slice, so thousands of conclusions cost proportionally, not one huge prompt.
CHUNK_CHARS = 24000


def _plain(text):
    return re.sub(r'\s+', '', str(text or ''))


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
        cost = len(json.dumps(item, ensure_ascii=False))
        if chunk and size + cost > CHUNK_CHARS:
            yield chunk
            chunk, size = [], 0
        chunk.append(item)
        size += cost
    if chunk:
        yield chunk


def review(call, *, rules, conclusions, codes=()):
    """conclusions: [{key, label, conclusion, reason, quotes}] -> {key: finding} for contradictions only.

    A finding is kept only when its quote is verbatim in the skill rules or in the
    item's own cited originals, so the reviewer cannot invent a standard.
    """
    if not str(rules or '').strip() or not conclusions:
        return {}
    by_key = {c['key']: c for c in conclusions}
    findings = {}
    for chunk in _chunks(conclusions):
        messages = [dict(role='system', content=PROMPT), dict(role='user', content=json.dumps(
            dict(skill_rules=rules, saved_items=chunk), ensure_ascii=False))]
        for item in _json((call(messages) or {}).get('content')).get('contradictions') or []:
            if not isinstance(item, dict) or item.get('key') not in by_key:
                continue
            quote = _plain(item.get('rule_quote'))
            sources = [_plain(rules), *(_plain(q) for q in by_key[item['key']].get('quotes') or [])]
            if len(quote) < 6 or not any(quote in source for source in sources):  # a clause, not a fragment
                continue
            expected = item.get('expected_conclusion')
            findings[item['key']] = dict(rule_quote=str(item['rule_quote'])[:500], why=str(item.get('why') or '')[:500],
                                         expected_conclusion=expected if expected in codes else None)
    return findings


def checked(call, *, rules, conclusions, codes=()):
    """review() plus its trace step; a failing reviewer is skipped and never blocks the run."""
    try:
        findings = review(call, rules=rules, conclusions=conclusions, codes=codes)
    except Exception as exc:  # noqa: BLE001 - an extra guard, not a gate
        return {}, dict(tool='consistency_review', status='skipped', error_type=type(exc).__name__)
    return findings, dict(tool='consistency_review', status='done', checked=len(conclusions), contradictions=len(findings))


def reason(finding):
    return '复核发现与规则或原文矛盾：' + finding['rule_quote']


def _digest(conclusion):
    body = {k: v for k, v in conclusion.items() if k != 'key'}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class ReportReview:
    """Whole-report outputs: challenge contradicting entries once.

    `conclusions(report)` and `flag(report, entries)` adapt one report format. The
    model's resubmission is its re-judgement; an entry resubmitted unchanged after
    the challenge stays needs-manual instead of silently passing.
    """

    def __init__(self, call, rules, *, conclusions, flag):
        self.call, self.rules, self.conclusions, self.flag = call, rules, conclusions, flag
        self.flagged, self.step = {}, None

    def challenge(self, report):
        """Findings to send back once, or None."""
        if self.step is not None:
            return None
        conclusions = self.conclusions(report)
        findings, self.step = checked(self.call, rules=self.rules, conclusions=conclusions)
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
