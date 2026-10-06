import type { WorkflowV2CapabilityEntry } from '@/lib/api';
import type { WorkflowV2Node, WorkflowV2ValueRef } from './workflow-v2-definition';

export const defaultTableResultFormat = {
  conclusion_label: '总体结论',
  verdict_map: { 合理: '合理', 不合理: '不合理', 需人工: '需人工' },
};

export function tableReviewerInput(capability: WorkflowV2CapabilityEntry): string | null {
  if (!capability.callable) return null;
  if (capability.input_fields.length === 0) return 'input';
  const required = capability.input_fields.filter(f => f.required);
  const field = required.length === 1 ? required[0] : required.length === 0 ? capability.input_fields[0] : null;
  return field && (!field.type || field.type === 'text') ? field.key : null;
}

export function tableReviewer(loop: WorkflowV2Node): string {
  const body = loop.config.body as { nodes?: WorkflowV2Node[] } | undefined;
  return String(body?.nodes?.find(n => n.id === 'judge' && n.type === 'skill')?.config.skill_id || '');
}

export function callTableReviewer(loop: WorkflowV2Node, capability: WorkflowV2CapabilityEntry): WorkflowV2Node {
  const input = tableReviewerInput(capability);
  if (!input) throw new Error('请选择接受一份文字输入的已发布能力');
  const old = loop.config.body as { nodes: WorkflowV2Node[] };
  const judge = old.nodes.find(n => n.id === 'judge');
  const render = old.nodes.find(n => n.id === 'render');
  const result = old.nodes.find(n => n.id === 'result');
  const ref = (node_id: string, output_key: string): WorkflowV2ValueRef => ({scope:'node',node_id,output_key,path:[]});
  const node = (id: string, type: WorkflowV2Node['type'], config: Record<string, unknown>): WorkflowV2Node => ({
    id,type,node_version:1,label:'',position:{x:0,y:0},config,error_policy:{mode:'stop',max_attempts:1},
  });
  const nodes = [
    node('render','template_transform', {
      template: render?.config.template || judge?.config.prompt_template || '审核对象：{{object}}',
      inputs: {object:{scope:'iteration',output_key:'item',path:['material']}},
    }),
    node('judge','skill', {skill_id:capability.skill_id,
      ...(capability.version_id ? {skill_version_id:capability.version_id} : {}),
      input_mapping:{[input]:ref('render','text')}}),
    node('result','table_review_result', {mode:'user_table_review/v1',review_mode:'call_skill',
      prescription_ref:{scope:'iteration',output_key:'item',path:['object']},result_ref:ref('judge','text'),
      result_format: result?.config.result_format || structuredClone(defaultTableResultFormat)}),
  ];
  // The old prompt may include a fixed retrieval placeholder. The child owns
  // retrieval now; preserve the user's instructions and remove that wrapper.
  nodes[0].config.template = String(nodes[0].config.template).replace('\n本项工具返回资料：{{guidelines}}','');
  return {...loop,config:{...loop.config,max_concurrency:3,body:{nodes,
    edges:[{id:'render_judge',source:'render',target:'judge',source_port:'default',target_port:'control'},
           {id:'judge_result',source:'judge',target:'result',source_port:'default',target_port:'control'}],
    output_ref:ref('result','object')}}};
}
