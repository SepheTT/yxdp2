# Knowledge Asset v3a-1b2 High-Value Repair Candidates

- record_count: `11`
- candidate_refs_found: `10`
- needs_manual_source: `1`
- writes_db: `False`
- source_json_modified: `False`

This pack does not patch source JSON directly. Candidate refs must be reviewed before re-running the v3a-1b1 importer.

## `dose_table.json:entries:ppi_class_single_dose_pilot_v1`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `needs_manual_source`
- support_level: `none`
- candidate_source_ref_count: `0`
- recommended_action: `manual_source_search_required`

Class-level fallback entry has no drug-specific claim and should not inherit all PPI refs automatically.


## `dose_table.json:entries:ppi_esomeprazole_single_dose_kb_v0`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `candidate_refs_found`
- support_level: `same_drug_dose_regimens`
- candidate_source_ref_count: `2`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate refs come from dose_regimens entries for the same canonical drug. Human review must decide whether those indication-specific refs support this broad single-dose screening entry.

- ref: `PPI_说明书包_精简版_20260511/埃索美拉唑.md` / `d066dc3e-289a-4c86-af21-f93335d0fe28::kb::2` / `sha256:4d39e622124ff38631d1177c18b58018d4fc8fd050028f91f09469abf56fb2d2`
  - quote: 药片应和液体一起整片吞服，而不应当咀嚼或压碎。 1. 对于存在吞咽困难的患者，可将片剂溶于半杯不含碳酸盐的水中（不应使用其他液体，因肠溶包衣可能被溶解），搅拌，直至片剂完全崩解，立即或在30分钟内服用，再加入半杯水漂洗后饮用。微丸决不应被嚼碎或压破。 2. 对于不能吞咽的患者，可将片剂溶于不含碳酸盐的水中，并通过胃管给药。重要的是应仔细检查选择的注射器和胃管的合适程度。通过胃管给药、将片剂放入合适的注射器，并加入约25mL水及5mL空气。有时需要5ｏmL水，以防止管子被微丸堵塞。立即振摇注射器约2分钟使片剂溶解。使注射器尖端朝上，检查尖端未被堵塞。将注射器插入管，并保持此位置。振摇注射器，使尖端朝下。立即注射5-10mL入管。注射后翻转注射器并振摇（注射器必须保持尖端朝上，以免尖端堵塞）。使注射器尖端朝下，立即
- ref: `PPI_说明书包_精简版_20260511/埃索美拉唑.md` / `d066dc3e-289a-4c86-af21-f93335d0fe28::kb::4` / `sha256:80ddc30e14f44a4cd07d1081671d40a6320a6195c681abe66055da7d4289d0b1`
  - quote: ### 禁忌 已知对埃索美拉唑、其它苯并咪唑类化合物或本品的任何其他成份过敏者禁用。 ### 注意事项 1. 当出现任何报警症状(如显著的非有意识的体重减轻?反复呕吐?吞咽困难?呕血或黑便)，怀疑有胃溃疡或已患有胃溃疡时，应排除恶性肿瘤，因为使用埃索美拉唑镁肠溶片治疗可减轻症状，延误诊断。 2. 长期使用该药治疗的患者(特别是使用1年以上者)应定期进行监测。 3. 应告知按需治疗的患者，在其症状特征改变时与医生联系。在按需用药治疗时，应考虑由于埃索美拉唑血药浓度的波动而可能产生的药物相互作用（见【药物相互作用】）。 4. 当埃索美拉唑用于根除幽门螺杆菌的治疗时，应考虑三联疗法中所有成份的可能的药物相互作用。克拉霉素是CYP 3A4的有效抑制剂，因此当三联疗法的患者同时服用其它也经CYP 3A4代谢的药物，如西沙

## `dose_table.json:entries:ppi_ilaprazole_single_dose_kb_v0`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `candidate_refs_found`
- support_level: `same_drug_dose_regimens`
- candidate_source_ref_count: `1`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate refs come from dose_regimens entries for the same canonical drug. Human review must decide whether those indication-specific refs support this broad single-dose screening entry.

- ref: `PPI_说明书包_精简版_20260511/艾普拉唑.md` / `f2941a8f-3a7e-48e2-acb6-a2eac57b902e::kb::0` / `sha256:cf09dfa7be8a2c019d1b680e7ddf0900841971cd799108548a55cc5c0179157b`
  - quote: # 艾普拉唑 共 1 个通用名（每个通用名取最完整的一份说明书） ## #1 艾普拉唑肠溶片（参考规格：5mg*6片 / 厂家：丽珠集团丽珠制药厂） ### 适应症

