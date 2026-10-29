"""Grounded global missing-data defaults and bounded author confirmations."""
from copy import deepcopy
import re

GLOBAL_MISSING_ID = 'missing_global_policy'
LOWEST = '按最低档计分并标证据不足'
MANUAL = '待人工判断'


def author_missing_policy(author_text):
    # Only an explicit instruction in the author's words authorizes a default.
    for sentence in re.split(r'[。；;\n]', author_text):
        if re.search(r'[？?]|是否|要不要|能否|未规定|未说明|待确认|或者', sentence):
            continue
        if (re.search(r'(无|没有|缺少|缺失|不足|找不到|未找到|未提供).*(证据|资料|依据)', sentence)
                and re.search(r'按最低(档|分).*(赋分|计分|评分|处理)', sentence)
                and not re.search(r'(不|勿|不能|不得|不应|禁止).{0,4}按最低', sentence)):
            return dict(action='minimum', basis=dict(author_text=sentence.strip()))
        if (re.search(r'(资料|数据|证据|依据).*(不足|缺失|找不到|不全|未找到)|看不清|找不到|前后矛盾|相互矛盾', sentence)
                and re.search(r'(待人工|转人工|人工核对|交人工判断)', sentence)
                and not re.search(r'(不(?!足)|勿|不能|不得|不应|禁止).{0,3}(待人工|转人工|人工核对|交人工判断)', sentence)):
            return dict(action='manual', basis=dict(author_text=sentence.strip()))
    return None


def score_minimum(node, decision):
    if node.get('source', 'material') != 'material':
        return None
    if node['type'] == 'choice':
        options = node['options']
        # Numeric scores must actually participate in a select score or a sum.
        if not options or any(type(o.get('value')) not in (int, float) for o in options):
            return None
        if not any(node['id'] in {ref.split('.')[0] for ref in _refs(c)} for c in decision['calculations']):
            return None
        return min(options, key=lambda o: o['value'])['id']
    if node['type'] == 'number' and node.get('domain', {}).get('min') is not None:
        # A raw measurement/cost used in conditions is not a directly entered score.
        if any(c['op'] == 'sum' and any(t.get('ref') == node['id'] for t in c['terms'])
               for c in decision['calculations']):
            return node['domain']['min']
    return None


def _refs(value):
    from app.services.decision_rules.common import references
    return references(value)


def apply_missing_policy(decision, policy, *, overwrite=False):
    """Mutate the proposal only; explicit single-item exceptions win by default."""
    if not policy:
        return
    for node in decision['inputs']:
        minimum = score_minimum(node, decision)
        if minimum is None or (not overwrite and node.get('missing', {}).get('basis')):
            continue
        node['missing'] = (dict(action='use_value', value=minimum,
            statuses=['absent', 'incomplete'], basis=deepcopy(policy['basis']))
            if policy['action'] == 'minimum' else dict(action='unknown'))


def deduplicate_questions(questions):
    """Merge only declared common topics or equivalent questions with same choices.

    Every affected node remains addressable and is changed together on answer.
    No similarity truncation: unrelated decisions stay pending and fold in the UI.
    """
    result, seen = [], {}
    def norm(text):
        return re.sub(r'[\W_]+', '', text).lower()
    for raw in questions:
        q = deepcopy(raw)
        key = (q.get('topic') or norm(q['question']), tuple(norm(o) for o in q['options']),
               q.get('status', 'open'), q.get('answer'))
        if key in seen:
            prior = seen[key]
            prior['related_rule_ids'] = list(dict.fromkeys([*prior.get('related_rule_ids', []),
                q.get('rule_id'), *q.get('related_rule_ids', [])]))
            prior['related_rule_ids'] = [x for x in prior['related_rule_ids'] if x and x != prior.get('rule_id')]
        else:
            seen[key] = q
            result.append(q)
    return result
