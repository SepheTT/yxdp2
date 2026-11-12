"""Host-resolved transport fixture, including identity and exact-route proof."""
from types import SimpleNamespace


def exact_target(*, model_name, resolved=None, exact_route=True, **values):
    if not hasattr(resolved, 'model_name'):
        resolved = SimpleNamespace(model_name=model_name, config_version=1, provider_id='fixture')
    return SimpleNamespace(model_name=model_name, resolved=resolved, exact_route=exact_route,
                           api_base=values.pop('api_base', 'http://fixture/v1'),
                           task_name=values.pop('task_name', 'default_agent_turn_v1'), **values)
