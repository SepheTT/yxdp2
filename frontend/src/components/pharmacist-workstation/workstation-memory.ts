/**
 * 患者工作台记住上次的选择（智能体组、组内子智能体）和见过的科室，只存本浏览器。
 * 隐私窗口或禁用存储时读写会失败：失败就当没记住，不影响页面。
 */
const PREFIX = "hospital.workstation.";

export function recall(key: string): string {
  try {
    return globalThis.localStorage?.getItem(PREFIX + key) || "";
  } catch {
    return "";
  }
}

export function remember(key: string, value: string): void {
  try {
    if (value) globalThis.localStorage?.setItem(PREFIX + key, value);
    else globalThis.localStorage?.removeItem(PREFIX + key);
  } catch {
    // 存不下就不记，下次回到默认选择。
  }
}

export const groupKey = () => "group";
export const agentKey = (groupId: string) => `agent.${groupId}`;

/** 记住的值仍在候选里就用它，否则用第一个。 */
export function pickRemembered<T>(items: T[], idOf: (item: T) => string, remembered: string): string {
  return items.some((item) => idOf(item) === remembered) ? remembered : (items[0] ? idOf(items[0]) : "");
}

/** 见过的科室按账号记住：带病案号打开或搜索后刷新，结果行没有科室时科室框仍在。 */
export const departmentsKey = (owner: string) => `departments.${owner}`;
export const recallList = (key: string) => recall(key).split("\n").filter(Boolean);
export const rememberList = (key: string, values: string[]) => remember(key, values.join("\n"));
