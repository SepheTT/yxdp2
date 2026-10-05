# PPI run 7 后续改进交付报告（2026-10-05）

## 目标、因果链与范围
完成条件：在现有 PPI 固定工作流内补齐输入语义与机构口径，保留逐处方证据约束；只读重放 run 7 已保存的完整响应，给出计数与序号；分支全量测试 0 failures / 0 errors；交付 v4 和导入/Claude 重跑步骤，不提交。
分支 `fix/ppi-run7-followup`；开始 HEAD / merge-base(origin/main) 均为 `1ff21e1e69b6c6093df5e5e723939c8910a17911`（含 #659）。开始只有既有未跟踪 `.codex-out/`；保留原 prompt/log。
实测因果链：certain/eligible 的词义歧义、PPI 场景词表未覆盖和预防风险未显式计算 → 模型主动需人工或错误理解诊断 → 宿主保留这些判断。未知分类并不代表没有适应证；其他慢性病也不代表 PPI 慢性疗程。

## 接线、库存与授权
已读两份优先规范、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及能力来源索引。本任务明确授权在已接通的 PPI 工作流内改宿主/content，沿用该授权，不重复确认。
现场读取 `ppi_review_workflow.fixed_definition/definition_content_version`、`general_workflow_v2_executors` 的检索/模型/结果调用点、`table_review_result_contract.bind_guideline_delivery`、导入脚本、当前 run/iteration 与 KB 资产。复用 `general_workflow_v2` 主轨、既有药品 master/类别、供药计算、receipt/delivery 与 ACL/version gateway；扩展现有 content，不创建 skill family/package/template/runtime/服务/模型路由。
数据库库存：run 7 使用 skill `f25a5910-45c0-4fe1-b743-aadde2eec92a`、version `9ef9a008-41e8-4fe7-9d0d-e2fa311496e3`、8 个冻结知识文档。输出仍是逐处方模型初评，药师审核状态 pending；机构口径不是指南证据。没有生产导入、发布、写 run 7、模型调用。通用产品/template 全库存为 N/A：本任务不新建主轨或资产家族。

## 修改与理由
- 新增 `backend/app/data/ppi_review/content.v4.json`，版本 `ppi-run7-followup/2026-10-05-v4`；保留 v1/v2/v3 内容文件不动。定义识别、模型 schema、输入和结果出口均接入 v4，冻结历史定义仍能识别。
- v4 宿主只交付 `certain_diagnoses`，不再交付 `eligible_diagnoses`；明确“确定诊断≠PPI适应证”。腹痛仍可用于急性场景分类，但不能因此自动成立适应证。现有 v2/v3 的字段与行为保持冻结。
- 版本化术语表补入慢性萎缩性胃炎、喉咽/咽喉反流、反流性咽喉炎。胃炎、食管炎等未注明病程者不强行归类；新增常见共病仅排除在 PPI 疗程分类之外。脑梗死等仍可能有其他临床条件者保留模型判断，不把一般共病分类冒充预防适应证结论。
- 新增机构肾病、NSAIDs、口服抗凝预防规则；source 记录产品负责人、2026-10-05、授权 Claude 拟定及本任务确认。宿主从确定诊断、年龄和同处方药品类别计算风险；疑似/否认的病史不作为阳性风险，多种抗栓药按不同规范药名计数，不按别名或重复药品行计数。
- NSAIDs 阳性风险：年龄≥65、消化性/消化道溃疡或出血、并用激素/抗凝/抗血小板。低风险负向只用于本表门诊默认场景、可算供药≤7日、普通非COX-2 NSAIDs；COX-2、长疗程、不可算供药或年龄未知且无其他风险继续交模型。七日是本表“短期”的机构操作定义，源于既有第十九条一般门诊用量，不是所有 NSAIDs 的疾病疗程上限。
- 口服抗凝按 DOAC/华法林词表识别；风险包括年龄≥65、溃疡/出血、联合不同抗栓药、NSAIDs/激素，以及共识原文列出的记录内反流、Hp/消化道疾病、烟酒过量、药物滥用、情绪应激。肝素等注射抗凝不冒充口服抗凝。只核本处方记录；未记录不等于患者终生无病史，这一边界保留在事实与理由中。
- 慢性肾功能不全/慢性肾脏病不能单独成立预防指征；另有溃疡、其他未分类可能适应证、已记录透析/肾脏替代/急性肾衰或阳性预防风险时不硬判无指征。缺诊断也不能由宿主宣称全部指征排除。
- 无任何治疗/预防指征经本次证据核实后，duration 标“不合理”，理由前缀“随适应证不合理”，复用 indication 的已验证 basis。选择理由：无适应证时疗程无临床依据，再强求急慢性既不能改变该结论，又制造独立人工缺口；沿用汇总既有“不合理优先”规则，不新增第四种 verdict。某一治疗适应证不成立、预防仍未完成/合理时不继承。保存响应只能在宿主已排除全部指征，或模型明确排除且相关预防检查完成时继承。
- 相关原文未交付时，按第十九条同样的 canonical literal gateway 做确定性补检索；只在已冻结/已授权文档范围内检索，真实 mint receipt 后再走原 render/bind delivery。新检索不是离线重放的一部分。失败只造成相应负向维度依据未核实，不造原文、不使整处方技术失败。
- v4 删去模型 schema 中 checks/basis 等数组的 maxItems 提示；继续宿主格式修复、逐维度隔离和超长文字截断标记，修得了的格式不导致整项失败。

