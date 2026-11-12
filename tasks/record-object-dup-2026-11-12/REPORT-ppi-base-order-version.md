已按正规创建流程生成同一技能的未发布新版本，预览达到小例 1×4、大例 5×4。
第一份真实试跑完成 4/4 项，但核对实送原文确认剂量项引用了其他药物的口服剂量，疗程项引用编号也指向另一段原文，触发本轮“出处不符合预期即停下”条件。
因此没有启动大例及其重复试跑，没有批准或发布；建议不发布，交 Claude 核对下列原文和已确认标准。

# 执行边界与现场
- 时间：2026-11-13 本机执行；工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`，main；开工与退场 HEAD / 本地 origin/main 均为 `e393eef971c55156efc75f0029a138ab204ff1c2`。未 fetch、切分支或 commit。
- 已读创建协议、能力来源索引、本任务方案第六/七节及上一轮代码报告；沿用户已确认的接线方案执行，无新业务口径。上一轮代码报告是历史收据，本轮未把它的 NOT_READY 改写为测试通过。
- 开工 SELECT：技能 `d4898708-9617-402f-8d56-159197c6c4ce` 仍发布 `08357c6f-e9ef-4354-abc0-7ccac21f484d`；批量入口 `b07cb1f2-2607-44f8-833e-7ccecc707034` 的发布版本 `c1ef9557-b019-4000-a449-ddae9ef5fa3a` 仍 pin 旧单份版本；相关 queued/running/cancel_requested 为 0。
- API `GET /api/v1/general-authoring/forms/543d6f8e-e327-4bd7-9b4b-967a8537d5a2/bridge` 现场返回 `MEDICATION / 用药医嘱（不含按天展开）`。8000 监听进程 cwd 为本主仓；新选项由运行中的本机接口实际提供。
- 仅走本机既有创建、保存、预览、生成、试跑接口。未改代码、模型路由或生成参数，未连接两台测试机，未部署。既有四份其他任务的 tracked 修改保持原状。API 正规生成的草稿、版本、bundle 与试跑记录予以保留。

# 创建与接线回执
| 项目 | 实际值 |
| --- | --- |
| 技能 | `d4898708-9617-402f-8d56-159197c6c4ce` |
| 新 skill_version_id | `79f8eb84-7731-4a6c-b374-150328d43a94（第 7 版，is_published=0）` |
| form_draft_id | `4e227f72-eb6b-4d0c-9535-814122dc78e7` |
| revision | `reopen 返回 20；保存并逐题确认、complete 后 31；最终仍 31，state=applied` |
| checkpoint_id | `1b8df304-ea14-4b07-b411-88b5e1b26448` |
| checkpoint body_hash | `1afd9d3719ef3d5bbc2240a27f81699818643e6c1a05f7db9e596b3e1e9e5df1` |
| 新 capabilities_hash | `569e016ce55a9fccb1853d7c6333b13fbbc7baed4f9667c10fedbb8e9ddb071b` |
| 新 reference proposal_hash | `8d67ea5791036834cf4d17e01ed8bfefc9ff939922150ffcd85302554844fe9f` |
| 创建页 | `/skill-studio/create?skill_id=d4898708-9617-402f-8d56-159197c6c4ce&version_id=79f8eb84-7731-4a6c-b374-150328d43a94` |

执行顺序为 reopen → PUT 作者字段 → POST questions/{question_id}/confirm（含受依赖影响的重确认）→ complete → GET/PUT bridge → 两份 bridge/preview → prepare → generate → 重读版本 → preview-stream。prepare 的 issues/notices 均为空，checks_status=deterministic。没有新建第二个技能，没有覆盖已发布版本。

作者字段实际保存如下；其他七个核心字段与重开时逐项相同，四方面标准 C3 未改：
- C2.range：本次住院中选定名称的每条PPI用药医嘱（长期和临时），包括出院带药。每天展开的记录只作参考。
- C2.unit：仅用药医嘱（长期和临时）独立给结果；每天展开的记录只作参考，其他用药和病案摘要作背景。
- C4.facts：用药医嘱原行用于核对医嘱内容与时间；病程和诊断用来找适应证、进食/鼻饲与改静脉理由，肯定、否定和更正都要保留；其他用药（抗血小板、抗凝、NSAIDs、激素）只作背景。每天展开的记录只作参考，不单独作答，也不能据此认定已给药。
- C4.limit：概括性病程可以提示适应证，但不能单独证明已实施用药。每天展开的记录也不能单独证明已给药。
- C8.rule：相关记录可以一起参考；结合同一病历其他记录理解背景，但每条用药医嘱独立出结果，每天展开的记录不单独作答。

按推荐处理：草稿名改为当前技能名“住院PPI用药点评”，不沿用实验后缀；四个病程栏目保留原 id/title/aspect 及临床判断文字，仅将其 purpose 内重复的旧 C4 材料角色说明同步替换为新 C4，避免正文与栏目互相矛盾。没有改四方面临床阈值或精确药名。

接线与读回验证：
- `target.source_id=MEDICATION`，mode=exact_names；18 个 exact_names 原序列及 11 个 sample_version_ids 保留。新合同仅一个 selection，data_types 恰为 `[MEDICATION]`；aliases / field_value_sets 仍为空。
- 名称原文 hash 仍为 `13d25e1cb8708f8a4f5eb4d15965ff1a1b9a2dfa13118a029a9df55967af62b9`；正规编译后 locator 为 `references/authoring-rules.md:[3977,4215)`，不是手写旧 offset。配置及合同内 26 处 source_locator 已逐一按新 bundle 原文校验 SHA256；packet_v2_contract.validate 通过。
- 背景明确 `[CASE_INFO, drug_name]`、mode=all；仅两个原 source_set，分别为 CASE_INFO 与 MEDICATION+V_MEDICATION，没有重复增加 MEDICATION 背景。背景 id、四个 check_id、四个栏目、资料角色和正文读回均已核对。
- 新旧 `packet_runtime` 完全相等；本次审计模型为 qwen3.6-35b-a3b，未修改参数。
- 指南仍为 document `d11fb7ad-f11f-446b-a295-f939817dfc5d` / file `0c54cee6-2ead-48c3-973a-081b9eb6f63c` / parse `prun_c29d0c8d867248876ffa9d92aff2aa3e`；四个 references 对象（含 confirmed_scope）与旧版逐值相同：

| 方面 | check_id | confirmed_scope hash | 原区间数 |
| --- | --- | --- | ---: |
| 适应证 | `check_18850ed9100072d361894fc2` | `a5680e2e6ff129f8271bbd2b21c7102b609e19557f5b9b4140ec5313d01a540c` | 29 |
| 剂量频次 | `check_0c95012357a1ec58fe8730b2` | `12169df78f1f7d0d6b6289d4b6e55c3edba7873ca392a7988267fc4ad437ed41` | 18 |
| 静脉转口服 | `check_9d2f9ba8ade82f5e66060a2d` | `3039bf2c04b2c2dbaf683e35571ac67746cb9c7bcc34cc2fc6cb00ea88ef1c3e` | 5 |
| 疗程 | `check_493a0e74ece74d94b96aaf7c` | `a64362d4330d817d3b33c529fad034e1a36682a37db0c294542accdd50959cd9` | 13 |

# 生成前复查与两份预览
生成前以只读可重复读事务刷新调查，未覆盖原调查快照：截至 2026-11-13 00:26:18+08，原技能 120 次运行涉及 35 encounter / 35 version。全部展开用药 2,982 行中 attached=2,686、ambiguous=296；找不到任何基础行的展开记录 0 行/0 份。精确 PPI 范围的展开 127 行全部 attached，PPI orphan=0。296 行歧义不在 PPI 对象范围，本轮未修数据或增补对象。指定两份病历当前 HIS 明细与冻结快照仍相同。

| 样例 | encounter / record version | bridge/preview | 基础来源 | 展开 PPI | 后续实际运行 |
| --- | --- | --- | --- | ---: | --- |
| 小例 | `b97c05dd-9440-428a-a08e-26df74db533e` / `eeb87d84-c982-499b-952c-a6331d303e6c` | 1 对象、4 项；unknown=0；background=23 | 1 长期 | 3，只作背景 | `ddb14ec8-fa94-4eb7-894d-48ba2b01660b` |
| 大例首次 | `8c09c370-9985-407d-9374-3385b674d445` / `605e53a4-b45b-445d-9779-c725afbc0909` | 5 对象、20 项；unknown=0；background=346 | 4 长期+1 临时 | 14，只作背景 | 未启动，无 run_id；小例触发停止条件 |
| 大例重复 | 同上、同一新版本 | 不重复以预览冒充运行 | 未验证实际运行 | 未验证 | 未启动，无 run_id；稳定性 N/A |

# 小例每次检查 1：分母和来源
- 正规 `POST /api/v1/skill-editor/d4898708-9617-402f-8d56-159197c6c4ce/versions/79f8eb84-7731-4a6c-b374-150328d43a94/preview-stream`，输入精确 encounter/version，input_files=[]、runtime_options={}。由本机后端原执行链运行，脚本没有另行调用模型。run_purpose=studio_eval，status=success，duration=14,598 ms。
- 从同一冻结病历独立调用 enumerate_source_rows 重枚举，确认 object_ids 与保存覆盖快照完全相等；items 集合恰为 object_id×四个 check_id，4/4，无重复、漏项、拒收或技术未完成，V_MEDICATION 对象数=0。
- 唯一对象 `rs_86044ba6232e998f9d8db816a80c4187`，基础 detail_id `EZ6J5tuu6s`，MEDICATION / LONGTERM_ORDER；通过 detail_original 实际重新读取，status=transcribed，unit `detail:RVo2SjV0dXU2cw:0`。该对象身份在新旧运行相同。

# 小例每次检查 2：实送材料和出处
- source_enumeration.complete=true；source_sets 的枚举与原文覆盖均完整：CASE_INFO 1/1，全部用药 23/23；originals expected/read=24/24、missing=0。
- 判断页 host_map：CASE_INFO 背景 1、MEDICATION 背景 7+本对象 1、V_MEDICATION 背景 15。PPI 的 3 条展开包含在这 15 条全部展开记录中，不是只有 PPI 背景。全部 V_MEDICATION 的 wire_kind 均为 background_row；本对象 wire_kind=target_row。
- 24 条来源的实送 text 与冻结 snapshot unit 的 start/end 原文逐条一致。病程准备 21/21 原区间、10 份记录，planned/acquired/completed=6,112 字，处理未决/容量阻断=0；实际摘出 1 段。
- 指南四方面原范围的去重并集为 56 段，实送 56/56；按 chunk_id/start/end 与原 confirmed_scope 对齐，56 个原文 text_hash 全部一致。实送另含 local_rule 17、rule 9、narrative 1。
- 页 0 manifest `9a436a664393113ec9d1dc274f5235f15867efcd08ec2bbc0209e92f4795b7b7`；messages `4f4a82a9c5456ac03af38d2443a531b434f3d08853edb47a6abb93874b589773`；input_projection=packet-input/v2，citation_role_policy=host-evidence-role/v1。validate_resource、validate_manifest、validate_delivery 与 real_trial_audits 均 PASS。
- **材料交付与哈希完整不能证明模型选用出处正确。** 下列出处错配已逐一对照保存的 sent_manifest.host_map，触发停止条件：

1. **剂量项错药、错剂型引用。** 对象为注射用奥美拉唑钠 40mg qd；新理由称“奥美拉唑注射剂标准剂量通常为40mg，每日1-2次”。但 basis 的 E0037 是“不同质子泵抑制剂注射剂的适应证”中奥美拉唑适应证行（绑定适应证 check）；E0059 / src35-3cc826c06f78 / 指南 p4 是“质子泵抑制剂口服剂的标准剂量”中“泮托拉唑；标准治疗剂量/d: 40 mg；低维持剂量/d: 20 mg”。这两条被选引用不支持该奥美拉唑注射剂剂量断言。保留 evidence_bound_to_other_check、literal_claim_unverified 警告，不自行换引用制造通过。旧基础结果也有剂量依据不足，不能当金标。
2. **疗程项编号与引文不对应。** 新 basis 给 E0076 / src52-3cc826c06f78 / p1，却摘录“使用质子泵抑制剂超过6个月的患者…每周减少50%的剂量…”。E0076 实送是“1.1.2.3 疗程…根据疾病特点和治疗目标…最短疗程…预防应激性黏膜病变…仅存在严重危险因素时应用”。超过6个月减量的真实材料位于 E0077 / src53-3cc826c06f78 / p4。此为可复核的错绑，保存警告 literal_quote_unverified；不把它说成宿主硬失败。
3. **静脉转口服免评违反已确认 C3。** 原文标准明确“全程静脉、没见口服医嘱不能据此免评”；新结果仍以“全程静脉滴注，无口服制剂医嘱”判 not_applicable。该错误在旧基础结果也存在。这里只确认新旧都不服从同一明确规则，不在本轮改临床口径或自动给替代标签。

硬失败总数=0；证据警告涉及 4/4 项，共 7 条警告记录：reference_original_basis_missing×2、evidence_bound_to_other_check×1、literal_claim_unverified×3、literal_quote_unverified×1。它们仍与临床标签分列。停止依据是逐条核实的错绑原文及内容问题，绝非“有任何细节警告就失败”，也没有据此扩大证据门或平台改造。

# 小例每次检查 3：基础 detail_id × check_id 新旧对比
旧运行 `33bcc356-1ee6-47e3-9ab6-9f6e27f9e03b`；新运行 `ddb14ec8-fa94-4eb7-894d-48ba2b01660b`。按同一基础明细对齐，标签 4/4 一致；旧同组是该基础行+3条展开，共4行。旧整组标签一致并不代表临床或出处正确。

| 方面 | 旧基础标签 | 新基础标签 | 旧同组标签集合（行数） |
| --- | --- | --- | --- |
| 适应证 | issue | issue | issue×4 |
| 剂量频次 | no_concern | no_concern | no_concern×4 |
| 静脉转口服 | not_applicable | not_applicable | not_applicable×4 |
| 疗程 | manual_required | manual_required | manual_required×4 |

## 适应证：`EZ6J5tuu6s` × `check_18850ed9100072d361894fc2`
旧理由：该对象为住院期间医嘱记录（2026-05-21至05-24）。患者诊断为左侧乳腺原位癌，无消化性溃疡、消化道出血、反流病等酸相关疾病治疗指征。背景资料中未检出抗血小板、抗凝或NSAIDs用药记录，不支持胃肠损伤预防适应证；亦无重症应激危险因素支持预防应激性黏膜损伤。常规化疗伴随或笼统护胃不构成适应证，故判定为有问题。

新理由：患者诊断为左侧乳腺原位癌，无消化性溃疡、消化道出血、反流病或酸相关症状等治疗性适应证。背景用药中未包含抗血小板、抗凝或NSAIDs类药物，不支持胃肠损伤预防。病程记录仅提及‘停用保护胃黏膜等药物’，未提供重症应激预防所需的严重或潜在危险因素证据。常规肿瘤手术及笼统‘护胃’不构成PPI使用适应证。

旧出处：object_original / E0003 / # 药品信息
- 药品名称: 注射用奥美拉唑钠
- 剂量: 40mg
- 给药途径: 静脉滴注
- 给药频次: qd
- 医嘱开始日期: 2026-05-21
- 医嘱结束日期: 2026-05-24；background / E0001 / "diagnosis": "左侧乳腺原位癌"

新出处：object_original / E0003 / - 药品名称: 注射用奥美拉唑钠
- 剂量: 40mg
- 给药途径: 静脉滴注
- 给药频次: qd
- 医嘱开始日期: 2026-05-21
- 医嘱结束日期: 2026-05-24；background / E0001 / "diagnosis": "左侧乳腺原位癌"；background / E0107 / 今日停用抗肿瘤、保护胃黏膜等药物治疗

## 剂量频次：`EZ6J5tuu6s` × `check_0c95012357a1ec58fe8730b2`
旧理由：医嘱显示剂量40mg，频次qd。根据指导原则，奥美拉唑注射剂标准治疗剂量通常为40mg/d，该用法用量符合规范。

新理由：医嘱显示注射用奥美拉唑钠剂量为40mg，频次qd（每日一次）。根据《质子泵抑制剂临床应用指导原则》，奥美拉唑注射剂标准剂量通常为40mg，每日1-2次。该处方剂量和频次符合常规标准剂量范围，未见明显超出指导原则规定的异常。

旧出处：object_original / E0003 / - 剂量: 40mg
- 给药频次: qd；reference_original / E0037 / p2 / 表格行：质子泵抑制剂\适应证: 奥美拉唑；...

新出处：object_original / E0003 / - 剂量: 40mg
- 给药频次: qd；reference_original / E0037 / p2 / 表格行：质子泵抑制剂\适应证: 奥美拉唑；GERD: +；消化性溃疡: +；NSAIDs相关性溃疡: +；卓-艾综合征: +；上消化道出血: +；预防应激性黏膜损伤: +；reference_original / E0059 / p4 / 表格行：质子泵抑制剂: 泮托拉唑；标准治疗剂量/d: 40 mg；低维持剂量/d: 20 mg

## 静脉转口服：`EZ6J5tuu6s` × `check_9d2f9ba8ade82f5e66060a2d`
旧理由：该对象医嘱全程为静脉滴注，未见同期口服PPI医嘱，不存在静脉转口服情形。

新理由：该对象为注射用奥美拉唑钠，给药途径全程为静脉滴注，无口服制剂医嘱，不存在静脉转口服的情况，故该项检查不适用。

旧出处：object_original / E0003 / - 给药途径: 静脉滴注
- 医嘱开始日期: 2026-05-21
- 医嘱结束日期: 2026-05-24

新出处：object_original / E0003 / - 给药途径: 静脉滴注

## 疗程：`EZ6J5tuu6s` × `check_493a0e74ece74d94b96aaf7c`
旧理由：该对象为连续方案用药（5月21日至24日），但缺乏明确的适应证诊断或病程记录支持其疗程合理性。由于适应证判定为“有问题”，且无法确认是否存在其他未记录的合理疗程依据（如术后预防应激性溃疡的具体天数要求），现有记录不足以确定疗程是否符合指导原则，需人工核实。

新理由：医嘱起止日期为2026-05-21至2026-05-24，住院期间连续用药4天。由于适应证判断存在问题（见check_1），且缺乏明确的疾病阶段（如术后预防应激性黏膜损伤的具体指征或严重程度评估）来匹配指导原则中的推荐疗程，现有记录不足以确定该疗程是否符合特定适应证下的最短疗程要求，需人工核实。

旧出处：object_original / E0003 / - 医嘱开始日期: 2026-05-21
- 医嘱结束日期: 2026-05-24

新出处：object_original / E0003 / - 医嘱开始日期: 2026-05-21
- 医嘱结束日期: 2026-05-24；reference_original / E0076 / p1 / 使用质子泵抑制剂超过6个月的患者, 应逐渐减量至停药。对于接受标准剂量或较大剂量质子泵抑制剂的患者, 每周减少50%的剂量...

新对象原文 E0003 / source_ref `cf5245bc-1bc6-40f3-ac34-84d02f825775` / unit `detail:RVo2SjV0dXU2cw:0` / `[0,100)`；snapshot_sha256 `42480a9ec59dd855a0c33a43bfbca17a80503e8ab2a9e70e127008368283e918`，manifest_sha256 `da52606314d8a479678e1e835326a3a2647dd220c2ecb5670132a9d1b9ce94db`，parse `1a62e399-194e-42d4-9f25-5852a4417dcd`。来源可以重读，不使用患者身份标记。

# 小例每次检查 4：自动结论率与编号
| 口径 | automatic/expected | manual_required | not_applicable | not_checked | 证据警告项 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 新基础口径 | 2/4=50% | 1 | 1 | 0 | 4/4 |
| 旧同一保留基础行 | 2/4=50% | 1 | 1 | 0 | 4/4 |
| 旧整份混合口径 | 8/16=50% | 4 | 4 | 0 | 16/16 |

新 automatic=issue 1+no_concern 1；not_applicable 和转人工未计自动。没有把删除12个展开检查项当自动完成或准确率提高。内容缺陷仍在，50%不是正确率。大例新自动结论率及20项两次标签一致率均 N/A；旧大例46/76只是历史混合口径，未用于新版本验收。

理由编号统计（按包含编号的结果项数）：rs_=0/4，E编号=0/4；另有 check_1=1/4（疗程理由）。本轮仅记录，没有改回答编号。

# 小例每次检查 5：调用、token 与成本
| 阶段 | 实际 HTTP 调用 | prompt | completion | total |
| --- | ---: | ---: | ---: | ---: |
| narrative_prepare/v1 | 1 | 7,522 | 106 | 7,628 |
| check_packet_v2 | 1 | 18,764 | 1,261 | 20,025 |
| 背景选择（all） | 0 | 0 | 0 | 0 |
| 判断补问/HTTP重试 | 0 | 0 | 0 | 0 |
| 合计 | 2 | 26,286 | 1,367 | 27,653 |

- 两次 audit 均 HTTP 200、retry_index=0：病程 `llma_d5ba0f0931bd43b1afe7264598ef5455`，判断 `llma_6255fb607e9f41d982ed860cf2b414b4`。pool.packet_usage.known=27,653、unknown=0、inflight=0。actual=0 是该旧字段未记账，不能解释为免费。
- 病程准备 new_calls=1、reused_segments=0，使用本次新身份；供应商 cached_prompt_tokens 两次均 null，缓存命中及金额未知，未估算费用。prepare/generate 为现有确定性编译，本次真实模型调用均出自上述试跑。助手会话计费额度工具未提供。
- 最终判断页1页、4项，按新冻结请求重算 U=21,234，output reserve=16,384，reserved=37,618，input budget=47,616；病程调用 U=9,767。没有按对象比例推算 token。
- **整份**：旧混合4对象/16项，判断2页、U=21,768/21,743，实际41,848 token；本次1对象/4项，一次病程准备+判断1页，实际27,653，少14,195（约33.9%）。旧运行 new_calls=0、reused_segments=1，成本口径有准备缓存差异，不能归因为编码或模型性能提升。
- **同一保留基础行**：旧4项与另外4个展开项共用页0，其判断页 prompt=19,288、completion=1,617、total=20,905；不能精确拆成只属于基础4项的 token，不作按项均摊。新页仅含保留4项，判断20,025，加本次新准备7,628=27,653。这个相关页比较不证明同分母总成本下降；旧准备缓存历史成本不在该旧run账本。大例362,384是旧历史整份成本，本轮未产生大例新成本。

# 门禁、停止点与交回 Claude
- 小例已通过 PUT form 的 preview_run_id 关联到该正规草稿。GET encounter-trial-readiness（指定新版本和小例run）返回 trial_valid=true、reason=null、can_approve=true、approved=false、approval=null；publish_reason=encounter_trial_run_required。尚未写 approval、last_dryrun_run_id 或 dryrun_approved_at；这是既有发布审批尚未完成，不能用技术 trial_valid 冒充事实/出处批准。
- 本轮未执行 encounter-trial-approval / publish。退场 SELECT：旧版 is_published=1，新版 is_published=0；批量仍固定旧版，相关在跑任务=0。
- 用户指定的停止条件已触发于第一份真实试跑的出处核对，故第二、第三次没有 run_id，20项覆盖/临时医嘱真实结果/≥80%稳定性未验证。不能写成“步骤1–7和三次试跑全部完成”。
- Now：保留候选、草稿、唯一试跑及本报告，交 Claude 对上述三处事实和出处核对。建议不发布；本轮不继续调内容、不修代码、不更换模型、不追加实验。后续如何处理这些原有内容缺陷由主会话决定后另行通知。
- Later：问题处理后如仍沿用同一业务口径，再安排缺失的大例及稳定性验证；批准后另行通知发布。两台测试机仍不在本轮范围。Not needed：新建技能、去重/合并机制、改证据门、扩量基准。
- 回退/退出：当前生产发布位置和批量pin未变，无需回滚代码或数据；保留草稿/候选未发布即可，不删除历史记录。本报告是本轮唯一工作区新增交付文件，不提交；临时核对材料位于 /tmp/ppi-*.json、/tmp/ppi_*.py，关键原始回执仍保存在本机数据库。

NOT_READY（新版本已生成且预览计数符合预期，但小例确认存在出处错配和沿用旧免评错误，按停止条件未启动后两次试跑；不建议发布，待 Claude 核对事实与出处）

# 第三步：大例稳定性与发布

大例两次均完成 5 条基础医嘱、20 项，硬失败为零；但相同实送输入下仅 13/20 项标签一致（65%），低于约定的 80%，本轮不发布。
单份仍发布 08357c6f，批量仍发布 c1ef9557 并固定该旧单份版本；候选 79f8eb84、草稿及两次新运行保留。
因此没有进入试跑批准、发布或发布后的批量小样；停止原因是本轮稳定性未达标，不是上一轮已获主会话认可的原有准确率问题。

## 授权、边界与开工复核

- 本轮执行用户给定的第三步；Claude 已按 R7 核对小例 `ddb14ec8-fa94-4eb7-894d-48ba2b01660b`，确认上一轮三处内容问题原本存在，按 R34 只记录，不据此阻断本次发布。用户已授权目标内连续执行及按推荐处理决策；本轮没有改变业务口径或验收门槛。
- 工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`，main，开工及退场 HEAD 均为 `e393eef971c55156efc75f0029a138ab204ff1c2`。原有四份 tracked 修改未动；未改代码、模型路由或参数，未 commit、连接两台测试机或部署。
- SELECT 复核：单份 `d4898708-9617-402f-8d56-159197c6c4ce` 发布 `08357c6f-e9ef-4354-abc0-7ccac21f484d`；候选 `79f8eb84-7731-4a6c-b374-150328d43a94` 未发布，来源草稿 `4e227f72-eb6b-4d0c-9535-814122dc78e7`，revision=31 / applied；批量 `b07cb1f2-2607-44f8-833e-7ccecc707034` 发布 `c1ef9557-b019-4000-a449-ddae9ef5fa3a`，固定旧单份。相关 queued/running/cancel_requested=0，无需处理现场漂移。
- 已复查现行创建协议、能力来源索引、本任务方案第七节及真实 owner：`api/v1/skill_test.py:626` 的 preview-stream、`services/patient_record_publish_service.py` 的 readiness/approval、`api/v1/skills.py:3408` 的 publish，以及 `services/authoring_record_batch_service.py` 的派生与自动跟随。沿已确认路径复用，不创建新机制。

