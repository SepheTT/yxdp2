已修复两项问题，未提交、推送或切换分支。

**文件隔离。** 通用去重在未指定来源渠道时，原先会查到病历文件；资料库上传自身会传入渠道。现在由 [共享私有渠道条件](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/private_file_sources.py:3) 同时排除 `external_facade` 和 `patient_record_upload`。排除条件覆盖：

| 路径 | 位置 |
|---|---|
| 通用去重 | [upload_service.py:394](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/upload_service.py:394) |
| 病例审核 | [review_service.py:1574](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/review_service.py:1574) |
| general task 文件解析、skill Markdown 读取 | [general_task_service.py:1125](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/general_task_service.py:1125)、[5421](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/general_task_service.py:5421) |
| file binding 解析、列表 | [file_binding_service.py:48](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/file_binding_service.py:48)、[102](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/file_binding_service.py:102) |
| 通用创作资源 | [general_authoring_service.py:161](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/general_authoring_service.py:161) |
| Skill Studio 预览 | [skill_studio.py:1260](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/skill_studio.py:1260) |
| 资料库列表 | [library_file_service.py:105](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/library_file_service.py:105) |

**大小上限。** [config.py:652](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/config.py:652) 新增 `PATIENT_RECORD_MAX_FILE_SIZE_BYTES`，默认 1GB。保存时仍逐块检查病历专属上限，通用上传仍用 100MB，见 [upload_service.py:136](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/upload_service.py:136)；病历幂等重试也按专属上限逐块检查，超限返回 413，见 [patient_records.py:143](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/patient_records.py:143)。病历调用仍为 `skip_dedup=False`，保存服务仅在 `skip_dedup=True` 时查重，因此每次明确上传仍生成新文件，见 [patient_records.py:159](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/api/v1/patient_records.py:159)、[upload_service.py:216](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/upload_service.py:216)。

**测试与比对。** 回归测试先运行并得到预期失败；修复后定向测试 **132 项通过**。全量 **10,330 项**：91 失败、219 错误、63 跳过。相对 M1 基线多出的 5 个失败均依赖沙箱禁止的 `ps`；相对本工作树修复前的 M1.2/M1.5 全量结果，**新增失败为 0**。日志和逐项比对在 [m1.2-fix1 证据目录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m1.2-fix1/baseline-comparison.md)。

**未核实：** 未用真实超过 100MB 的扫描病历或 1GB 文件实测；上限与流式行为通过缩小测试阈值验证，见 [测试文件](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_patient_record_api.py:186)。

