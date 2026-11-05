import type { ChatRunOrigin } from '@/lib/api';
import type { PreparedLaunch } from '@/components/skill-run/skill-run-launch';

// Separate from Pi's PendingFirstTurn. A recovered page never POSTs by mounting.
export type PendingChatSkillLaunch = { schema: 'chat-skill-launch/v1'; launch: PreparedLaunch; origin: ChatRunOrigin };
type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;
export const skillLaunchPendingKey = (userId: string, scope: string) => `chat:skill-launch:${userId}:${scope}`;
export function writePendingSkillLaunch(store: Store, key: string, value: PendingChatSkillLaunch) {
  store.setItem(key, JSON.stringify(value));
}
export function readPendingSkillLaunch(store: Store, key: string): PendingChatSkillLaunch | null {
  const raw = store.getItem(key);
  if (!raw) return null;
  const value = JSON.parse(raw) as PendingChatSkillLaunch;
  if (value.schema !== 'chat-skill-launch/v1' || !value.origin?.session_id || !value.origin.client_request_id
    || !['general', 'record_batch', 'table'].includes(value.launch?.kind)) throw Error('运行恢复信息无效');
  return value;
}
export function clearPendingSkillLaunch(store: Store, key: string) { store.removeItem(key); }
