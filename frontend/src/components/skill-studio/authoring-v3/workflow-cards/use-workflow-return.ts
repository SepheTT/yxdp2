"use client";
import { useEffect, useState } from 'react';

/**
 * An ability draft opened from an old flow step ("为这一步新建能力").
 *
 * Old flows are read-only since the fixed-workflow workspace took over, so the
 * draft no longer fills that step; the page only names the flow it came from.
 */
export function useWorkflowReturn() {
  const [childContext, setChildContext] = useState<{ parentId: string; contextId: string } | null>(null);
  useEffect(() => {
    const params = new URL(window.location.href).searchParams;
    const parentId = params.get('workflow_parent'), contextId = params.get('workflow_context');
    setChildContext(parentId && contextId ? { parentId, contextId } : null);
  }, []);
  return { childContext };
}
