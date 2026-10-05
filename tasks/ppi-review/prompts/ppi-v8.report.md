# PPI 内容 v8：反流/食管炎低剂量宿主判定

**READY。v8 已实现；最终定向 61 项及全量 12,421 项零失败/零错误；独立测试库已删除。**

工作位置 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiv8`，分支 `fix/ppi-v8-low-dose`；HEAD / origin/main 均为 `a86f059ef83ea095f5c510517326d1915147ec33`（含 v7 #671）。无提交、推送、生产导入或运行状态变更。

## 目标、授权与因果链

本任务只落实 2026-10-06 用户已确认的选项 A：反流性食管炎 / 食管炎 / 胃食管反流（GERD，沿用 v7 将可疑/疑似按确诊）时，表 3-1 低维持至标准剂量范围由宿主判剂量合理；低于标准时附固定初始治疗提示。处方不能区分初始/维持，本次主要抓用多/用错，不抓用少。低于低维持、超出本表确定范围、频次不可解析、无上述诊断继续交模型。其他临床口径全部继承 v7。

背景 run `2c9a520a-0257-40ce-a794-c67aff90206e` 的 1/35/44 号形态由用户提供；本任务未读取患者原文或运行模型。原 v7 没有此剂量 policy fact / host draft，因此同类剂量仍由模型自由判断。只改 prompt 不能固定最终结论；v8 将规则接入 `clinical_policy_facts → host_conclusion_drafts → validate_io_result`，复用原宿主覆盖与冲突记录。

完成条件：三种合成形态统一合理及固定提示，边界和 v7 回归通过；v8 全部版本门、六处方并发及同处方检索并发接通；独立 TEST_PG_DSN 全量零失败/零错误，结束删除测试库；交付本报告。不含真实模型、生产导入/发布/部署或 Git 提交。

已读 `AGENTS.md`、两个优先架构文档和 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` / `SKILL_CAPABILITY_SOURCES.md`。主轨和接线方案均为用户本任务明确指定的现有 PPI workflow 扩展，按本次明确实施授权执行，不重复要求确认。

## 接线与复用事实

- 复用现有 `general_workflow_v2` 固定 PPI definition；`general_workflow_v2_runtime.py` 迭代派发至 `table_review_service.execute_items`，不用旧 prescription-review runtime。
- 新增 `content.v8.json`，除版本标识、剂量维度 instruction 和 `reflux_dose_policy` 外继承 v7 全部内容。旧 v1–v7 JSON 字节未改。
- `content_at_least(version, N)` 只接受登记的 v1–v8；统一 content、workflow、IO、结果契约、检索执行器、处方派发版本门。未知版本与普通 workflow 不会获得 PPI 特权。
- v8 默认六处方并发，单方四查询线程，继续使用原预算、取消、费用、响应、账本 CAS、执行锁、恢复与依赖冻结。导入及重放 CLI 的 choices 包含 v8。旧默认值保留，使用 v8 必须显式指定。
- 复用 `table_supply_days` 的频次投影、单位换算、供药归一化；新增日剂量读取小函数。qd/qn/bid/q12h 等不另建频次映射。直接质量剂量不要求数量字段；按片/粒的剂量仅使用原解析器已证实的规格与计数单位。按同一 PPI 通用名汇总本处方所有行的日剂量。
- 表 3-1 是口服剂表，注射、未知途径或未知药物保持模型判断。仅所有 PPI 日剂量均在确定范围时覆盖整项 dose；不对部分已知剂量放行未知剂量。重复用药等其他维度仍独立判断。

## 剂量数据与出处

仓库现有 `clinical_dictionaries/dose_table.json` 是说明书粗筛的**单次剂量**上下界，不能当作表 3-1 的每日低维持/标准值；`dose_regimens.json` 是具体适应证说明书方案，也不替代表 3-1。本次只读核实本地 KB 的表行及脚注，固化为小表 `backend/app/data/ppi_review/oral_doses.table3-1.2020.json`。

