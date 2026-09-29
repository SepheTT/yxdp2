已在指定 worktree 完成修改，未提交、推送或处理数据库中的病历。

- [patient_record_structure.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_structure.py)：将文书类型约束为 `TYPES` 的 34 个值。类型不合规或触发 `ValidationError` 时同一步重试一次；仍失败则仅将该文书标为“未识别／待核对”，并在 state 中记录截断至 40 字符的类型原值。边界候选集合不一致时也重试一次，之后丢弃多余项、重复项取首个、缺失项记为 `uncertain`，并累计降级次数。本地一致性校验未改。
- [patient_record_structure_storage.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_structure_storage.py)：移除新逻辑不再抛出的两个已知错误码。
- [RecordFacts.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordFacts.tsx) 通过现有 progress 接口确认 `document_structure.status === "failed"`，显示指定失败文案；[RecordDirectory.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/patient-records/RecordDirectory.tsx) 沿用边界提示样式显示“类型待核对”。相应类型定义和测试已更新。

**Schema 核实：**`call_structured_exact` 将 `DocumentType.model_json_schema()` 放进模型请求的 `submit_structured_result` 工具参数；本地确认其中包含全部 34 个枚举值。它走工具 schema，非 `response_format=json_schema`；未调用真实模型验证提供方的遵循情况。

`RULESET` 从 `/3` 升至 `/4`。旧输入哈希因此变化；那份已失败病历在 `retry_structure` 后会通过新任务**整体重跑**，不会从第 18 份续跑。

**验证：**两组前端测试分别通过 7/7、6/6；`git diff --check` 通过。不启动服务的 fake model 校验覆盖了类型重试与降级、`ValidationError`、三种边界异常及本地校验致命错误。指定的后端 `unittest` 命令已尝试，但测试引导创建隔离 Redis 时，沙箱禁止绑定本地端口（`PermissionError`），因此**后端单测尚未运行**，需由 Claude 在沙箱外复测。未运行全量后端测试；原有 `frontend/tsconfig.json` 修改和未跟踪提示词文件均未触碰。