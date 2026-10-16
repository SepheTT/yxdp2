# 当前运行入口与前后端 API 映射

更新时间：2026-10-16（retire2b）

`/api/v1/reviews` 与旧审核图管线已删除。本文件替代 2026-02-19 的 MVP 点评映射，不再指导创建旧 review、人工批准旧 review 或导出旧 PPI 表格报告。

| 用户操作 | 接口（省略 `/api/v1`） | 当前 owner |
| --- | --- | --- |
| 创建能力运行 | `POST /skill-runs` | `skill_run_router_service.create_skill_run` → `general_task_service` |
| 读取运行、事件、进度 | `GET /skill-runs/{run_id}`、`/{run_id}/events`、`/{run_id}/progress` | 通用运行及其资源 ACL |
| 停止与重跑 | `POST /skill-runs/{run_id}/cancel`、`/{run_id}/rerun` | 通用运行生命周期、冻结版本与输入校验 |
| 病历批量 | `POST /skill-runs/batch-check`；`GET /skill-runs/{run_id}/batch-check` | `batch_check_service` → 工作流 v2 → 逐对象能力 |
| 表格检查与列对应预览 | `POST /skill-runs/table-review/inspect`、`/preview` | `table_review_entry_service` → `user_table_review` |
| 启动表格审核 | `POST /skill-runs/table-review/start` | `user_table_review/v1` 工作流 v2；单对象可调用检查器技能 |
| 表格汇总与导出 | `GET /skill-runs/{run_id}/table-review/summary`、`/export` | 通用表格投影与导出 |
| 继续批量 | `POST /skill-runs/{run_id}/continue` | 当前表格或病历批量 owner |

表格输入传递原文件 ID、已确认的工作表/表头/起始行/列坐标与分组键；预览返回 `material_hash`，启动校验相同物料。平台不提供 PPI 药品识别、固定 PPI 检查项、专属模型路由或无 PPI 自动跳过。

默认助手、资料问答/增强核验、病历中心、资料库和说明书库、内容发布、定时任务各有独立路由及服务；它们不经旧 `review_service`。具体字段以相应 API schema 和当前路由为准，不能沿用旧 review 的 `patient_context`、`strict_mode` 或审批字段。

本次只做静态调用核对与离线测试；数据库迁移、生产运行和 2a 合并后的总路由验收尚未执行，详见 `tasks/skill-framework-v2/fixes/impl-retire2b-report.md`。
