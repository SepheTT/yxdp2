**M5-A 后端 READY**。未改前端、未提交代码，分支与 HEAD 保持不变。完整清单、接口契约和测试证据见 [交付报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m5a/report.md)。

1. **现状与新增**  
   保留已有上传幂等、追加版本、版本绑定读取、作废/恢复和权限检查。新增默认版本解析、合并候选、合并事务及旧 ID 解析；修正默认选择和缺失页面制品返回空内容的问题。

2. **界面接口**  
   前缀 `/api/v1/patient-records`。读接口允许有权 viewer/member/admin；写接口仅 member/admin。全部拒绝 `chat_first`，无权资源返回 404。

   | 方法与路径 | 权限 | 关键请求 → 响应 |
   |---|---|---|
   | GET `/encounters/{id}/read-version` | 读 | 可选 `version_id` → 固定的 `version_id,content_base_url,resolved_encounter_id` |
   | GET `/encounters/{id}/merge-candidates` | 读 | → 可合并 `items`、冲突 `hints`、双方 revision、匹配依据 |
   | POST `/encounters/{id}/merge` | 写 | `target_encounter_id,source_revision,target_revision,reason` → 合并 ID、新 revision、目标详情 |
   | GET `/encounters/{id}/versions` | 读 | 可选 `status` → 聚合版本、上传时间/序号、识别/目录/分类状态、有效及默认标识 |
   | GET `/encounters/{id}` | 读 | → 三个版本指针、聚合计数、旧 ID 重定向信息 |

   已有内容、作废/恢复接口继续使用；完整字段与错误码已写入报告，版本列表不暴露内部整理批次。

3. **默认版本**  
   区分最新上传、最新有效上传、默认可读版本。默认选择最新有效且第二层可读的版本；处理中或失败的新版本不替代旧版，分类整理无需完成。没有可读版本返回 `409 NO_READABLE_VERSION`。入口解析一次后，全部内容请求固定使用该版本。

4. **合并事务**  
   仅同上传人、同医院或同来源，按确认号码匹配；次数/日期冲突仅提示，管理员也不能跨上传人合并。事务内重新校验身份和双方 revision，并防止循环、重复提交。保留原版本、号码、事实、出处及原 ID，不拼 PDF、不去重。**一期不做撤销合并**。

5. **保护补充**  
   增加事实批次、工作项、来源、覆盖结果、录制文件及合并记录保护，包含作废数据。reset 待删除清单与病历引用相交时阻断。现有 reset CLI 不支持物理执行，本次未声称完成物理 reset 验证。

6. **测试统计**  
   病历模块 **325 项通过**；最终 M5-A **13 项通过**；身份组合回归 **31 项通过**；最终 reset **14 项＋真实库保护 1 项通过**。这些运行存在重叠，不累加。仅连接指定测试库，非本地网络尝试为 0。

M5.4 界面及三份样例浏览器验收留给界面任务。