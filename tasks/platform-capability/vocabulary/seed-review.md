# S1 种子审核

审核基线：2026-10-05 用户批准的 v1 方案及三项决定；代码 `9b63a25259dc2739593be001e7417bb63e284010`。仅公共 frequency / route 种子，医院 overlay、发布指针与模型建议均未开放。运行不依赖个人 home 目录。

## 来源与分发边界

读取 `~/.yxdp2/vocab-sources/tables/` 的 UTF-8 BOM CSV，代码保持字符串。生产 JSON 仅保存必要术语事实、概念、审核别名、源表哈希和出处。没有原 PDF、医保目录、药品产品/剂型/单位表。来源许可按 2026-10-04 研究快照记录，没有重新确认开放授权；公开下载不等于全文再分发许可，也不给整个种子套 MIT/CC0。

| 来源 | 使用 | SHA-256 / 许可说明 |
|---|---|---|
| [WS/T 364.12—2023 官方发布入口](https://www.nhc.gov.cn/fzs/c100048/202310/16a32e2b1c0b42e99480b945ef10c0dc.shtml)，表48 CV06.00.228 | 全部14条频次事实；01/09保留前导零 | CSV `97a93508689d123f0b6933106c28f69fc874ecb9c8b83b5de1cbf3ba01af6e0b`；未发现开放再利用许可，保留署名/版权，不复制全文 |
| 同标准表2 CV06.00.102 | 全部26条途径事实；4/404/6保留上位含义 | CSV `fba2ab7bd217237a90eebc8f4e182dc23e44a202a91fdbaad29425894743b7e5`；同上 |
| [HL7 GTSAbbreviation 5.0.0](https://terminology.hl7.org/CodeSystem-v3-GTSAbbreviation.json) | 必要间隔补充 q2h/q4h；不虚构国标码 | CSV `c3c8ecd95c4aa2337ba86838a208d4b03405cbdaeca390ae5c9b381ef954dbe8`；[HL7 自有术语 CC0](https://terminology.hl7.org/en/license.html)，不包含第三方术语许可 |
| [中国药物警戒投稿指南](https://zgywjj.magtechjournal.com/CN/column/item53.shtml)，四、文字格式、国际代号与缩写 | ivgtt、im、ih、po、tid 等必要事实 | CSV `8eb408a0fb9b4aba3fb5a07552d4218dd878e193213cacd5ae4a30e61c3570bd`；未发现开放再利用许可，仅记录术语事实，不复制网页正文 |
| 现有代码与批准方案 | 中文写法、sc、iv drip、qm/qn、事件及参数语法 | 文件、SHA、来源及审核边界记入 JSON `sources`；不是新国标或医院临床批准声明 |

## 冲突与逐项决策

| 写法/问题 | 来源或现代码 | S1 决定及原因 |
|---|---|---|
| bid 与 q12h | 旧消费者只留每日次数 | 独立 count_per_day=2 与 interval_hours=12，投影可均为2/day，不合并概念 |
| q24h→qd | 旧引擎子串归一化 | 禁止；q24h 独立 interval_hours=24，无国标码。供药投影1/day不改变临床允许频次；旧引擎暂不迁移 |
| ivgtt→iv | 旧引擎 iv 子串 | ivgtt 精确匹配 iv_drip；不触及旧引擎，只有新 supply-days 使用 |
| iv=静注 | 发行方指南；当前 route regex 判为注射 | 裸 iv ambiguous，列出 iv_drip/iv_injection 两个候选，不能触发注射容器公式。未知医院不猜 |
| 国标404 | 静脉注射或静脉滴注 | 保留 intravenous 上位概念，broader_only；两细分概念分别关联404（broader mapping），不互相合并 |
| 静注/静推/静脉注射 | 当前代码 | iv_injection；静滴/静点/静脉滴注/iv drip/ivdrip/ivgtt 为 iv_drip；必须整个单元格确定命中 |
| po/口服/oral；im/肌内注射；ih/sc/皮下注射 | 发行方及代码 | 分别 oral、intramuscular、subcutaneous；不是 substring 匹配 |
| st、prn、必要时、术前/术中 | 国标与当前代码 | 事件/按需，无固定每日次数；术前30min仅保留事件偏移，不当间隔 |
| qod；biw/qw | 国标 | cross_day；qod=1/2天。只允许明确平均供药投影，附跨日平均标签；默认日剂量投影拒绝平均 |
| qm/qn/Hs | 代码/国标 | morning/night/bedtime 独立事件，不因1/day合并 |
| 未知 vs 其他 | 旧引擎未知非空亦计识别 | unknown/missing/ambiguous/broader_only 均非 recognized；只有原词确为国标“其他”才可 matched，但无固定计算语义 |
| qNh、每N小时、每日N次、N次/日/天/d、N/day | 当前算术解析器与批准方案 | 固定语法登记，数字由纯解析器读取；正数才匹配；N=1/2/3/4次数可对应 qd/bid/tid/qid，间隔不映射次数概念。无已知标准码的参数频次留空 |
| 外用/局部应用 | 代码 | 仅局部用药上位概念，broader_only；不猜具体途径 |
| 泵入、管路冲洗、瘤体内注射、穴位注射、喷口腔、涂患处、输注、ig | 当前不同入口/公共候选 | 不批准为标准途径别名；S1无确定来源/细分映射，保留 unknown，不猜静脉，不落“其他” |
| 随意删空白或句点 | 旧 supply-days 去全部空白/route点 | 新匹配器仅全半角转换、空白折叠、汉字间空白；不拼 `q1 2h`、`b id`、`iv+drip`，不接受未批准 `i.v.`。原文与原始单元格 span 始终保存 |
| 路线未知而数量是支/瓶 | 旧算法默认按可拆分含量计算 | gap；已明确注射剂药名/剂型可独立证明一次性容器。匹配“其他途径”同样不足以决定容器分支 |
| 历史冻结材料 | 无 terminology_ref 的旧marker | 显式 legacy adapter 保留原供药v1行为及原JSON形状/哈希。历史错误不当作新seed映射；未知legacy版本或seed哈希必须失败，不回落最新版 |

生产种子 SHA-256 以 `backend/app/data/terminology/manifest.v1.json` 为准；最终值及验证证据写入 S1 报告。来源事实与公共别名分别保存；每个概念/别名带 source_refs，标准映射带版本/字符串代码。