## `dose_table.json:entries:ppi_lansoprazole_single_dose_kb_v0`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `candidate_refs_found`
- support_level: `same_drug_dose_regimens`
- candidate_source_ref_count: `3`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate refs come from dose_regimens entries for the same canonical drug. Human review must decide whether those indication-specific refs support this broad single-dose screening entry.

- ref: `PPI_说明书包_精简版_20260511/兰索拉唑.md` / `8cd84b8d-1af3-461e-86fa-1b7aa27697e6::kb::0` / `sha256:fed6bb258c9e7f2508bd9ff6e75a16891fe7212516caeed195f89af8bb854254`
  - quote: # 兰索拉唑共 7 个通用名（每个通用名取最完整的一份说明书）## #1 兰索拉唑口崩片（参考规格：15mg / 厂家：Takeda Pharmaceutical Company Limited）### 适应症用于治疗胃溃疡，十二指肠溃疡，吻合口溃疡，反流性食管炎和卓-艾综合征等。### 用法用量本品不是设计用于吞咽或咀嚼，而是置舌上有水或无水让其崩解成颗粒后吞下。片剂完全崩解不超过1分钟。### 禁忌尚不明确。### 注意事项参见详细说明### 不良反应参见详细说明### 药物相互作用参见详细说明### 孕妇及哺乳期妇女用药尚不明确### 儿童用药尚不明确### 老年用药尚不明确### 药理作用对基础胃酸和所有刺激物所致的胃酸分泌均有明显的抑制作用，其抑制作用明显优于H2受体阻滞剂。一次口服30mg，可维持作
- ref: `PPI_说明书包_精简版_20260511/兰索拉唑.md` / `8cd84b8d-1af3-461e-86fa-1b7aa27697e6::kb::1` / `sha256:425f2997f70106b21e8c2b30520d5fa9a85595600b7fe3802b9355768e0752d1`
  - quote: 该药主要在肝脏被代谢，大多经胆汁于粪中排泄。原型药及其代谢物在体内无蓄积。### 主要成分本品主要成份为兰索拉唑。### 贮藏遮光，密封，在凉暗干燥处保存。### 有效期2年## #3 兰索拉唑肠溶片（参考规格：15mg / 厂家：山东罗欣药业集团股份有限公司）### 适应症本品适用于胃溃疡?十二指肠溃疡?反 流性食管炎?卓-艾综合征（Zollinger-Ellison综合征）。### 用法用量通常成人口服兰索拉唑片,每日一次,一次1片（30mg）.十二指肠溃疡,需连续服用4～6周;胃溃疡?反流性食管炎?卓-艾综合征,需连续服用6～8周;或遵医嘱.### 禁忌1.对本品过敏者禁用。2.8岁以下儿童禁用。3.孕妇及哺乳期妇女禁用。### 注意事项1.治疗过程中应注意观察,因长期使用的经验不足,暂不推荐用于维持治疗

## `dose_table.json:entries:ppi_omeprazole_single_dose_kb_v0`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `candidate_refs_found`
- support_level: `same_drug_dose_regimens`
- candidate_source_ref_count: `3`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate refs come from dose_regimens entries for the same canonical drug. Human review must decide whether those indication-specific refs support this broad single-dose screening entry.

- ref: `PPI_说明书包_精简版_20260511/奥美拉唑.md` / `a83811ac-2069-432e-9267-a440c4461945::kb::2` / `sha256:5ee6838ce20db2e88e7fd940230cd53a11d231c3ce2ddcb512e72c1aa00706c1`
  - quote: ## #6 奥美拉唑肠溶胶囊（参考规格：聚酰胺-铝箔-聚氯乙烯泡罩包装,20mg*14粒/盒。/ 厂家：韩美药品株式会社）### 适应症本品适用于胃溃疡?十二指肠溃疡?应激性溃疡?反流性食管炎和卓-艾综合征（胃泌素瘤）。### 用法用量口服,不可咀嚼。1.消化性胃溃疡:一次20mg（一次1粒）,一日1～2次。每日晨起吞服或早晚各一次,胃溃疡疗程通常为4～8周,十二指肠溃疡疗程通常2～4周。2.返流性食道炎:一次20～60mg（一次1～。粒）,一日1～2次。晨起吞服或早晚各一次,疗程通常为4～8周。3.卓-艾氏综合征:一次60mg（一次3粒）,一日1次,以后每日总剂量可根据病情调整为20～120mg（1～6粒）。若一日总剂量需超过80mg（4粒）时,应分两次服用。### 禁忌对本品过敏者?严重肾功能不全者及婴幼儿
