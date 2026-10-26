export function safeCapabilityReturnTo(value: string | null | undefined): string {
  if (!value) return "/my-skills?presentation=agent";
  if (!value.startsWith("/my-skills") || value.startsWith("//")) {
    return "/my-skills?presentation=agent";
  }
  return value;
}
