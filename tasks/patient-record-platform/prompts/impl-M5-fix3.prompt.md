你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`。工作区里有未提交的 M5 改动（包括 fix1、fix2），请保留。

# 问题（Claude 浏览器验收发现，截图 `tasks/patient-record-platform/evidence/m1-browser/80-merge-compare-fix2.png`）

就诊 `89114c3d…` 原来的第 1、2 版在确认身份时都没有填医院。之后，另一条确认过"济南市儿童医院"的就诊被合并进来。合并对话框里：

- 这条记录的"医院 / 来源"显示为"未填写"；
- 后端候选判定医院已经相符（因为合并进来的那个版本医院相同），所以没有给出 `hospital_unconfirmed` 提示；
- 结果是界面显示的内容和判定所依据的内容不一致，核对人会被误导。

**根因**：`encounters.hospital/source` 只在首次建就诊时写入（`backend/app/api/v1/patient_records.py` 中确认身份的 INSERT）。后续追加的版本和合并进来的就诊确认过的医院或来源都不会反映到这里。`_encounter_view` 直接返回 `target['hospital']`。

# 要求

1. **不改写历史数据。** 在读取时，从这条就诊的全部成员（`versioning.members`）中**有效版本**的身份确认（`encounter_identity_confirmations.confirmed_values_json`）里汇总医院和来源的去重值。
   - 在 `_encounter_view` 中新增 `hospital_values`、`source_values` 两个列表，按确认时间排序。
   - 保留原有的 `hospital`、`source` 字段，保证兼容：取原值；原值为空时，取汇总后的第一个值。
   - 如果列表接口和详情接口用的不是 `_encounter_view`，也按同一规则处理，保证列表、详情、合并对话框三处一致。
2. **前端**：
   - `RecordMergeDialog`：
     - 对照表的"医院 / 来源"显示汇总值；有多个值时用顿号并列。
     - "相似之处"对医院或来源的判断改用汇总值：两边的集合有交集才算相符。这与后端 `match_identity` 按版本配对取交集的规则一致。
     - 候选标签也用汇总值。
   - 列表页、详情页标题中凡是显示医院的地方，改用汇总值。
3. 后端 `match_identity` 的判定逻辑不要改。
4. **测试（先写测试）**：
   - 后端：
     - 首个版本没填医院、后追加的版本填了医院时，`hospital_values` 包含该医院；
     - 合并进来的就诊的医院出现在目标就诊的 `hospital_values` 中；
     - 已作废版本的医院不计入。
   - 前端：对照表和相似之处都使用汇总值。
5. **必须通过**：
   - 病历后端模块，只跑病历模块，不要跑后端全量测试：

         cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
         export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
         export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
         export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
         /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

   - 前端（先 `cd frontend`）：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`。

# 纪律

不要 commit、push 或切换分支；不要启停服务；不要连接 `pharmacy_review_prp_dev`；不要读 `.env`。证据放到 `tasks/patient-record-platform/evidence/m5-fix3/`。

# 最终回复

用中文写明修改点、三处界面是否一致，以及测试统计。
