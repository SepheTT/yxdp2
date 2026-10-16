# F16：填格说理精简（提速）

工作区：/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-concise（分支 fix/check-runner-concise-explanations，基于 origin/main 09570e23b）。Claude 自改。用户 10-16 选定提速方式：让模型推理写得更精简。

## 背景
new50 每张处方平均 65.7 秒，其中填格 49 秒（old60 填格 34 秒）。模型输出量是填格耗时的主因：每格说理平均 128–159 字、每张处方合计 1000–1500 字，长的 10% 超过 220–300 字，多为抄录依据原文。

## 改动（只改 cells.py 提示与工具参数说明）
- 提示：explanation 要简明，只写关键事实、必要的计算与比较、结论；资料用依据编号指代，不抄原文；一般不超过 80 字。
- 工具参数 explanation 描述同步。
作者要求的计算过程（如“实际值 vs 上限值”）属于“必要的计算与比较”，保留。

## 验证
check_runner 单测全过；合并后本机跑 new50 与 old60，对比每格说理字数、填格阶段每张平均秒数、准确率。
