已完成供审核的 [题目清单](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/phase2/questions-draft.md) 和 [结构化 JSON](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/phase2/questions-draft.json)。**主问题 30 道**：s1、s2、s3 各 10 道；建议开发集 18 道、保留集 12 道。另有 2 道“重点只做加法”附加用例，不计入 30 道。

- **维度：**基本信息 4、诊断 4、医嘱／用药 5、检验 5、检查报告 3、生命体征 4、手术／操作 3、费用 2。
- **题型：**指定数值和时间 5、跨页记录 9、同页多条 3、否定和疑似 2、全部记录 2、费用与医嘱区分 1、记录冲突 2、疑似重复 2、没有找到 4。
- **“没有找到”题：**Q19（s2 首页手术栏）、Q25（s3 粘贴化验单）、Q28（s3 CT 报告）、Q29（s3 手写护理记录血氧栏）。

请重点审核 **Q20** 的跨文书操作是否应视为同一次、**Q25** 的粘贴单可读边界、**Q27** 的报告重复判定，以及 **Q29** 的手写字段与时间对应关系。已核对两份文件的题目、配额和划分一致；未改代码、未提交。