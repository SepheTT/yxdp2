import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  listReviews,
  getReviewDetail,
  createReview,
  createBatchReviews,
  type ReviewQuery,
  type CreateReviewPayload,
  type BatchReviewPayload,
} from "@/lib/api";

export function useReviewList(params?: ReviewQuery) {
  return useQuery({
    queryKey: ["reviews", params],
    queryFn: () => listReviews(params ?? {}),
  });
}

export function useReviewDetail(runId: string) {
  return useQuery({
    queryKey: ["reviews", runId],
    queryFn: () => getReviewDetail(runId),
    enabled: !!runId,
  });
}

export function useCreateReview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: CreateReviewPayload) => createReview(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["reviews"] });
    },
  });
}

export function useBatchReview() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: BatchReviewPayload) => createBatchReviews(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["reviews"] });
    },
  });
}
