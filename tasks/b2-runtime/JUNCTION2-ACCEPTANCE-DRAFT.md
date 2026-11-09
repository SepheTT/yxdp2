# 汇合二验收脚本草案（本轮不执行）

目标：本机普通member测试账号，从两份**真实完整B1稿**（用药类/检验类各一）确认、生成未发布版本，实际试跑并回读可追溯报告。主轨仍为deep_agent + tool_runtime_v1 + per_check_packet/v2。检验的是作者链、材料、合同、预算、证据与展示，不签临床判断正确性。不手写runtime JSON、不SQL写业务库、不发布、不新增评测批次。

## 开跑前门

1. Claude/集成人核对当前服务进程的cwd、HEAD/dirty文件hash及本轮checkpoint，确认运行的确为集成后的代码。本轮未重启/部署，不能把源码已改当本机服务已生效。
2. 2026-11-10 用户已授权方案 C，本机隔离环境由“Claude 代审”审核能力资格，汇合二管理员取证与成员终验共用 300 万额度。模型容量采用经审核的 35B 最终配置，经既有 admin API 写入，先证实显式 null 可回滚；不得套用旧 27B APPROVAL-PATCH-DRAFT。读回精确task/model/provider/config_version、capacity及两阶段profile，不从旧gate复制模型、思考界、tokenizer或原费用池。
3. D的实际使用绑定已获有效目录资格。pending时普通member保存/试跑应拒绝且不触发模型；不能为这次验收手填passed或使用进程patch。先按 C-ACCEPTANCE-PROTOCOL 阶段一执行 admin/dev 真实取证，再由本轮授权的“Claude 代审”出具带审核人、范围、时间的回执，使用 prepare_c_acceptance.py 登记仅本整合分支/私库/存储有效的成员终验资格。此时 member_final_acceptance 仍为 pending，admin 证据不算 member 成功。目录当前允许获批stale记录继续授权，真实验收仍需冻结当前实现与依赖hash，不能宣称旧证明已验证新代码。
4. 用已有普通member测试账号登录，核真实users.role=member、不是admin/dev/冒充header；来源版本与依据资产对该账号有真实ACL。不要在此脚本里创建/提权账号，不复制他人凭据。管理员会话用于阶段一取证及配置；阶段二试跑使用独立 member 会话。
5. 冻结两份真实B1稿身份、checkpoint/hash、来源版本/manifest/hash、依据文档/文件hash与角色，以及作者选定名称的候选样例来历。正文和患者信息仅留仓库外受控位置；交付只放hash/计数/脱敏指针。
6. 另有明确的两份试跑**累计授权额度**。`authorized_batch_token_limit`这个字段只约束当前run及已有祖先，两个无共同parent的preview不会自动共享费用池。没有合法祖先池时，执行人仍须串行维护会话授权余额并在每份前核准；没有明确累计授权不得开跑。不得借用/清零旧gate祖先池。

## 每份稿的真实用户步骤及API锚点

两类串行，先用药类，完整结算后重新预检检验类；若第一份后余额不足，第二份明确未执行。

