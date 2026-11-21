# 里程碑 B 交接报告

工作区为 `feat/label-identity-qa`，基于 `c1212569a`。开关 `SOURCE_QA_FIELD_IDENTITY_ENABLED` 默认关闭。全部检查在本机执行，生成用例使用固定响应。交付文件为 [逐轮回放](tasks/label-identity-qa/replay-B.jsonl) 和 [身份提取试跑](tasks/label-identity-qa/identity-preview-B.json)。

## 改动与理由

- **分项发布。** 新建普通资料问答把每项的 `doc_id`、`parse_run_id`、`projection_id` 和文件哈希冻结到请求。程序从冻结文档取标题。同名资料按明确版本标注，无可区分的版本标识时标为“资料 1 / 资料 2”。跨剂型按各自文档输出。模型沿用 JSON 契约，只需提交每项编号、正文和可选的完成状态。生成侧列出每项实际送达的引用编号。程序用同一套引用解析、签发和发布前回验核对分项归属。文档或版本越界拒绝发布该份输出，格式纠正仍受同一证据范围约束。证据未送达或模型未给出可引用内容时，程序写“本次在可用资料中未确认 X”。归属可确认但表述无法由机械检查核实时，在对应行提示复核。
- **指代承接。** 从同一用户会话紧接的上一条用户消息关联到冻结请求，沿用已认准的文档及其版本。中间的独立请求、明确选材范围、版本变化、导航候选分别阻断相应承接。文件改名时，可以继续使用授权范围内相同的原文版本，同时撤销旧文件名的匹配依据。增强核验、病历问答、技能工具、受控摘录继续走原入口。历史请求按原冻结契约执行。
- **身份卡。** `document_identity/v9` 对原文顺序异常的药品说明书，仅从单个完整且哈希一致的原文窗口提取带明确标记的字段。空规格和裸“名称”不收。同一字段的候选冲突单列，章节继续标为无法定位。OCR 公式字符转换用于比较，同时保留源字符串和原文位置。自动激活和重跑受现有确认、预核、编辑及批量改类记录保护。入库提取和问答认名共用身份提取服务中的原文窗口读取入口，查询按精确文档版本过滤。试跑工具只读导出文件，输出覆盖、差异、冲突和写回资格。
- **上传。** 接收回执显示“已接收，后台处理中”。处理完成后，上传队列和资料详情展示识别值、正文或文件名依据和待核原因。管理员通过资料详情使用现有身份确认入口，普通上传人使用只读展示。改名仍走现有文件名与标题更新，读取时识别已经失效的文件名依据。确认入口也会校验改名后的依据，正文依据仍然可用。

## 校准总账

执行以下命令复现。验收程序按要求使用 `python3 -I`，回放和测试使用主仓解释器，并校验 `app` 从此工作区导入。

```sh
export PYTHONPATH="$PWD/backend" PYTHONDONTWRITEBYTECODE=1 LLM_MOCK_MODE=true
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
QA=/Users/ryan/.yxdp2/qa/label-feedback-20261120
"$PY" tasks/label-identity-qa/replay_resolver.py "$QA" --output tasks/label-identity-qa/replay-B.jsonl
python3 -I "$QA/dev/eval_ledger_targets.py" tasks/label-identity-qa/replay-B.jsonl
RUN="$PWD/.local-milestone-B-tests"
mkdir -p "$RUN"
python3 -I - "$QA/calibration/LEDGER.json" "$RUN/ledger-registered.json" <<'PY'
import json
import sys
from pathlib import Path
rows = json.loads(Path(sys.argv[1]).read_text())
for row in rows:
    turn = row["turn"]
    selected = (row.get("complaint_turn") or turn.get("complaint_turn")
                or turn.get("registered") or row.get("registered"))
    if isinstance(selected, dict) and {"session", "seq"} <= selected.keys():
        turn["last"] = selected
Path(sys.argv[2]).write_text(json.dumps(rows, ensure_ascii=False))
PY
python3 -I "$QA/dev/eval_ledger_targets.py" tasks/label-identity-qa/replay-B.jsonl "$RUN/ledger-registered.json"
```

