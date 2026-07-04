import { useQuery } from "@tanstack/react-query";
import { listSkills, getSkillDetail } from "@/lib/api";

export function useSkillList(params?: {
  category?: string;
  status?: string;
  keyword?: string;
  capability_type?: string;
  execution_profile?: string;
  visibility_scope?: string;
  tag?: string;
  sort_by?: "updated_at" | "created_at" | "name" | "category";
  sort_order?: "asc" | "desc";
}) {
  return useQuery({
    queryKey: ["skills", params],
    queryFn: () => listSkills(params),
  });
}

export function useSkillDetail(skillId: string) {
  return useQuery({
    queryKey: ["skills", skillId],
    queryFn: () => getSkillDetail(skillId),
    enabled: !!skillId,
  });
}
