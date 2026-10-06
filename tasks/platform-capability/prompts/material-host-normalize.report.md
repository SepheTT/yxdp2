# material_blocks 宿主输出规范化

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-normalize`，分支 `fix/material-host-normalize`，起点 `36e4770f1ca2645363019c9c33c570fbae779295`（启动时 origin/main，含 #694）。日期：2026-10-06。未提交、推送、合并、部署或重启服务。验证期间 origin/main 前进到 #695（文档身份卡）；本分支 HEAD 未变，新增主线文件与本任务修改文件无交集，未自动变基，验证范围是本分支。

## 冻结目标与原因链

只关闭两个已观察到的宿主输出波动：类别待确认被模型写成未检查；没有检查对象的说明被模型写成问题。完成条件：重放指定两轮真实子 run 后，1217263 两轮完成，1223249 两轮 0 问题，1238805 两轮原有 4 个问题不受影响；独立库全量后端 0 失败并删除；提供 Claude 真实复验步骤。

生产库只读查询使用 `REPEATABLE READ READ ONLY` 冻结输入。没有真实生成模型调用，没有读取 `.env`，没有输出患者原文，没有导出仓库副本。私有输入、模型录制、测试日志、临时存储、pycache 都在 `.codex-out/normalize/`。没有修改 Skill、药品类别资产、模型路由、预算或并发政策。

1. #694 的 `scope.decision()` 只识别有限类别不明表达，没有覆盖真实模型的“类别未确认/确认是否纳入范围”；`ledger_incomplete()` 又将类别待确认计为未完成。真实 1217263 第二轮的 4 条记录因此留下 `not_checked`，整体 `not_completed`。
2. #693 的 `scope.summarize()` 要求所有台账行都是 `not_applicable`，不能处理 1223249 的 56 条不适用 + 4 条类别待确认；其问题移除逻辑也未保留摘要内容。第二轮无用药对象与体重缺失说明因此计为 2 个问题。

## 最小修复及边界

### 类别待确认

- 使用宿主结构化 `scope_screen.status=undetermined`、需求 `scope_classes`、模型 verdict、结构化 dimensions/basis_not_found，以及宿主理由分类共同判定。既有范围外排除机制继续使用，不增加药名猜测或模型调用。
- 理由分类返回明确的 category/rule：范围不确定、材料缺失、证据缺失或原因不明。解析的是“类别尚未确认”“确认是否纳入范围”“材料未交付”“缺少某维度依据”等主语/原因关系；只复制 `scope_screen=undetermined` 或只写 KB 未返回条款，不足以改状态。
- `not_checked` 只有在明确范围不确定、没有独立未检查维度、没有材料/原文/临床依据缺口、没有已查/问题维度、没有明确范围内类别声明时，才能成为 `class_confirmation_required`。未交付材料/原文证据不能被另一段范围外类别声明覆盖。混合或无法分类的理由保留 `not_checked`；畸形维度交给既有 L7 局部修复，不能以类别理由免掉。
- KB 未返回泛指围手术期条款可以是类别问题的附带说明；具体剂量/频次/疗程等依据缺口，以及维度 `basis_not_found`，保留临床未检查。
- 完整保留模型 reason，并保存 `scope_decision.reason_classification`、需求 hash 和药师复核标记。类别待确认单列，排除于未检查/不完整计数；真实未检查及维度缺口仍影响完成度。“完成”表示宿主已记录检查与类别处置，不表示人工分类或临床审核已完成。

### 无对象问题转摘要

- 先核对完整冻结全住院清单：`expected_complete=true`、台账 ID 集合与全清单一致、宿主 `in_scope_count=0`、有明确需求药类。分批子集不能宣称全住院无对象；任一批之外存在 in_scope 药物时直接保留问题。
- 问题还须属于正向识别的“无检查对象”或“无药物对象时无法执行依赖体重/年龄/给药时间/切口类型的用药检查”。一般诊断问题、含有临床指征/漏用指控、复合临床问题、模糊“检查无法开展”均不移走。
- 从 `fact_ids`、正文 fact 占位符、药物事实维度/药名字段、台账及维度 `issue:Ix` 核对问题关联。关联任何药物事实（包括类别未知药物）、事实关联不确定、存在台账问题绑定时，保守保留。这比仅检查是否引用已知 in_scope 更严格，防止类别资产不完整时吞掉真实用药问题。
- 移出的完整 issue（四段文本、fact_ids、basis_refs 和证据状态）进入 `summary_notes[].issue`；附理由分类、宿主计数和引用药物 IDs。报告摘要渲染“无对象可查，不计问题”，audit 同步保存 notes/issues。问题数仍取 `issues`，不包含 notes。
- 剩余问题、台账/维度问题编号与说明同步重编号；问题依据状态与未核实问题数按剩余问题重算。分批合并携带摘要并重绑定事实 ID，不扩大 receipt。重复注解不重复增加 notes。
- 全台账不适用才写“无相关用药/不适用”；存在待确认类别时写“已确认范围内用药为0；药物类别待人工确认”，避免把宿主计数 0 当成所有药品类别已确定。

## 真实冻结重放

父批次：`ef733fb2-3bec-42db-b7f5-84db9987dade`、`23056661-6830-4d8f-a4ee-d41bfa53055a`。实际 skill：`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`，版本 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`。病案号通过身份确认元数据独立核对，两轮 encounter/version/generation 和父输入一致。

