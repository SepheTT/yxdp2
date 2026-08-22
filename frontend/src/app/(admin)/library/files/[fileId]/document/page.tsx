import { DocumentWorkspace } from "@/components/library/document-workspace/DocumentWorkspace";

export default function LibraryDocumentWorkspacePage({ params }: { params: { fileId: string } }) {
  return <DocumentWorkspace fileId={params.fileId} />;
}
