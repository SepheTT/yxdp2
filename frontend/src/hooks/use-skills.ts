import { useQuery } from "@tanstack/react-query";
import { listSkills, getSkillDetail } from "@/lib/api";

export function useSkillList(params?: {
  category?: string;
  status?: string;
  keyword?: string;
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
