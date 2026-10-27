"""按原冻结资产顺序运行，避免并发修改采集清单。"""
import safety
import current as q
q.run('原版单跑-4459ee6d','preview')
q.run('用药材料补证-29项','preview')
q.run('材料计算-ddacf3e9','preview')
# 首轮975afb2d两条模型问题含未声明占位符；partial_diagnosis已独立确认，
# 复跑原三项输入，不改资产，不丢弃首轮；成功后停止。
q.batch()
