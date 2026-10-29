"""冻结原输入顺序重放；每份终态完成后再启动下一份。"""
import safety
import current as q
for name,mode in [('粘连日期时刻-单元定位-7e68b798','launch'),('原版单跑-4459ee6d','preview'),('用药材料补证-29项','preview'),('材料计算-ddacf3e9','preview')]:
 q.run(name,mode)