- ref: `PPI_说明书包_精简版_20260511/奥美拉唑.md` / `a83811ac-2069-432e-9267-a440c4461945::kb::0` / `sha256:23e0d28319ec27fd0ca4bdfab02b25ef687879bd388b6b7e998a1292d22b7352`
  - quote: # 奥美拉唑共 11 个通用名（每个通用名取最完整的一份说明书）## #1 奥美拉唑（参考规格：原料药。/ 厂家：四川科伦药业股份有限公司）### 适应症适用于胃溃疡、十二指肠溃疡、应激性溃疡、反流性食管炎和卓-艾综合征（胃泌素瘤）。### 用法用量奥美拉唑使用过量，会出现视物模糊、意识模糊、嗜睡、头痛、口干、颜面潮红、恶心及心动过速或心律不齐等症状。本药物不宜经过透析清除，如意外过量服用，应该立即处理。### 禁忌婴幼儿、严重肾功能不全者、过敏者禁用奥美拉唑。肾功能不全者，应该慎用。### 注意事项1?治疗胃溃疡时，应首先排除溃疡型胃癌的可能，因用本品治疗可减轻其症状，从而延误 治疗；│2?肝肾功能不全者慎用；│3?本品为肠溶胶囊，服用时注意不要嚼碎，以免药物在胃内过早释放而影响疗效。### 不良反应尚不明确

## `dose_table.json:entries:ppi_pantoprazole_single_dose_kb_v0`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `candidate_refs_found`
- support_level: `same_drug_dose_regimens`
- candidate_source_ref_count: `1`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate refs come from dose_regimens entries for the same canonical drug. Human review must decide whether those indication-specific refs support this broad single-dose screening entry.

- ref: `PPI_说明书包_精简版_20260511/泮托拉唑.md` / `c817a47e-fb48-4bdd-a4b8-ec621682c5ff::kb::1` / `sha256:74d3ed8072e63f232dc9bde37e5e521de9c35d09ced73477608f868c931a8467`
  - quote: ## #2 泮托拉唑肠溶片（参考规格：40mg/片 / 厂家：Byk-Gulden Lomberg Chemische Fabrik GmbH）### 适应症1.十二指肠溃疡。│2.胃溃疡。│3.中、重度反流性食管炎。│4.与下述药物配伍用能够根除幽门螺杆菌感染:│(1) 克拉霉素和阿莫西林。│(2) 克拉霉素和甲硝唑。│(3) 阿莫西林和甲硝唑。（详见用药方法）以减少该微生物感染所致的十二指肠溃疡与胃溃疡的复发。提 示泮托拉唑不用于治疗病变轻微的胃肠道疾患?如神经性消化不良。在应用泮托拉唑治疗胃溃疡前?须除外胃与食道的恶性病变?以免因症状缓解而延误诊断。反流性食管炎的诊断应经内镜检查核实。### 用法用量1.本品若无医师特殊处方，应按下述方法服用，请遵守这些方法，否则可能疗效不佳。│2.对伴有幽门螺杆菌感染的

## `dose_table.json:entries:ppi_rabeprazole_single_dose_kb_v0`

- type: `dose`
- source_file: `dose_table.json`
- repair_status: `candidate_refs_found`
- support_level: `same_drug_dose_regimens`
- candidate_source_ref_count: `2`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate refs come from dose_regimens entries for the same canonical drug. Human review must decide whether those indication-specific refs support this broad single-dose screening entry.

- ref: `PPI_说明书包_精简版_20260511/雷贝拉唑.md` / `bc341c63-f3f0-4e1a-b706-6c8460ab15e1::kb::2` / `sha256:5317d536fc7ad128bec8590b3d009dcb971736dc20ad476da8ed899d48abe98c`
  - quote: 药理作用：│(1)雷贝拉唑钠属于抑制分泌的药物，是苯并咪唑的替代品，无抗胆碱能及抗H2组胺特性，但可附着在胃壁细胞表面通过抑制H+/K+-ATP酶来抑制胃酸的分泌。此酶系统被看作是酸质子泵，故雷贝拉唑钠作为胃内的质子泵抑制剂阻滞胃酸的产生，此作用是剂量相关性的。动物试验证实雷贝拉唑钠在用药后不久即可从血浆和胃黏膜中排出。│(2)抑制胃酸分泌特性：在口服雷贝拉唑钠20mg后一小时内发挥药效，在2~4小时内血药浓度达峰值，在初次用雷贝拉唑钠23小时后可抑制基础胃酸量和由食物刺激产生的胃酸量，抑制率分别为69%和82%,且时间可长达48小时，此作用时间明显长于药代动力学中的半衰期（约1小时）。作用机制为抑制H+/K+-ATP酶。雷贝拉唑钠对胃酸分泌的抑制作用随剂量增加可轻微增强，但在三天后可达稳定水平。即使在停药后，
