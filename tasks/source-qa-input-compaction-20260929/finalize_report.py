# -*- coding: utf-8 -*-
import datetime,hashlib,json,subprocess
from pathlib import Path
P=Path(__file__).parent
r=json.loads((P/'revealed-results.json').read_text())
locked=json.loads((P/'blind-verdicts-locked.json').read_text())
assert hashlib.sha256((P/'blind-review.md').read_bytes()).hexdigest()==locked['review_sha256']
base=(P/'preregistered-report.md').read_text()
base=base.replace('结论：评估准备中，尚未执行生成，不作采用结论。','**结论：精简格式可采用（按本轮预设的相对质量规则）。五题中两题精简后更好、两题答案相当、一题两组均请求补查；无题观察到更差。10 次生成全部解析成功、均关闭思考、无重试。Q10 没有最终答案，不能外推为其最终质量已验证；两组共有的支持性问题也没有被格式精简解决。**')
base=base.replace('实际部署 generation_messages 验证精简前逐字节一致','实际部署的 messages 构造语句验证精简前逐字节一致')
base=base[:base.index('## 生成状态')]
base+='''## 实际生产构造一致性与本地提交

生产版本没有独立 generation_messages 函数，仍在 run_source_qa_job 内构造 payload/messages/input_bytes。首次 import helper 的只读预检以 ImportError 结束，未发任何模型请求；保留 production-input-preflight.*。随后从实际部署源码 AST 提取这三条赋值语句（不调用 job），在相同 frozen/sources/trace/feedback/can_lookup 下执行，继续使用生产 model_sources 与 generation_system。五题精简前消息均与本轮重建值逐字节相等。production-construction-preflight.jsonl 保存构造原文、实际部署文件/构造/解析器 hash 与逐题结果；generation.jsonl 在出站前再次完成同一断言。生产温度/max_tokens 由实际部署代码核对为 0.1/4096。

2d41da5ac 单独提交 backend/tests/unit/test_source_qa_structure.py 的一行修正：构造 LEGACY_VERSION 时删除 model_view_policy。原因是该格式字段仅适用于新冻结版本，而原适配行混在放弃的读取分配提交中；不应通过放宽生产 validate_frozen 来使错误夹具通过。三项 cherry-pick 提交均原样保留为独立提交（冲突适配如前），并未 squash 或改写旧分支。

## 生成与盲评执行

每题独立以 secrets 随机安排 X/Y 格式标签，再独立随机调用顺序。sealed-mapping.json 在执行前创建并封存；模型输出、调用顺序及 token/耗时写入文件，但评阅时仅导出按题号/X/Y 排列的 blind-answers.md。评阅前未读取映射与性能指标；先读 review-sources.md 与共同 system 的识别规则，对每份输出逐项评阅，再反向按 Y/X 复核。blind-review.md 完成后先写 blind-verdicts-locked.json（时间、hash、胜负），才读取映射并生成 revealed-results.json。盲评为本助手单评阅者，不是独立专家小组或新增评阅模型调用；反向复核不是独立样本。

全部 10 次使用实际注册表路由 qwen3.8-27b，enable_thinking=false，temperature=0.1、max_tokens=4096；HTTP transport retries=0、禁止重定向。隔离进程直连供应商，未调用生产 stream wrapper，避免其审计写入；使用相同共享 request-options 函数。SQL pool 默认只读，连接逐事务验证 READ ONLY。来源复用本地落盘对象，未执行检索、embedding、重排、来源重读、lookup 或产品问答会话。所有输出 reasoning_content 字符数为 0、finish_reason=stop、收到 DONE，无传输错误；实际生产 parse_answer 全部成功。两个 lookup 只记录请求，不执行。

'''
before=r['summary']['before'];after=r['summary']['after']
base+='## 揭盲结果\n\n|题号|X|Y|精简后判定|理由|\n|---|---|---|---|---|\n'
reasons={'1':'两份都给出同一条件目标，且共有卒中到 ASCVD 映射缺依据的问题。','2':'精简后保留超高危组合规则及缺目标数值行的边界；精简前省略并无据断言高血压/吸烟不改变目标。精简后结尾仍有过度确定。','3':'溶媒主结论相当，均遗漏部分产品 4 h 例外并将不推荐强化为禁止。','10':'两份均请求儿童 LPRD 品种、体重剂量、疗程补查；仅首轮行为相当，最终答案未生成、不可评。','17':'精简后保留诊断后 6 h 用药；精简前遗漏该直接相关信息，转而扩展一般胆汁穿透率原则。'}
for n,m in r['mapping'].items():
 base+=f"|Q{n}|{'精简前' if m['X']=='before' else '精简后'}|{'精简前' if m['Y']=='before' else '精简后'}|{r['verdicts'][n]}|{reasons[n]}|\n"