## 两次真实试跑与输入同一性

| 运行 | run_id | 状态 / 耗时 | 对象 / 项目 | 硬失败 |
| --- | --- | --- | --- | --- |
| 大例第1遍 | `8b039221-6e2e-4a78-9ec4-45d9d743f3a3` | success / 36.215s | 5 / 20 | 0 |
| 大例第2遍 | `2fc7ae89-2d8e-4c80-829c-d41d1dd85d39` | success / 36.433s | 5 / 20 | 0 |

- 两次均为正规 `POST /api/v1/skill-editor/d4898708-9617-402f-8d56-159197c6c4ce/versions/79f8eb84-7731-4a6c-b374-150328d43a94/preview-stream`，run_purpose=studio_eval。输入 `encounter_id=8c09c370-9985-407d-9374-3385b674d445`、`version_id=605e53a4-b45b-445d-9779-c725afbc0909`，input_files=[]、runtime_options={}；由现有本机后端调用模型。对照旧运行 `1c9540fc-e8cf-4142-996c-747a16d1878d`。
- 同一请求体（按键排序、紧凑 JSON）SHA256 `25fa251438d4578f5c653d3a62f99b00e721f4c4c27c405e9b9aba348f63a057`；两次保存的 general_input/input_files/input_text 及非宿主 options 相同。inputs_json 的唯一变化为后端生成的 `options._reference_trial.run_id`，不是用户输入变化。
- 版本内容 hash 均为 `0f5695a933df9617cd53405a1525cd3bc567c07e1c6ea1e3d06a5a7bf4b11593`；三个判断页的实际 request.messages 逐页完全相同、manifest.messages_hash 相同、最终 U 相同。病程准备 plan_hash/result_hash 相同，第二遍复用第一遍准备结果。故这次 65% 是相同判断输入的重复标签稳定性，不是不同材料之间的对比。
- 全部真实调用审计模型为 qwen3.6-35b-a3b，路由 config_version=111；temperature=0.3、top_p=0.95、thinking=disabled、max_tokens=16384，未改配置；HTTP 均为 200、retry_index=0，无判断补问。