- ref: `PPI_说明书包_精简版_20260511/雷贝拉唑.md` / `bc341c63-f3f0-4e1a-b706-6c8460ab15e1::kb::0` / `sha256:51491a32c9ae7e84881945ad78f47f683ff02617dcff5ea6dccabf529f76bd9c`
  - quote: # 雷贝拉唑共 3 个通用名（每个通用名取最完整的一份说明书）## #1 雷贝拉唑钠片（参考规格：20毫克/片 / 厂家：Eisai Co.,Ltd Misato Plant）### 适应症适用于胃溃疡、十二指肠溃疡、吻合口溃疡、反流性食管炎、胃泌素瘤(卓-艾综合征)。### 用法用量1.口服给药：胶囊每次20mg，每天1～2次，单用或合用抗生素。│2.一般情况下，胃溃疡、吻合口溃疡、反流性食管炎的疗程以8周为限，十二指肠溃疡的疗程以6周为限。### 禁忌1.有药物过敏史者。│2.肝硬化患者。│3.高龄患者。│4.孕妇。### 注意事项1.应在排除恶性肿瘤前提下给药。│2.根据病情将用量控制在治疗所需的最低限度内。│3.不宜于维持治疗。### 不良反应1.血液系统：可引起红细胞、淋巴细胞减少、白细胞减少或增多、

## `gastroprotection_risk_model.json:medication_triggers:NSAID`

- type: `conditional_indication`
- source_file: `gastroprotection_risk_model.json`
- repair_status: `candidate_refs_found`
- support_level: `broad_risk_factor_quote`
- candidate_source_ref_count: `1`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate ref is a broad gastroprotection risk-factor quote naming NSAIDs, corticosteroids, and other antithrombotic exposure; human review must decide whether it is sufficient for this trigger class.

- ref: `PPI相关指南-知识库上传/口服抗栓药物相关消化道损伤防治专家共识.pdf` / `0fcadd8f-4cfe-4fa9-ac50-b1cc3cc21b9b::kb::1` / `sha256:ce24055adc62b7bda096fa4d285782347a10278d884acf9ad68ef5f4c3e7f0a2`
  - quote: ## 二、抗凝药物单纯抗凝或抗凝联合抗血小板治疗均显著增加消化道出血的风险 $ ^{[2,4]} $ ，局部和全身作用导致消化道损伤或易损部位（包括胃肠道恶性肿瘤）的出血。华法林相关的消化道出血风险与抑制维生素K依赖性凝血因子产生的抗凝作用相关。DOACs引起的消化道损伤与小肠黏膜通透性糖蛋白（permeability glycoprotein，P-gp）的调节相关。P-gp调节胃肠道内DOACs的浓度，联合应用影响P-gp的药物时可增加出血风险。达比加群在胃肠内转运过程中激活，可引起消化道出血，尤其是下消化道出血。阿哌沙班引起的消化道出血风险低于其他Xa因子抑制剂，可能与药物的剂量、峰浓度和清除等差异相关 $ ^{[4]} $ 。## 消化道损伤和出血的风险评估和预防## 一、消化道损伤高风险人群的特点服用抗

## `gastroprotection_risk_model.json:medication_triggers:anticoagulant`

- type: `conditional_indication`
- source_file: `gastroprotection_risk_model.json`
- repair_status: `candidate_refs_found`
- support_level: `broad_risk_factor_quote`
- candidate_source_ref_count: `1`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate ref is a broad gastroprotection risk-factor quote naming NSAIDs, corticosteroids, and other antithrombotic exposure; human review must decide whether it is sufficient for this trigger class.