627 轮全部为材料级，精确重放 0 轮。有 253 轮关联详情，194 轮有读取轨迹。共 312 轮被标记为找资料或后续发布路径有差异。回放核对找资料的目标集，分项发布另用固定响应验证。

### 默认轮次

```text
38 ('ok', 'ok')
17 ('clarify/none', 'ok')
7 ('partial', 'ok')
6 ('ok+extra', 'ok+extra')
6 ('ok+extra', 'ok')
5 ('ok', 'ok+extra')
3 ('clarify/none', 'ok+extra')
2 ('partial', 'partial')
1 ('wrong', 'ok')
1 ('clarify/none', 'clarify/none')
REGRESSED []
IMPROVED [16, 17, 22, 31, 32, 33, 34, 35, 41, 42, 43, 44, 45, 46, 47, 49, 56, 59, 66, 70, 71, 72, 76, 77, 81, 82, 83, 85]
NEW_WRONG []
WORSENED []
STILL_INCOMPLETE [3, 89, 90]
```

28 行改善，和用当前总账复算的 A3 一致。第 3 行待修正原资料名称及身份字段。第 89、90 行的指定版本不在导出资料中。

### 登记轮次

临时副本只改可定位的 29 行 `turn.last`，按 `complaint_turn`、`registered` 的顺序取值。验收脚本输出如下。

```text
41 ('ok', 'ok')
16 ('clarify/none', 'ok')
6 ('ok+extra', 'ok+extra')
6 ('ok+extra', 'ok')
6 ('partial', 'ok')
4 ('ok', 'ok+extra')
2 ('partial', 'partial')
2 ('clarify/none', 'ok+extra')
1 ('clarify/none', 'partial')
1 ('wrong', 'ok')
1 ('clarify/none', 'clarify/none')
REGRESSED []
IMPROVED [31, 32, 33, 34, 35, 41, 42, 43, 44, 45, 46, 47, 49, 56, 59, 66, 70, 71, 72, 76, 77, 81, 82, 83, 85]
NEW_WRONG []
WORSENED []
STILL_INCOMPLETE [3, 17, 89, 90]
```

第 17 行需要主会话确认验收口径。登记 seq25 问“本品能否用于治疗高血压？”。seq21 认准两份地高辛，seq25 导出的实际附件范围只有其中一份。回放承接该份，并记录另一份的范围缺口。独立诊断在两份都可读且未限定单份时承接了两份，完整目标为 `766d50ef-87ce-43c3-8776-d8f855130845` 和 `c9b9ff30-dd97-4e24-815c-6c2cb0c1fa6e`，见该轮的 `current_readable_scope_diagnostic`。仅换轮次的副本仍要求另一道题使用的氯化钙说明书 `57577ec7-20e8-4005-ab2e-ba1afd5cdf97`，所以脚本仍把这一行计为不完整。生产路径按用户本轮选材范围执行。

## 身份提取试跑

```sh
"$PY" tasks/label-identity-qa/preview_identity_extraction.py \
  "$QA/evidence/calib_chunks_all.json" --drafts "$QA/evidence/idcards_all.json" \
  --output tasks/label-identity-qa/identity-preview-B.json
```

输入为 43,967 个片段、173 份资料。按资料现有登记类型聚合。扫描每个单独窗口得到的候选覆盖如下，百分比以该类型资料数为分母。

| 类型 | 资料数 | 有明确字段 | 通用名 | 商品名 | 批准文号 | 生产企业 | 上市许可持有人 | 规格 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 药品说明书 | 166 | 153 | 144（86.75%） | 44（26.51%） | 87（52.41%） | 5（3.01%） | 15（9.04%） | 2（1.20%） |
| 共识 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 指南 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 制度 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 其他 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

与草稿有 34 个字段差异。候选互相冲突 6 项、涉及 5 份资料。已有草稿中的持有人脱敏值跳过差异比较。具备写回资格 0 份。导出只给出片段文本、页号和片段 ID，缺少当前版本的原文哈希、窗口完整性和逐资料的人工事件状态。工具保留这些候选供核对，只有导出能同时验证原文窗口和人工状态，才可列为具备资格。

