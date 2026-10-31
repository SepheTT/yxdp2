export function serviceInterrupted(status: string, error?: string | null) {
  return status === 'failed' && !!error && /服务重启或进程中断/.test(error);
}
export const interruptionMessage = '服务中断，已结束，可重新运行';