## 每次检查 1–2：分母、实送材料与硬失败

两次均独立读取同一冻结病历，重新 enumerate_source_rows，再逐一 detail_original 读回下列五条。对象集合与 coverage_snapshot.object_ids 完全相等；items 恰为五个 object_id × 原四个 check_id，20/20 无重复、无漏项；V_MEDICATION 对象为 0。
| 基础 detail_id | object_id | 真实来源 / 原文状态 |
| --- | --- | --- |
| `QFQMPtZn3j` | `rs_69faf93d87bd844efdb0dde4059ef9e5` | TEMPORARY_ORDER / transcribed |
| `RG0n2RvSM2` | `rs_e3e5bcc9e873efdda5028b4115ea9d7f` | LONGTERM_ORDER / transcribed |
| `Sz57Aur6FR` | `rs_2989f5e360f1560970a7db191c42a1a0` | LONGTERM_ORDER / transcribed |
| `qS3W1UeYkG` | `rs_df7720b5fe38c636e35f6006f3e84659` | LONGTERM_ORDER / transcribed |
| `zFQvfY0slB` | `rs_30cdfb5aef7ab645c885843f4c77dd75` | LONGTERM_ORDER / transcribed |

- 来源为 4 条 LONGTERM_ORDER、1 条 TEMPORARY_ORDER；不是把五条合为一疗程，也未删除同名基础医嘱。每遍 completion 的 submitted/addressed/resolved=20，host_missing/rejected/uncompleted=0，not_checked=0。
- 两遍均 source_enumeration.complete=true、preparation_complete=true；CASE_INFO source_set 1/1、全部用药 source_set 350/350，verified_members 与 members 相等；originals expected/read=351/351、missing=0。
- 每遍判断分页为 8+8+4 项。每页送达 CASE_INFO 1、MEDICATION 102、V_MEDICATION 248，共 351 条来源；每条 text 与冻结 snapshot unit 的 start/end 原文逐一比较相等。页0/1各2个 target_row、页2有1个 target_row，其余行仅 background_row；全部 V_MEDICATION（含选中 PPI 的14条展开）只作背景。
- 每遍病程准备覆盖 18 个原区间 / 18 份 physical_units，planned/acquired/completed/response_processed=7,486 字；outcome_unknown/capacity_blocked=0；实际准备3段，两遍 result_hash 相同。
- 原四方面 references（含 confirmed_scope）与旧版本逐值相同。每一判断页都送达原范围去重并集56/56段，按 document_id/chunk_id/start/end 与原 confirmed_scope 对齐，56个原文 SHA256 全部相等；每页另有 local_rule 17、rule 9、narrative 3。未把其他资料或改写文本冒充原范围。
- 两遍每页 validate_resource / validate_manifest / validate_delivery 均通过，real_trial_audits 均通过；item.hard_failures 总数均0。材料和技术门通过不代表内容正确。

