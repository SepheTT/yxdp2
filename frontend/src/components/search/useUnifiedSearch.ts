"use client";

import { useEffect, useMemo, useState } from "react";
import {
  listChatSessions,
  listLibraryFiles,
  listSkills,
  type ChatSession,
  type LibraryFile,
  type SkillItem,
} from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";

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

export function getSkillHref(skill: SkillItem): string {
  return getSkillPrimaryRunHref(
    skill.skill_id,
    skill.preferred_entry_shell ?? null,
    skill.launch_contract ?? skill.default_launch_contract,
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
  const enabled = options?.enabled ?? true;
  const chatSessionLimit = options?.chatSessionLimit ?? 50;
  const perGroupLimit = options?.perGroupLimit ?? 5;
  const debounceMs = options?.debounceMs ?? 250;
  const [debouncedQuery, setDebouncedQuery] = useState(query);
  const [chatBucket, setChatBucket] = useState<SearchBucket<ChatSession>>(() => emptyBucket<ChatSession>());
  const [fileBucket, setFileBucket] = useState<SearchBucket<LibraryFile>>(() => emptyBucket<LibraryFile>());
  const [skillBucket, setSkillBucket] = useState<SearchBucket<SkillItem>>(() => emptyBucket<SkillItem>());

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
      setSkillBucket(emptyBucket());
      return;
    }

    const trimmed = debouncedQuery.trim();
    if (!trimmed) {
      setChatBucket(emptyBucket());
      setFileBucket(emptyBucket());
      setSkillBucket(emptyBucket());
      return;
    }

    const normalized = normalizeQuery(trimmed);
    let cancelled = false;

    setChatBucket({ items: [], loading: true, error: null });
    setFileBucket({ items: [], loading: true, error: null });
    setSkillBucket({ items: [], loading: true, error: null });

    void listChatSessions(chatSessionLimit, 0)
      .then((result) => {
        if (cancelled) {
          return;
        }
        const items = result.items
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
          error: error instanceof Error ? error.message : "加载对话结果失败",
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

    void listSkills({ keyword: trimmed })
      .then((items) => {
        if (cancelled) {
          return;
        }
        setSkillBucket({ items: items.slice(0, perGroupLimit), loading: false, error: null });
      })
      .catch((error) => {
        if (cancelled) {
          return;
        }
        setSkillBucket({
          items: [],
          loading: false,
          error: error instanceof Error ? error.message : "加载技能结果失败",
        });
      });

    return () => {
      cancelled = true;
    };
  }, [chatSessionLimit, debouncedQuery, enabled, perGroupLimit]);

  const firstHref = useMemo(() => {
    if (chatBucket.items[0]) {
      return `/chat/${chatBucket.items[0].session_id}`;
    }
    if (fileBucket.items[0]) {
      return getFileHref(fileBucket.items[0]);
    }
    if (skillBucket.items[0]) {
      return getSkillHref(skillBucket.items[0]);
    }
    return null;
  }, [chatBucket.items, fileBucket.items, skillBucket.items]);

  const totalResults = chatBucket.items.length + fileBucket.items.length + skillBucket.items.length;
  const hasLoading = chatBucket.loading || fileBucket.loading || skillBucket.loading;
  const hasError = Boolean(chatBucket.error || fileBucket.error || skillBucket.error);

  return {
    debouncedQuery,
    chatBucket,
    fileBucket,
    skillBucket,
    firstHref,
    totalResults,
    hasLoading,
    hasError,
  };
}
