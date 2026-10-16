# 通用表格批量与检查器

旧 PPI 平台固定流程及模板播种已经退场。业务方法由用户技能定义，平台不设业务特判。

当前入口由表单创建页的工作流卡片和专业模式提供。表格逐组执行使用
`backend/app/services/user_table_review.py`，单对象检查使用
`backend/app/services/check_runner/__init__.py`，流程编排使用
`backend/app/services/general_workflow_v2_runtime.py`。病历批量使用
`backend/app/services/batch_check_service.py`。

导入使用本地/远程通用技能包。模型调工具走 deep_agent + tool_runtime_v1；代码执行、文件生成
及沙箱镜像构建继续由当前 sandbox owners 提供。发布使用当前完成合同和病历试跑门禁，
内容发布支持 general_skill / general_workflow_v2 及其知识依赖。

代码证明不替代真实环境的上传、执行、发布与持久化验收。
