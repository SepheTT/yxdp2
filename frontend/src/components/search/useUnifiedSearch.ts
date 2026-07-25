"use client";

import { useEffect, useMemo, useState } from "react";
import {
  listChatSessions,
  listLibraryFiles,
  listCapabilityLibrary,
  getFeatureFlagsResult,
  type ChatSession,
  type LibraryFile,
  type CapabilityLibraryItem,
  type LaunchContract,
  type PreferredEntryShell,
} from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { useAuth } from "@/lib/auth-context";
import {
  getSearchableProductCapabilities,
  type ProductCapabilityEntry,
  type ProductRole,
} from "@/lib/product-capabilities";
import { isVisibleTaskSession } from "@/components/chat/chat-session-list";

export type SearchBucket<T> = {
  items: T[];
  loading: boolean;
  error: string | null;
};

type UseUnifiedSearchOptions = {
  enabled?: boolean;
  chatSessionLimit?: number;
  perGroupLimit?: number;
  debounceMs?: number;
};

export function emptyBucket<T>(): SearchBucket<T> {
  return {
    items: [],
    loading: false,
    error: null,
  };
}

export function normalizeQuery(value: string): string {
  return value.trim().toLowerCase();
}

export function getFileCategory(file: LibraryFile): "my_files" | "chat_attachments" | "ai_generated" | "system_knowledge_base" {
  if (file.source_channel === "system_kb_upload") {
    return "system_knowledge_base";
  }
  if (file.source_channel === "chat_upload") {
    return "chat_attachments";
  }
  if (file.source_channel === "chat_artifact") {
    return "ai_generated";
  }
  return "my_files";
}

export function getFileHref(file: LibraryFile): string {
  const category = getFileCategory(file);
  const params = new URLSearchParams();
  params.set("q", file.original_name);
  params.set("category", category);
  if (category === "my_files") {
    params.set("scope", file.visibility_scope);
  }
  return `/library?${params.toString()}`;
}

export function getCapabilityHref(skill: CapabilityLibraryItem): string {
  return getSkillPrimaryRunHref(
    skill.skill_id,
    skill.preferred_entry_shell as PreferredEntryShell | null,
    skill.launch_contract as LaunchContract,
  );
}

export function getSearchPageHref(query: string): string {
  const trimmed = query.trim();
  if (!trimmed) {
    return "/search";
  }
  const params = new URLSearchParams();
  params.set("q", trimmed);
  return `/search?${params.toString()}`;
}

