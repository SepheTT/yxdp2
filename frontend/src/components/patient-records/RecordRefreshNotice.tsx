import type { PatientRecordRefresh } from '@/lib/api';
import { refreshNotice } from '@/lib/patient-record-refresh';

export function RecordRefreshNotice({ results }: { results: PatientRecordRefresh[] }) {
  return <>{results.map((result, index) => {
    const text = refreshNotice(result);
    return text ? <p key={index} role="status" className="text-sm text-warning-fg">
      {text}{result.new_version_id ? <> <a className="underline" href={`/patient-records/uploads/${encodeURIComponent(result.new_version_id)}`}>查看新版本准备进度与确认</a></> : null}
    </p> : null;
  })}</>;
}
