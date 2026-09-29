**READY：本机 3000 主系统已完成重启与验证。**

- 已按指定脚本停服，重新备份并校验，再启动新代码；后端就绪后才启动 worker，无 DDL 错误。
- 后端、Runtime readyz、前端登录页均返回 200；全部受管进程存活，7 个 ARQ 检查全部通过。
- `documents` 与知识库均为 28 条，两个身份触发器存在；14 条病历路由全部使用 qwen3.8-27b，无 MiniMax。
- 聊天消息 155 条、模型注册表 7 条，重启前后计数和哈希一致；仅修改指定病历授权行。

根目录 `.env` 仅追加四个键：

- `PATIENT_RECORD_QA_ENGINE`
- `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS`
- `PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS`
- `PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS`

回退步骤已记录：停服、经确认恢复备份、`git checkout de0909995`、删除本次追加四行。**本次新备份已包含新增数据库结构，精确回退旧结构需核对上轮备份。**

无阻断遗留问题；未上传病历、未发起真实问答、未提交代码。

完整回执：[LOCAL-3000.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/evidence/patient-record-release-20260929/LOCAL-3000.md)。