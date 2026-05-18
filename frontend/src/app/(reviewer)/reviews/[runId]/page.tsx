import { redirect } from "next/navigation";

export default function LegacyReviewDetailPage({
  params,
}: {
  params: { runId: string };
}): never {
  redirect(`/skill-runs/${params.runId}?tab=case-processing&processingTab=pages`);
}
