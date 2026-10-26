/** Recognised calendar dates share one display in the picker and its summary. */
export function encounterDate(value: string | null | undefined): string {
  const raw = value || "";
  const match = /^(\d{4})(?:-(\d{1,2})-(\d{1,2})|年(\d{1,2})月(\d{1,2})日|\/(\d{1,2})\/(\d{1,2})|\.(\d{1,2})\.(\d{1,2}))$/.exec(raw.trim());
  if (!match) return raw;
  const year = Number(match[1]);
  const month = Number(match[2] || match[4] || match[6] || match[8]);
  const day = Number(match[3] || match[5] || match[7] || match[9]);
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  if (month < 1 || month > 12 || day < 1 || day > days[month - 1]) return raw;
  return `${match[1]}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}
