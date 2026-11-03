'use client';
import { Button } from '@/components/ui/button';
import { downloadBlob } from '@/lib/artifact-export';

export function LegacyRunResult({ runId, output, outputObject, unavailableReason }: { unavailableReason?: string; runId: string; output?: unknown; outputObject?: unknown }) {
  function download() {
    const emptyObject = typeof outputObject === 'object' && outputObject !== null && Object.keys(outputObject).length === 0;
    const json = outputObject !== null && outputObject !== undefined && !(emptyObject && typeof output === 'string' && output.length > 0);
    const text = json ? JSON.stringify(outputObject, null, 2) : String(output ?? '');
    downloadBlob(new Blob([text], { type: json ? 'application/json;charset=utf-8' : 'text/plain;charset=utf-8' }),
      `原始结果-${runId}.${json ? 'json' : 'txt'}`);
  }
  return <div className="space-y-3" data-testid="legacy-run-result">
    <p>这是旧版本的结果，已不再显示。可点“用这份材料再跑一次”。</p>
    <Button variant="outline" disabled={!!unavailableReason} title={unavailableReason} onClick={download}>下载原始结果</Button>
  </div>;
}