## unknown 诊断词频与归类
run 7 有临床结果的 59 张中 unknown 为 26 张；按确定诊断原始条目计 75 次。一张处方可贡献多条，因此不是互斥处方计数。下表是词频统计，未输出处方与诊断对应关系。

| 诊断词/术语 | 条目计数 | v4 归类/用途 |
|---|---:|---|
| 冠心病 | 7 | 非 PPI 疗程分类共病/非适应证场景 |
| 高脂血症 | 6 | 非 PPI 疗程分类共病/非适应证场景 |
| PCI术后（随诊检查） | 5 | PCI 场景：须本方相应药物及风险；非单独适应证 |
| 2型糖尿病 | 4 | 非 PPI 疗程分类共病/非适应证场景 |
| 失眠 | 4 | 非 PPI 疗程分类共病/非适应证场景 |
| 冠状动脉粥样硬化性心脏病 | 3 | 非 PPI 疗程分类共病/非适应证场景 |
| 焦虑状态 | 3 | 非 PPI 疗程分类共病/非适应证场景 |
| 高胆固醇血症 | 3 | 非 PPI 疗程分类共病/非适应证场景 |
| 高血压 | 3 | 非 PPI 疗程分类共病/非适应证场景 |
| 冠状动脉支架植入术后 | 2 | PCI 场景：须本方相应药物及风险；非单独适应证 |
| 慢性心力衰竭 | 2 | 非 PPI 疗程分类共病/非适应证场景 |
| 胃炎 | 2 | 病程/条件未明，保留 unknown/模型判断 |
| 高血压病1级 | 2 | 非 PPI 疗程分类共病/非适应证场景 |
| 高血压病3级 | 2 | 非 PPI 疗程分类共病/非适应证场景 |
| 便秘 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 健康查体 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 反流性咽喉炎 | 1 | 慢性 PPI 场景（分类不证明适应证） |
| 喉咽反流 | 1 | 慢性 PPI 场景（分类不证明适应证） |
| 心房颤动 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 急性气管支气管炎 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 慢性肾功能不全 | 1 | 共病：不决定 PPI 急慢性；肾病另按机构口径 |
| 慢性肾脏病5期 | 1 | 共病：不决定 PPI 急慢性；肾病另按机构口径 |
| 慢性萎缩性胃炎 | 1 | 慢性 PPI 场景（分类不证明适应证） |
| 支气管哮喘 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 支气管炎 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 梅尼埃病 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 焦虑抑郁状态 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 糖尿病 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 糖尿病伴有并发症 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 结缔组织病 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 肝功异常 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 肝功能异常 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 胃肠功能紊乱 | 1 | 病程/条件未明，保留 unknown/模型判断 |
| 脑梗死 | 1 | 病程/条件未明，保留 unknown/模型判断 |
| 腹胀 | 1 | 病程/条件未明，保留 unknown/模型判断 |
| 非感染性腹泻 | 1 | 病程/条件未明，保留 unknown/模型判断 |
| 食管炎 | 1 | 病程/条件未明，保留 unknown/模型判断 |
| 骨质疏松症 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 高血压病2级 | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 高血压病3级（极高危） | 1 | 非 PPI 疗程分类共病/非适应证场景 |
| 鼾症 | 1 | 非 PPI 疗程分类共病/非适应证场景 |

