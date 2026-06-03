# 病历质控0603

病历质控0603是 LLM-first 的住院病历质控技能。规则来源为 Excel `CODE`/`NAME`/`检查规则`，`CODE` 是编号，`NAME` 仅展示，`检查规则` 是唯一可执行要求；检查规则为空时默认符合。

运行时先生成当前病历地图，再按结构化 LLM 输出 pass/issue/na/review_needed。明确 issue 必须有可落地证据，否则转为 review_needed。
