继续 worktree /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1（分支 feat/phase3-medication-prototype），上轮未提交，见 prompts/phase3-medication-tool-r4.report.md。只落实 Claude（复核人）的两条裁决，然后重新评分：

1. 金标裁决：样例5 p15 出院医嘱中三药（左乙拉西坦、胞磷胆碱、艾地苯醌）的 order_type 应为 discharge（金标三项均缺）。改这三项，写 gold.adjudications.json（样例/位置/字段/原值/新值/裁决人=Claude/理由="出院医嘱段落中的继续用药即出院带药；原金标漏标"/日期 2026-10-01）。不改其他金标。
2. 规则裁决：成组括号语法明确闭合时（含跨页明确接组），组内共享用法的继承不因某成员是"目录缺口待判定"而被阻止——括号表达的是成组共用用法，与药名是否在词表无关。继承字段加 issue `inherited_from_unresolved_member`，出处保留。组语法不明确时仍按原规则不继承。补单测（明确组+待判定成员可继承且带 issue；不明确组仍不继承）。

重新评分三例（门槛来源：医嘱+出院药），原始召回与门槛判定分列；样例1/4 不得退化；旧版回归无未解释变化；列出全部变化。纪律同前（只读库、不调模型、数据在仓库外、不提交、不碰其他 worktree）。最终回复（中文）：前后表、变化清单、测试结果。
