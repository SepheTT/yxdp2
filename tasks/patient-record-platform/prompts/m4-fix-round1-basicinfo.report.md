修复已完成，[报告已写入指定文件](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4attr/tasks/patient-record-platform/prompts/m4-fix-round1-basicinfo.report.md)。

主要损失发生在 admin 原始回包：大量元数据、清点表字段被返回为 `no_fact`。离线双轮 basic_info 下界恢复为：

| 样例 | Round 1 → 修复后 |
|---|---:|
| s1 | 88 → **109/118** |
| s4 | 119 → **234/271** |
| s5 | 83 → **83/92** |

procedure **+16**、lab **+5/+8** 保留；其余七个维度的事实、字段及来源保持一致。少量旧漏项仍未逐条闭合。

新增 9 项测试通过。指定套件和 FULL 均已运行，对起始冻结的 origin/main **无新增故障 ID**，但两个大套件仍未全绿，详情见报告。

提示词效果需新真实双轮确认，整体仍 **NOT READY**。未调用真实模型、未改 `.env`、未提交；患者数据留在仓库外。