分类计数：unknown 26→23，chronic 23→26，acute 9→9，mixed 1→1。新增慢性场景覆盖 3 张；保存的模型已经判需人工时，单改事实词表不会凭空替模型重做判断。

## KB 原文存在性与可检索性
8/8 文档 `is_searchable=true`；当前 active parse 与 run 7 冻结 parse 一致。用只读事务、run 7 用户/skill_run 授权调用真实 `resolve_retrieval_scope` + `find_canonical_children_literal`；五个补检索条款全部命中 canonical chunk。这里只验证检索可达，未 mint 生产 receipt、未向模型交付。记录在 `.codex-out/kb-policy-verification.json`。

| 条款 | 原文所在文档 | 文档 ID | 页 | 现场 canonical chunk |
|---|---|---|---:|---|
| renal_sup | 质子泵抑制剂临床应用指导原则(2020年版).pdf | `d11fb7ad-f11f-446b-a295-f939817dfc5d` | 9 | `kbc_799e35c10be275b27c2e33dbd62f2daf19af0040` |
| nsaid_low_risk | 质子泵抑制剂优化应用专家共识.pdf | `62311f88-6ac6-42b1-b94a-987ac533a2af` | 4 | `kbc_0d16c8de4eacdb5dcb2ed8902f3280ef93b4b6cd` |
| nsaid_risks | 质子泵抑制剂临床应用指导原则(2020年版).pdf | `d11fb7ad-f11f-446b-a295-f939817dfc5d` | 6 | `kbc_801b0d5eb99b745e6236b9e6f5bfbf7f7ed61350` / `kbc_341ac2ca9a5b9caf6b9511042741ac2bfd3bda6c` |
| antithrombotic_risks | 口服抗栓药物相关消化道损伤防治专家共识.pdf | `f5a8ecf4-5ff6-4f28-907c-d8800794e185` | 2 | `kbc_57bc7f07a09e164d6b14a1960707ab2264c91e7f` |
| antithrombotic_ppi | 口服抗栓药物相关消化道损伤防治专家共识.pdf | `f5a8ecf4-5ff6-4f28-907c-d8800794e185` | 3 | `kbc_b387dccf5c8b94895ce761f1052f46e4202a458a` |

五条分别核到：急性肾功能衰竭/肾脏替代治疗，低风险 NSAIDs 不需要预防，NSAIDs 风险清单，口服抗栓消化道风险清单，以及高风险患者联用 PPI 建议。抗凝负向草案必须同时交付风险清单和 PPI 推荐段，不能只凭风险清单标题。
其余同 scope 文档：部门规章-处方管理办法（2a8fed7b-3954-46a1-8d75-e16c9021a746）、咽喉反流共识（344036e0-e763-440b-bd7f-abd652bb2b11）、儿童 PPI 共识（4925d0cf-b06c-4091-a35a-c1273ee2f9b1）、抗血小板 2012 共识（87045b86-2ba0-4017-bb1a-c193ccc14532）、PPI 审方规则共识（b3b9e47d-d713-479c-8ad5-545ccd80c28a）。
原文的年龄边界是 >65 岁，机构授权口径是 ≥65 岁；v4 source/risk facts/reason 显式记录差异，不把机构决定伪称为指南原句。抗栓共识第3页图1的图题可检索，但图内决策树不是本次宿主规则的证据来源；本次使用第2页风险清单与第3页文字推荐，不宣称已恢复整张图。

## 离线重放结果
只读 parent_run_id `68095c0c-1edc-4809-92cd-a340c9392b2d`；标签仅用于末端比较，宿主规则与检索不读取 Gold。模型原文先经现有 `_parse_llm_output`（含代码围栏修复）解码，再分别走冻结 v3 与新 v4。22 个响应有代码围栏，均为可修复格式，不作失败。
59 个完整模型响应全部可重放，原 v3 结果复现 59/59。639 条历史交付身份核对：84 条采用保存的已引用身份，555 条在冻结 doc/parse 中唯一原文匹配，未出现未解决身份。重放未补搜新证据、未改模型原文，不代表真实 v4 模型效果。

