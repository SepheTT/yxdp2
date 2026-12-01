"""离线回放：用已有组任务的单项运行重新拼一份患者综合报告，只读数据库、不调用模型、不写库。

用法（仓库根）：
    PG_DSN=... STORAGE_ROOT=... backend/.venv/bin/python scripts/hospital/replay_summary_report.py <任务编号前缀> [...]
输出每个病人的综合报告正文与引用条数。需要与生成运行时相同的 JWT_SECRET，
病历写作类结果的出处回执才能通过核对；否则这些段落会按主线规则显示“回执不完整”。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))

from app.core.database import fetch_all, get_conn  # noqa: E402
from app.services.hospital_summary_report import patient_summary  # noqa: E402


def main(prefixes):
    with get_conn() as conn:
        for prefix in prefixes:
            for job in fetch_all(conn, 'SELECT * FROM batch_jobs WHERE id LIKE %s', (prefix + '%',)):
                for patient in fetch_all(conn, 'SELECT * FROM batch_job_patients WHERE job_id=%s ORDER BY id',
                                         (job['id'],)):
                    built = patient_summary(conn, job, patient)
                    print(f"===== 任务 {job['id'][:8]} 病人 {patient['patient_id']} =====")
                    if built is None:
                        print('（没有完成的单项，不生成综合报告）')
                        continue
                    text, sources = built
                    print(text)
                    print(f'-- 引用 {len(sources)} 条')
        conn.rollback()


if __name__ == '__main__':
    main(sys.argv[1:])
