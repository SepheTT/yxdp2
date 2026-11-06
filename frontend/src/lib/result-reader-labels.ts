export function resultObjectLabel(value: string, number = 1): string {
  return !value || /^(?:sha256:)?[a-f\d]{32,}$/i.test(value) ? `对象 ${number}` : value;
}
