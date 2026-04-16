import { useQuery } from "@tanstack/react-query";
import {
  listSkillRuns,
  getReviewDetail,
  type ReviewQuery,
} from "@/lib/api";

export function useReviewList(params?: ReviewQuery) {
  return useQuery({
    queryKey: ["skill-runs", params],
    queryFn: () => listSkillRuns(params ?? {}),
  });
}

export function useReviewDetail(runId: string) {
  return useQuery({
    queryKey: ["skill-runs", runId, "case-detail"],
    queryFn: () => getReviewDetail(runId),
    enabled: !!runId,
  });
}
