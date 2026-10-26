"use client";

import { useId, useLayoutEffect, useRef, useState } from "react";
import { descriptionPlainText } from "@/lib/description-plain-text";
import { Button } from "@/components/ui/button";

export function RunDescription({ description }: { description: string }) {
  const text = descriptionPlainText(description);
  const id = useId();
  const ref = useRef<HTMLParagraphElement>(null);
  const [expanded, setExpanded] = useState(false);
  const [overflow, setOverflow] = useState(false);
  useLayoutEffect(() => { setExpanded(false); }, [text]);
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node || expanded) return;
    const measure = () => setOverflow(node.scrollHeight > node.clientHeight);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [text, expanded]);
  return <div>
    <p ref={ref} id={id} className={`whitespace-pre-line text-sm leading-7 text-muted-foreground${expanded ? "" : " line-clamp-3"}`}>{text}</p>
    {overflow ? <Button variant="link" className="h-auto px-0 py-1" aria-expanded={expanded} aria-controls={id} onClick={() => setExpanded(value => !value)}>{expanded ? "收起" : "展开"}</Button> : null}
  </div>;
}
