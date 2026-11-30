"""The ordered step chain as declared: node ids, step roles, graph and step identity.

Version 1 is a private reader followed by a private writer. Version 2 lists
2..4 private steps. One main file enters the first step and each writer receives only the
text its predecessor's checked readback hands on.
"""
from app.services import skill_reference_scope_service as references

MAX_CHAIN_STEPS = 4
FILE_FIELD = 'material_file'
HANDOFF_FIELD = 'previous'
V1_OUTPUT = 'second_step'
V2_OUTPUT = 'final_step'
PROFILE_V1 = 'step_chain/v1'
PROFILE_V2 = 'step_chain/v2'
# How a step's own result is read back and handed on.
READER = 'reader'          # private single-file reader report
WRITER = 'writer'          # private writer paragraphs, each verbatim against the previous step
NUMERALS = '一二三四'


def node(index):
    return f'step_{index + 1}'


def title(index):
    return f'第{NUMERALS[index]}步'


def is_v2(requirements):
    return (requirements or {}).get('version') == 2


def steps(requirements):
    """Every declared step with its node id, role and input key, for either version."""
    raw = (requirements or {}).get('steps') or []
    if not is_v2(requirements):
        first, second = raw
        return [dict(node=node(0), text=first['text'], source='private', role=READER,
                     columns=first.get('columns'), input_key=FILE_FIELD),
                dict(node=node(1), text=second['text'], source='private', role=WRITER, input_key=HANDOFF_FIELD)]
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_CHAIN_STEPS:
        raise ValueError('workspace_workflow_invalid')
    for index, step in enumerate(raw):
        role, input_key = (READER, FILE_FIELD) if index == 0 else (WRITER, HANDOFF_FIELD)
        keys = {'text', 'source', 'role', 'input_key'} | ({'columns'} if index == 0 else set())
        if (not isinstance(step, dict) or set(step) != keys
                or (step['source'], step['role'], step['input_key']) != ('private', role, input_key)):
            raise ValueError('workspace_workflow_invalid')
    return [dict(step, node=node(index)) for index, step in enumerate(raw)]


def output_key(requirements):
    return V2_OUTPUT if is_v2(requirements) else V1_OUTPUT


def profile(requirements):
    return PROFILE_V2 if is_v2(requirements) else PROFILE_V1


def definition(entries, requirements):
    """The exact composition for these exact step Versions; nothing else uses chain reuse."""
    def ref(node_id, key):
        return dict(scope='node', node_id=node_id, output_key=key, path=[])

    def make(node_id, kind, config):
        return dict(id=node_id, type=kind, node_version=1, config=config, error_policy=dict(mode='stop', max_attempts=1))

    declared = steps(requirements)
    nodes = [make('start', 'start_input', dict(fields=[dict(key='material', label='主资料', type='file', required=True)]))]
    for index, (step, entry) in enumerate(zip(declared, entries, strict=True)):
        source = ref('start', 'material') if index == 0 else ref(declared[index - 1]['node'], 'text')
        nodes.append(make(step['node'], 'skill', dict(skill_id=entry['skill_id'], skill_version_id=entry['version_id'],
                                                       input_mapping={step['input_key']: source})))
    last = declared[-1]['node']
    if is_v2(requirements):
        output = dict(key=V2_OUTPUT, label='最后一步交付', value_ref=ref(last, 'text'), primary=True, nullable=True)
    else:
        output = dict(key=V1_OUTPUT, label='第二步交付', value_ref=ref(last, 'text'), primary=True, nullable=False)
    nodes.append(make('output', 'output', dict(fields=[output])))
    order = ['start', *[step['node'] for step in declared], 'output']
    return dict(format='general_workflow_v2', schema_version=1, nodes=nodes,
        edges=[dict(id=a + '_' + b, source=a, target=b, source_port='default', target_port='control')
               for a, b in zip(order, order[1:])])


def entries(graph, requirements):
    configs = {item['id']: item['config'] for item in graph['nodes']}
    return [dict(skill_id=configs[step['node']]['skill_id'], version_id=configs[step['node']]['skill_version_id'])
            for step in steps(requirements)]


def matches(graph, requirements):
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    try:
        expected = definition(entries(graph, requirements), requirements)
        return compute_execution_definition_hash(graph) == compute_execution_definition_hash(expected)
    except (KeyError, TypeError, IndexError, AttributeError, ValueError):
        return False


def step_hash(graph, requirements, node_id):
    """A step's identity includes every earlier step's: a change upstream invalidates it."""
    start = next(item for item in graph['nodes'] if item['id'] == 'start')
    chained = [start['config']]
    for step in steps(requirements):
        current = next(item for item in graph['nodes'] if item['id'] == step['node'])
        chained.append([current['config'], graph['frozen_dependencies']['skills'][step['node']],
                        {key: step.get(key) for key in ('text', 'role', 'columns')}])
        if step['node'] == node_id:
            if not is_v2(requirements) and node_id == node(0):
                # Version 1 keeps its original first-step identity so saved reuse receipts still match.
                return references.digest([start['config'], current['config'],
                                          graph['frozen_dependencies']['skills'][node_id]])
            return references.digest(chained)
    raise KeyError(node_id)


def first_changed(before, after):
    """Index of the first changed requirement; later steps all rerun."""
    old, new = steps(before), steps(after)
    for index, step in enumerate(new):
        if index >= len(old) or {k: v for k, v in old[index].items()} != step:
            return index
    return len(new) if len(old) == len(new) else min(len(old), len(new))
