# L7 0.3.9：说明书小节交付、草稿留存及两项规则修复

日期：2026-10-05。用户已确认原报告接线设计第1–10条，以及补充修复A/B。本报告取代上一轮待确认报告；历史计划留在 `.codex-out-plan/`。未提交、推送、合并、发布或部署；未调用真实模型。

## 目标、因果链与完成条件

目标：修复 L7 的依据输入与问题可见性，让药师收到适用说明书小节、看到缺指南的问题，并能回看宿主处理前的模型草稿。

用户提供的真实运行证据：0.3.7 的按药语义检索给错剂型/小节或未交付，剂量维度大量未检查；0.3.8 的 `issue_basis_required` 又把缺指南的问题移除；台账修复把漏 verdict 的溶媒行补成未检查。草稿没有保存，无法核对被删内容。这里区分输入、规则和存储三个原因，不修改模型政策或检索算法。

完成条件：中英文、字形变体、跨页/多栏顺序、剂型/途径与别名选择、缺失回退、公平预算、实际交付引用、A/B规则与草稿权限/删除均有合成回归；portable包核验通过；本分支全量0 failures/0 errors，明确原因的skip除外。真实临床质量、耗时由Claude后续六次运行验证，不以离线测试冒充临床成功。

## 实现与接线

### 1. 说明书输入

新增 `backend/app/services/material_blocks/label_sections.py`，接到既有 `medication_lookup.lookup` 和 `run_record_agent` 的 L7 `medication_kb_lookup` 分支。

- `AuthorizationContext(kind='skill_run', actor_user_id, persisted_run_id)` → `resolve_retrieval_scope`，复用当前用户可读集合与该运行固定KB绑定求交。包内静态 kb-bindings 不替代运行权限。
- 从该scope的 canonical 文档中识别说明书候选；复用 gateway `browse_canonical_children` 的有序分页。gateway已有每页9个child的上限仅为分页大小，循环读到末尾，不新增文档总条数限制，也不新增直接查询 KB 正文的 owner。
- 复用既有药品主数据/别名以及 S3 途径匹配结果。匹配标题及【药品名称】，避免“测试药”误匹配“复方测试药”或“测试药甲”。按医嘱药名/原始名、剂型、途径选择；具体剂型优先于宽泛途径。剂型不明确时保留多份并标 `selection_ambiguous`，每段标明文档剂型。按药名加途径/剂型分组，口服与注射医嘱不会被按药名合并丢掉。
- 中文标准完整标题和FDA主标题切分，复用 `_compact` 的 NFKC 字形规范化与原始位置映射，正文保持原文。英文子标题、目录点线与行内交叉引用不当作主小节边界。
- 复用当前 canonical 投影从IR获得的阅读顺序，不按原始多栏行交错拼接。重复窗口按同source-unit原始字符偏移核对并去重；窗口缺口/重叠不一致、unknown源单元、投影缺失或无标题时记录单药原因并回退检索。没有可证明的原文次序时不自行猜顺序。
- 用法用量/DOSAGE AND ADMINISTRATION、儿童用药/USE IN SPECIFIC POPULATIONS优先；禁忌和相互作用在所有药主要小节尝试后再分配。完整小节可由多个原始chunk片段组成，每片附doc_id、page_no、section_name与source_ref；跨页保留各页定位。
- 使用现有输入预算，先按药分配，再在该药剂量/儿童片段间分配；药间轮转，额外小节最后。只能在句界软截断并加既有通知；不能安全截断的长句只省略该片段。实际交付的 `section_complete=false` 表明小节未完整交付，不让整份报告失败。
- 无说明书或关键小节缺失时继续原有 `search_skill_kb`。保留已切出的可用小节，并补回退检索；不因一份说明书缺儿童小节阻断其他药/维度。

### 2. 回执与实际交付边界

继续使用原 `HostReceiptRegistry` 的真实chunk定位、typed parse/projection身份、run、scope、runtime owner与channel。没有自造chunk ID或只凭doc_id赋予引用资格。

同一chunk可能同时包含多个标准小节，回执仍记录该真实chunk；`DeliverySet.kb_section_content` 仅在模型实际响应确认该次请求送达后登记宿主交付的小节片段。报告gate逐片验证实际送达文本是回执原文的字面子串，并仅把送达部分放进依据摘录。未交付正文不能借同chunk回执进入报告。没有小节片段的历史检索继续原有前缀验证。合成负例证明编造片段仍触发 `basis_not_delivered_to_model`。