| 页 | 项数 | 最终 U（两遍相同） | 第一遍 manifest_hash | 第二遍 manifest_hash |
| --- | --- | --- | --- | --- |
| 0 | 8 | 37082 | `27e47fe84daa7fadf309ce30ce8f8f2f4207ef22a9c82a44c01ae9e22949abc4` | `fb89ba109ca2b5a28ae20bf31b5fc6ad0b4fa773bdc3b137ea04e01af7f6de4c` |
| 1 | 8 | 37071 | `610dfcff2f10b0cdf51ca716686cb2390ddf99561a2bffaa7827bc9f6c204608` | `bed9cb1f0e904ca0ac8cfaff12bdba8fe69d400591cb61316ca3418c05f88586` |
| 2 | 4 | 36336 | `80dfc47e6ba5dd39be09d38db60f0cb1a60f46dbde212fa764b2b82fa8c759f0` | `16019beab98ac9fc351e291c30b3314a6e347f4fe4427cd9f05cdde7192aac62` |

证据细节警告保留，与标签和硬失败分开：
| 警告 code | 第一遍记录数 | 第二遍记录数 |
| --- | --- | --- |
| basis_extra_fields_ignored | 2 | 1 |
| evidence_bound_to_other_check | 2 | 1 |
| literal_claim_unverified | 10 | 10 |
| literal_quote_unverified | 11 | 2 |
| object_original_basis_missing | 14 | 3 |
| reference_original_basis_missing | 8 | 10 |