| 病案号/轮次 | 子 run | 起点离线重放 | 修改后离线重放 |
|---|---|---|---|
| 1217263 / 1 | `2f2ec2b3-df97-47ab-86da-512bd27e7c3a` | 21 不适用，0 问题，completed | 同前 |
| 1217263 / 2 | `b87c0316-cbe8-433c-a224-47369e334a0c` | 17 不适用 + 4 未检查，not_completed | 17 不适用 + 4 类别待确认，0 未检查/问题，completed |
| 1223249 / 1 | `622c73fd-5b41-40ad-8378-b9a544fabfad` | 56 不适用 + 4 类别待确认，0 问题，partial | 0 问题，completed，保留 4 类别待确认 |
| 1223249 / 2 | `bc0c331e-1c70-4ff5-a4e0-b831bcf7ceaa` | 同上台账，2 问题，partial | 0 问题 + 2 完整摘要说明，completed |
| 1238805 / 1 | `07a2cc41-e7ee-438e-91e5-8ed59c4584bb` | 4 问题，partial | 4 问题、适用维度/问题台账不变，partial |
| 1238805 / 2 | `d5b4e93f-061b-4648-8707-1f471abe8562` | 4 问题，partial | 同前 |

1217263 第二轮对应肠胃散两条、开喉剑喷雾剂、注射用盐酸平阳霉素，4 条 reason 与录制草稿逐字一致。1223249 第二轮的两条摘要四段文本与 fact_ids 与原录制一致，并保留报告 gate 核验后的引用/依据元数据。

1238805 的宿主类别资产也未确认为 in_scope，不能仅依靠 `in_scope_count=0` 删除问题。其实际药物事实及问题台账关联阻止转换。修前/修后重放的完整 `issues` 对象 SHA-256 及问题台账/维度 SHA-256 两轮均相同；与生产保存结果的四段临床文本、fact_ids、问题台账/维度也一致。重建 receipt 的宿主元数据不宣称与生产保存对象逐字节相同。

重放恢复冻结事实 generation、医嘱投影、模型实际交付 IDs、fact bindings、原文交付 ranges、KB receipt 与录制模型草稿；原 identity/hash/range/交付/引用 gate、L7 修复、宿主注解及分批合并仍执行。10 次录制模型交付按原批次映射（两份 60 条病历各 3 次，其余各 1 次）；重放禁止数据库及网络连接，不重新生成模型答案。

起点 `--baseline 36e4770f...` 在内存中加载选定宿主函数，不 checkout 或复制仓库。6 个起点结果都复现生产保存的台账状态及问题数。`.codex-out/normalize/replay-acceptance.json` 的 6 项冻结验收均通过。离线证明宿主对这些录制输出的行为，不证明新模型输出、实时 ACL、当前事实 generation 或药师临床认可。

证据目录：`frozen/`（私有只读冻结输入）、`identity.json`、`baseline.json`、`after.json`、`replay-acceptance.json`。冻结文件 SHA-256 在 baseline/after 一致，具体 hash 在 JSON 内，未将患者资料提交到报告。

```bash
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
PYTHONPYCACHEPREFIX="$PWD/.codex-out/normalize/pycache" "$PY" \
  scripts/dev/replay-material-scope.py --folder .codex-out/normalize/frozen \
  --baseline 36e4770f1ca2645363019c9c33c570fbae779295 \
  > .codex-out/normalize/baseline.json
PYTHONPYCACHEPREFIX="$PWD/.codex-out/normalize/pycache" "$PY" \
  scripts/dev/replay-material-scope.py --folder .codex-out/normalize/frozen \
  > .codex-out/normalize/after.json
```

## 后端验证

新增失败回归先于生产修改执行：9 项、10 个失败的断言/子用例，复现类别表达、完成度、无对象摘要与依据状态问题；独立库已删除。最后边界定向回归（`final_boundary/`）108 项、0 失败/错误、1 skipped（107 实际执行），23.016 秒，已含逗号分句、真实缺口、畸形/未知维度、范围内及药物事实关联负例，独立库已删除。

**最终全量后端：12,686 项，0 failures、0 errors、114 skipped（实际执行 12,572 项），529.054 秒，退出码0。** 全新空库 `normalize_full_final_20261006_test` 从初始化开始执行，结束已 drop；维护库只读查询确认本任务创建的全部 11 个测试库均不存在。7 个生产/测试/重放文件的全量前后 hash、最后边界回归 hash、当前文件 hash 完全一致。隔离连接日志只有最终独立库，非本地网络尝试日志0字节。`git diff --check` 通过。

