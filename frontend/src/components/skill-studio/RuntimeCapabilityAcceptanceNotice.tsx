"use client";

import { useEffect, useState } from "react";
import { getRuntimeCapabilityCatalog } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

export function RuntimeCapabilityAcceptanceNotice({ templateVariant }: { templateVariant: string }) {
  const { user } = useAuth();
  const admin = user?.role === 'admin';
  const [stale, setStale] = useState(false);
  useEffect(() => {
    let live = true;
    setStale(false);
    if (!admin) return;
    void getRuntimeCapabilityCatalog().then(catalog => {
      const template = catalog.entries.find(entry => entry.id === "template.check_one_record" && entry.variant === templateVariant);
      const ids = new Set(["input.encounter", ...(template?.dependencies || [])]);
      if (live) setStale(!!template?.acceptance_stale || catalog.entries.some(entry => ids.has(entry.id) && entry.acceptance_stale));
    }).catch(() => { /* An informational notice never blocks authoring. */ });
    return () => { live = false; };
  }, [templateVariant, admin]);
  return admin && stale ? <p role="status" className="text-sm text-muted-foreground">程序更新后，这项能力还没有重新测试，请管理员安排验证。</p> : null;
}