第一遍20/20项涉及警告（共47条），第二遍17/20项涉及警告（共27条）；未抹掉或降级这些条目。理由内编号按涉及项数：两遍均 rs_=0/20、E编号=5/20、check_=0/20。

## 每次检查 3：基础 detail_id × check_id 对照及两遍稳定性

标签原值保留：issue=有问题，no_concern=未见问题，manual_required=需人工，not_applicable=不适用。下表仅比同一保留基础行；旧整组内部不一致的情况另列，旧标签不当正确性金标。
| 基础 detail_id | check_id / 方面 | 旧基础行 | 新版第一遍 | 新版第二遍 |
| --- | --- | --- | --- | --- |
| `QFQMPtZn3j` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | not_applicable | not_applicable |
| `QFQMPtZn3j` | `check_18850ed9100072d361894fc2` / 适应证 | issue | no_concern | no_concern |
| `QFQMPtZn3j` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | not_applicable | not_applicable | not_applicable |
| `QFQMPtZn3j` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | not_applicable | not_applicable |
| `RG0n2RvSM2` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | no_concern |
| `RG0n2RvSM2` | `check_18850ed9100072d361894fc2` / 适应证 | no_concern | no_concern | no_concern |
| `RG0n2RvSM2` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | no_concern | no_concern | not_applicable |
| `RG0n2RvSM2` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | no_concern | not_applicable |
| `Sz57Aur6FR` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | no_concern |
| `Sz57Aur6FR` | `check_18850ed9100072d361894fc2` / 适应证 | no_concern | no_concern | no_concern |
| `Sz57Aur6FR` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | manual_required | manual_required | no_concern |
| `Sz57Aur6FR` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | manual_required | manual_required | manual_required |
| `qS3W1UeYkG` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | no_concern |
| `qS3W1UeYkG` | `check_18850ed9100072d361894fc2` / 适应证 | issue | no_concern | no_concern |
| `qS3W1UeYkG` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | manual_required | no_concern | not_applicable |
| `qS3W1UeYkG` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | manual_required | not_applicable |
| `zFQvfY0slB` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | no_concern |
| `zFQvfY0slB` | `check_18850ed9100072d361894fc2` / 适应证 | no_concern | no_concern | no_concern |
| `zFQvfY0slB` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | manual_required | no_concern | not_applicable |
| `zFQvfY0slB` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | no_concern | not_applicable |

两次同标签 **13/20=65%**，要求≥80%（至少16/20），差3项，**未达标**。按方面：适应证5/5、剂量频次5/5、静脉转口服2/5、疗程1/5。

7个不一致项：
| 基础 detail_id | 方面 | 第一遍 → 第二遍 | 核对到的直接变化 |
| --- | --- | --- | --- |
| `Sz57Aur6FR` | 疗程 | manual_required → no_concern | 同为7天预防性用药；第一遍以缺疗程上限/停药依据转人工，第二遍称常规范围内而判正常。 |
| `zFQvfY0slB` | 静脉转口服 | no_concern → not_applicable | 第二遍把实际长期 qd、4月7–13日的目标原行称作“单次临时”。 |
| `zFQvfY0slB` | 疗程 | no_concern → not_applicable | 同一长期跨日医嘱被视为“已确认单次”。 |
| `RG0n2RvSM2` | 静脉转口服 | no_concern → not_applicable | 第二遍把实际长期 qd、4月13–14日原行称作“单次临时”。 |
| `RG0n2RvSM2` | 疗程 | no_concern → not_applicable | 同上，未按原行起止核疗程。 |
| `qS3W1UeYkG` | 静脉转口服 | manual_required → not_applicable | 实际为长期 qd、4月13–14日，第二遍以临时/短期/无口服对比免评。 |
| `qS3W1UeYkG` | 疗程 | no_concern → not_applicable | 第二遍把临时、短期及单次混同，免评。 |

第二遍这三条长期医嘱实际已在对应判断页以 E0042、E0278、E0299 target_row 送达，原文有 qd 和起止日期；临时基础行是另一对象 QFQMPtZn3j / E0018（频次“临时”、有执行日期）。现场证据支持“相同材料下，模型对单次/连续用药及免评条件的判断摇摆”，未发现对象枚举或实送丢失。尚未通过实验区分提示表达、同页上下文干扰等更深成因，不据此改代码或调模型。