最终证据：`.codex-out/normalize/full_final/suite.log`、`full_final/verification.json`、`full_final/isolation/`、`verification-manifest.json`、`final-verification.json`。首轮完整测试 12,686 项、0 failures/errors、114 skipped，但 3 个文件发生边界/重放修订，不作为最终冻结稿证据。第二轮因逗号分句边界修订明确中断，退出码1，不能算通过。两轮库均已删除，日志与 hash 留在 `full/`、`full_verified/`，不拼接为最终结果。

测试 wrapper 在 `.codex-out/normalize/run-suite.py`，创建空 `*_test` 库、设置 test bootstrap/mock/私有 Redis、记录 7 个生产/测试/重放文件 hash，并在 finally 中 drop。运行参数：

```bash
PYTHONPYCACHEPREFIX="$PWD/.codex-out/normalize/pycache" \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  .codex-out/normalize/run-suite.py full_final \
  discover -s backend/tests -p 'test_*.py'
```

## Claude 真实复验步骤（本次未执行）

1. 获准部署/真实生成后，核对 API/worker 实际代码路径及本报告 manifest 的文件 hash，保留上述已发布 Skill 版本、包装版本、三份原 encounter/version、focus、并发和预算。不要另改 Skill 或事实 generation。当前任务未授权部署或真实生成。
2. 私有 `real-request.json` 已从两个原父批次一致的冻结输入恢复，`trial=false`。使用已有授权会话 TOKEN；不读取 `.env`。readiness 或原包装版本不符则停止，不擅自重新发布。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-normalize
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
API=http://127.0.0.1:8000
: "${TOKEN:?提供已有授权会话 TOKEN，不读取 .env}"
curl -fsS --get "$API/api/v1/skill-runs/batch-check/readiness" \
  -H "Authorization: Bearer $TOKEN" \
  --data-urlencode 'skill_id=2b37e769-dfcf-42e3-8e2c-32dddb510e1c' \
  --data-urlencode 'skill_version_id=fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516' \
  --data-urlencode 'trial=false' > .codex-out/normalize/real-readiness.json
"$PY" -c 'import json; r=json.load(open(".codex-out/normalize/real-readiness.json")).get("data",{}); old=json.load(open(".codex-out/normalize/original-parent-input-round1.json"))["_batch_check"]; assert r.get("ready") is True and r.get("wrapper_version_id")==old["wrapper_version_id"], "就绪或原包装版本不符，停止"' || exit 1
ROUND=1 # 第1轮终态核对后，改为2，再执行以下步骤。
curl -fsS -X POST "$API/api/v1/skill-runs/batch-check" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  --data-binary @.codex-out/normalize/real-request.json \
  > ".codex-out/normalize/real-parent-round$ROUND.json"
PARENT_RUN_ID=$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["data"]["run_id"])' ".codex-out/normalize/real-parent-round$ROUND.json")
# 重复以下 GET，直到父批次和3个子检查全部终态，再导出。
curl -fsS "$API/api/v1/skill-runs/$PARENT_RUN_ID/batch-check" \
  -H "Authorization: Bearer $TOKEN" > ".codex-out/normalize/real-summary-round$ROUND.json"
curl -fsS "$API/api/v1/skill-runs/$PARENT_RUN_ID/batch-check/export" \
  -H "Authorization: Bearer $TOKEN" > ".codex-out/normalize/real-export-round$ROUND.xlsx"
```

3. 两轮逐子 run 核对 `output_object_json`、`agent_trace_json`、报告草稿与 batch 汇总/Excel：1217263 恰好 21 个冻结用药 IDs，无遗漏/重复，类别明确排除可不适用，类别仍不明必须单列待确认且原 reason 保留，`not_checked_count=0`、完成度 completed。类别待确认不计临床问题；人工药品分类仍需完成。
4. 1223249 恰好 60 个用药 IDs；两轮 issues=0。如模型再次输出无对象/无对象时剂量无法检查说明，应进入 summary_notes，保留其事实和依据出处，报告摘要可见、汇总/Excel 问题数为0。不得将未知类别伪装成已确定无相关用药。
5. 1238805 两轮继续核对品种、疗程、时机、儿童剂量的原 4 个问题及药物/事实/KB引用；若模型发生真实新判断，逐项解释，不能声称与录制输出逐字一致。另核对范围内药物和真实材料/依据缺口的未检查没有被转换；保留调用数、材料交付、预算、终态与 elapsed。由药师确认临床内容。

Now：两处宿主规范化、冻结重放、独立库全量和报告。Later：另行获准后的 Claude 真实生成/部署及药师确认。Not needed：新模型/服务、药品资产扩编、Skill 改造、预算/并发/锁策略或 UI 改造。

READY
