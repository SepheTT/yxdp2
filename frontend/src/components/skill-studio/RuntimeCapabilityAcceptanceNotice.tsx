"use client";

import { useEffect, useState } from "react";
import { getRuntimeCapabilityCatalog } from "@/lib/api";

export function RuntimeCapabilityAcceptanceNotice({ templateVariant }: { templateVariant: string }) {
  const [stale, setStale] = useState(false);
  useEffect(() => {
    let live = true;
    setStale(false);
    void getRuntimeCapabilityCatalog().then(catalog => {
      const template = catalog.entries.find(entry => entry.id === "template.check_one_record" && entry.variant === templateVariant);
      const ids = new Set(["input.encounter", ...(template?.dependencies || [])]);
      if (live) setStale(!!template?.acceptance_stale || catalog.entries.some(entry => ids.has(entry.id) && entry.acceptance_stale));
    }).catch(() => { /* An informational notice never blocks authoring. */ });
    return () => { live = false; };
  }, [templateVariant]);
  return stale ? <p role="status" className="text-sm text-muted-foreground">这项能力在当前代码上尚未重新验收</p> : null;
}
