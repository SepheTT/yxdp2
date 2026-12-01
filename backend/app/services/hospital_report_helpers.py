"""Presentation helpers for hospital reports only.

New report bodies come from hospital_summary_report; these helpers remain for the
read-time projection of stored item reports whose arrangement failed.
"""
from __future__ import annotations

from app.schemas.author_shape import AuthorShape, PENDING
from app.services.author_result_service import version_shape as platform_version_shape


def version_shape(version) -> AuthorShape | None:
    if isinstance(version, dict) and version.get('author_shape'):
        # Saved run snapshots can store the validated shape directly.
        shape = platform_version_shape(version)
        if shape is None:
            return AuthorShape.model_validate({'show': 'problems_only', **version['author_shape']})
        return shape
    return platform_version_shape(version)


def with_record_identity(text: str, identity: dict | None) -> str:
    """Keep the host's patient header independently of the formatter's prose."""
    label = identity.get('label') if isinstance(identity, dict) else None
    if isinstance(label, str) and label and label not in text:
        return label + '\n\n' + text
    return text


def failure_text(shape, reason: str = '') -> str:
    """The author's declared shape filled with an agent-execution error.

    A failed or empty arrangement never falls back to the host's generic report:
    every declared label stays in its declared order, so the reader sees the
    same format and knows the agent did not produce its content. A technical
    reason belongs in the run's reasons, not in the report body.
    """
    shape = AuthorShape.model_validate(shape) if isinstance(shape, dict) else shape
    if shape is None:
        return ''
    note = '智能体执行异常：本次未能按作者声明的输出格式生成内容。'
    if reason:
        note += '（' + reason + '）'
    lines = []
    if shape.conclusion:
        lines.append(f'**{shape.conclusion.label}**：{PENDING}')
    for field in shape.fields:
        lines.append(f'**{field.label}**：智能体执行异常，本项未生成。')
    for index, section in enumerate(shape.sections):
        lines.append(f'## {section.title}')
        lines.append(note if index == 0 else '智能体执行异常：本段内容未生成。')
        lines.append('')
    if not lines:
        lines.append(note)
    return '\n'.join(lines).strip()