原文文档：`质子泵抑制剂临床应用指导原则(2020年版).pdf`；文档 ID `d11fb7ad-f11f-446b-a295-f939817dfc5d`；PDF 第 **4 页**；表 **3-1 质子泵抑制剂口服剂的标准剂量**；源 projection `drp_a402b2a10ff47c79cc207dd6dbc523b2`。读取的表行和脚注 `is_citable=true`。资产保留每行原文、chunk/source-unit/projection ID 及原文 SHA-256，运行时不查询生产 DB。

| 药物 | 低维持 mg/d | 标准 mg/d（本规则上界） | 出处 | KB 表行 chunk_id |
| --- | ---: | ---: | --- | --- |
| 奥美拉唑 | 10 | 20 | PDF p4 表3-1 | `kbc_149fc278968156322b37a391cab85289b5f3c8c6` |
| 兰索拉唑 | 15 | 30 | PDF p4 表3-1 | `kbc_2efe2f7fb54d0fc9aadd36b8445b1969112daf34` |
| 泮托拉唑 | 20 | 40 | PDF p4 表3-1 | `kbc_0cf6062ea461f6c70570bda9219e879ae10afd06` |
| 雷贝拉唑 | 10 | 20 | PDF p4 表3-1 | `kbc_71cbd09ce31ae2da2a16d345c63e5f7a7be3e253` |
| 艾司奥美拉唑 | 20 | 40 | PDF p4 表3-1及脚注 b | `kbc_56019768afe11545bdf7d4f3127bf179c10ae60a` |
| 艾普拉唑 | 5 | 10 | PDF p4 表3-1及脚注 b | `kbc_ea322bc6502038fa6389914b6e521b0c69734575` |

后二药原表标准值分别为 20(a)/40(b)、5(a)/10(b)，脚注原文为“a非胃食管反流;b反流性食管炎”，chunk `kbc_7ac4b8b58dca0d08a5649d706dfaa3f317c95515`。本次食管炎/反流口径采用 b 值。表内没有另列“最大剂量”；不能把既有粗筛单次最大值或任意倍增解释为每日最大剂量，超出本表标准上界继续交模型，不新判不合理。

## 宿主结果与证据边界

`institution_policy_facts.dose_policy` 记录命中诊断、每种 PPI 的日总量、上下界、初始治疗提示与固化出处；满足范围时 `required_verdict=合理`。

dose 结果使用 `determination_source=host_institution_reflux_dose_policy`，覆盖模型合理/不合理/需人工及缺失 dose。沿用 `model_host_conflict`、`model_verdict`、`io_repairs` 保留审计，模型理由不能替换宿主理由。

低于标准时理由固定附：**“如为初始治疗，剂量低于标准剂量（X mg/d），请医生确认”**；达到标准时不附“低于标准”提示，避免事实错误。理由直接写《指导原则》PDF 第 4 页表 3-1。

`policy_basis` 保存固化规则出处及原文。原 `basis` / `basis_status` 继续表示本次处方实际交付的检索依据；固化表不伪装成带 source_ref 的运行交付，未交付时 `basis=[]`、`basis_status=未引用指南`，但宿主剂量口径及出处仍保留。其他不合理结论的原引用/交付门不变。

## 已完成定向验证

最终定向闭合 **61 tests，22.386s，OK，0 failures / 0 errors / 0 skipped**。日志 `.codex-out/v8/closure.log`（涵盖原 v5 回归、v8、v7 及导入/结果 surface）；首轮定向 46 项通过，日志 `.codex-out/v8/focused-final.log`。其中新增 v8 24 项（11 项合成内容/契约测试，13 项真实独立 PG 测试）；其余为原 v7 和导入/结果 surface 回归。