旧组内本已不一致的8个组×方面，单列如下；不取多数、不强行对齐新结果：
| 基础 detail_id | 方面 | 旧组标签集合（基础+展开） |
| --- | --- | --- |
| `RG0n2RvSM2` | 适应证 | no_concern×1、issue×1 |
| `RG0n2RvSM2` | 疗程 | no_concern×1、manual_required×1 |
| `Sz57Aur6FR` | 疗程 | manual_required×4、no_concern×3 |
| `Sz57Aur6FR` | 静脉转口服 | manual_required×1、not_applicable×4、no_concern×2 |
| `qS3W1UeYkG` | 适应证 | issue×1、no_concern×1 |
| `qS3W1UeYkG` | 疗程 | manual_required×1、not_applicable×1 |
| `zFQvfY0slB` | 疗程 | manual_required×2、not_applicable×3、no_concern×2 |
| `zFQvfY0slB` | 静脉转口服 | not_applicable×6、manual_required×1 |

其他新旧变化的内容与出处复核记录：
- 适应证 QFQMPtZn3j、qS3W1UeYkG：旧基础行 issue，两遍均 no_concern。旧理由本身已提到同期硫酸氢氯吡格雷/抗血小板，但又因“护胃”笼统而判有问题；两次新理由转按抗血小板背景支持预防适应证，引用对象/背景和本地规则。此处记录标签与依据变化，不把旧 issue 当金标，也不据自动结论率变高宣称准确率变高。
- 剂量 QFQMPtZn3j：旧 no_concern，两遍 not_applicable；新理由均基于“单次临时”。原文为频次临时、有执行日期；是否满足业务上的真正单次，不在本轮自动裁成临床正确。
- 旧 Sz57Aur6FR/zFQvfY0slB/RG0n2RvSM2/qS3W1UeYkG 的静脉转口服与疗程结果本已存在免评、转人工或组内分歧；两遍的新理由、basis（含 wire_ref/source_ref/unit_id/locator/quote）及警告均保存可回读，没有改旧结果或给替代标签。完整逐项对照保存在本机临时审计文件，原始回执在 general_runs 与 workflow_v2_iteration_items。
- 小例上一轮发现的错选剂量依据、疗程引文错绑、C3旧免评继续作为既有准确率问题记录，按本轮 Claude 代确认不构成阻断。这次不发布仅需稳定性65%这一项就已成立，无需重新以这些旧问题设门槛。

## 每次检查 4：自动结论率

| 口径 | automatic / expected | manual_required | not_applicable | not_checked | 证据警告项 |
| --- | --- | --- | --- | --- | --- |
| 旧版同一5条基础行 | 11/20=55% | 4 | 5 | 0 | 未将旧整份警告混作新分母 |
| 新版第一遍 | 14/20=70% | 3 | 3 | 0 | 20/20 |
| 新版第二遍 | 10/20=50% | 1 | 9 | 0 | 17/20 |
| 旧版整份混合口径（仅历史） | 46/76≈60.5% | 不用于新分母 | 不用于新分母 | 0 | 不用于新分母 |

automatic 只计 issue+no_concern，未把 not_applicable、需人工或删掉的56个展开检查项算自动完成。第二遍相对旧同分母少1/20（-5个百分点），相对第一遍少4/20（-20个百分点）：3个长期医嘱共5项原自动结论变成免评，Sz57Aur6FR疗程1项由人工变自动，净减4项；另1项由人工变免评不改变自动数。下降在逐项标签上可解释，但其免评依据与原文不符，不能作为已消除的风险或“准确率先停”的豁免；本轮已因稳定性失败停止。

## 每次检查 5：调用、token、缓存与成本

| 运行 | 阶段 | 实际 HTTP 调用 | prompt | completion | total |
| --- | --- | --- | --- | --- | --- |
| 第1遍 | narrative_prepare/v1 | 1 | 8,213 | 356 | 8,569 |
| 第1遍 | check_packet_v2 | 3 | 102,163 | 5,912 | 108,075 |
| 第1遍 | 合计 | 4 | 110,376 | 6,268 | 116,644 |
| 第2遍 | narrative_prepare/v1 | 0 | 0 | 0 | 0 |
| 第2遍 | check_packet_v2 | 3 | 102,163 | 6,087 | 108,250 |
| 第2遍 | 合计 | 3 | 102,163 | 6,087 | 108,250 |

- 本轮两遍共7次模型HTTP调用、224,894 token（prompt=212,539，completion=12,355）；全部200，unknown/inflight=0、HTTP重试0、判断补问0。background_mode=all，背景选择调用0。供应商 cached_prompt_tokens 全为 null，缓存命中量及金额未知，不估算费用；助手会话计费额度工具未提供。
- 病程准备：第一遍 new_calls=1 / reused_segments=0，第二遍 new_calls=0 / reused_segments=1；相同 result_hash `ee952c388f2f53435daa291a1149bb3621d1e3e04ae5cd22ce30c0c0127dfed2`，第二遍不是再次调用病程模型。两遍判断三页均真实重新调用。
- 每页最终 U 为37,082 / 37,071 / 36,336，output reserve=16,384，reserved=53,466 / 53,455 / 52,720，均低于输入预算47,616加输出预留；未按19→5对象比例估算。第一遍病程 U=10,472。
- 整份对比：旧混合19对象/76项、10判断页，账本362,384 token；新5对象/20项、3判断页，两次分别116,644（少245,740，约67.8%）和108,250（少254,134，约70.1%）。第二遍不含新病程调用，不能把它与第一遍差额全归于对象减少；token减少也不证明结论稳定或正确。
- 同一保留基础行：旧20项分布在页0/1/7/8，这四页共32项（其中12项为展开），实际146,623 token；无法从混合页精确分离仅基础20项的成本。新判断仅20项，第一遍判断108,075，第二遍108,250；第一遍另有病程8,569。只列相关页实数，不按项均摊，不声称获得同分母纯基础总成本降幅。

## 发布决定、批量现状与退场

| 条件 | 结果 | 发布决定 |
| --- | --- | --- |
| 覆盖正确 | 两遍均5基础对象、20/20；4长期+1临时；展开对象0 | 通过 |
| 实送材料 / 硬失败 | 完整性与哈希通过；硬失败均0 | 通过 |
| 两遍标签一致率≥80% | 13/20=65% | 不通过，停止 |
| 自动结论率无无法解释下降 | 70% / 50%，旧同分母55%；第二遍因长期误免评下降 | 已定位标签原因，不能据此视为通过 |

- 未调用 encounter-trial-approval 或 POST /skills/{id}/publish；没有复用/复制旧批准。本轮不选择批准试跑，因为发布条件不成立。若后续再获准发布，优先使用 Claude 已实核事实和出处的小例 ddb14ec8；仍须重新 GET encounter-trial-readiness，并由该真实run生成审批，不能以本轮技术检查替代门禁。
- 未进入“发布后自动批量跟随”步骤，也未启动批量小样；未手改批量 DSL。本轮因此没有新 child_run 可用于证明79f8eb84跟随，也不将旧批量仍pin旧版判为自动跟随失败（没有触发发布）。
- 退场 SELECT（2026-11-13 00:42:56.102439+08:00）：候选 is_published=0、last_dryrun_run_id=NULL、dryrun_approved_at=NULL，无 encounter_trial_approval，批准审计事件0，authoring_meta.record_batch_entry=NULL；草稿仍revision31/applied。单份仍08357c6f；批量最新及已发布版本仍c1ef9557，generated_record_batch_child核验仍固定08357c6f。相关在跑任务0。
- 当前无发布状态变化，无需回滚；两次试跑与审计记录保留。本轮唯一工作区写入是在此报告末尾追加本节；临时审计脚本/结果均在 /tmp，未改其他用户文件。
- 回退锚点：如果未来已发布本候选后需要恢复，通过现有 `POST /api/v1/skills/d4898708-9617-402f-8d56-159197c6c4ce/publish`（version_id=08357c6f-e9ef-4354-abc0-7ccac21f484d）或 `/rollback`（target_version同上）恢复旧单份；再 SELECT 核对批量回到 `c1ef9557-b019-4000-a449-ddae9ef5fa3a`、节点pin及frozen_dependencies均指向08357c6f。回滚接口本身不保证批量自动处理，不得只回单份就宣称完成；必要时用现有批量发布/回滚接口恢复c1ef9557，不能手改DSL。本轮未执行任何回退写入。
- Now：本节交回主会话，保留候选但不发布；事实是“技术覆盖通过、难例重复标签稳定性未通过”。Later：由主会话按现有准确率授权决定是否另立内容调整/再次验证任务；本轮不再试跑。Not needed：换模型、改平台门、扩大样本、部署两机。