| 指标 | 保存 run 7 / v3 | v4 宿主重放 |
|---|---:|---:|
| 标签一致（分母60） | 32/60 | 38/60 |
| 不合理 | 17 | 23 |
| 合理 | 12 | 12 |
| 需人工 | 30 | 24 |
| 无结果/不可重放 | 1 | 1 |
| 与标签合理/不合理硬冲突 | 0 | 0 |

新增标签一致：5、11、13、17、27、32；没有丢失原有一致序号。标签是 Claude provisional v2，不是经过正式临床签署的 Gold。
序号33 在原 run 7 为 `workflow_retrieval_failed`，没有模型响应；保持不可重放，不捏造第60个响应。它是原运行的技术失败，与分支全量测试是否0失败是两个指标。
duration manual 31→20（其中模型自主需人工30→19），indication manual 20→14，gastroprotection manual 2→1。原描述的 indication=19 是纯 `model_manual_assessment` 独占原因计数；序号13 同时还有宿主事实冲突，所以总 manual 是20。

### 各维度需人工原因（计数与序号）
原因可重叠；下表只导出宿主白名单原因码，不导出模型 gap prose、患者行或原始响应。

| 维度 | 原因 | v3计数/序号 | v4计数/序号 |
|---|---|---|
| indication | asserted_diagnosis_absent_from_prescription | 1 / 13 | 0 / — |
| indication | model_manual_assessment | 20 / 4、5、7、11、13、15、17、18、19、20、23、27、32、38、41、43、47、48、50、52 | 14 / 4、7、15、18、19、20、23、38、41、43、47、48、50、52 |
| gastroprotection | model_manual_assessment | 2 / 42、48 | 1 / 42 |
| drug_choice | 无需人工 | 0 / — | 0 / — |
| dose | model_manual_assessment | 4 / 31、35、44、60 | 4 / 31、35、44、60 |
| dose | 依据未核实 | 1 / 26 | 1 / 26 |
| frequency | 无需人工 | 0 / — | 0 / — |
| route | 无需人工 | 0 / — | 0 / — |
| duration | model_manual_assessment | 30 / 1、4、5、7、11、13、15、17、18、19、22、23、24、27、28、32、34、36、39、40、42、43、46、47、48、50、52、54、56、57 | 19 / 1、4、7、15、18、19、23、34、39、40、42、43、47、48、50、52、54、56、57 |
| duration | 依据未核实 | 1 / 35 | 1 / 35 |
| diluent_admin | model_manual_assessment | 1 / 41 | 1 / 41 |
| duplicate | 无需人工 | 0 / — | 0 / — |
| ddi_clopidogrel | 无需人工 | 0 / — | 0 / — |
| ddi_other | model_manual_assessment | 1 / 14 | 1 / 14 |
| pediatric_special | model_manual_assessment | 1 / 26 | 1 / 26 |
| conditional_indication | model_manual_assessment | 23 / 4、5、7、11、13、15、17、18、19、20、22、23、27、28、32、37、38、41、43、47、48、50、52 | 23 / 4、5、7、11、13、15、17、18、19、20、22、23、27、28、32、37、38、41、43、47、48、50、52 |
| conditional_indication | required_check_missing | 1 / 55 | 1 / 55 |
| conditional_indication | 依据未核实 | 1 / 34 | 1 / 34 |

维度改变序号：indication 5、11、13、17、27、32；duration 5、11、13、17、22、24、26、27、28、32、36、46；gastroprotection 48。duration 序号26 原为合理，现随已核实的无指征改不合理，整处方之前已经是不合理。未调整其他维度的真实缺口。

## 规则必要性审计
本次没有新增整处方格式门禁，没有新增模型尝试次数、字数或处方数量上限。下表覆盖本次新增临床条件及复用的校验/限制。

