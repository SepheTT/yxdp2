# PPI 内容 v10：抗栓依据补交付 + 咽喉反流机构口径

## 结果与授权边界

v10 从 v9 继承，仅增加用户指定的两项：抗血小板/抗凝情形的抗栓共识两段固定原文交付，以及咽喉反流性疾病（LPRD）的机构适应证、剂量/频次与原文交付。保留默认六并发、四路查询并发、`whole-cell-pair/v2`、原检查清单及逐项证据门。版本门使用 `content_at_least`，v1–v9 内容文件没有修改。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiv10`，分支 `fix/ppi-v10`，基线 `09b950de40bfb742c594caf739d215d196103f22`（含 v9 #675）。初始跟踪文件/index 干净，已有 `.codex-out/` 保留。本次没有 commit、push、merge、生产导入/发布、重启或真实生成模型调用。

完成条件：真实冻结输入摸底；定位并修复四张抗栓漏交付；核实 LPRD 共识原文；v10 导入/编译、版本继承与冻结恢复；真实输入重放和最终代码宿主事实重算；独立 PG 全量后端零失败并 drop 测试库。

## 原始数据与现有接线

先于生产代码修改，通过 psycopg 只读事务读取两个 run 的 `workflow_v2_iteration_items.frozen_input_json`，各 60 张；读取原冻结来源8份及原术语 release。只输出诊断写法计数、汇总与处方序号验收布尔值，不输出患者姓名、ID、原文件或完整处方。证据 `.codex-out/v10/baseline.{py,json,log}`。

| 冻结 run | 张数 | 喉咽反流 | 反流性咽喉炎 | 抗血小板 | 口服抗凝 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `0db35a46-71e7-4f47-bf7a-e29116a85637` | 60 | 1 | 4 | 4 | 1 |
| `45c977d7-4e62-4d4e-950a-05fc56b545a1` | 60 | 1 | 4 | 4 | 1 |

真实组合写法包括 `喉咽反流、鼾症`、`反流性咽喉炎、反流性食管炎`、`反流性咽喉炎`、`反流性咽喉炎、反流性食管炎、过敏性鼻炎`；测试保留这些实际写法，身份和单元格使用合成数据。

已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 和能力来源索引；用户任务已明确授权这一现有接线范围，因此直接实施，无新平台机制。主轨仍为 `ppi_review_workflow.fixed_definition` → `table_review_service` → V2 `ppi_table_review/v1`；`general_workflow_v2_executors` 负责检索、渲染与 prompt 内实交付；`table_review_result_contract` / `ppi_io_control.validate_io_result` 负责本项 receipt、原文、结果校验和宿主规则。输入为冻结处方表，输出为原表点评结果；硬判仅本次授权机构范围，其余维度及超出范围继续原规则/模型。新建 skill/package/template/rule asset 为 N/A：复用现有流程与八文档绑定，不重新选运行轨或发表规则。

实时库存：正式 skill `15a7c79a-31ae-470b-b104-13457c23c210`，workflow/published，原版本 `ppi-v9-20261006`，8份 enabled KB 绑定。旧 run 的 skill `8c39e5f0-8133-44b0-b09f-8d5e5d2801b2` 已 archived，但保有8份绑定；只用于读取历史冻结输入，未恢复或改状态。事实与当前 canonical 来源核验在 `.codex-out/v10/final-facts.{py,json}`。

## 抗栓漏交付根因与修复

四张 8/12/33/53 的实际药名均为 `(集采)硫酸氢氯吡格雷片(波立维)`。`prescription_drug_classes` 已正确识别 `antiplatelet`；因此不是药名漏识别。宿主的 `required_policy_evidence` 原来只在 `gastroprotection_risk.oral_anticoagulant_present` 为真时补 `antithrombotic_risks` / `antithrombotic_ppi`。四张抗血小板处方该布尔值为 false，没有进入固定补交付路径；48 的利伐沙班为 true，可以触发。

v6 已有的是“按宿主选出的 required 条目，检查当前交付，缺失时 canonical literal 查找补交付”，不是所有抗栓处方无条件读两段。四张普通诊断/药对查询也未交付这两段，而错误的 required 条件使固定机制无法补救。四张不存在这两条 fallback 状态；根因在补交付范围，比 query 选择、预算截断更早。

v10 在事实中增加 `antithrombotic_present = classes ∩ {antiplatelet, anticoagulant}`，以此触发两段原文；旧版本继续原条件。只扩大阅读范围，不扩大抗栓预防硬判：`gastroprotection_risk.required_verdict` 与旧版本保持原判定，抗血小板专属风险判断仍交模型。

两段沿用既有 document、literal、pattern 与 gateway；交付的是实际 active parse/projection receipt，不以页码或静态引用冒充依据：

- doc `f5a8ecf4-5ff6-4f28-907c-d8800794e185`，《口服抗栓药物相关消化道损伤防治专家共识.pdf》；第2页 `antithrombotic_risks`，第3页 `antithrombotic_ppi`。
- 补充 hits 仍经生产 `render_guideline_passages`，在最终 judge prompt 中核对完整 JSON，并 `bind_guideline_delivery`，不是“检索到就计交付”。

防漏看分支两文件不在其 commit 中，已只读查看对应 `yxdp2-wt-evguard` 工作树文件。地图与最小判定逻辑只复制到 `.codex-out/v10/` 的本地核对脚本，生产代码没有依赖未合并模块。

## LPRD 原文与宿主口径

绑定 doc `344036e0-e763-440b-bd7f-abd652bb2b11`，《咽喉反流性疾病诊断与治疗专家共识.pdf》。从真实 canonical 文本核实并冻结出处、projection、chunk、quote SHA-256；随后通过生产 literal gateway 重新核验。两个 run 的30次 LPRD 条款定位/原文 hash 与内容资产完全一致。

**第10页 6.3.1**，chunk `kbc_993e7c080e73216f94329c9e2a1c0107e6ee5167`：

> 6.3.1 共识意见: 治疗 LPRD 应给予标准剂量 PPI 每日 2 次、餐前 30~60 min 服用, 或标准剂量 P-CAB, 疗程 8~12 周, 甚至更长。[证据等级: 中等质量; 推荐级别: 弱推荐]

**第11页 6.3.2**，chunk `kbc_720dde0f1869e394d359d10a5985a7b16abdc81d`：

> 6.3.2 共识意见: PPI 试验性治疗的方法是标准剂量 PPI 治疗 8~12 周, 然后评估疗效, 如果有效即可确诊, 如果无效需要进行客观检查进一步明确或排除诊断。[证据等级: 中等质量; 推荐级别: 弱推荐]

**第11页慢性病程段**，chunk `kbc_b1cc6fb603d3e85b6d74b8355fadd17ff4fd3da0`：原文写“多数 LPRD 是一个慢性病程, 故推荐疗程至少为 8 周”，并写“理想情况下初始治疗时间应为 3 个月”。完整原文及 hash 存于 `content.v10.json`，作为第三段固定交付。

由此实现：

1. `咽喉反流`、`喉咽反流`、`反流性咽喉炎`、`LPRD`（英文大小写/边界）为治疗适应证。先使用 v7 的不确定诊断归一化及明确否定排除；可疑/疑似命中，明确否定不触发。
2. 每张命中固定交付上述3段。适应证、剂量、频次宿主正向结论必须有本处方本次交付的6.3.1；缺失、错误文档、其他 item 的 receipt 或只有标题/参考文献均不能代替，降为需人工。可覆盖模型“表1-1未列”的不合理/需人工，并保留模型冲突注记。
3. 共识没有逐药列 mg 标准表；数值复用 v8 已核实的 `oral_doses.table3-1.2020.json`，使用表内较高标准值，并保留其实际来源。这是冻结的机构映射，不声称数字来自 LPRD 共识。口服且剂量、频次可计算时，单次不超过该标准、同品种每日总量不超过标准的2倍，dose 宿主判合理；同品种每日固定1～2次，frequency 宿主判合理。不抓用少/频次不足，餐前时间仍附原文要求。
4. 超出单次/每日总量、频次>2、未知/按需/事件频次、每周/隔日供药平均、注射或不明确途径不由新规则批准，继续原规则/模型。同品种多行按总量和总次数聚合，不能逐行绕过上界；部分不可算不对整张批准。LPRD 与 GERD 共存时以具体 LPRD 宿主范围为准，不能用较泛 GERD 平均剂量规则补回一个超出范围的宿主批准。
5. 加入 LPRD 的慢性疗程依据，8周为推荐总疗程下限，`max_days=None`；“8～12周，甚至更长”不产生84天硬上限。短于推荐总疗程的单张供药继续 v5/v9 的续方提示，不判疗程不足。

PPI 其他风险、重复用药、相互作用、特殊人群等检查没有放宽；本次没有运行真实模型作临床整体结论。

## 真实只读验收

`.codex-out/v10/replay.py` 使用同一 exported repeatable-read snapshot，连接全部为 read-only；加载两次 run 原冻结输入及原术语 release，在内存选择 v9/v10 matcher 重算，逐张断言原对象未改变。执行生产 query → `search_skill_kb` → canonical 补交付 → render → judge prompt 绑定 → result validation；生成入口仅返回本地 `{"checks":[]}`。普通 search 显式指定真实 PG 词法模式，未调用 embedding、reranker 或真实生成模型。

| 两次 run 各自结果 | v9 词法重放 | v10 词法重放 |
| --- | ---: | ---: |
| 张数 | 60 | 60 |
| 原防漏看地图应读项 | 185 | 185 |
| 地图实际实交付 | 173 | 181 |
| 抗栓两条同时实交付处方 | 1/5 | 5/5 |
| 8/12/33/53 两条同时实交付 | 0/4 | 4/4 |
| LPRD 宿主适应证/剂量/频次合理 | 原模型负责 | 各5/5 |

**模式边界：**用户提供的是真实混合检索 v8 重放177/185；本次未读 `.env`，执行显式词法重放，因此不宣称复现混合检索排名或总覆盖185/185。词法模式比给定混合基线额外缺4条第十九条，序号6/12/37/45；两版本差异恰为四张抗栓各2段（+8），剩余缺口不在本次授权两项内，未改地图或原第十九条策略以凑满分。

每张 v10 required policy 条款均完成实交付（60/60）；LPRD 三段各5张，抗栓两段各5张。处方7/55 的 indication、dose、frequency、duration 均为宿主合理；这里只证明宿主/交付链和输入口径，不是一次真实生成模型验收。

最终代码另通过 `.codex-out/v10/final_facts.py` 再读两次冻结输入重算宿主事实，统计仍为每 run LPRD 5、抗栓5，两段抗栓及三段 LPRD 各5次 canonical 成功，处方7/55 四维度宿主合理。定位、标题、页码、active parse/projection、chunk 与 quote hash 存 `.codex-out/v10/final-facts.json`，没有患者信息。

## 测试与交付

先跑新增真实写法测试：9 tests / 9 errors，原因 `ppi_content_version_invalid`，证明 v10 尚不存在。新增范围/实交付负例后，最终定向 unit 为11 tests、0 failures/errors，覆盖实际诊断/药名/整格途径、疑似/否定、不同文档与缺交付、低剂量/标准每日两次、超量、重复行、不可算、跨日平均、疗程无硬上限，以及普通搜索失败时固定原文仍进入实际 prompt 并被结果使用。

PPI 定向（backend cwd、`discover -s tests -p 'test_ppi*.py'`）：452 tests / 119.410s，0 failures/errors，1 skip；包括 v10 六并发/取消/预算/恢复、草稿导入编译及真实写法的matcher冻结、重建和续跑。期间随后增加的2项负例及最终代码以全量结果为最终验收。

首次定向命令误从仓库根 `discover -s backend/tests/unit` 执行，152 tests / 22 errors，含 `No module named tests` 与测试连接隔离拒绝；该结果已作废，日志保留，不计通过。随后改为规范 backend cwd / tests 包入口，独立库无活跃连接后 drop/recreate，再运行最终全量。没有把计划运行描述成已通过。

最终全量（全量启动后生产代码与测试文件 hash 未变）：**12,471 tests / 480.920s，0 failures、0 errors、114 skips（12,357 执行通过）**。日志 `.codex-out/v10/full.log`，汇总 `.codex-out/v10/full-summary.json`，启动前后 hash `.codex-out/v10/code-hashes.json`。v10 新增11项 unit 与14项 PG（含继承并发/恢复用例）均实际执行，无新增 skip。

数据库连接审计 6888 次，目标全部为 `ppi_v10_20261006_test`；非本地网络调用记录0。全量完成后独立库连接数0，执行 `DROP DATABASE ppi_v10_20261006_test` 后 `pg_database` 中数量0。清理证明 `.codex-out/v10/cleanup.json`；本任务 pycache/tmp 已删除，保留汇总、核对脚本和日志，原 `.codex-out` 文件未动。

执行命令（backend cwd）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true YXDP2_TEST_MODE=1 \
TMPDIR="$PWD/../.codex-out/v10/tmp" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_v10_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/v10/isolation-full" \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/v10/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

测试 bootstrap 先于应用配置导入，设置测试模式、mock 模型、私有 Redis 与数据库/网络隔离；只读审计脚本单独设置 `YXDP2_TEST_MODE=1`，没有将测试 bootstrap 连到生产库。所有任务临时文件放 `.codex-out`，没有导出仓库副本。最终 `git diff --check` 通过，index 未改。原未知未来版本测试仅从 v10 改为 v11，旧行为断言保留。

导入脚本接受显式 `--content-version v10`，标签 `ppi-v10-20261006`，默认仍v7；可用原 `--skill-id 15a7c79a-31ae-470b-b104-13457c23c210` 加新版本，八文档复用，默认六并发。本次仅测试库草稿导入/编译，没有生产导入/发布。

Now：两项根因修复、真实冻结输入只读摸底/重放/重算、v10 导入、必要回归、独立库全量与清理。

Later：Claude 进行真实生成模型与药师整体验收；按独立授权导入/发布/合并。若要验证全地图混合检索覆盖，应在提供受授权服务配置的前提下另行重放。

Not needed：引入防漏看未合并代码、改抗栓风险结论、增加运行轨/平台协议/服务/模型策略/数据库/UI、大规模 benchmark、以记忆或文献研究举例代替共识推荐。

READY
