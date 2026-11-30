import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import {
  listMedcaseCategories,
  type MedcaseCategory,
} from "@/lib/medcase-categories";

export function useMedcaseCategories() {
  const { user } = useAuth();
  const [categories, setCategories] = useState<MedcaseCategory[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const reload = useCallback(async () => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setError("");
    try {
      if (!user?.user_id) {
        setCategories([]);
        return;
      }
      const response = await listMedcaseCategories(controller.signal);
      if (!controller.signal.aborted) setCategories(response);
    } catch (cause) {
      if (!controller.signal.aborted)
        setError(cause instanceof Error ? cause.message : "分类加载失败");
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [user?.user_id]);
  useEffect(() => {
    setCategories([]);
    void reload();
    return () => pending.current?.abort();
  }, [reload]);
  return { categories, loading, error, reload };
}