可复核证据：两次 general_runs 原始输出/输入/快照、workflow_v2_iteration_items 的冻结判断请求与 manifest、llm_call_audit；本机辅助摘要 `/tmp/ppi-large1-audit.safe.json`、`/tmp/ppi-large2-audit.safe.json`、`/tmp/ppi_step3_input_identity.safe.json`、`/tmp/ppi_step3_stability.safe.json`、`/tmp/ppi_step3_exit.safe.json`。这些临时文件不是生产链的替代证据；以落库原记录为准。

NOT_PUBLISHED（大例两次同输入20项标签仅13项一致，稳定性65%低于80%；未批准、未发布、未触发批量跟随或批量小样，现有发布与批量固定版本保持旧版）


# 第四步：发布与批量跟随

## 决定依据与旧版基线复算

本轮执行 Claude 已获用户授权的本机发布决定：本次只解决基础医嘱重复判定；准确率与稳定性工作按用户既有决定暂停。先独立复算旧版基线，若达到80%则停止发布；实际为 **12/20=60%**，未推翻主会话决定。新版两遍65%仍低于80%，此限制保留，不写成稳定性达标，也不能据两次观测证明普遍“不会回归”。

数据口径：只取用户指定的5个基础 object_id × 原4个 check_id，共20个唯一键。第一遍读取 `1c9540fc-e8cf-4142-996c-747a16d1878d` 的 `general_runs.output_object_json.items`；第二遍 `4f979ab8-c352-4a16-82a4-7f4fb10f6a59` 根报告为空，读取 `workflow_v2_iteration_items` 中 profile=per_check_packet/v2 的 `result_json.submission.output_object.items`，未使用模型原始文本代替宿主标签。两遍都绑定08357c6f，键集合完全一致，无重复、漏项。第二遍10页均success，共76项，逐页common_result_exit签封验签通过；其根运行状态是failed，仅将已封存逐项结果用于标签对比，绝不称为整份成功。第二遍多一句输出说明要求，故这是旧版近同输入历史对照，不是严格相同输入的稳定性实验。

| 基础 object_id | check_id / 方面 | 旧第1遍 | 旧第2遍 | 相同 |
| --- | --- | --- | --- | --- |
| `rs_69faf93d87bd844efdb0dde4059ef9e5` | `check_18850ed9100072d361894fc2` / 适应证 | issue | no_concern | 否 |
| `rs_69faf93d87bd844efdb0dde4059ef9e5` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | manual_required | 否 |
| `rs_69faf93d87bd844efdb0dde4059ef9e5` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | not_applicable | 是 |
| `rs_69faf93d87bd844efdb0dde4059ef9e5` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | not_applicable | not_applicable | 是 |
| `rs_e3e5bcc9e873efdda5028b4115ea9d7f` | `check_18850ed9100072d361894fc2` / 适应证 | no_concern | no_concern | 是 |
| `rs_e3e5bcc9e873efdda5028b4115ea9d7f` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | 是 |
| `rs_e3e5bcc9e873efdda5028b4115ea9d7f` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | not_applicable | 是 |
| `rs_e3e5bcc9e873efdda5028b4115ea9d7f` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | no_concern | not_applicable | 否 |
| `rs_2989f5e360f1560970a7db191c42a1a0` | `check_18850ed9100072d361894fc2` / 适应证 | no_concern | no_concern | 是 |
| `rs_2989f5e360f1560970a7db191c42a1a0` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | 是 |
| `rs_2989f5e360f1560970a7db191c42a1a0` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | manual_required | not_applicable | 否 |
| `rs_2989f5e360f1560970a7db191c42a1a0` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | manual_required | no_concern | 否 |
| `rs_df7720b5fe38c636e35f6006f3e84659` | `check_18850ed9100072d361894fc2` / 适应证 | issue | no_concern | 否 |
| `rs_df7720b5fe38c636e35f6006f3e84659` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | 是 |
| `rs_df7720b5fe38c636e35f6006f3e84659` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | not_applicable | 是 |
| `rs_df7720b5fe38c636e35f6006f3e84659` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | manual_required | not_applicable | 否 |
| `rs_30cdfb5aef7ab645c885843f4c77dd75` | `check_18850ed9100072d361894fc2` / 适应证 | no_concern | no_concern | 是 |
| `rs_30cdfb5aef7ab645c885843f4c77dd75` | `check_0c95012357a1ec58fe8730b2` / 剂量频次 | no_concern | no_concern | 是 |
| `rs_30cdfb5aef7ab645c885843f4c77dd75` | `check_9d2f9ba8ade82f5e66060a2d` / 静脉转口服 | not_applicable | not_applicable | 是 |
| `rs_30cdfb5aef7ab645c885843f4c77dd75` | `check_493a0e74ece74d94b96aaf7c` / 疗程 | manual_required | no_concern | 否 |

分方面一致数：适应证3/5、剂量频次4/5、静脉转口服4/5、疗程1/5，合计12/20；旧版8项不一致中，疗程4项、适应证2项、剂量频次1项、静脉转口服1项。按同分母 automatic=issue+no_concern，旧两遍均11/20=55%；manual_required分别4、1，not_applicable分别5、8。这是标签复算，不是正确率参照。

## 发布前现场复核

- SELECT时间：2026-11-13 00:49:49.578121+08:00。单份仍发布 `08357c6f-e9ef-4354-abc0-7ccac21f484d`；候选 `79f8eb84-7731-4a6c-b374-150328d43a94` 未发布，无本版本批准；批量 `b07cb1f2-2607-44f8-833e-7ccecc707034` 仍发布 `c1ef9557-b019-4000-a449-ddae9ef5fa3a`，节点pin与frozen_dependencies均固定08357c6f。相关queued/running/cancel_requested=0。
- 工作区main，HEAD=`e393eef971c55156efc75f0029a138ab204ff1c2`；8000监听进程cwd均是本主仓。沿既有readiness→approval→publish和批量自动派生机制；不改技能内容、平台代码、模型路由、生成参数或批量DSL。原有4份tracked修改未动。
- 批准选小例 `ddb14ec8-fa94-4eb7-894d-48ba2b01660b`：它是该候选精确版本真实完成的1对象/4项试跑，且主会话已经按R7核对事实和出处、按R34记录既有内容问题；不是拿大例65%冒充稳定性合格。现场GET readiness返回trial_valid=true、can_approve=true、reason=null、approved=false、publish_reason=encounter_trial_run_required。新审批仍须由此真实run生成，不复制旧批准。
- 已读创建协议和能力来源索引，授权和接线方案沿本任务既定决定执行；本节先记录已完成基线与现场检查，再执行发布，后续结果继续追加。

## 正规批准、发布与批量自动跟随