### 3. Trace与空对象

`material_medication_lookup` 现在记录每组药的entry_ids、matched_doc_ids、候选小节名、returned_count、reason_codes，并在实际模型交付后补delivered_count、delivered_sections（doc_id/页码/小节/完整性）、undelivered_reason_codes。`material_medication_kb_delivery` 和最终报告交付摘要也只计实际发送过的packet，不能把最后一次未发送的预算拟合当成已阅读。

缺失/回退原因包括 `label_not_found`、`label_sections_missing`、`label_dosage_missing`、`label_pediatric_missing`、`label_order_unreliable`、`label_window_discontinuity`、`label_projection_incomplete`、`label_fragment_uncitable`、`input_budget`、`model_not_delivered`。只记录ID、计数、小节名、原因码，不记录药名、文档标题或正文。

已覆盖生成→统一trace序列化→PostgreSQL→详情读取的合成replay，字段不会变为空对象。用户提供的历史空对象没有原始trace和对应API响应，本轮不读取真实患者运行，因此不能虚构历史清空发生在哪一层；Claude真实运行还需核对该字段是否正常。当前代码的候选/实际交付信息已补齐，并有持久化读取证据。

### 4. 草稿保存、权限与生命周期

新增 `patient_record_report_drafts` PostgreSQL表，与最终报告的general_runs同存储与备份等级，字段为run_id、round_no、model_content、created_at、review_status、review_json；复合主键为run/轮次，run外键 `ON DELETE CASCADE`。

L7每次成功收到模型report content后，在strip fence、JSON修复、事实绑定、单项删除之前写入原文；以独立短事务保存，随后写入审查状态、格式修复、整稿拒绝及单项拒绝原因。即使后续报告审查失败，原文不会随该事务回滚。取消发生在模型返回后时保存原文并记cancelled_before_review；尚未审查的草稿保持pending，不能冒充已批准。

只保存模型报告content，不保存请求、患者输入副本、provider错误响应或独立reasoning字段。真实调用的既有模型适配器已处理隐藏思考；本改动不绕开该处理。

主动读取入口：`GET /api/v1/patient-records/runs/{run_id}/drafts`。调用最终报告的 `bound_run_read_access`，包含当前病历权限与补充材料权限；不接受仅凭运行创建者访问无病历权限的草稿，不对未绑定运行返回草稿。响应为 `Cache-Control: private, no-store`。通用运行详情、列表、trace、事件不自动携带草稿正文；本次没有新增前端。

保留期与运行/最终报告一致，无独立过期天数；删除运行级联删除草稿。核对了现有 `skill_service` 删除流程：先删运行事件再删general_runs；新表无需再建独立清理服务。测试先清既有事件再删除运行，验证草稿级联归零，未扩大其他表删除权限。

存储不可用时抛出固定诊断码 `PATIENT_RECORD_DRAFT_STORAGE_FAILED`，不吞错、不宣称已保存，异常不携带模型正文；当前L7停止该次执行。这是草稿留存这一明确交付条件失败，区别于可宿主修复的格式问题。没有把存储故障转换成临床问题删除或“无问题”结果。

### 5. 修复A：缺指南保留问题

删除 `issue_basis_required` 与其专用出院完整性豁免分支（现在所有有本次交付病历事实的问题均可带未核实依据提示，无需单独例外）。

- basis_refs=[]：保留问题，basis_status=not_found。
- 无效/其他运行/未交付KB引用：继续拒绝该引用；移除不可用引用及相关占位引用，保留有病历出处的问题，basis_status=unverified。
- 两类均在报告显示“依据未核实，需药师确认”。不把来源核验升级成临床审核，不把问题从报告藏掉，不降低其他维度结论。
- 维度已引用问题却同时写basis_not_found时，保留issue:Ix，将依据缺口写入reason，不修成已查无问题，也不让该字段把问题引用改成未检查。
- 本次交付材料中无法定位/编造的病历事实及依赖它的问题仍单项移除；scope、内容哈希、可引用资格和实际病历交付校验保留。词法医学分析扫描仍只提示，不充当临床裁判。

回归以0.3.8的 `issues[0]` / `issue_basis_required` 路径形态构造五项缺指南问题，全部保留；unknown病历事实负例仍单项移除并重新映射台账。同步修正宿主附加prompt和包内说明，避免提示词继续要求“缺指南不能提问题”。

### 6. 修复B：漏verdict溶媒行

