# PPI 第 15 轮无效引用降级：根因与修复

## 结论

根因是 **把可定位的分段摘引当成必须连续的引文**，不是 v10 改变交付编号、顺序或文档。序号 36、46 的模型均提交了本项实际交付的正确 `source_ref`；表 1-1 引文全部文字可按原文顺序定位，但最长连续匹配仅占引文 72.22%，低于旧规则 80%。序号 36 的另一条引文最长连续片段仅 23 字，也低于旧规则 24 字及 80% 两项门槛。

已在 `ppi_io_control.match_delivered_quote` 增加严格的分段摘引匹配，并回填包含省略部分的真实交付原文。第 15 轮序号 36、46 的 `indication` 均恢复为 **不合理 / 已引用指南**，依据分别 2 条、1 条。序号 46 的第二条改写仍拒绝，不为了消除审计标记接受不可核实文字。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppibasis`，分支 `fix/ppi-invalid-basis`，基线 `e1d199b8f3c131ef9cf5bcd1675fdc85aed5db64`（含 #677）。初始跟踪文件与 index 干净；已有 `.codex-out/` 保留。本次仅修改引用匹配、添加回归测试及本报告，无 commit、push、merge、发布或生产数据修正。

完成条件：取到完整隐藏响应；用本项冻结交付清单证明拒绝原因；最小修复；两轮各 60 张冻结响应离线重放；两张目标恢复；第 15 轮全部标记计数；独立库全量后端零失败并 drop。

## 原始响应与交付证据

只读查询 `workflow_v2_iteration_items` 的 `frozen_input_json`、`result_json`、`attempts_json`，以及 `general_runs.inputs_json._table_review.sources`。四个目标响应都存在于 **`result_json.model_response.content`**，attempt 数均 1、`truncated=false`，取出后在内存通过生产 `_parse_llm_output` 解码。不是拿降级后的空 `basis` 推测模型提交内容。定位及响应 SHA-256：`.codex-out/invalid-basis/raw-locations.json`。

| 轮次 | 冻结 run | 序号 | 完整响应 SHA-256 |
| --- | --- | ---: | --- |
| 14 / v9 | `45c977d7-4e62-4d4e-950a-05fc56b545a1` | 36 | `96e4cd38370291dbf2f96add1e00a852ae82371c1d78dd26be26579a3ef9d234` |
| 14 / v9 | 同上 | 46 | `bca1a9c1932001663b94683194c2807ac0a517f2a371552abf9171b148673fa6` |
| 15 / v10 | `22681360-95af-4f41-aa06-5244226e1d4d` | 36 | `f54de86a87d7ad5de9e70fb34d078dc564eec3a29f32b23b83df154d8f4c635a` |
| 15 / v10 | 同上 | 46 | `abb8b57e13ab00e53c17d732527831fd8ff8ebfab6f524f736b35867bb30087c` |

两轮均冻结 8 个来源，目标依据 doc 均为 `d11fb7ad-f11f-446b-a295-f939817dfc5d`；parse 为 `prun_d81d68e13e534cfee6b21aeb3e69bc30`，projection 为 `drp_a402b2a10ff47c79cc207dd6dbc523b2`。没有用当前最新 parse 替换历史来源。

两轮序号 36 各交付 10 段，序号 46 各 9 段。逐段对比 `(citation_id, text_sha256)`，每个序号的全部文本及顺序一致；仅运行级 `source_ref` 后缀不同。首四段如下，两轮两张均相同：

| 本项编号 | 第 14 轮 ref | 第 15 轮 ref | 文本字符数 | 交付文本 SHA-256 |
| --- | --- | --- | ---: | --- |
| G1 / 表 1-2 | `src1-24fe22105c91` | `src1-84cd522fada9` | 85 | `b626b56386ce1d1382ff0d00e7494fb9f195f4c75c1aca61c75115d2c0d7abbd` |
| G2 / 表 1-1 | `src3-24fe22105c91` | `src3-84cd522fada9` | 83 | `206e717613893872853c5a73a7f54f2e1eded80eb3f0d17ca02eb8ac9abd3134` |
| G3 | `src34-24fe22105c91` | `src34-84cd522fada9` | 137 | `ef65bc6eb614d71189c8d75b316ace4f9859ec2052ab659b518bc3cb8530e8ab` |
| G4 | `src35-24fe22105c91` | `src35-84cd522fada9` | 337 | `72b51373fd4381900d3979a68095fdbb4bb58245514295d672b83e09b92b4d8e` |

G2：第 2 页，chunk `kbc_949307b722e7b6f3009c6d1f25b4a8b772b5637c`；G3：第 9 页，chunk `kbc_b1f4e2792f6f6d369f4006d3eef120ca695f6019`。两张每轮均提交这两个 ref，没有引用 G1 或其他文档。全部交付逐条比较数据见 `.codex-out/invalid-basis/inspection.json`，所有目标引文指标见 `claim-provenance.json`。原始响应、引文和患者字段仅在内存读取，不导出。

## 每条实际 basis 为什么被拒绝

以下字数均为现有 NFKC、去空白/标点归一化后的字数。引文指纹可在原隐藏响应中核对，不输出患者原文。

| 轮次 | 序号 | 实际提交 ref / 编号 | 引文字数 | 按序匹配片段 | 最长连续占比 | 旧结果 / 原因 |
| --- | ---: | --- | ---: | --- | ---: | --- |
| 14 | 36、46 | `src3-24fe22105c91` / G2 | 68 | 68 | 100% | 接受 / `normalized` |
| 14 | 36、46 | `src34-24fe22105c91` / G3 | 112 | 112 | 100% | 接受 / `normalized` |
| 15 | 36 | `src3-84cd522fada9` / G2 | 54 | 15 + 39，原文中间省略 12 字 | 72.22% | 拒绝 / `continuous_ratio_below_0_8` |
| 15 | 36 | `src34-84cd522fada9` / G3 | 39 | 16 + 23，原文中间省略 25 字 | 58.97% | 拒绝 / `continuous_chars_below_24`、`continuous_ratio_below_0_8` |
| 15 | 46 | `src3-84cd522fada9` / G2 | 54 | 15 + 39，原文中间省略 12 字 | 72.22% | 拒绝 / `continuous_ratio_below_0_8` |
| 15 | 46 | `src34-84cd522fada9` / G3 | 47 | 16 + 16 + 4 + 1 + 1；9 字无法逐字匹配 | 34.04% | 拒绝 / `quote_not_locatable` |

第 15 轮四条引文 SHA-256（顺序对应上表后四行）：

1. `13aaf74b923901ce946c7f15d0d665a4ca86573d53ea0103d9b7b974c80e4bd5`
2. `3122a45a179c5932fbcd68633bbe4d33e863ca9063fbb3b0c9766b4c22e87e46`
3. `1388dff78148d057dfef307b510ae32808bcac744cdf4b6fcbd4a78b7a226d03`
4. `b0baee77bcfd466188dbeec5b1242576fe58a813eb0d108d2aec69fabddd7b9b`

序号 36 的两条都有显式省略号；序号 46 的 G2 没有省略号，但同样是删除原文中间文字后的连续片段拼接，全部 54 字有出处。它不是错号。序号 46 的 G3 是不能全部逐字核实的改写，不能为恢复两条依据而强行接受。

因果链：模型保持 `indication=不合理` → 提交缩写引文 → 旧匹配器仅取最长连续片段，忽略其他真实片段 → 所有 claim 被过滤并记 `invalid_basis_ignored` → `basis=[]` → `validate_io_result` 添加 `依据未核实` 并将 verdict 改为 `需人工`。序号 36 的两轮模型 reason SHA-256 完全一致；序号 46 的 reason 文本指纹不同，但模型 verdict 同为不合理。两张宿主 `required_verdict` 均为空、`triggered_rules=[]`，所以没有宿主确定性草案替代模型结论。

渲染代码 `table_review_result_contract.render_guideline_passages` 确实在最终整批渲染时统一编 G1…Gn；固定补充段落可能改变其他处方的排序，但这两张真实交付无变化。没有证据支持修改编号机制，因此本次不改检索、渲染或内容 v10。

## 最小修复及边界

生产修改仅 `backend/app/services/ppi_io_control.py:22`。完整连续引文仍按原逻辑接受；连续匹配失败时增加 `ordered_fragments` 分支：归一化引文至少 24 字；由至少两段组成；**每段至少 12 字、全引文 100% 字符覆盖、原文顺序一致、都在同一条本项交付文本内**。不要求模型使用省略号，不做同义词或语义猜测，也不降低原连续片段的 80% 门槛。

为什么保留片段长度：排除靠散落药名、疾病词或单字拼出一句话的匹配；这两张需要恢复的片段最短 15/16 字。12 字是保守的片段识别下限，24 字沿用既有最低证据长度；不是按两张处方序号设置特例。

宿主回填从首段到末段的 **真实交付原文完整跨度**，保留原文中被省略的栏目、条件与限定词，而非发布模型拼接文字。记录 `basis_quote_ordered_fragments`，继续通过原 receipt 绑定得到 doc/page/chunk/parse/projection。未交付段落、其他 item/run、错误来源范围、伪造文字、乱序或多出处歧义仍不能由新分支接受。

新增分支要求零新增引文字符；原有 `common_fragment` OCR 容错保留，其行为是只发布实际匹配的原文、不发布未匹配模型尾段。本次没有将所有模型改写都视为原文，也不声称通过引用校验就证明医学推理正确。

负例与成功例覆盖 `backend/tests/unit/test_ppi_invalid_basis.py`：显式/无标记省略、全半角/换行、真实跨度回填；编造条款、未交付文档、乱序、散词、空交付、跨 item/run、错号唯一恢复与歧义拒绝；单靠 reason 声称对照清单仍不造依据。另验证原文限定条件在回填时恢复。

## “无适应证”时宿主绑定清单的评估

建议：**在模型引文仍能确定性定位到本项交付清单时，由宿主恢复并绑定原清单，而不是因摘引格式降级；本次已经这样实现。** 来源属于事实定位，临床排除结论仍来自冻结模型判断，不增加新的宿主医学硬判。

不建议本次加入“basis 为空，只要 reason 写了对照表 1-1/1-2，就自动附上清单”。两张的宿主均未产生确定性不合理结论；只匹配表号或“无适应证”措辞，不能证明模型完整排除了治疗、预防及其他已交付指南适用条件。风险是把真实来源错误地绑定给未经验证的否定推理，掩盖漏评条件或编造理由。还可能把一段标题/局部清单误当完整排除依据。

现有 `host_conclusion_drafts` 对宿主已经确定的否定结论会绑定本项交付清单及必要风险段；它不适用于本次两个 `required_verdict` 为空的输入。保留该边界，不用关键词新造硬判。将来若要处理完全无 basis 的同类响应，须先给出独立、可验证的适应证及预防条件覆盖规则；不属于本次最小修复。

## 两轮真实冻结响应离线重放

脚本 `.codex-out/invalid-basis/replay.py`，修前 `before.json`、修后 `after.json`。两轮各 60 个完整原响应、原冻结输入和原 `deliveries`；不重新检索、不重渲染、不调用生成/embedding/reranker 模型，也不改术语或宿主事实输入。读取生产库的连接为只读，单轮重放使用 repeatable-read 事务。

已保存引用身份直接取宿主 basis，并用冻结 doc/parse 范围内真实 chunk 的 doc/chunk/parse/projection 与交付子串验证；历史未引用段落只能在原冻结 doc/parse 范围唯一匹配真实 `kb_chunks.evidence_text` 后重建内存 receipt。第 14 轮 171 个保存身份、604 个唯一匹配；第 15 轮 173 个保存身份、627 个唯一匹配；未解析身份 0。没有用标题/页码猜 identity，也没有 mint/persist 新 receipt。

修前生产校验对两轮各 **60/60** 项重现原全部检查的 verdict、assessability、gap、basis_status、io_repairs 及 source_ref/quote；先证明重放基线可信再修。修前/后 120 张冻结输入、响应、交付的 SHA-256 全部一致。

| 轮次 | 序号 | 修前 indication / basis_status / basis数 | 修后 | gap |
| --- | ---: | --- | --- | --- |
| 14 | 36 | 不合理 / 已引用指南 / 2 | 不合理 / 已引用指南 / 2 | 空 |
| 14 | 46 | 不合理 / 已引用指南 / 2 | 不合理 / 已引用指南 / 2 | 空 |
| 15 | 36 | 需人工 / 依据未核实 / 0 | 不合理 / 已引用指南 / 2 | 空 |
| 15 | 46 | 需人工 / 依据未核实 / 0 | 不合理 / 已引用指南 / 1 | 空 |

统计口径：对 60 张所有检查的 `io_repairs` 数组逐项统计 **实际 `invalid_basis_ignored` 标记出现次数**。该数组按检查去重，同一检查丢掉两条 claim 仍计 1 次；不把原模型全部 claim 的失败数当标记次数。

| 轮次 | 张数 | 修前标记次数 | 修后标记次数 | 含标记处方数（前→后） |
| --- | ---: | ---: | ---: | --- |
| 14 | 60 | 6 | 1 | 5 → 1 |
| 15 | 60 | **15** | **5** | **9 → 4** |

第 15 轮残留：8/gastroprotection、14/indication、18/drug_choice、18/frequency、46/indication。8 的引文由 23+7 字组成，短片段不满足新分支保守下限；另外四项有无法逐字核实的改写文字。14、46 均已有另一条有效清单引用，残留无效附加引文不会再推翻负向结论；其余三项原 verdict 合理，保留合理。残留 5 次不诱发降级，不为清零继续放宽。

其他变化：第 15 轮 14、34 的 `indication` 也从需人工恢复不合理；均为冻结模型原本提交的不合理、已交付清单的相同摘引问题。9 个其他维度补回出处或真实跨度，均未改变原合理结论。详细逐项变化见 `after.json.items`。第 14 轮所有临床 verdict 均不变。原模型 claim 定位失败数另外为第 15 轮 22→8，但包含被宿主草案替代、未进入最终审计的 claim，故不能称为标记次数。

边界：这是历史结果校验契约的离线重放，未更新生产持久结果、未运行新模型，也不宣称完成一次新临床评审。

## 测试与收尾

新增定向修前：12 tests，6 failures、0 errors，失败均为摘引恢复正例。修后新增加现有 IO 测试：**42 tests，0 failures/errors**。负例实际执行。首次测试启动因独立库尚不存在退出；显式创建独立库后重新执行。首次绿测歧义用例的测试 receipt 缺属性导致 1 error，改为 `dataclasses.replace` 保留真实 receipt 属性后 42 项通过；不计为通过结果。

最终全量后端：**12,485 tests / 488.371s，0 failures、0 errors、114 skips（12,371 执行通过）**，退出码 0。新增 12 项测试在全量中实际执行。日志 `.codex-out/invalid-basis/full.log`，汇总 `full-summary.json`；全量启动前后生产文件与测试文件 SHA-256 相同（`full-start.json` / `full-summary.json`）。

执行命令（backend cwd，独立库已预先创建）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true YXDP2_TEST_MODE=1 \
TMPDIR="$PWD/../.codex-out/invalid-basis/tmp" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_invalid_basis_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/invalid-basis/isolation-full" \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/invalid-basis/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

测试 bootstrap 在应用配置导入前设置测试模式、mock、私有 Redis 和数据库/网络隔离。数据库连接审计 **6,890 次，全部为 `ppi_invalid_basis_20261006_test`**；非本地网络调用 **0**。结束后该库活跃连接 0，执行 `DROP DATABASE`，`pg_database` 中剩余数量 0；证明 `.codex-out/invalid-basis/cleanup.json`。本次创建的任务 pycache/tmp 已清理，保留核对脚本、计数/hash 和测试日志，原 `.codex-out` 文件未动。最终 `git diff --check` 通过，index 未修改。

本任务临时脚本、日志、匿名计数/hash 全部在 `.codex-out/invalid-basis/`，没有读 `.env`，没有导出仓库副本，没有输出患者原文。生产库只读；测试库为单独新建库。任务只修已有运行轨的引用定位机制，不创建/改造 skill 内容、package、template 或规则资产，skill 接线变更 N/A；复用现有 `ppi_table_review/v1` → `table_review_service` → `table_review_result_contract` → `ppi_io_control` 链路。

Now：证据定位、摘引匹配修复、冻结响应重放、回归与独立库全量。

Later：按独立授权部署代码；原持久结果若需纠正，须另行授权，不在本次只读生产库范围内。

Not needed：改编号/渲染、改 v10 内容、真实生成模型复评、新建 skill、跨运行轨/数据库/UI、扩大医学硬判。

READY
