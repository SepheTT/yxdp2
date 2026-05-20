# Chart-QC 0519 Selector Baseline (Phase 0.5)

Generated: `2026-05-20` on branch `codex/chart-qc-0519-selectors-gates`, after rebasing onto `origin/main` (`b7eacd35`).

## PHI Boundary

- Sample names are abstract ids only: `sample_small`, `sample_medium`, `sample_large`.
- This document and the companion JSON do not include real source paths, original filenames, patient identifiers, case ids, file ids, or LLM rationale text.
- Internal run ids are kept so the local database can reproduce the aggregate numbers.
- Persisted trace in this runtime does not expose `prompt_chars`; this baseline uses DB token counts plus a selector context-char dry-run as the prompt-size proxy.

## Verdict

Proceed to Phase 1 selector implementation. No abort condition fired.

- Unit outcome coverage is `68/68` for all three samples.
- Large-bucket selector seed hit rate is `52/55` semantic rules (`94.5%`), above the `50%` gate.
- No bucket is below `40%` seed hit rate.
- Conservative selector context reduction estimate is `44.9%` to `48.7%`; large bucket is `48.7%`.
- E2E theoretical upper bound estimate is `23.2%` to `27.1%`, above the `10%` abort gate.

## Sample Metrics

| sample | run id | pages | chars | sections | e2e s | parse s | extract s | reasoning s | retrieval s | unit outcomes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `sample_small` | `d03e34c7-5b33-41e1-9351-906eb5b03e7b` | 17 | 21020 | 25 | 561.7 | 17.9 | 151.8 | 372.6 | 18.3 | 68/68 |
| `sample_medium` | `74079237-00ca-443c-8538-a90ebfa131a5` | 24 | 37402 | 28 | 541.3 | 25.6 | 119.5 | 384.6 | 11.0 | 68/68 |
| `sample_large` | `62ee596f-2f6b-4d6f-9135-321bd732da58` | 48 | 67078 | 54 | 671.0 | 44.0 | 185.2 | 427.5 | 13.6 | 68/68 |

## LLM Audit

| sample | total calls | total prompt tokens | total completion tokens | reasoning calls | reasoning prompt tokens | reasoning completion tokens | reasoning accumulated elapsed s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `sample_small` | 36 | 168031 | 61622 | 26 | 147339 | 41717 | 731.1 |
| `sample_medium` | 44 | 238160 | 80704 | 26 | 202753 | 46829 | 738.4 |
| `sample_large` | 59 | 406901 | 108949 | 28 | 344659 | 54322 | 839.7 |

## Selector Dry-Run

Dry-run seed source: rule name, rule group, trigger/check text, plus existing section-schema keywords for the unit section selectors. The reduction estimate is conservative: if any checkpoint in a batch misses, that batch falls back to the original unit section text.

| sample | semantic rules | seed hits | content hits | core-system hits | current context chars | selector context chars | context reduction | e2e upper bound |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `sample_small` | 55 | 38 (69.1%) | 25/34 | 13/21 | 55867 | 30765 | 44.9% | 23.2% |
| `sample_medium` | 55 | 47 (85.5%) | 31/34 | 16/21 | 75032 | 39820 | 46.9% | 27.1% |
| `sample_large` | 55 | 52 (94.5%) | 31/34 | 21/21 | 80273 | 41169 | 48.7% | 26.8% |

## Outcome Distribution

| sample | pass | issue | na | insufficient | skipped | error |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `sample_small` | 9 | 7 | 9 | 43 | 0 | 0 |
| `sample_medium` | 8 | 6 | 6 | 48 | 0 | 0 |
| `sample_large` | 20 | 5 | 4 | 39 | 0 | 0 |

## Rule Result Baseline

Only status labels are recorded here; rationale/reason text is intentionally excluded to avoid leaking chart content. Use the companion JSON for dry-run hit flags and raw result labels.