在L7台账格式修复中，漏verdict且未提供实质维度判断的整药行：优先使用已交付药品条目的category_code，其次行内已有合法category_code，或reason明确说明溶媒/载体；补not_applicable、category_code和分类原因，并记录 `ledger[0].verdict / required_field_missing / not_applicable_from_category`。空dimensions不再反向覆盖已恢复的不适用结论。

合成八行回归覆盖分类/明确reason两条路径；普通药及否认溶媒的reason不会被猜为不适用。稀疏维度的省略值仍补未判断，不把治疗用药漏verdict猜成已查。

### 7. 0.3.9包

更新SKILL.md、manifest版本/来源说明、输出合同/schema；同步两个既有包版本断言。未修改模型配置、线上skill/KB绑定或发布状态。

使用 `portable_method_package_contract.build_checksums_manifest` 先重建checksums，再 `compute_package_hash` 更新manifest，按同owner规则核验（manifest哈希计算排除其自身package_hash字段）。

当前package_hash：`sha256:f9eee5c75e29992a9be5babf4a64c5f09aa3966e28d04d2b7f387f6e8f52e962`。

## 规则必要性复核

| 规则/限制 | 防止的真实风险 | 更简单的已有手段 | 违反时行为 |
| --- | --- | --- | --- |
| 运行固定KB范围、当前ACL、typed身份 | 读到别人的私有文档或错误解析版；静态绑定不能证明授权 | 直接复用resolve_retrieval_scope/gateway | 权限/身份失败拒绝读取，不能伪装成无资料 |
| 药名/剂型/途径匹配 | 口服儿童剂量被注射浓溶液段落代替 | 既有药品主数据、S3途径、明确剂型；歧义多份交付 | 单药提示歧义/回退，不整稿作废 |
| 标准主标题、投影顺序、窗口连续性 | FDA子标题/正文引用误切节，多栏或漏窗造成剂量限定错拼 | 复用规范化与gateway有序分页 | 单药/小节回退并记原因，不猜正文 |
| 原始回执+实际交付子串核验 | 找到但没发送、预算裁掉或编造片段被当已阅读 | 既有registry/DeliverySet；只补宿主小节片段登记 | 拒绝该引用；L7问题保留未核实提示，编造病历事实才移除依赖项 |
| 既有每页9child、回执摘录界限 | 控制单次读取及既有引用对象大小 | 分页读全；不另设全文条数限。不可引用长片段显式回退 | 分页不截断总文档；不可引用仅该片段留缺口 |
| 既有输入/时间预算与安全句界 | 输入超模型容量；截掉剂量单位/分龄限定；先查药占完上下文 | 沿用RunBudget，药间轮转，剂量/儿童优先 | 单项软截断/未交付提示；不新增字数、轮次、秒数硬限 |
| 草稿同报告ACL、正文不进通用trace | 草稿包含被拒患者内容，通用追踪会扩大暴露 | 直接复用bound_run_read_access及no-store | 非授权读取拒绝；不授予新的角色权限 |
| 原文先存、run关联级联删除 | 0.3.8无法事后核对被删问题；产生独立永久草稿副本 | 原trace只有原因无正文，无法覆盖；随run lifecycle | DB不可用显式失败；无新清理服务/虚构天数 |
| 缺指南不删问题 | 0.3.8 s1/s5真实问题因儿童KB缺失全部被藏掉 | 用既有not_found/unverified和药师提示 | 删除issue_basis_required；拒绝无效引用但保留问题 |
| 漏verdict宿主修复 | 八行溶媒从不适用变成未检查，扭曲覆盖率 | 已有分类或明确reason | 补not_applicable/原因；普通药不猜结论；格式不整稿拒绝 |
| 包版本/checksum/hash | 声明版本与实际prompt不一致，无法复现 | 原portable contract | 构建核验失败不能交付READY包 |

没有新增“必须有儿童说明书才能报告”、整稿指南门禁、医学规则裁判、格式条数/字数/次数硬限。旧无指南删除规则已移除。对患者事实出处、实际交付和权限的证据要求未放宽。

## 验证与复现

所有测试在本worktree的backend目录运行，解释器使用用户指定的主目录venv，仅借用依赖，不从主目录导入app代码。专用库 `yxdp2_l7label_20261005_test`；未复用其他任务测试库或真实运行库。pycache及本次日志仅在本worktree `.codex-out/`。

已执行：