| 规则/限制 | 所防真实风险与例子 | 更简单的现有手段 | 违反/缺失的处理 |
|---|---|---|
| v4 冻结 content 与定义 hash 识别 | 改写 v3 会让保存定义不再命中，错误走旧证据绑定出口 | 既有 definition hash owner；直接新增版本即可 | 非本模板交原有运行逻辑，不冒认 v4 |
| certain/excluded 与适应证清单分离 | 原序号2、3把腹痛属 eligible 理解为适应证 | 改名+说明，复用现有诊断不确定语法；无需新增事实编号门 | 不是门禁；诊断不确定/判断不足仅相关维度人工 |
| CKD 不能冒充急性肾衰/RRT；另有指征不覆盖 | 慢性肾病误用 SRMD 严重风险清单；透析/溃疡例外被误排除 | 现有确定诊断/药类+交付清单，补专门肾衰原文 | 无其他指征且原文核实才负向；缺原文该维度人工 |
| 风险年龄/药类/确定病史；未知年龄不等于低风险 | 65岁边界、单药抗凝和联合抗栓被混同 | 复用 drug master/类别及原处方字段；无需模型事实编号 | 决策条件，不作整项作废；未覆盖场景留模型 |
| NSAIDs低风险只限普通门诊短期、供药已计算 | 不把COX-2或8日及不可计算供药也硬套本次负向 | 已有 supply_days 计算；不新建药物剂量规则 | 不满足则宿主不硬判，模型继续点评 |
| 无全部治疗/预防指征才继承 duration | 无溃疡不代表无抗凝预防；仍合理/未完成预防不能被疗程盖掉 | 复用已验证 indication、gastroprotection、conditional 结果和同一 basis | 不满足依赖不继承；保留原 duration，不新增失败 |
| 负向必须同 run/item/registry/允许doc、canonical版本、页码与实际交付quote | 别处方/旧run原文或模型记忆冒充本次证据 | 完全复用 bind/render delivery owner，不加新证据协议 | 无可用 basis 仅该负向维度需人工；有效引用不受无效附加引用牵连 |
| 规范化子串；共同片段≥24字符且覆盖quote≥80%（保留） | OCR标点断行造成误失配；药名/短标题的偶合不能支持长段临床结论 | 已有NFKC/去空白标点优先；24/80仅非子串fallback | 无匹配丢弃该引用；若仍有有效basis则不降级，否则仅负向维度人工；未放宽证据 |
| 明确药品/诊断存在断言对照宿主事实（保留） | 序号13已有不存在诊断断言；把指南举例误当处方事实 | 既有明确肯定句语法+词典，条件/否定/建议不触发 | 只本维度人工；宿主硬结论记录模型冲突并优先宿主，不新增整项失败 |
| 13维度、漏项/冲突重复判断隔离（保留） | 条件性指征序号55没有模型判断；不能静默当合理 | 现有 repair_result_structure 自动补NA与缺项、去同判重复 | 漏临床决策/异判重复仅该维度人工；额外字段/大小写/数组形式可修则修 |
| arrays maxItems删去；文字上限软截断（保留） | 旧格式数量限制并不能保证临床正确；失控重复文字影响展示 | 宿主去重复/格式修复；reason/recommendation已有超长标记 | v4不因数组数量拒绝；文字仅截断标记，不整项失败 |
| 常规12条检索配额、字数渲染预算（保留） | 常规召回占满导致第十九条/抗栓条件未交付 | 已有分组检索和软excerpt预算；缺条款按现有literal gateway补，不用新增服务 | 新条款可超常规12条追加，仍只用实际交付文本；被截断或未找到只影响该证据判断 |
| literal find候选limit=8（复用第十九条方式） | 限定当前本次缺失条款的只读查询规模；本次5条真实gateway均找到 | 限定文档+准确字面词+pattern；不做大benchmark或模型检索 | 找不到不整项失败，记not_delivered；后续owner若页面重投影应重新核导航 |
| JSON对象不可解析/处方结构不可用（保留） | 没有可恢复临床决策不能伪造完成 | 已有围栏/字符串/别名/容器等可逆修复先处理 | 完全不可解析的对象/非ready输入仍技术失败；不是格式长度失败 |
| 导入admin、读取scope与同code冲突（保留） | 错权限导入、不可读知识或覆盖已有草稿 | 标准skill_service与DbDependencyResolver | 不执行导入；需操作者权限/另选新code，旧资产不改 |
| 既有本表60张输入范围、20文档入口、16384生成预算、单次节点error_policy（未新增/未改） | 本任务固定60张8文档；这是既有产品/资源范围，不能证明医学正确 | 当前任务无需扩容量或改模型/重试策略；结果与引用校验仍按内容 | 超任务范围按原入口处理；不把这些限制用作本次新临床门。扩大输入/模型预算另议；普通输出格式超限不得触发新失败 |

