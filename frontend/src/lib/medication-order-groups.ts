/** Hospital source times are calendar values: never shift them between timezones. */
const SOURCE_TIME = /^(\d{4})-(\d{2})-(\d{2})(?:[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]+))?)?(?:Z|[+-]([0-9]{2}):([0-9]{2}))?)?$/;
export const ORDER_GROUP_PAGE_SIZE = 7;
type OrderFields = Partial<Record<string, unknown>>;

function text(fields: OrderFields, ...keys: string[]): string {
  for (const key of keys) {
    const value = fields[key];
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

export function orderStartTime(fields: OrderFields): string {
  return text(fields, "order_type").includes("临时")
    ? text(fields, "event_time_raw", "execution_date", "start_time", "order_start_date")
    : text(fields, "start_time", "order_start_date", "event_time_raw", "execution_date");
}

export function orderTimeText(fields: OrderFields): string {
  const start = orderStartTime(fields);
  return text(fields, "order_type").includes("长期")
    ? `${start || "未提供"} ~ ${text(fields, "stop_time", "order_end_date")}`.trimEnd()
    : start || "未提供";
}

/** Same accepted source syntax and calendar validation as medcase_service.py. */
export function orderCalendarTime(value: string): { date: string; sortTime: string } | null {
  const match = SOURCE_TIME.exec(value.trim());
  if (!match) return null;
  const [, year, month, day, hour = "00", minute = "00", second = "00", fraction = "", zoneHour = "00", zoneMinute = "00"] = match;
  const y = Number(year), m = Number(month), d = Number(day);
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (y < 1 || m < 1 || m > 12 || d < 1 || d > days[m - 1]
    || Number(hour) > 23 || Number(minute) > 59 || Number(second) > 59
    || Number(zoneHour) > 23 || Number(zoneMinute) > 59) return null;
  return { date: `${year}-${month}-${day}`, sortTime: `${hour}:${minute}:${second}.${fraction.replace(/0+$/, "")}` };
}

export function groupOrdersByStartDate<T>(items: T[], fields: (item: T) => OrderFields) {
  const sorted = items.map((item, index) => ({ item, index, time: orderCalendarTime(orderStartTime(fields(item))) }))
    .sort((a, b) => {
      if (!a.time || !b.time) return a.time ? -1 : b.time ? 1 : a.index - b.index;
      return a.time.date.localeCompare(b.time.date) || a.time.sortTime.localeCompare(b.time.sortTime) || a.index - b.index;
    });
  const groups: { key: string; label: string; items: T[] }[] = [];
  for (const { item, time } of sorted) {
    const key = time?.date || "unknown";
    let group = groups[groups.length - 1];
    if (!group || group.key !== key) {
      group = { key, label: `${time?.date || "开始时间未明确"}：用药医嘱`, items: [] };
      groups.push(group);
    }
    group.items.push(item);
  }
  return groups;
}
