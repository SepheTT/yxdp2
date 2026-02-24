import { useQuery } from "@tanstack/react-query";
import { listKbDocuments } from "@/lib/api";

export function useKbDocuments() {
  return useQuery({
    queryKey: ["kb-documents"],
    queryFn: () => listKbDocuments(),
  });
}