## 验证结果

```sh
"$PY" -c 'from pathlib import Path; import app; p = Path(app.__path__[0]).resolve(); assert p == Path("backend/app").resolve(); print(p)'
related=$(rg -l 'agent_composable_delivery_service|source_qa|label_catalog|document_identity' backend/tests/unit -g 'test_*.py' \
  | rg '/test_(agent_composable|composable_|document_composable|explicit_label|label_(title|catalog|qa_|section)|document_(identity|file_identity)|source_qa_|source_recognition|selected_copy_title|l7_label)' \
  | sed 's|/|.|g;s|\.py$||' | sort)
"$PY" -m unittest ${=related}  # 在 zsh 中运行
"$PY" -m unittest backend.tests.unit.test_agent_controlled_excerpt_native_service \
  backend.tests.unit.test_chat_composer_policy backend.tests.unit.test_agent_label_qa_source \
  backend.tests.unit.test_packet_target_selection backend.tests.unit.test_check_runner_label_lookup \
  backend.tests.unit.test_patient_record_sourceqa_enhanced
"$PY" -m unittest backend.tests.integration.test_document_identity_pg \
  backend.tests.integration.test_label_catalog_pg backend.tests.integration.test_document_source_version_pg \
  backend.tests.unit.test_document_retrieval_boundary
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --report-dir "$RUN/full"
PYTHON_BIN="$PY" scripts/dev/test-affected.sh origin/main --workers 6 --timeout 5400 \
  --report-dir "$RUN/final-full"
```

前端校验在 `frontend` 执行。上传、身份、新版抽屉 3 组独立 DOM 命令通过。资料库相关 16 条命令通过，治理与能力入口 20 条命令通过。TypeScript 检查通过。

```sh
node --import tsx src/components/library/UploadDialog.dom.test.tsx
node --import tsx src/components/library/DocumentIdentityDrawer.dom.test.tsx
node --import tsx src/components/library/DocumentVersionDrawer.dom.test.tsx
npm run test:library-document-knowledge
npm run test:capability-center
node --import tsx --test src/components/skill-run/ResultVisibility.dom.test.tsx \
  src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx
./node_modules/.bin/tsc --noEmit --incremental false
```

相关后端单测 654 项，653 项通过、1 项跳过。7 组必测反例包含在该组内。109 项共享入口全部通过。身份卡、资料版本、说明书读取的 PostgreSQL 用例和原文读取边界共 64 项通过。前端结果可见性与表单 238 项通过。

首轮受影响脚本判定全量，选择后端 1,402 个模块与前端 212 条命令，另跑 TypeScript 和 Agent Runtime 构建产物检查。后端有效项通过 17,829、跳过 154、失败 1、报错 22。隔离项 2 项通过、1 项失败、1 项报错。前端 214 条命令有 1 条失败。这一轮发现旧表查询兼容、A3 原型原文读取入口和前端身份字段组件命名三个问题，修复后分别重跑了 PostgreSQL、读取边界和前端检查。

最终全量通过，耗时 913.874 秒。后端有效项通过 17,856、跳过 154，失败与报错均为 0。隔离项按仓库清单执行，2 项通过、1 项失败、1 项报错，失败形态与隔离清单一致。前端 214 条命令全部通过，含 TypeScript 和 Agent Runtime 构建产物检查。测试库清理无报错。

## 剩余风险与开关判断

- 继续保持开关默认关闭。登记版第 17 行的验收范围和预期资料需要主会话裁定。该题回放的当前授权诊断已确认能够承接两个地高辛版本。正式用户选材只含一份时，程序会标出另一份缺口。
- 分项归属已用固定输出和发布前回验验证。真实 35B 输出的稳定性，以及未冻结历史范围中的实际送达和答案语义，仍待后续验证。
- 本批原文导出只能估算字段覆盖。具备可校验窗口和逐资料人工状态的导出，才能判断哪些草稿可以写回。

NOT_READY
