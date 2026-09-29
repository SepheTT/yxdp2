# -*- coding: utf-8 -*-
"""Render human-readable recorded evidence; no runtime/model/database access."""
import collections,hashlib,json
from pathlib import Path
HERE=Path(__file__).parent
lines=['# P2 M2 fix1 诊断与离线验证','',
'**结论：全拒的直接原因是引用范围与局部摘录不一致，不是未读取原文，也不是空白规范化或普通事实的限定语误判。Q03 的 12 条草稿、Q06 的手术信息 1 条可在本轮原文中唯一逐字定位，修复后可进入语义核验；Q06 的“未记载血氧数据”仍拒绝。旧录制没有任何语义核验响应，最终答案不能据此宣称通过。**','',
'目标：恢复可证明的引用到精确范围；在 17 次、192k 输入、66k 输出、300 秒内优先处理相关内容。完成条件：原始录制精确重放复现全拒，先失败测试后修复，恢复 12+1 条且伪引用/旧轮次/错范围/丢限定语仍拒绝；分类筛选覆盖新的确定性候选；新模型输入与未验证范围明确列出。','',
'Now：出处定位、分类预筛、命中上下文、预算与离线证据。Later：Claude 在固定 qwen3.8-27b 上重跑 Q03/Q06 与专用测试库验证。Not needed：第三层事实整理、数据库/服务/全局模型政策改动。未提交、未切分支。','',
'## 1. 逐条拒绝证据','',
'先用原六步服务和冻结原提示词按 JSONL hash、每个工具参数、每个模型输入/schema/prompt fingerprint 精确重放，再仅替换 gate，停在第一条新的 verify 请求之前。基线源代码与提示词位于 baseline_service.py、baseline_prompts.json；重放命令见末尾。所有模型结果来自录制，没有模拟 supported verdict。','',
'比对主键是本轮 source_ref → read_original 返回登记，再校验 qa_run_id、returned_to、version_id、parse_run_id、encounter_id、returned、citation_eligible、content_hash，最后校验 excerpt == receipt[claim.start:claim.end]。不是拿 atom_id/occurrence_id 与 unit_id 错比。下面每条引用的完整原始 claim、返回登记、比较键对照和逐字片段均在对应 *-checkpoint.json 的 facts[].checks[]；没有截断登记正文。','']
usage=[]
for label,name in [('Q03','c438d641-3c29-4d11-8411-af0322953166'),('Q06','edeca293-271c-42f5-8ad3-03f044794aed')]:
    path=Path.home()/'.yxdp2/prp-qa-recordings'/f'{name}.jsonl';rows=[json.loads(x) for x in path.read_text().splitlines()]
    result=json.loads((HERE/f'{name}-checkpoint.json').read_text());ctx=rows[0]['context']
    lines += [f'### {label}：{name}','',f'录制 SHA256：`{hashlib.sha256(path.read_bytes()).hexdigest()}`。基线完全匹配 {result["baseline_replay"]["matched"]} 个工具/模型事件，未消费 0，事实 0。',
        f'共同绑定：qa_run_id=`{name}`，version_id=`{ctx["version_id"]}`，parse_run_id=`{ctx["parse_run_id"]}`，encounter_id=`{ctx["encounter_id"]}`，returned_to=`{ctx["user_id"]}`。下列所有 source_ref 都存在，returned/citation_eligible 均 true，绑定与正文 hash 均一致。','',
        '| 草稿 | source_ref | 原文物理位置 page / unit / representation | 声明范围 → 登记范围 | 旧逐字范围校验 | 修复定位 |','|---|---|---|---|---|---|']
    for i,entry in enumerate(result['facts'],1):
        for check in entry['checks']:
            c=check['claim'];s=check['returned_record'];fixed=check['resolved']
            target=f'[{fixed["start"]},{fixed["end"]})' if fixed else check['resolution']
            lines.append(f'| f{i} | `{c["source_ref"]}` | {s["page_no"]} / `{s["unit_id"]}` / {s["representation"]} | [{c.get("start")},{c.get("end")}) → [{s["start"]},{s["end"]}) | {check["old_valid_subset"]} | {target} |')
    lines += ['','逐条草稿及处理：','']
    for i,entry in enumerate(result['facts'],1):
        reason='整段边界配局部摘录；唯一逐字定位成功，可进入语义核验' if entry['after'] else '第一引文的 end=1074 既不等于登记 end=1091，也不等于摘录 end；禁止纠正任意错误显式范围。且表头与首次病程标题不足以支持整份病历“未记载”'
        lines.append(f'{i}. {entry["fact"]["text"]} **{reason}。**')
    lines+=['']
    final=next(r['result'] for r in rows if r['kind']=='final')
    for stage in ('expand','select','extract','compose','followup','verify'):
        calls=[c for c in final['budget']['calls'] if c['stage']==stage]
        usage.append([label,stage,len(calls),sum(c['input_reserved'] for c in calls),sum(c['output_reserved'] for c in calls),sum(c.get('meta',{}).get('prompt_tokens',0) for c in calls),sum(c.get('meta',{}).get('completion_tokens',0) for c in calls),round(sum(c['elapsed_seconds'] for c in calls),3)])