## 验证
新增合成回归17项通过（`.codex-out/followup-tests.log`）；涵盖确定诊断/腹痛语义、冻结版本识别、未知分类保留、慢性肾病与透析/其他适应证、NSAIDs年龄/疗程/COX-2、否认/疑似病史、DOAC/华法林/注射抗凝、多个抗栓药去别名、缺原文、无指征duration依赖，以及检索→模型实际交付→结果绑定。真实gateway只读验证5/5条款可达；全量结果见末节。

第一轮全量12255项：1 failure、0 errors、114 skip，唯一失败是旧导入PG验收期待默认v3；本任务将默认导入改v4，已更新为v4及新version_label，保持私有、未发布、编译验证通过等原断言。最终代码已重新启动全量，不把首次失败隐藏为通过。

内容SHA256：`45ad66329c05e45730ace43f416c7a5b6cccb4a0ab8eddee4485a59644c32213`；8文档固定定义execution hash：`34b7277610a81e3c0c2b4fd6f5f7b16ad3a04d7e12f054fdf0636fdffb447530`。

## 导入与 Claude 真实重跑
新 content 文件：`backend/app/data/ppi_review/content.v4.json`；policy `ppi-run7-followup/2026-10-05-v4`；术语 `ppi-indication-course-terms/2026-10-05-v4`；风险 `ppi-gastroprotection-risk/2026-10-05-v4`。导入脚本默认创建 v4 草稿，版本标签 `ppi-run7-followup-20261005-v4`，新 code `ppi_review_run7_followup_20261005_v4`，不覆盖 run 7 的旧skill/version。
1. 由 Claude 在获得导入/发布运行授权的环境使用本分支代码；保留旧版本。在本 worktree 运行 `PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python scripts/import_ppi_review_workflow.py --content-version v4 --skill-code ppi_review_run7_followup_20261005_v4 --admin-user-id <ADMIN_UUID>`，追加下列8个 `--doc-id`。这是交付步骤，本次未执行。生产导入配置/凭据交由既有平台，报告不导出或展示。
   `--doc-id 2a8fed7b-3954-46a1-8d75-e16c9021a746`
   `--doc-id 344036e0-e763-440b-bd7f-abd652bb2b11`
   `--doc-id 4925d0cf-b06c-4091-a35a-c1273ee2f9b1`
   `--doc-id 62311f88-6ac6-42b1-b94a-987ac533a2af`
   `--doc-id 87045b86-2ba0-4017-bb1a-c193ccc14532`
   `--doc-id b3b9e47d-d713-479c-8ad5-545ccd80c28a`
   `--doc-id d11fb7ad-f11f-446b-a295-f939817dfc5d`
   `--doc-id f5a8ecf4-5ff6-4f28-907c-d8800794e185`
2. 导入返回 `published=false` 和 editor_url；在既有编译/发布入口核对8份知识绑定、v4定义和口径，发布为新version。`.codex-out/ppi-run7-followup-v4.workflow.json` 是无患者内容的可审阅固定定义副本，可用于核对。
3. Claude 使用仓库外的原表/已确认列映射、同一知识scope和已获准的非禁用模型运行新parent；不要恢复/覆盖run7，也不要把Gold输入模型。模型配置保持既有治理与禁用规则，本次未读取或改其配置。
4. 重点真实回归序号2、3：确定诊断中的腹痛不能自动成立适应证；unknown→chronic新增场景需要模型重新判疗程；新增肾病/NSAIDs/抗凝口径以及新增交付段落需要真实模型读取。所有60张最终记录执行失败数、与标签一致数、合理/不合理硬冲突与各维度需人工原因；序号33尤其必须重跑检索。
5. 对照新运行实际 `table_deliveries`/attempt/model_response/results 核对补检索页码、source_ref和原文。新增检索原文的效果不能由这次“仅旧交付”的离线重放声称已证明。

