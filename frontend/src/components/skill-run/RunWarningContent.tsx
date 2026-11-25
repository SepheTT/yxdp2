import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";

export function RunWarningContent({ message, originals = [], technicalAccess }: {
  message?: string; originals?: string[]; technicalAccess?: boolean;
}) {
  return <>
    {message && <p>{message}</p>}
    {originals.length > 0 && <AdminTechnicalDetails authorized={technicalAccess === true}>
      {() => <pre className="whitespace-pre-wrap break-words">{originals.join("\n")}</pre>}
    </AdminTechnicalDetails>}
  </>;
}
