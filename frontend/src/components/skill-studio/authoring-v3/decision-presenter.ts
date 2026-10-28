import type {DecisionCondition, DecisionNode, DecisionOperand, DecisionRules} from '@/lib/api';

export function ruleNodes(rules: DecisionRules): DecisionNode[] {
  return [...rules.inputs,...rules.calculations,...rules.checks,...rules.manual,
    {id:'conclusion',...rules.conclusion}];
}
export function findRule(rules: DecisionRules, id: string): DecisionNode | undefined {
  for(const node of ruleNodes(rules)) {
    if(node.id===id)return node;
    const child=[...(node.rows || [])].find(n=>n.id===id) || node.items?.find(n=>`${node.id}.${n.id}`===id);
    if(child)return child;
  }
  const [parent,field]=id.split('.');
  if(field==='value'){const input=rules.inputs.find(n=>n.id===parent && n.type==='choice');if(input)return {id,label:`${input.label}得分`,type:'number'};}
  const check=rules.checks.find(n=>n.id===parent);
  const suffix=({hit:'是否发生',hit_count:'发生次数',unknown_count:'尚未核清的次数'} as Record<string,string>)[field];
  if(check && suffix)return {id,label:`${check.label}的${suffix}`};
}
export function replaceRule(rules: DecisionRules, id: string, value: DecisionNode): DecisionRules {
  const copy=structuredClone(rules);
  if(id==='conclusion') { const {id:_,...content}=value;copy.conclusion=content as DecisionRules['conclusion'];return copy; }
  for(const key of ['inputs','calculations','checks','manual'] as const) {
    copy[key]=copy[key].map(node=>node.id===id?value:{...node,
      ...(node.rows?{rows:node.rows.map(n=>n.id===id?value:n)}:{}),...(node.items?{items:node.items.map(n=>n.id===id?value:n)}:{})});
  }
  copy.conclusion.rows=copy.conclusion.rows.map(n=>n.id===id?value:n);
  return copy;
}
export function operandText(value: DecisionOperand, rules: DecisionRules, related?: string): string {
  if('ref' in value) return findRule(rules,value.ref)?.label || '已核对的内容';
  if(typeof value.literal==='boolean')return value.literal?'是':'否';
  const option=related?findRule(rules,related)?.options?.find(o=>o.id===value.literal):undefined;
  return option?.label || String(value.literal);
}
export function conditionText(condition: DecisionCondition | undefined, rules: DecisionRules): string {
  if(!condition)return '';
  if('all' in condition)return condition.all.map(c=>conditionText(c,rules)).join('，并且');
  if('any' in condition)return condition.any.map(c=>conditionText(c,rules)).join('，或者');
  if('not' in condition)return `不符合以下情况：${conditionText(condition.not,rules)}`;
  if('state_is' in condition)return `${findRule(rules,condition.state_is)?.label || '这项资料'}：${{value:'已有资料',absent:'确认没有',incomplete:'资料不足',unreadable:'看不清',conflict:'原文互相矛盾'}[condition.status]}`;
  return `${operandText(condition.left,rules,'ref' in condition.right?condition.right.ref:undefined)}${{eq:'为',ne:'不是',lt:'不足',lte:'不超过',gt:'超过',gte:'达到或超过',in:'属于'}[condition.op]}${operandText(condition.right,rules,'ref' in condition.left?condition.left.ref:undefined)}`;
}
export function ruleSummary(node: DecisionNode, rules: DecisionRules): string {
  if(node.when)return conditionText(node.when,rules)+(node.value!==undefined?`，得 ${node.value} 分`:node.result?`，${rules.conclusion.options.find(o=>o.id===node.result)?.label || ''}`:'');
  if(node.instruction)return node.instruction;
  if(node.rows)return node.rows.slice(0,4).map(n=>n.label).join(' · ')+(node.rows.length>4?`等 ${node.rows.length} 种情况`:'');
  if(node.op==='sum')return `${node.label}${node.max!==undefined?`，最高 ${node.max} 分`:''}${node.min!==undefined?`，最低 ${node.min} 分`:''}`;
  if(node.op==='elapsed')return `${node.from?operandText(node.from,rules):''}到${node.to?operandText(node.to,rules):''}，按${{minutes:'分钟',hours:'小时',days:'天'}[node.unit as 'hours'] || '实际时间'}计算`;
  if(node.op==='count')return '按已核对的资料统计次数';
  return node.reason || node.label;
}