- POST encounter-trial-approval返回成功，审批run=`ddb14ec8-fa94-4eb7-894d-48ba2b01660b`，审计事件=`cf0b3e66-67f6-4685-b41e-59b495bedc47`，scope=record_facts_and_source_locations；重新GET readiness为trial_valid=true、approved=true、publish_reason=null。批准生成于2026-11-13 00:50:43+08:00；未复制旧批准。
- POST `/api/v1/skills/d4898708-9617-402f-8d56-159197c6c4ce/publish`，version_id=79f8eb84-7731-4a6c-b374-150328d43a94，返回status=published、warnings=[]；随后SELECT确认单份唯一已发布版本是79f8eb84。
- 发布后SELECT（2026-11-13 00:51:00.152567+08:00）：批量同一skill_id下自动新增并发布 `9e3d62d1-9ae6-460a-a415-dbdc95f3af49`，旧c1ef9557的is_published=0。check_records.body.check_record.config.skill_version_id及frozen_dependencies.skills.check_record.skill_version_id均为79f8eb84；generated_record_batch_child核验通过，content_hash=`0f5695a933df9617cd53405a1525cd3bc567c07e1c6ea1e3d06a5a7bf4b11593`。新单份authoring_meta.record_batch_entry回指同一批量skill_id、新批量version_id和single_version_id=79f8eb84，editor_url也含新批量版本。不是只生成草稿，未手改DSL。

## 发布后的批量入口真实小样

- GET `/api/v1/skill-runs/batch-check/readiness`（skill_id=d4898708、skill_version_id=79f8eb84）返回ready=true、wrapper_version_id=9e3d62d1。随后只启动一次正规 `POST /api/v1/skill-runs/batch-check`，trial=false；encounters仅含指定encounter `b97c05dd-9440-428a-a08e-26df74db533e` / record version `eeb87d84-c982-499b-952c-a6331d303e6c`，focus为空、general_input={}。未走预览冒充已发布批量入口。
- 父运行 `2573a99f-af53-41b2-bc11-afee26fdf912`：success，批量版本 `9e3d62d1-9ae6-460a-a415-dbdc95f3af49`，耗时13.529s；唯一子运行 `fcdbe9ea-ff91-40a9-b0b9-c459cd6029cb`：success，skill_version_id=`79f8eb84-7731-4a6c-b374-150328d43a94`，run_purpose=production_review，耗时13.367s。父逐份账本1/1 success，child_run_id与实际子运行对应。
- 子报告coverage_snapshot仅1个对象 `rs_86044ba6232e998f9d8db816a80c4187`；items恰好该对象×原4个check_id，键唯一、无漏项。encounter_ref与指定版本一致，报告签封和原输入绑定验签通过。completion.complete；expected/addressed/resolved/model_submitted=4，host_missing/rejected/uncompleted=0；hard_failures=0。

| 方面 | check_id | 标签原值 |
| --- | --- | --- |
| 适应证 | `check_18850ed9100072d361894fc2` | issue |
| 剂量频次 | `check_0c95012357a1ec58fe8730b2` | no_concern |
| 静脉转口服 | `check_9d2f9ba8ade82f5e66060a2d` | not_applicable |
| 疗程 | `check_493a0e74ece74d94b96aaf7c` | manual_required |

- 自动结论率=issue+no_concern=2/4=50%；manual_required=1、not_applicable=1、not_checked=0。该小样证明版本跟随及检查单位生效，不是重新验收临床准确率或稳定性。
- 4/4项带证据细节警告，共7条：literal_quote_unverified=2、reference_original_basis_missing=3、literal_claim_unverified=2。原结果与警告保留，不将“硬失败0”写成“出处全部正确”。
- 本轮业务模型实际HTTP调用1次，qwen3.6-35b-a3b，HTTP200，retry_index=0；prompt=18,764、completion=1,420，合计20,184 token。供应商cached_prompt_tokens=NULL，缓存命中量与金额未知；助手会话额度无可用计费工具，不估算。批准和发布没有额外模型调用。

## 回退锚点（记录方案，未执行）

回退按两个现有接口依次恢复，不能只恢复单份就宣称批量也恢复。先确认这两个技能相关运行已结束；本轮退场为0。
1. 单份：`POST /api/v1/skills/d4898708-9617-402f-8d56-159197c6c4ce/rollback`，JSON body：`{"target_version":"08357c6f-e9ef-4354-abc0-7ccac21f484d","rollback_reason":"恢复基础医嘱版本发布前状态"}`。
2. 再将同一批量入口恢复到原精确版本：`POST /api/v1/skills/b07cb1f2-2607-44f8-833e-7ccecc707034/rollback`，JSON body：`{"target_version":"c1ef9557-b019-4000-a449-ddae9ef5fa3a","rollback_reason":"随单份恢复原固定批量版本"}`。
3. SELECT回读两技能各自唯一is_published=1应分别为08357c6f、c1ef9557；回读c1ef9557的check_records.body.check_record.config.skill_version_id和frozen_dependencies.skills.check_record.skill_version_id均应为08357c6f，旧单份authoring_meta.record_batch_entry.version_id应为c1ef9557。接口拒绝就报告门禁，不能手改DSL或绕门。
- 现场只读确认：旧08357c6f的真实trial `3d6ef26a-325d-4a56-a117-d55b8003bd76` readiness仍trial_valid=true、approved=true、publish_reason=null；旧c1ef9557仍存在，generated_record_batch_child核验指向08357c6f。上述是保留锚点及只读检查，未实际回滚，也未宣称执行过回退验收；单份rollback本身不会自动调用批量跟随，因此明确记录第二步批量rollback。

## 退场与本轮范围

- 退场SELECT时间：2026-11-13 00:52:33.596130+08:00。单份唯一已发布=`79f8eb84-7731-4a6c-b374-150328d43a94`；批量唯一已发布=`9e3d62d1-9ae6-460a-a415-dbdc95f3af49`；相关queued/running/cancel_requested=0。旧版、原批量、候选来源草稿及历史试跑均保留。
- Now完成：独立复算旧版12/20=60%→重新生成本版本批准→本机发布→批量自动新增且发布→一份已发布批量入口小样成功。用户本机的单份和批量入口现在都只按基础医嘱独立检查，展开记录作背景。
- Later：原有准确率与稳定性问题，按用户暂停决定留给主会话后续工作；新版大例13/20=65%低于80%仍是事实，本次发布是主会话知悉限制后的范围决定，不代表该项被修复。
- Not needed：再次调模型/参数、修改平台或技能内容、扩大试跑、连接或部署两台测试机。
- main HEAD仍为e393eef971c55156efc75f0029a138ab204ff1c2；原有4份tracked修改的内容hash逐份不变。未改代码、未commit、未连接测试机或部署；本轮仓库唯一写入为在本报告末尾追加第四步。所有DB写入由批准、发布/自动派生及这一次批量小样现有接口完成，无直接SQL更新。
- 可复核证据以general_runs、workflow_v2_iteration_items、skill_versions和nl_authoring_events落库记录为准；本机辅助摘要：`/tmp/ppi_step4_baseline.safe.json`、`/tmp/ppi_step4_preflight.safe.json`、`/tmp/ppi_step4_approval.safe.json`、`/tmp/ppi_step4_approved_readiness.safe.json`、`/tmp/ppi_step4_publish.safe.json`、`/tmp/ppi_step4_after_publish.safe.json`、`/tmp/ppi_step4_batch_start.safe.json`、`/tmp/ppi_step4_batch_audit.safe.json`。

PUBLISHED_LOCAL（79f8eb84已在本机正规批准并发布；批量9e3d62d1已自动发布且节点pin/冻结依赖跟随；真实批量小样子运行79f8eb84成功，1对象/4项、硬失败0。新版65%稳定性限制及证据细节警告如实保留；两台测试机未连接、未部署）
