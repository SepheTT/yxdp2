"""Printed approval-number prefixes shared by label lookups and the Excel index."""
import re
import unicodedata


APPROVAL_PREFIX = (
    r'国药准字|进口药品(?:小包装|大包装)?注册证(?:小包装)?号|进口注册证号|'
    r'医药产品注册证号|分装批准文号|分包装(?:药品)?批准文号'
)
_PRINTED_PREFIX = re.compile(rf'^[\[【《]?({APPROVAL_PREFIX})[\]】》]?:?')


def _parts(value):
    number = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).upper()
    prefix = _PRINTED_PREFIX.match(number)
    return (prefix[1], number[prefix.end():]) if prefix else ('', number)


def approval_number(value):
    return _parts(value)[1]


def approval_authority(value):
    prefix, _ = _parts(value)
    if prefix.startswith('进口'):
        return '进口药品注册证号'
    return prefix if prefix in ('国药准字', '医药产品注册证号') else ''


def approval_numbers_match(left, right):
    number = approval_number(left)
    if not number or number != approval_number(right):
        return False
    authorities = {approval_authority(left), approval_authority(right)} - {''}
    return len(authorities) <= 1