- A/B首轮聚焦31 tests：0 failures/0 errors。
- 新增两份测试文件14个合成/测试PG用例；覆盖小节/字形/跨页/FDA子标题、药名边界与多剂型、多途径不合并、回退、公平预算、五项缺指南问题、八行溶媒、实际片段引用正反例、原文先存与单项拒绝原因、草稿owner/other ACL、私有API、trace不含草稿正文、run级联删除、存储故障固定诊断。
- 最终聚焦62 tests：0 failures/0 errors，1 skip（`optional frozen L7 snapshot`，没有设置L7_MEDICATION_SNAPSHOT，也没有读取真实患者快照）。日志 `.codex-out/focused-final.log`。
- 首次全量12251 tests / 381.447s：2 failures/1 error/114 skipped，已查明并修正：说明书模块的新增直接KB查询被边界测试拦截，改成复用gateway既有分页；另一处版本断言仍是0.3.8；删除运行测试需要先清掉既有general_run_events。未修改边界白名单或放宽它。
- 最终全量：12253 tests / 380.956s，0 failures / 0 errors，114 skipped。日志 `.codex-out/full-tests-final.log`。没有为取得通过放宽检索边界或删除失败用例。
- `git diff --check`通过。没有前端改动，因此未运行tsc/npm install。没有导出main或仓库副本。

## 风险与边界

- 离线验证不证明实际KB内容、患者剂型识别、dose checked比例、问题临床正确性或耗时改善。实际KB可能尚未生成canonical投影、标题不含可识别说明书标记、药品别名不齐全、标题未载剂型或阅读顺序不可确认；这些情况走明确回退/歧义交付，后续用trace与草稿核对。
- FDA USE IN SPECIFIC POPULATIONS按完整主小节交付，可能包含孕妇/老人等内容；不凭模型推断重新裁成儿童规则。
- 对旧回执长度边界无法表示的说明书片段，显式标不可引用并回退，不私造引用。预算不足的小节必须看section_complete，不能把送达一部分理解为完整。
- 草稿留存没有自动临床批准含义。药师复核仍是临床准确性的决定来源。DB存储故障会显式中止本次L7，运行恢复机制不在本任务扩展。
- 历史空对象根因没有真实trace原件可独立重放；当前三层合成证据不替代Claude对新真实运行的核对。

## Now / Later / Not needed

**Now（完成）**：本次授权的输入小节、trace、草稿权限/生命周期、A/B修复与0.3.9包；最终全量通过，专用测试库与本任务pycache已清理。

**Later**：Claude跑s1/s4/s5各2次，记录version/run_id、剂量维度checked分子/分母、basis_status分布、问题数、总耗时；先核对material_medication_lookup的逐药匹配/交付/回退，再用私有draft入口审查每轮被拒或修复内容。真实患者/草稿内容只保存在既有私有数据库或仓库外 `~/.yxdp2/`，不要复制进本报告/仓库。

**Not needed**：模型/路由/思考配置、基础设施、检索算法重构、证据放宽、新建skill/通用全文协议、前端草稿编辑器、独立清理服务、真实模型benchmark、发布部署、main对比导出、提交推送合并。

全量skip说明：没有为本任务开启额外opt-in环境变量或读取真实患者快照。静态跳过清单已保存 `.codex-out/skip-inventory.json`，共78项：未显式开启的PG/DB集成、可选sandbox/Docker/Node smoke、已退休Python Default Agent/直接Skill工具合同、仓库未提供的真实模型捕获包及可选L7快照等。其余运行期skip由既有测试的SkipTest处理私有历史录制/病历夹具或可选外部回放缺失等前置条件；本任务新增14个用例没有skip。114个skip不作为临床、真实模型或外部环境通过证据。

资源清理：已执行 `DROP DATABASE yxdp2_l7label_20261005_test`；已删除仅本任务创建的 `.codex-out/pycache`。保留既有 `.codex-out-plan/`、`.codex-out/codex.log`、`.codex-out/prompt.md` 及本任务小型验证日志，不处理无关文件。

交付状态：HEAD仍为 `1ff21e1e69b6c6093df5e5e723939c8910a17911`，分支fix/l7-label-sections；所有改动留在本worktree，index未暂存。本报告不包含患者内容；未读取.env，未修改主目录、真实运行数据库或MiniMax配置，没有模型调用/提交/推送/合并/部署。已完成用户本轮授权的实现与离线验证，后续Claude真实运行不属于本轮模型调用授权。

READY
