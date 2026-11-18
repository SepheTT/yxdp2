"""List-only categories. Saved author conclusions remain untouched."""

CATEGORIES = {
    'category:issue': '有问题', 'category:manual': '需人工', 'category:clear': '未见问题',
    'category:incomplete': '未完成', 'category:batch': '批量', 'category:other': '其他结论',
}
_VALUES = {
    '有问题': ('有问题', '发现问题', '不合理', '不适宜处方', '超常处方', '不符合', 'issue'),
    '需人工': ('需人工', '需人工核对', '待人工判断', '待人工核对', '需复核', 'manual_required', 'review_needed', 'insufficient_info'),
    '未见问题': ('未见问题', '未发现问题', '合理', '全部符合', 'no_concern', 'ok'),
    '未完成': ('未完成', '部分未完成', '没查成', '未检查', 'not_checked', 'blocked'),
    '批量': ('批量', '批量结果'),
}


def category_sql(expression):
    """Trusted SQL expression only; the same CASE drives options and pre-page filters."""
    clauses = [f"WHEN '{value}' THEN '{label}'" for label, values in _VALUES.items() for value in values]
    return f'CASE ({expression}) ' + ' '.join(clauses) + (
        f" ELSE CASE WHEN regexp_like(({expression}), '^发现问题，另有[0-9]+项未完成$') THEN '有问题' ELSE '其他结论' END END")
