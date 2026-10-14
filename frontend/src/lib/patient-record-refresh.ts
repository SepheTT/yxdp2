import { refreshPatientRecordBeforeRun, type PatientRecordRefresh } from './api';

export function recordResources(value: unknown): { version_id: string }[] {
  if (Array.isArray(value)) return value.flatMap(recordResources);
  if (!value || typeof value !== 'object') return [];
  const row = value as Record<string, unknown>;
  if (typeof row.encounter_id === 'string' && typeof row.version_id === 'string') {
    return [{ version_id: row.version_id }];
  }
  return Object.values(row).flatMap(recordResources);
}

export async function prepareRecordInputs(value: unknown): Promise<PatientRecordRefresh[]> {
  const results: PatientRecordRefresh[] = [];
  for (const id of new Set(recordResources(value).map(r => r.version_id))) {
    results.push(await refreshPatientRecordBeforeRun(id));
  }
  return results;
}

export function refreshNotice(result: PatientRecordRefresh): string {
  if (result.status === 'updated') return '院内数据有更新，新版本准备中，完成后再运行。请核对并确认新版本。';
  if (result.status !== 'failed') return '';
  const date = new Date(result.read_at || '');
  const parts = Number.isNaN(date.getTime()) ? [] : new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'numeric', day: 'numeric', hour: 'numeric', minute: '2-digit', hour12: false,
  }).formatToParts(date);
  const part = (type: string) => parts.find(p => p.type === type)?.value;
  const time = parts.length ? `${part('month')}月${part('day')}日${part('hour')}时${part('minute')}分` : '原读取时间';
  const reason = result.reason === "owner_required" ? "当前账号可查阅这份病历，但只有原导入账号能刷新院内数据。" : "院内数据暂时无法重读，请稍后重试或联系管理员。";
  return `未能刷新院内数据，本次使用 ${time}读取的版本。${reason}`;
}