1. 在现有B1创建入口完成全部问题和十题确认，complete形成authoring_checkpoint；保存form_draft_id/revision/checkpoint_id/hash。复用现有question confirm/group confirm/complete接口，不走旧organize_checks模型路径。
2. `GET /api/v1/general-authoring/forms/{id}/bridge`，读取当前来源目录和获准参数；按稿件确认目标、背景、栏目、标签归类及必要资料角色。作者不填内部路由/池/技术映射。
3. 实际候选名来自 `GET .../bridge/candidates?source_id=...&version_id=...`；精确名称保持逐字一致，不自己写途径过滤。按C本轮最终F5接口逐份显式选sample_version_id，跨样例预览各自分母、背景与名称来历，不沿旧“默认第一份样例”的行为。一次能看样例不能替代未来目标来源授权。
4. `PUT .../bridge` 使用当前revision、bridge_revision和request_id保存确认。`POST .../bridge/preview` 使用同一确认与显式sample_version_id；记录目标N、检查K、目标集合hash及背景计数。确认来源形态在R1已核范围内；未知类型/未核PDF不混入本次HIS验收。
5. `POST .../prepare {expected_revision}`；用响应的prepared_hash/checks_review_hash确认候选。`POST .../generate {expected_revision,prepared_hash,checks_review_hash}`；使用返回的skill_id/version_id/generation_key/真实trial.endpoint，不直接写skill_config。`GET /skills/{skill_id}/versions`重开对比冻结声明及未发布状态。
6. 先对本份实际材料执行下述零模型预算核算；本轮文档准备不执行这步。门全满足后，member对generate返回的preview-stream endpoint发送 `{inputs:{encounter:{encounter_id,version_id}}}`。响应取 `X-Run-Id`，消费完整stream；run_id未拿到先恢复generation历史，不盲重发启动。
7. 同时轮询 `GET /api/v1/skill-editor/previews/{run_id}`，记录packet_progress的stage/计数。F4是已提交台账投影；短阶段可能两次轮询间已完成，不强求每个阶段都被屏幕采到。最终必须回读output_object，不用HTTP200判成功。刷新页面后能找回同一version/run；前端验收由C完成。
8. 通过服务端已有运行/审计owner核对：目标原行×检查项、背景不扩大分母、整理只读声明目录且保留原否定/更正、两阶段实际参数和最终wire、引用/资料角色、首答已采纳不重问、只补缺失/可修项一次、报告保存/历史JSON同值。原始台账/审计由有权读取者在受控位置核，member公共页面不暴露消息正文或内部请求。
9. 结算所有本份尝试，含失败、在途/未知占额、实际超预占；记录remaining，再决定第二份。不得因局部标签不合参照、某项主动人工或一份partial就修改参数再跑。两份计划至多各一次，不追一个好结果。

请求草案（只表述现有接口，不是本轮执行命令；sample DTO以C本轮最终F5为准）：

```python
# auth/client由既有member登录会话提供；不将token放入脚本、命令行或日志。
for draft in (real_b1_medication, real_b1_laboratory):
    saved = complete_and_confirm_existing_b1(draft)  # 真实B1操作，不手写skill JSON
    caps = GET(form(saved) + '/bridge')
    for sample in confirmed_samples(saved):
        GET(form(saved) + '/bridge/candidates', source_id=source_id, version_id=sample.version_id)
        POST(form(saved) + '/bridge/preview', expected_revision=saved.revision,
             confirmation=confirmed_choices, sample_version_id=sample.version_id)
    PUT(form(saved) + '/bridge', current_revisions_and_request_id, confirmation=confirmed_choices)
    prepared = POST(form(saved) + '/prepare', expected_revision=saved.revision)
    generated = POST(form(saved) + '/generate', expected_revision=saved.revision,
                     prepared_hash=prepared.prepared_hash, checks_review_hash=prepared.checks_review_hash)
    # 必须先以真实冻结路由/材料算界，确认同一累计授权当前余额；此处不造ready布尔值绕门。
    require_current_route_catalog_acl_and_budget(generated, remaining_session_authorization)
    stream = POST_STREAM(generated.runtime_bridge.trial.endpoint,
                         inputs={'encounter': {'encounter_id': actual_encounter_id, 'version_id': actual_source_version}})
    run_id = stream.headers['X-Run-Id']
    poll_existing_preview_and_consume_stream(run_id)
    report = GET('/api/v1/skill-editor/previews/' + run_id)
    reconcile_original_ledgers_and_exact_report(report)
    remaining_session_authorization = settle_all_attempts_and_recheck_remaining()
```

以上辅助函数是步骤占位，**不是新平台API或可直接运行的SDK**。其真实owner为现有B1/bridge、packet运行、runtime_limits与D取证工具，不另造执行器。

## 预算核算