- ref: `PPI相关指南-知识库上传/口服抗栓药物相关消化道损伤防治专家共识.pdf` / `0fcadd8f-4cfe-4fa9-ac50-b1cc3cc21b9b::kb::1` / `sha256:ce24055adc62b7bda096fa4d285782347a10278d884acf9ad68ef5f4c3e7f0a2`
  - quote: ## 二、抗凝药物单纯抗凝或抗凝联合抗血小板治疗均显著增加消化道出血的风险 $ ^{[2,4]} $ ，局部和全身作用导致消化道损伤或易损部位（包括胃肠道恶性肿瘤）的出血。华法林相关的消化道出血风险与抑制维生素K依赖性凝血因子产生的抗凝作用相关。DOACs引起的消化道损伤与小肠黏膜通透性糖蛋白（permeability glycoprotein，P-gp）的调节相关。P-gp调节胃肠道内DOACs的浓度，联合应用影响P-gp的药物时可增加出血风险。达比加群在胃肠内转运过程中激活，可引起消化道出血，尤其是下消化道出血。阿哌沙班引起的消化道出血风险低于其他Xa因子抑制剂，可能与药物的剂量、峰浓度和清除等差异相关 $ ^{[4]} $ 。## 消化道损伤和出血的风险评估和预防## 一、消化道损伤高风险人群的特点服用抗

## `gastroprotection_risk_model.json:medication_triggers:antiplatelet`

- type: `conditional_indication`
- source_file: `gastroprotection_risk_model.json`
- repair_status: `candidate_refs_found`
- support_level: `broad_risk_factor_quote`
- candidate_source_ref_count: `1`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate ref is a broad gastroprotection risk-factor quote naming NSAIDs, corticosteroids, and other antithrombotic exposure; human review must decide whether it is sufficient for this trigger class.

- ref: `PPI相关指南-知识库上传/口服抗栓药物相关消化道损伤防治专家共识.pdf` / `0fcadd8f-4cfe-4fa9-ac50-b1cc3cc21b9b::kb::1` / `sha256:ce24055adc62b7bda096fa4d285782347a10278d884acf9ad68ef5f4c3e7f0a2`
  - quote: ## 二、抗凝药物单纯抗凝或抗凝联合抗血小板治疗均显著增加消化道出血的风险 $ ^{[2,4]} $ ，局部和全身作用导致消化道损伤或易损部位（包括胃肠道恶性肿瘤）的出血。华法林相关的消化道出血风险与抑制维生素K依赖性凝血因子产生的抗凝作用相关。DOACs引起的消化道损伤与小肠黏膜通透性糖蛋白（permeability glycoprotein，P-gp）的调节相关。P-gp调节胃肠道内DOACs的浓度，联合应用影响P-gp的药物时可增加出血风险。达比加群在胃肠内转运过程中激活，可引起消化道出血，尤其是下消化道出血。阿哌沙班引起的消化道出血风险低于其他Xa因子抑制剂，可能与药物的剂量、峰浓度和清除等差异相关 $ ^{[4]} $ 。## 消化道损伤和出血的风险评估和预防## 一、消化道损伤高风险人群的特点服用抗

## `gastroprotection_risk_model.json:medication_triggers:glucocorticoid`

- type: `conditional_indication`
- source_file: `gastroprotection_risk_model.json`
- repair_status: `candidate_refs_found`
- support_level: `broad_risk_factor_quote`
- candidate_source_ref_count: `1`
- recommended_action: `review_and_patch_source_json_then_rerun_v3a1b1_importer`

Candidate ref is a broad gastroprotection risk-factor quote naming NSAIDs, corticosteroids, and other antithrombotic exposure; human review must decide whether it is sufficient for this trigger class.

- ref: `PPI相关指南-知识库上传/口服抗栓药物相关消化道损伤防治专家共识.pdf` / `0fcadd8f-4cfe-4fa9-ac50-b1cc3cc21b9b::kb::1` / `sha256:ce24055adc62b7bda096fa4d285782347a10278d884acf9ad68ef5f4c3e7f0a2`
  - quote: ## 二、抗凝药物单纯抗凝或抗凝联合抗血小板治疗均显著增加消化道出血的风险 $ ^{[2,4]} $ ，局部和全身作用导致消化道损伤或易损部位（包括胃肠道恶性肿瘤）的出血。华法林相关的消化道出血风险与抑制维生素K依赖性凝血因子产生的抗凝作用相关。DOACs引起的消化道损伤与小肠黏膜通透性糖蛋白（permeability glycoprotein，P-gp）的调节相关。P-gp调节胃肠道内DOACs的浓度，联合应用影响P-gp的药物时可增加出血风险。达比加群在胃肠内转运过程中激活，可引起消化道出血，尤其是下消化道出血。阿哌沙班引起的消化道出血风险低于其他Xa因子抑制剂，可能与药物的剂量、峰浓度和清除等差异相关 $ ^{[4]} $ 。## 消化道损伤和出血的风险评估和预防## 一、消化道损伤高风险人群的特点服用抗
