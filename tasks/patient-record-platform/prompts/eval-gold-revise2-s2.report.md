已逐页对照原图并写回 s2 的 17 个候选文件；未提交。

| 规则 | 修改条数 |
|---|---:|
| 1 曲线估读值 | 0 |
| 2 表单勾选项 | 删除 1 |
| 3 整段叙述及其中事实 | 删除 5、补列 2、校正用药名 1，共 8 |
| 4 首页编码项 | 补列 17 |
| 5 身份信息按名称和值去重 | 恢复 2 |

最没有把握的是 [p005.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/gold-candidates/s2/p005.json) 中“2023-05-05复查CT，结果提示脑转移”是否应作为一条独立检查记录；原页另有同日胸腹增强CT。JSON 均可解析，`git diff --check` 通过。