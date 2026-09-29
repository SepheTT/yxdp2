**中间机部署：READY，已恢复**

全部服务已切换到 `642f09526`，完成 Runtime 网络重建、nginx 重载。文件哈希、内部及公网健康检查全部通过；消息、模型注册表、原路由及设置未变，知识库与 `documents` 均为 106 条。14 条病历路由全部指向 `qwen3.8-27b`，完整列表见回执。

**中间机病历功能：READY**

两个病历 worker 均健康，病历列表 API 返回 200。新增 `compose.patient-record.override.yml`，配置项为：

- `PATIENT_RECORD_QA_ENGINE`
- `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS`
- `PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS`
- `PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS`

当前没有病历授权界面/API；按提示词允许的例外，仅更新 `patient_record_processing_policy`，开启 OCR、模型授权。无需用户界面操作，真实病历处理尚未验证。

回退需关闭授权、停止两个新 worker、排除新增 override，再重建后端及 Runtime、重载 nginx。

**本机：NOT READY，旧版本已恢复**

快进被 **13 个未跟踪重名文件**阻止，其中 README、决策记录与上游不同。按停止条件保留现场，未覆盖。`lessons.md` 原样恢复，仍为未提交的 **+26 行**。

已补充并校验备份；原脚本恢复全部旧服务，包括缺失的两个 worker，三项健康检查均为 200。未改配置、未开启病历功能，无需代码回退。知识库页面要求重新登录，未完成列表 API 验收。继续升级前须处理重名文件。

[完整发布回执](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/evidence/patient-record-release-20260929/RELEASE.md) · [病历启用回执](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/evidence/patient-record-release-20260929/ENABLE-PATIENT-RECORD.md)

未提交代码、未恢复/reset 数据库、未发起真实问答。