base+='\n## 每次 token 与耗时\n\ntoken 为供应商 usage 原值；耗时为独立进程从请求前至流读取结束的墙钟，不包含 SSH 建连、路由预检或本地解析时间。两组全部 cached_tokens=0。\n\n|题号|格式|盲标签|输入 token|输出 token|耗时（秒）|输出/解析|\n|---|---|---|---:|---:|---:|---|\n'
for n in [1,2,3,10,17]:
 for arm in ['before','after']:
  c=next(c for c in r['calls'] if c['number']==n and c['arm']==arm)
  base+=f"|Q{n}|{'精简前' if arm=='before' else '精简后'}|{c['label']}|{c['usage']['prompt_tokens']:,}|{c['usage']['completion_tokens']:,}|{c['seconds']:.3f}|{'请求补查' if c['kind']=='lookup' else '答案'} / 成功|\n"
base+=f'''
|汇总|精简前|精简后|变化|
|---|---:|---:|---:|
|输入 token 合计|{before['input_tokens']:,}|{after['input_tokens']:,}|减少 {(1-after['input_tokens']/before['input_tokens'])*100:.2f}%|
|输出 token 合计|{before['output_tokens']:,}|{after['output_tokens']:,}|增加 {(after['output_tokens']/before['output_tokens']-1)*100:.2f}%|
|五次耗时合计（秒）|{before['total_seconds']:.3f}|{after['total_seconds']:.3f}|减少 {(1-after['total_seconds']/before['total_seconds'])*100:.2f}%|
|单次耗时中位数（秒）|{before['median_seconds']:.3f}|{after['median_seconds']:.3f}|减少 {(1-after['median_seconds']/before['median_seconds'])*100:.2f}%|

每题仅一次配对、temperature=0.1，不能证明稳定胜率或精简字段对内容变化的因果贡献。Q10 的短 lookup 同样计入全体统计，不作为最终答案延迟。此次十个请求均无缓存命中，不代表后续运行也无缓存。

## 完整盲评表（锁定原文）

'''
base+=(P/'blind-review.md').read_text()
base+='\n\n## 10 份模型原始输出\n\n以下为 raw 原文，未做风格修订；Q10 为 lookup 而非虚构最终答案。结构化解析结果与传输证据另见 generation.jsonl。\n\n'
rows=list(map(json.loads,(P/'generation.jsonl').open()))
for n in [1,2,3,10,17]:
 for label in ['X','Y']:
  rr=next(x for x in rows if x['type']=='result' and x['number']==n and x['label']==label)
  arm=r['mapping'][str(n)][label]
  base+=f"### Q{n} / {label} / {'精简前' if arm=='before' else '精简后'}\n\n```json\n{rr['raw']}\n```\n\n"
base+='''## 实际调用、范围与最终判定

|动作|实际次数|
|---|---:|
|生成模型调用|10 / 10|
|重试、纠正重生成、追加评阅模型调用|0|
|enable_thinking=true 调用|0|
|embedding / 检索 / 重排 / 补查|0 / 0 / 0 / 0|
|产品真实问答会话 / 线上业务或审计写入|0 / 0|
|推送 / PR / 合并 / 部署 / 新服务 / 全局模型配置改动|0|

按测前规则，没有任何一题“精简后更差”，故格式可采用；无需触发最小字段恢复方案，本轮不修改生产代码、不追加调用。此结论仅针对五题固定已交付材料下的格式比较，不代表临床正确性、全链路安全验收或发布授权。Q1 缺来源映射、Q2 结尾过度确定、Q3 忽略产品例外/强化禁止等共同问题仍在；它们未在本任务扩成修复项目。Q10 最终答案质量未验证。通用识别声明在两组正文均未出现，不能宣称该展示行为已验证；具体图文/继承关系限定缺失亦见盲评。

Now 完成：撤掉读取分配，仅保留三项生产改动、迁移夹具修正、离线逐名对比及 10 次固定输入比较。Later：共同答案支持性问题及 Q10 最终回答另行处理。Not needed：本轮字段恢复、追加生成、服务或发布动作。

材料索引：prepare_inputs.py / inputs.json / input-proof.json / code-proof.json 为本地构造与一致性证据；production-construction-preflight.* 为生产实际构造核对；remote_generate.py / launch_generation.py / generation.* 为隔离直连和逐次记录；review-sources.md / blind-answers.md / blind-review.md / blind-verdicts-locked.json / sealed-mapping.json / revealed-results.json 为盲评及揭盲链；baseline-tests.* / final-tests.* / test-comparison.json 为离线逐名结果。preregistered-report.md 在调用前留存，hash 已写入 generation-started.json。

精简格式 可采用（本轮无题更差；Q10 仅验证请求补查行为，最终答案未验证；无需最小恢复方案）。
'''
(P/'report.md').write_text(base)
print('report complete',len(base),'characters')
