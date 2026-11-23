'use client';
import { Button } from '@/components/ui/button';
import { downloadBlob } from '@/lib/artifact-export';

function legacyMemberText(output: string): string | null {
  const candidate = output.trim();
  if (['{', '['].includes(candidate[0])) {
    try {
      // A serialized result is structured even when it arrives as text.
      if (typeof JSON.parse(candidate) === 'object') return null;
    } catch {
      // Ordinary prose can begin with a bracket.
    }
  }
  return output;
}

export function LegacyRunResult({ runId, output, outputObject, technicalAccess, unavailableReason, showLegacyNotice = true, showDownload = true }: {
  runId: string; output?: unknown; outputObject?: unknown; technicalAccess?: boolean; unavailableReason?: string;
  showLegacyNotice?: boolean; showDownload?: boolean;
}) {
  const original = outputObject && typeof outputObject === 'object' ? outputObject as Record<string, unknown> : null;
  const rawText = typeof output === 'string' ? output : '';
  const structured = !technicalAccess && original && original.schema_version !== 'evidence_floor/v1'
    && Object.keys(original).some(key => !['kind', 'schema_version', 'version'].includes(key));
  const plainText = !technicalAccess && !structured ? legacyMemberText(rawText) : null;
  const hideDownload = !showDownload || (!technicalAccess && plainText === null);
  const emptyObject = original && Object.keys(original).length === 0;
  const json = technicalAccess && outputObject !== null && outputObject !== undefined && !(emptyObject && rawText.length > 0);
  const text = json ? JSON.stringify(outputObject, null, 2) : technicalAccess ? String(output ?? '') : plainText ?? '';
  const disabled = Boolean(unavailableReason) || (!technicalAccess && (hideDownload || !text.trim()));
  function download() {
    if (disabled) return;
    downloadBlob(new Blob([text], { type: json ? 'application/json;charset=utf-8' : 'text/plain;charset=utf-8' }),
      `原始结果-${runId}.${json ? 'json' : 'txt'}`);
  }
  return <div className="space-y-3" data-testid="legacy-run-result">
    {showLegacyNotice && <p>这是旧版本的结果，已不再显示。可点“用这份材料再跑一次”。</p>}
    {!hideDownload && <Button variant="outline" disabled={disabled} onClick={download}>下载原始结果</Button>}
    {!hideDownload && disabled && <p className="text-sm text-muted-foreground">{unavailableReason || '这次没有可下载的结果。'}</p>}
  </div>;
}