- 雷贝拉唑 10mg qd、奥美拉唑 10mg qn、奥美拉唑 10mg qd 三种合成形态，在模型合理/不合理/需人工时均为合理，附 20 mg/d 固定提示和 p4 表3-1出处。
- 六药低维持/标准边界合理；低于下界及超出上界不触发；疑似/可疑、否定、非目标诊断及 GERD 英文词边界验证通过。
- bid/q12h/qn、g→mg、按片规范化、数量缺失的质量剂量、不可解析频次、注射排除、同药多行汇总与部分未知剂量验证通过。
- 缺模型 dose / 缺运行交付仍生成宿主 dose，同时不伪造运行引用；v7 dose 保留原模型结论，其他维度及非目标诊断结果逐字段相等。
- 实测 v8 原并发账本套件：六项重叠、私有上下文/响应/费用、顺序、恢复、CAS、互斥锁、取消、额度/预算/冻结漂移、原子写入失败停派；模型调用全部为合成 transport，测试名中的 live provider 不表示调用真实模型。
- 显式 v8 管理员导入在测试 DB 创建 private/unpublished、validation pass 草稿，version_label=`ppi-v8-20261006`，执行定义识别 v8，默认六并发。
- 与 HEAD 原函数现场比对：v1–v6 原默认定义、v7 的 1/6/60 并发定义对象及 hash 相同；旧 v1–v7 内容文件字节相同。元数据 `.codex-out/v8/assets-metadata.json`。

## 全量验证与清理

**最终全量：12,421 tests，457.930s，OK (skipped=114)，0 failures / 0 errors。** 日志 `.codex-out/v8/full-suite-final.log`，安全元数据 `.codex-out/v8/final-test-metadata.json`；本次 24 项 v8 测试全部实际运行、无跳过。最终测试的 PG 连接日志仅记录 `ppi_v8_20261006_test`。

首轮全量 12,421 tests / 446.513s，出现 6 个失败断言、0 errors、114 skips，均定位于 v5 的同一版本门兼容问题：旧 v5 JSON 没有 content_version，原门读取 checklist_version。该门现在仍从 checklist_version 提取版本再调用统一序号函数，恢复原 v5 宿主疗程上界与预防结论。没有修改旧内容资产、弱化断言或新增 skip；原 v5 回归与本次全部定向 61 项已通过。修复后的全量成绩见上。

命令（在本 worktree 的 backend 运行）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TMPDIR="$PWD/../.codex-out/v8/tmp" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/ppi_v8_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/v8/isolation-full-final" \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/v8/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

`ALLOW_UNSAFE_REPO_STORAGE=true` 仅对本次测试进程启用，原因是用户要求临时文件都在 `.codex-out`，测试 bootstrap 的 throwaway STORAGE_ROOT 随 TMPDIR 位于仓库内；生产存储策略未改。使用独立测试 PG、私有 Redis、mock 模型及既有网络隔离。测试模式在配置加载前启用，跳过真实 `.env`。

| 跳过原因 | 数量 |
| --- | ---: |
| 专项 PG/DB opt-in、temp-table 或专用 fixture 未启用（含独立 reranker DSN） | 61 |
| 仓库外历史/真实样本、模型 capture 或可选快照缺失 | 37 |
| 已退役 Python Default Agent / 直接 Skill 工具契约 | 12 |
| 沙箱无法读取 OS ps lstart | 2 |
| Docker sandbox smoke 未启用 | 1 |
| 未提供编译后的 Node review projector | 1 |

专用库已执行 `DROP DATABASE ppi_v8_20261006_test`，随后查 `pg_database` 确认不存在；清理证据 `.codex-out/v8/cleanup.json`。本任务 pycache 已删除。`.codex-out` 原有 `codex.log`、`prompt.md` 保留；任务日志和元数据保留于 `.codex-out/v8`。`git diff --check` 通过，index 未改。

## 第 13 轮交接

部署本次宿主代码后，沿用原 PPI workflow 与原八文档绑定，通过现有 import 脚本指定 `--skill-id '<现有PPI workflow ID>' --content-version v8` 创建新版本，不新建同名能力。v8 默认六并发，可显式 `--max-concurrency 6`，新版本标签 `ppi-v8-20261006`；CLI 默认仍是 v7，不能省略 content-version。

本任务仅在测试库验证导入/编译，未向生产导入、发布或重启。Claude 第 13 轮才验证真实模型和用户的六十张处方；本次合成验证不冒充真实六十张验收。

Now：v8 内容、表3-1 固化、宿主剂量判定、版本门、继承并发、合成/PG/全量测试、测试库删除、本报告。

Later：Claude 第 13 轮真实模型与药师复核；生产版本导入/发布/部署按既有授权办理。

Not needed：新服务、规则平台、DB 表、全局模型政策、前端改造、其他临床口径、扩大评测或真实模型重放。

READY
