import { runWarningPresentation } from "@/lib/run-warning-presentation";

export function RunWarningContent({ warning, technicalAccess }: { warning: unknown; technicalAccess?: boolean }) {
  const { message, technical } = runWarningPresentation(warning);
  return <>
    <p>{message}</p>
    {technicalAccess && technical && technical !== message ? <details className="mt-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer">技术详情</summary>
      <pre className="mt-1 whitespace-pre-wrap break-all">{technical}</pre>
    </details> : null}
  </>;
}
