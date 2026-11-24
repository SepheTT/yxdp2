import { runWarningPresentation } from "@/lib/run-warning-presentation";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";

export function RunWarningContent({ warning, technicalAccess }: { warning: unknown; technicalAccess?: boolean }) {
  const { message, technical } = runWarningPresentation(warning);
  return <>
    {message && <p>{message}</p>}
    {technical && technical !== message && <AdminTechnicalDetails authorized={technicalAccess === true}>
      {() => <pre className="whitespace-pre-wrap break-words">{technical}</pre>}
    </AdminTechnicalDetails>}
  </>;
}
