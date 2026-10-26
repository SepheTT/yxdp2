"""Old declarations used only to exercise shared validation rejection paths."""
def table_check_declaration(checks):
    from app.services.check_items_contract import validate_declaration, SCHEMA
    from app.services.per_check_packet_contract import CHECK_FIELDS
    if not isinstance(checks,list) or not checks:
        raise ValueError('请先核对并确认逐项检查清单')
    normalized=[]
    for check in checks:
        if not isinstance(check,dict) or set(check)-{'check_id','label','instruction','source_quote',
                'assessed_basis_roles','scope_basis_roles','no_concern_basis_roles', *CHECK_FIELDS}:
            raise ValueError('check_items_check_invalid')
        normalized.append(dict(check,assessed_basis_roles=['object_original','reference_original'],
            scope_basis_roles=['object_original'],no_concern_basis_roles=check.get('no_concern_basis_roles',['object_original'])))
    return validate_declaration(dict(kind='table_review_report',description='逐项审核结论和原文依据',
        schema_version=SCHEMA,object_collection='table_objects',checks=normalized,export_formats=['xlsx']))



from pydantic import model_serializer, Field
from typing import Literal
from app.services.per_check_packet_contract import PacketCheckFields, CHECK_FIELDS

class CheckDeclaration(PacketCheckFields):
    model_config = {'extra':'forbid', 'strict': False}
    check_id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_.-]{0,99}$')
    label: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    source_quote: str | None = None
    assessed_basis_roles: list[Literal['object_original','reference_original']]
    scope_basis_roles: list[Literal['object_original','reference_original']]
    no_concern_basis_roles: list[Literal['object_original','reference_original']] | None = None

    @model_serializer(mode='wrap')
    def serialize(self,handler):
        value=handler(self)
        for key in ('source_quote','no_concern_basis_roles', *CHECK_FIELDS):
            if value.get(key) is None: value.pop(key,None)
        return value
