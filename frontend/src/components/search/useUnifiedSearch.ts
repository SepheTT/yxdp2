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
import { getFileHref } from "@/lib/library-file-navigation";
export { getFileCategory, getFileHref } from "@/lib/library-file-navigation";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { useAuth } from "@/lib/auth-context";
import {
  getSearchableProductCapabilities,
  type ProductCapabilityEntry,
  type ProductRole,
} from "@/lib/product-capabilities";
import { chatSearchErrorMessage, getChatSearchHref } from "./chat-search-result";

export type SearchBucket<T> = {
  items: T[];
  loading: boolean;
  error: string | null;
};

type UseUnifiedSearchOptions = {
  enabled?: boolean;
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
  const perGroupLimit = options?.perGroupLimit ?? 5;
  const debounceMs = options?.debounceMs ?? 250;
  const [debouncedQuery, setDebouncedQuery] = useState(query);
  const [requestedQuery, setRequestedQuery] = useState("");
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
      setRequestedQuery("");
      setChatBucket(emptyBucket());
      setFileBucket(emptyBucket());
      setCapabilityBucket(emptyBucket());
      setPageBucket(emptyBucket());
      return;
    }

    const trimmed = debouncedQuery.trim();
    setRequestedQuery(trimmed);
    if (!trimmed) {
      setChatBucket(emptyBucket());
      setFileBucket(emptyBucket());
      setCapabilityBucket(emptyBucket());
      setPageBucket(emptyBucket());
      return;
    }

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

    void listChatSessions(Math.min(perGroupLimit, 100), 0, trimmed)
      .then((result) => {
        if (cancelled) {
          return;
        }
        const items = result.items;
        setChatBucket({ items, loading: false, error: null });
      })
      .catch((error) => {
        if (cancelled) {
          return;
        }
        setChatBucket({
          items: [],
          loading: false,
          error: chatSearchErrorMessage(error),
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
  }, [debouncedQuery, enabled, featureFlags, perGroupLimit, user]);

  const firstHref = useMemo(() => {
    if (pageBucket.items[0]) {
      return pageBucket.items[0].route;
    }
    if (chatBucket.items[0]) {
      return getChatSearchHref(chatBucket.items[0]);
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
    awaitingQuery: query.trim() !== requestedQuery,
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