export function useUnifiedSearch(
  query: string,
  options?: UseUnifiedSearchOptions,
) {
  const { user } = useAuth();
  const enabled = options?.enabled ?? true;
  const chatSessionLimit = options?.chatSessionLimit ?? 50;
  const perGroupLimit = options?.perGroupLimit ?? 5;
  const debounceMs = options?.debounceMs ?? 250;
  const [debouncedQuery, setDebouncedQuery] = useState(query);
  const [chatBucket, setChatBucket] = useState<SearchBucket<ChatSession>>(() => emptyBucket<ChatSession>());
  const [fileBucket, setFileBucket] = useState<SearchBucket<LibraryFile>>(() => emptyBucket<LibraryFile>());
  const [capabilityBucket, setCapabilityBucket] = useState<SearchBucket<CapabilityLibraryItem>>(() => emptyBucket<CapabilityLibraryItem>());
  const [pageBucket, setPageBucket] = useState<SearchBucket<ProductCapabilityEntry>>(() => emptyBucket<ProductCapabilityEntry>());
  const [featureFlags, setFeatureFlags] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void getFeatureFlagsResult().then((result) => {
      if (!active) return;
      setFeatureFlags(Object.fromEntries(
        Object.entries(result.flags).filter((entry): entry is [string, boolean] => typeof entry[1] === "boolean"),
      ));
    });
    return () => { active = false; };
  }, [enabled]);

  useEffect(() => {
    if (!enabled) {
      return;
    }
    const timer = window.setTimeout(() => {
      setDebouncedQuery(query);
    }, debounceMs);
    return () => window.clearTimeout(timer);
  }, [debounceMs, enabled, query]);

  useEffect(() => {
    if (!enabled) {
      setChatBucket(emptyBucket());
      setFileBucket(emptyBucket());
      setCapabilityBucket(emptyBucket());
      setPageBucket(emptyBucket());
      return;
    }

    const trimmed = debouncedQuery.trim();
    if (!trimmed) {
      setChatBucket(emptyBucket());
      setFileBucket(emptyBucket());
      setCapabilityBucket(emptyBucket());
      setPageBucket(emptyBucket());
      return;
    }

    const normalized = normalizeQuery(trimmed);
    let cancelled = false;

    setChatBucket({ items: [], loading: true, error: null });
    setFileBucket({ items: [], loading: true, error: null });
    setCapabilityBucket({ items: [], loading: true, error: null });
    setPageBucket({
      items: user ? getSearchableProductCapabilities(trimmed, {
        role: user.role as ProductRole,
        accessProfile: user.access_profile,
        isDepartmentHead: user.is_department_head,
        isClinicalReviewer: user.is_clinical_reviewer,
        featureFlags,
      }, perGroupLimit) : [],
      loading: false,
      error: null,
    });

    void listChatSessions(chatSessionLimit, 0)
      .then((result) => {
        if (cancelled) {
          return;
        }
        const items = result.items
          .filter(isVisibleTaskSession)
          .filter((session) => normalizeQuery(session.title).includes(normalized))
          .slice(0, perGroupLimit);
        setChatBucket({ items, loading: false, error: null });
      })
      .catch((error) => {
        if (cancelled) {
          return;
        }
        setChatBucket({
          items: [],
          loading: false,
          error: error instanceof Error ? error.message : "加载任务结果失败",
        });
      });

    void listLibraryFiles({
      q: trimmed,
      storage_status: "usable",
      page: 1,
      page_size: perGroupLimit,
    })
      .then((result) => {
        if (cancelled) {
          return;
        }
        setFileBucket({ items: result.items, loading: false, error: null });
      })
      .catch((error) => {
        if (cancelled) {
          return;
        }
        setFileBucket({
          items: [],
          loading: false,
          error: error instanceof Error ? error.message : "加载文件结果失败",
        });
      });

    void listCapabilityLibrary({ q: trimmed, page: 1, page_size: perGroupLimit })
      .then((result) => {
        if (cancelled) {
          return;
        }
        setCapabilityBucket({ items: result.items, loading: false, error: null });
      })
      .catch((error) => {
        if (cancelled) {
          return;
        }
        setCapabilityBucket({
          items: [],
          loading: false,
          error: error instanceof Error ? error.message : "加载能力结果失败",
        });
      });

    return () => {
      cancelled = true;
    };
  }, [chatSessionLimit, debouncedQuery, enabled, featureFlags, perGroupLimit, user]);

  const firstHref = useMemo(() => {
    if (pageBucket.items[0]) {
      return pageBucket.items[0].route;
    }
    if (chatBucket.items[0]) {
      return `/chat/${chatBucket.items[0].session_id}`;
    }
    if (fileBucket.items[0]) {
      return getFileHref(fileBucket.items[0]);
    }
    if (capabilityBucket.items[0]) {
      return getCapabilityHref(capabilityBucket.items[0]);
    }
    return null;
  }, [capabilityBucket.items, chatBucket.items, fileBucket.items, pageBucket.items]);

  const totalResults = pageBucket.items.length + chatBucket.items.length + fileBucket.items.length + capabilityBucket.items.length;
  const hasLoading = chatBucket.loading || fileBucket.loading || capabilityBucket.loading;
  const hasError = Boolean(chatBucket.error || fileBucket.error || capabilityBucket.error);

  return {
    debouncedQuery,
    chatBucket,
    fileBucket,
    capabilityBucket,
    pageBucket,
    featureFlags,
    firstHref,
    totalResults,
    hasLoading,
    hasError,
  };
}
