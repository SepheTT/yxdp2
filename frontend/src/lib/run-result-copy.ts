// The stored choice is still used for edits and saved evaluations.
export const LEGACY_MANUAL_CHOICE = '待人工判断';
export const MANUAL_COPY = '需人工';

export function readerManualLabel(value: string) {
  return value === LEGACY_MANUAL_CHOICE ? MANUAL_COPY : value;
}