lines += ['限定语：旧流程在 valid_subset 就已拒绝，没有运行到 MARKERS；所以这两题不存在证据支持“限定语把所有普通事实错杀”的猜测。修复不做空白、全半角、数值或医学同义改写；仅允许缺省/整段包络范围内唯一的逐字子串定位。任意错误显式范围、重复子串无法定位、未返回/不可引用凭据、旧轮次/错误绑定、hash 篡改仍拒绝。限定语检查按精确位置覆盖的完整句/行检查，不允许从“未使用/考虑/拟行”中截出肯定结论。最终 citations 也写回服务端校准后的精确范围，原始声明保留在诊断审计中。','',
'Q03 两条葡萄糖记录引用同一段三行上下文，该三行段落在凭据中唯一，两个事实文本分别指定第一/第二行，因此不按文字相同合并；它们仍须语义核验确认逐行关系。若只引用重复的单行且没有正确偏移，则拒绝。','',
'## 2. 实际规模与预算','',
'录制中分类条数实际是 **645（645 个不同 occurrence_id）**，不是题面 642：basic_info 190、diagnosis 51、medication_order 85、lab_result 91、exam_report 11、vital_sign 27、procedure 30、billing 160。两题展开都返回全部八类，原流程按类别顺序耗完筛选额度，相关医嘱/生命体征尚未充分处理。','',
'| 题 | 阶段 | 实际请求数 | 预留输入上界 | 预留输出 | usage 输入 | usage 输出 | 请求耗时秒 |','|---|---|---:|---:|---:|---:|---:|---:|']
for row in usage:lines.append('| '+' | '.join(map(str,row))+' |')
lines += ['','Q03：9 次请求，输入预留 87,736、输出预留 34,000；**已记录 usage 输入 28,523 / 输出 9,519**，总墙钟 162.186 秒。extract 中一次 ValidationError 的录制 result=null，没有 usage，因此这两个 usage 总和只是已知下界，不能捏造失败请求用量。Q06：9 次请求，输入预留 86,844、输出预留 34,000；**usage 输入 28,532 / 输出 5,275**，墙钟 103.127 秒。两题均未用到全局总量上限；是步骤份额、输入表示和处理顺序先耗尽。','',
'input_bound 是包含真实提示词、schema、协议余量的 UTF-8 字节保守上界，不能称为模型实际 token。中文与重复元数据使它明显大于 usage；本次不改成未经证明的字符/4估算。','',
'| 项目 | Q03 原始情况 | Q06 原始情况 |','|---|---|---|',
'| select | 11 批；处理 153 条，9 批 / 492 条未处理 | 11 批；处理 154 条，9 批 / 491 条未处理 |',
'| extract | 3 个成功批次，另 1 次结构失败重试；15 个事实草稿 | 4 批已处理、13 批 / 208 个片段待处理；仅 3 个草稿，没有血氧时间/数值 |',
'| read_original | 35 次 | 274 次（272 个物理 unit/representation） |',
'| compose | 5 个分类候选、14 个补充草稿输入；另 1 个补充被预算截掉；输出 12 条 | 3 个分类候选、3 个补充草稿；输出 2 条 |',
'| 关键词 | 模型展开 27 词，旧上限 24 丢到待查 3 词：抗生素、补液、营养支持 | 23 词；271 个合并搜索命中中 % 出现于 198 个、记录 26 个；泛词挤占抽取 |',
'| verify | 确定性 gate 拒绝全部 12，模型核验 0 次 | 确定性 gate 拒绝全部 2，模型核验 0 次 |','',
'## 3. 最小修复与确定性预筛规则','',
'1. QA 专用 resolve_excerpt 修复包络范围与局部摘录的配对；M1 公用 valid_subset 的严格语义保持不变。只接受本轮 read_original 真实返回登记。','2. 分类先全量分页读取，再按“问题明确领域整类保留 ∪ 展开别名逐字匹配”取并集，不做 top-k；例如问抗菌药时整类保留 medication_order（未展开的药名仍保留），展开的头孢曲松也能匹配 billing 中的具体药名。检索匹配仅做 NFKC、casefold、去空白，绝不用于出处校验。展开仅给 ≤3 类时这些类别全保留；无法识别问题领域或无匹配时退回全类。所有不送模型的 occurrence_id 保留到 checklist.prefilter.deferred_ids，并明确为未语义核对，不能把预筛当成完整召回证明。领域映射、泛词表见 patient_record_qa_service.py；没有药理常识硬编码。','3. 本题领域：Q03 保留全部 medication_order/procedure，115 条；Q06 保留 procedure/vital_sign 并合并展开词匹配，69 条。这是保守类别加法，不要求药物字面必须含“抗菌药”。测试覆盖别名、整类兜底、未知意图退回、645 条真实规模与重复行保留。无法从两题证明所有医学同义词召回率，仍须真实验收。','4. 初始关键词可处理 48 个不同词，每次 search 仍最多 24 个；Q03 27 词不再因 24 的传输限制直接丢弃。跟进仍每轮 8 个新词、最多两轮；过长或超限词继续登记待查。具体词命中先抽取，泛词仍搜索并保留，不静默丢弃 %、时间单位等可能相关内容。','5. read_original 的 match_context 从服务端已登记搜索命中定位，返回完整命中句/行及前后相邻句/行；表头独立登记并随抽取片段附带。长句保留限定语、按既有续读机制分块，window_end 阻止续读扩成全单元。未加此选项的原工具读取行为保持原样。多命中按物理范围去重，绝不合并不同物理行。','6. 同物理分类原文复用读取，compose 用共享 originals + original_refs，减少反复携带同一原文；组织不下的已抽取 supplement 不再无声丢失，转入同一严格 gate/语义 verify，仍受核验预算约束。','',
'步骤份额调整只有：select 从 2×12k 提到 **2×13k**，extract 从 4×12k 降到 **4×11.5k**。依据：真实 Q03 的 115 个候选在旧份额下需 3 批（58/55/2），新份额恰可两批；原文命中窗口与去重用于补偿 2k 转移。其他阶段不变。常规最坏仍 **16 次 / 176k 输入 / 60k 输出**，全局失败重试最多 **1 次 / 16k / 6k**，总硬上限仍 **17 / 192k / 66k / 300 秒**，末尾核验预留仍 45 秒。','',
'## 4. 静态投影与不能完全重放的边界','',
'以下只对录制数据计算新输入大小与排序，不调用模型、不假造新工具凭据，不是新流程完整回放（详见 budget-projection.json）。Q03 新增三词的搜索结果不在旧录制中；新 select 决策、新 extract/compose 内容、新 verify 结果都未知。','',
'| 指标 | Q03 投影 | Q06 投影 |','|---|---|---|',
'| 分类候选/未语义筛选 | 115 / 530 | 69 / 576 |',
'| select 批数与输入上界 | 2 批：63/52 条；12,991 / 11,031 | 1 批：69 条；12,571 |',
'| 旧搜索命中的窗口抽取 | 1 批（仅旧 24 词覆盖的已知范围） | 仍需 18 批；超出额度的内容继续明确待处理 |',
'| Q06 氧饱和度/血氧相关凭据的优先级 | — | 共 16 个，全部进入前 4 批 |',
'| 旧草稿的新 compose 输入上界 | 15,863；1 条组织不下的补充转核验 | 11,059；无遗漏 |','',
'**Q06 的全量抽取预算问题没有被虚报为消失。** 旧流程的 17 个原文批次变成命中窗口后的静态投影仍有 18 批（窗口数/凭据元数据增加），不能承诺全量完成；本次可证明的是具体血氧命中不再被泛词排在预算之后。若真实重跑仍不足，先看冻结新录制中的遗漏范围再决定下一步，不扩大总上限或静默删除泛词。','',
'模型输入变化：expand 提示词要求相关类别/具体别名并允许 48 词；select 候选集合、批次和上界变化；extract 命中窗口/表头/排序/去重/提示词变化；compose 使用共享原文、提示词变化、溢出补充转核验；followup 随上游草稿/关键词变化；verify 是旧录制完全没有的新请求。除了“只替换 gate 的检查点实验”，这些都必须 Claude 真模型重跑，不能拿旧 response 顺序硬塞进新请求。','',
'## 5. 测试与重现','',
'先写录制片段测试：9 项，预修复失败 13 个子断言、3 个错误（test-first.log）；之后补到 16 项修复专项测试。最终 M1/M2/修复专项合计 74 项通过（focused-final.log）。覆盖真实逐字子串、Q06 错范围拒绝、重复引用歧义、旧轮次/绑定/返回状态/hash、限定语、药物领域和别名、真实规模预算、具体命中排序、长窗口续读停止、表头凭据和重复物理行。','',
'病历模块与前端统计见 TESTS.md；数据库相关测试不因离线替身通过而冒充真实事务验证。没有调用真实模型、连接数据库、启动/停止服务或读取 .env；没有修改第三层事实整理实现。','',
'离线命令（使用主 checkout 的 Python 虚拟环境可执行文件，但 PYTHONPATH/源码均为本工作树）：','',
'```sh','PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2m2-fix1/replay_checkpoint.py','PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2m2-fix1/budget_projection.py','PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2m2-fix1/run-offline-tests.py test_patient_record_p2m2_fix1.py test_patient_record_p2m2.py test_patient_record_p2m1.py','```','',
'## 6. Claude 需要确认','',
'- qwen3.8-27b 固定路由重跑两题并保留录制：Q03 手术当天长期医嘱的完整性及同文不同物理行；Q06 真正给出血氧监测时间/读数，不能用手术背景信息或无根据“未记载”代替回答。','- 所有进入核验的草稿必须获得真实 supported + 六项 checks=true，拒绝/缺失结果不得发布。验证 Q03 的空停止日期、两条葡萄糖行与 Q06 的血氧时间对齐。','- 检查预筛 deferred_ids、原文待处理范围、每阶段实际 usage 和墙钟；特别是新关键词/类别导致的规模变化与 45 秒核验预留是否够用。','- 在受控专用测试库运行病历模块集成；验证 match_context 真工具登记、续读、绑定/权限变化与最终引用回查。','',
'**工程离线修复可交复核；真实答案验收 NOT READY（需要上述新模型及集成验证）。**','']
(HERE/'DIAGNOSIS.md').write_text('\n'.join(lines))