## Now / Later / Not needed
**Now（已实现）**：v4词表与语义、机构风险事实/来源、必要原文补检索、无指征duration依赖、离线计数/序号、合成回归、全量测试和无提交报告。
**Later（Claude执行）**：导入/发布新v4、真实重跑60张、序号33检索恢复、核验提示词真实效果、补检索交付效果与当前provisional标签的临床复核。没有额外基建/大benchmark决策需要。
**Not needed**：修改全局模型策略、重建KB、另造runtime或证据协议、事实编号绑定、扩大到通用临床风险模型、前端改动/npm安装、导出main副本或比较main测试、提交/推送/合并。

## 最终验证与清理
最终全量从本 worktree 的 `backend/` 运行（没有导出/比较 main）：

```sh
cd backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_run7_followup_20261005_test PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir7/.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

`Ran 12256 tests in 381.541s`，`OK (skipped=114)`：0 failures / 0 errors，12142项执行通过。日志 `.codex-out/full-tests-final.log`；skip原因汇总 `.codex-out/full-test-skips.json`，不把这些条件集成用例说成已运行通过。

| skip原因（测试自带） | 数量 |
|---|---:|
| historical patient recording missing under ~/.yxdp2; set PRP_REAL_EVIDENCE_DIR with the original PDF/OCR/answer pack | 31 |
| 仓库外真实病历夹具缺失（省略历史文件标识） | 2 |
| Set LIBRARY_PR1_INTEGRATION=1 + PG available | 24 |
| Set LLM_MODEL_SWITCH_PG_INTEGRATION=1 + PG available | 11 |
| retired Python Default Agent chat path removed by 7866359a6; current Pi chat has separate Host/adapter tests | 6 |
| Set LIVENESS_PG_INTEGRATION=1 + PG available | 6 |
| Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools | 6 |
| Skipped: set RUN_DB_TESTS=1 to run database tests | 5 |
| opt-in temp-table PostgreSQL tests | 4 |
| Set KB_REPAIR_PG_INTEGRATION=1 + PG available | 2 |
| Set SKILL_ASSET_IMPORT_PG_INTEGRATION=1 + PG available | 2 |
| explicit isolated PG opt-in required | 2 |
| set RUN_PG_INTEGRATION_TESTS=1 | 1 |
| set DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION=1 | 1 |
| OS ps lstart is unavailable; live cross-process receipt binding requires host process metadata | 1 |
| real sandbox image smoke requires PPI_V2_SANDBOX_INTEGRATION=1 and an available Docker daemon/image | 1 |
| 本地真实数据缺失，跳过 sanity | 1 |
| local external model capture packs are not delivered by Git; real-run qualification needs both original packs | 1 |
| OS ps lstart is unavailable in this sandbox; real process receipt binding cannot be proven | 1 |
| optional frozen L7 snapshot | 1 |
| requires dedicated test database | 1 |
| Skipped: set RUN_DB_TESTS=1 and ensure PostgreSQL is available | 1 |
| Set SKILL_REGRESSION_SUITE_PG_INTEGRATION=1 + PG available | 1 |
| private historical evidence remains outside source repository | 1 |
| compile Node projection and set NODE_REVIEW_PROJECTOR | 1 |

没有前端改动，tsc为N/A。`git diff --check`通过。专用测试库在首次查询确认不存在后创建；结束已执行 `DROP DATABASE ppi_run7_followup_20261005_test`，删除 `.codex-out/pycache`。保留原有 `.codex-out/prompt.md`/`codex.log` 及本任务的小型计数、定义、日志文件；无患者行/原始模型响应导出。无生产DB写入，无真实模型调用，无提交/推送/合并；主 checkout 未修改。

风险/未完成真实性边界：38/60是旧响应的宿主重放；新提示词、新补检索及序号33恢复必须由Claude真实重跑证明。当前药类/诊断词表是本任务事实分类资产，未宣称泛化到全病历；正式临床签署与Gold裁决另行完成。

READY
