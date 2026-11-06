"""The material composer discovers capabilities; execution needs a later launch."""

DISCOVERY_TOOLS = frozenset({'list_skills', 'request_skill_selection'})
NO_MATCH = 'capability_discovery_no_match'
NO_MATCH_TEXT = '当前没有能处理这份材料的可用技能（或你还没有可用技能）。可从“技能”菜单选择，或联系管理员安装。'


def discovery_only(context) -> bool:
    # Ordinary factual questions also carry prepare: only the explicit material
    # intent closes native execution. Neither field conveys material access.
    return bool(context and context.get('composer_skill_mode') == 'prepare'
                and context.get('composer_intent') == 'material_task')
