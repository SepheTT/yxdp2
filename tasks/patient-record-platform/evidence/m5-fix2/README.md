# M5 fix2 前端展示验收

- 范围：仅修改 `RecordMergeDialog.tsx` 及其 DOM 测试；未修改后端接口或数据。
- 相似项现在由两侧就诊详情中的实际值比较产生；空值、不同值或一侧多出不同值的字段不会写成相符。`hospital_unconfirmed` 会在“需要核对”中指出哪侧没有记录医院；住院次数、入院日期冲突和无法确认同次住院的提示各自说明核对项。
- 对比字段和候选标签按字段去除重复确认值，不同值仍用顿号并列。候选标签依次使用医院或来源、病案号、住院次数、入院日期及版本数；缺失项省略。`merge-candidates` 本身没有版本数；已有的就诊详情接口返回 `version_count`，对话框原本已读取该详情，因此未增加接口调用。
- DOM 测试覆盖医院缺失时的相似项及明确提示、各类冲突提示、重复值与不同值、完整及缺失字段的候选标签。

## 检查

在 `frontend/` 执行，均退出码 0：

| 命令 | 结果 | 日志 |
| --- | --- | --- |
| `npm run test:patient-records` | 47/47 通过，含合并对话框 7/7 | `frontend-patient-records.log` |
| `npm run test:phase0-capabilities` | 8/8 Node 测试通过；75/75 路由登记检查通过，其他脚本检查通过 | `frontend-phase0-capabilities.log` |
| `npx tsc --noEmit -p tsconfig.json` | 退出码 0，无诊断输出 | `frontend-tsc.log` |

检查时未启停服务，也未执行新的浏览器验收。