| rule | lane | name | small | medium | large |
| --- | --- | --- | --- | --- | --- |
| `1.1.1` | `content_qc` | 入院记录完整，既往诊疗情况描述全面、准确 | `insufficient` | `insufficient` | `insufficient` |
| `1.1.2` | `content_qc` | 及时开展入院评估，对入院患者全面、规范查体，特殊部位查体描述清晰、准确 | `pass` | `insufficient` | `insufficient` |
| `1.1.3` | `content_qc` | 既往辅助检查情况全面，无遗漏 | `pass` | `insufficient` | `insufficient` |
| `1.2.1` | `content_qc` | 出院症状、体征、疾病转归等描述清晰、准确 | `insufficient` | `insufficient` | `na` |
| `1.2.2` | `content_qc` | 出院医嘱规范、系统、全面，出院带药用法、用量明确 | `insufficient` | `insufficient` | `na` |
| `1.2.3` | `content_qc` | 预后、复诊、随访等告知事项详细、完整 | `insufficient` | `insufficient` | `na` |
| `1.3.1` | `content_qc` | 入院诊断准确、全面，诊断依据明确，无漏诊或误诊 | `insufficient` | `issue` | `pass` |
| `1.3.2` | `content_qc` | 出院诊断准确、全面，诊断依据明确，无漏诊或误诊，符合疾病转归 | `insufficient` | `insufficient` | `pass` |
| `1.3.3` | `content_qc` | 诊断和鉴别诊断区分准确，诊疗思路清晰 | `insufficient` | `insufficient` | `issue` |
| `1.4.1` | `content_qc` | 穿刺、活检、置管、诊刮等有创性操作符合适应症，获取的标本及组织根据病情及 | `insufficient` | `insufficient` | `insufficient` |
| `1.4.2` | `content_qc` | 病程中完整记录操作过程，与医嘱、出院记录等信息一致 | `insufficient` | `insufficient` | `insufficient` |
| `1.4.3` | `content_qc` | 有充分风险评估，未造成患者明显损害 | `insufficient` | `insufficient` | `pass` |
| `1.5.1` | `content_qc` | 开展术前讨论，术前讨论完成后开具手术医嘱，签署手术知情同意书 | `na` | `insufficient` | `insufficient` |
| `1.5.2` | `content_qc` | 落实手术安全核查制度，手术指征充分，手术风险评估充分，不存在越权手术情况 | `na` | `insufficient` | `insufficient` |
| `1.5.3` | `content_qc` | 麻醉方式、用药等合理，麻醉风险及应对措施评估充分 | `na` | `insufficient` | `insufficient` |
| `1.6.1` | `content_qc` | 治疗方式选择具有循证医学证据，参照国内外最新临床治疗指南、共识、规范等开 | `insufficient` | `insufficient` | `pass` |
| `1.6.2` | `content_qc` | 治疗符合规范，根据患者病情变化及相关风险因素处置及时，不存在延误患者病情 | `insufficient` | `insufficient` | `pass` |
| `1.6.3` | `content_qc` | 无过度治疗 | `insufficient` | `pass` | `pass` |
| `1.7.1` | `content_qc` | 药物使用指征明确，药物类型、给药方式、用药时间等合理，无超范围使用情况 | `insufficient` | `pass` | `insufficient` |
| `1.7.2` | `content_qc` | 不良反应较多的药物及时调整剂量、控制用药时间、监测血药浓度等，确保用药安 | `insufficient` | `insufficient` | `insufficient` |
| `1.7.3` | `content_qc` | 特殊使用级抗生素、抗肿瘤药物、免疫制剂、靶向药物、大剂量激素、贵重药品等 | `insufficient` | `insufficient` | `insufficient` |
| `1.7.4` | `content_qc` | 实行抗菌药物分级管理，落实处方授权管理、特殊使用级抗菌药物应用会诊制度 | `insufficient` | `na` | `insufficient` |
| `1.8.1` | `content_qc` | 入院护理级别评估合理，开展入院宣教 | `insufficient` | `insufficient` | `insufficient` |
| `1.8.2` | `content_qc` | 落实分级护理制度，根据患者病情及时调整护理级别 | `insufficient` | `insufficient` | `pass` |
| `1.8.3` | `content_qc` | 护理措施落实到位，危重患者护理记录单齐全 | `insufficient` | `insufficient` | `pass` |
| `1.9.1` | `content_qc` | 检查检验符合疾病诊断、治疗需要，无遗漏，具有循证医学证据 | `insufficient` | `insufficient` | `pass` |
| `1.9.2` | `content_qc` | 异常检查检验结果及时处置 | `pass` | `insufficient` | `pass` |
| `1.9.3` | `content_qc` | 无过度检查检验，进行大型检查、有创性检查检验时依据充分，有评估分析记录 | `insufficient` | `insufficient` | `insufficient` |
| `1.10.1` | `content_qc` | 根据患者病情需要及时安排会诊，前往或邀请机构外会诊，严格遵照国家有关规定 | `insufficient` | `insufficient` | `insufficient` |
| `1.10.2` | `content_qc` | 机构内急会诊在会诊请求发出后10分钟内到位，普通会诊在会诊发出后24小时 | `insufficient` | `pass` | `insufficient` |
| `1.10.3` | `content_qc` | 会诊及处置情况在病程中记录 | `insufficient` | `issue` | `insufficient` |
| `1.11.1` | `content_qc` | 严格临床用血审核，输血方式、成分选择合理，输血效果评估及时、全面 | `na` | `na` | `insufficient` |
| `1.11.2` | `content_qc` | 各类病历记录中出血与输血量一致、输血量与发血量一致，输血治疗病程记录完整 | `na` | `na` | `insufficient` |
| `1.11.3` | `content_qc` | 对输血不良反应进行监测，发生时处置及时 | `na` | `na` | `insufficient` |
| `2.1.1` | `core_system_qc` | 首诊医师在一次就诊过程结束前或由其他医师接诊前，负责该患者全程诊疗管理 | `pass` | `insufficient` | `insufficient` |
| `2.1.2` | `core_system_qc` | 首诊医师做好医疗记录，保障医疗行为可追溯 | `pass` | `pass` | `pass` |
| `2.1.3` | `core_system_qc` | 非本医疗机构诊疗科目范围内疾病，告知患者或其法定代理人，并建议患者前往相 | `na` | `na` | `na` |
| `2.2.1` | `core_system_qc` | 严格落实三级医师查房制度，术者必须亲自在术前和术后24小时内查房 | `na` | `na` | `insufficient` |
| `2.2.2` | `core_system_qc` | 查房频次符合要求：工作日每天至少查房2次，非工作日每天至少查房1次，三级 | `insufficient` | `insufficient` | `insufficient` |
| `2.2.3` | `core_system_qc` | 上级医师查房体现对病情的分析和诊疗计划的指导 | `pass` | `pass` | `pass` |
| `2.3.1` | `core_system_qc` | 当值医务人员中必须有本机构执业的医务人员，非本机构执业医务人员不得单独值 | `insufficient` | `insufficient` | `insufficient` |
| `2.3.2` | `core_system_qc` | 四级手术患者手术当日和急危重患者必须床旁交班 | `insufficient` | `insufficient` | `insufficient` |
| `2.3.3` | `core_system_qc` | 值班期间所有诊疗活动及时记入病历 | `insufficient` | `insufficient` | `insufficient` |
| `2.4.1` | `core_system_qc` | 及时开展疑难病例讨论，根据病情组织多学科会诊 | `insufficient` | `insufficient` | `insufficient` |
| `2.4.2` | `core_system_qc` | 参加讨论成员至少2人具有主治及以上职称，讨论内容主持人审核签字，记入病历 | `insufficient` | `insufficient` | `insufficient` |
| `2.4.3` | `core_system_qc` | 不流于形式，及时解决患者面临的诊疗难题 | `insufficient` | `insufficient` | `insufficient` |
| `2.5.1` | `core_system_qc` | 急危重患者抢救及时，诊疗符合规范，未延误患者病情 | `insufficient` | `insufficient` | `pass` |
| `2.5.2` | `core_system_qc` | 抢救完成后6小时内将抢救记录记入病历，记录时间具体到分钟，主持抢救人员签 | `insufficient` | `insufficient` | `insufficient` |
| `2.6.1` | `core_system_qc` | 死亡病例讨论在患者死亡1周内完成，尸检病例在尸检报告出具后1周内必须再次 | `insufficient` | `pass` | `pass` |
| `2.6.2` | `core_system_qc` | 不流于形式，全面梳理诊疗过程，深刻分析患者死亡原因 | `issue` | `issue` | `pass` |
| `2.7.1` | `core_system_qc` | 无检查、检验、输血、输液、出入量、麻醉等记录前后不一致情况 | `issue` | `pass` | `insufficient` |
| `2.7.2` | `core_system_qc` | 无患者姓名、年龄、性别等个人信息前后不一致的情况 | `pass` | `pass` | `pass` |
| `2.8.1` | `core_system_qc` | 危急值信息传递及时、无缝衔接且可追溯 | `insufficient` | `insufficient` | `insufficient` |
| `2.8.2` | `core_system_qc` | 接诊医师对上报的危急值及时处理，处理过程记录在病历里 | `insufficient` | `insufficient` | `insufficient` |
| `2.8.3` | `core_system_qc` | 涉及危急值的指标根据诊疗情况及时复查 | `insufficient` | `insufficient` | `insufficient` |
| `3.1.1` | `formal_qc` | 诊疗记录完整：住院病案首页、入院记录、病程记录、出院记录、术前讨论记录、 | `insufficient` | `insufficient` | `insufficient` |
| `3.1.2` | `formal_qc` | 检查检验等报告单齐全，粘贴格式规范 | `insufficient` | `insufficient` | `insufficient` |
| `3.1.3` | `formal_qc` | 患者出现疾病变化、死亡等客观判定资料（如心电图）齐全 | `insufficient` | `insufficient` | `insufficient` |
| `3.1.4` | `formal_qc` | 医师、患者或家属签字无遗漏 | `issue` | `issue` | `insufficient` |
| `3.2.1` | `formal_qc` | 病历书写及时：入院记录在患者入院后24小时内完成；首次病程记录在入院后8 | `pass` | `insufficient` | `pass` |
| `3.2.2` | `formal_qc` | 病程记录完整，无粘贴复制情况，体现对病情的分析与思考，及时记录病情变化 | `issue` | `insufficient` | `pass` |
| `3.2.3` | `formal_qc` | 病历书写无明显、低级错误，不存在前后矛盾情况 | `pass` | `insufficient` | `pass` |
| `3.3.1` | `formal_qc` | 首页填写完整、准确 | `issue` | `insufficient` | `issue` |
| `3.3.2` | `formal_qc` | 主要诊断编码选择正确，与病历书写相符 | `insufficient` | `insufficient` | `pass` |
| `3.3.3` | `formal_qc` | 手术操作项目及编码填写准确、规范 | `na` | `insufficient` | `issue` |
| `3.4.1` | `formal_qc` | 家属签字时有授权同意书和知情同意书，签署或填写规范 | `issue` | `issue` | `issue` |
| `3.4.2` | `formal_qc` | 手术、麻醉、有创操作、输血、自费药品、病危病重、尸检等重要事项履行告知义 | `issue` | `issue` | `issue` |
| `3.4.3` | `formal_qc` | 及时告知手术或输血治疗替代方案 | `insufficient` | `insufficient` | `insufficient` |

## Abort Check

- Prompt contribution proxy: reasoning prompt tokens are `77.9%`, `81.3%`, and `86.4%` of reasoning tokens for small/medium/large, so the prompt-side contribution is not below the `25%` abort gate.
- Large-bucket seed hit rate is above `50%`; no bucket is below `40%`.
- Theoretical E2E improvement upper bound is above `10%` in all three samples.
- Result comparison after Phase 1 must diff every rule against this table, not just aggregate status counts. Any rule-status flip requires explicit explanation; if clinical review is unavailable, release notes must mark the unreviewed impact count.

## Next Phase Notes

- Implement selector as opt-in `reasoning_schema.evidence_selection_policy`; default off for other skills.
- Keep selector read-only: do not mutate `section_files`, chunks, patient facts, `unit_outcomes`, or external `rule_results` projection.
- Selector snippets are prompt input only. Finding evidence remains handled downstream by the existing `_v2_direct_evidence_candidates()` path.
- Partial hit policy for Phase 1 should remain conservative: a missed checkpoint must get explicit fallback context rather than silent empty evidence.