使用本份保存版本经真实admission冻结的runtime、capacity和来源，零模型运行当前来源读取/计划owner：`packet_v2_input.prepare`、`packet_narrative_preparation.plan`；不能复用实验签封、手写材料或另一份样例的分段数。

- 每次HTTP尝试预留 `R_i = count_request(...).input_upper_tokens + capacity_contract.output_reserve_tokens`。输入计数用本份获准策略；tokenizer=null是UTF-8 byte upper/v1，经ceil(1.02×(序列化UTF-8字节+64))+2048，不用chars/4。
- 输出界只用当前审核过的路由语义。草案判断启思考时O_j=16384+262144=278528；整理真正关闭时O_n=8192。这些当前仍是待批准的官方保守值，不是中转物理保证；路由界未核时不开真实材料调用。
- 已知整理N段可用精确 `ΣR_n`。判断的最终页可能受实际整理结果影响；保证界用每个可运行对象一页的最坏页数P_max=N_target，不以旧运行页数/平均压缩率代替。输入可用固定I_j=capacity.input_budget作上界。每页最多首问+一次补问，补问只含缺失项但保守仍留整页上界。
- 无未知付费重发时 `B_run ≤ ΣR_n + 2×P_max×(I_j+O_j)`；若只用固定整理输入上界，则为 `N_seg×(I_n+O_n)+2×N_target×(I_j+O_j)`。硬阻容量的对象仍列未完成，不靠拆散同一对象检查项或丢背景凑页。
- 生产运输最多额外三次普通429重试；仅已确定无计算的拒绝按0结算、原子预占后释放，故不把其当已收费成功重算；若响应有处理迹象/费用未知则不重发、保留预占并阻断下一份。不是忽略HTTP尝试数。真实usage按prompt+completion算一次，reasoning是completion子集。
- 每一已有祖先/阶段/当前run，都必须满足 `occupied=known_actual+unknown_reserved+inflight_reserved`，`occupied+next_reserve≤limit`。先保证本份界不超过当前单份/会话授权可用余额，再串行准入；下一份按上一份实际结算重算，不要求两份最坏界先相加才能运行第一份，也不预先承诺两份都完成。
- 如果运行级合法partial是本份预算上限导致，如实验收停止语义；不能因“额度不够完整”手动提cap。无共同祖先的两份仍要在会话台账扣同一授权余额，不能只看每份fresh run池。

## 停止条件及结果分级

立即停止新调用/下一份：账号/资料ACL失效、来源/版本/路由/hash漂移、分母损坏或跨对象证据、重复扣费、思考关闭违约、当前路由输出硬界失真、未知/在途未结算、真实预检不足、禁用模型/endpoint。用既有 `/api/v1/skill-editor/previews/{run_id}/cancel` 请求取消并等终态结算；取消不能抹掉已知费用或已采纳首答。

已知一次超预占先按实际计费。`packet_overrun`本身是历史审计标记，**不自动永久锁死余额足够的池**；只有查明count/route硬界不可信、费用未知或下一次额度不足才停新调用。不得借新预检清除未审核路由停点。

局部条目失败保留其他结果，背景/资料未核与主动人工独立显示。完成条件是两类member链均真实执行并能复核：来源身份、十个冻结字段、一次补问、完成分母守恒与历史回读。临床结果/稳定性不在本次签收；合法partial能证明隔离/停止语义，不能登记为“完整检查成功”。任何一类没跑清楚记NOT READY/未执行及原因，不以第一份成功替两份完成。

交付每份脱敏run/version/checkpoint/route/config身份、原文/材料/请求/报告hash、实际HTTP审计、known/unknown/inflight及余额、completion、stage投影、独立核查结论。复用D `C-ACCEPTANCE-PROTOCOL.md` 的精确绑定取证，不手改 passed。阶段一批准只打开成员终验资格；两类真实 member 闭环和独立回读完成后才签最终 READY。Now 已具备两阶段协议及登记工具；真实管理员取证、Claude 代审和成员终验留待汇合二。
