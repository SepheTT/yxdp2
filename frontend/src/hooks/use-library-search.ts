"use client";

import { useCallback, useEffect, useRef, useState, type DependencyList } from "react";

/** Keep typing immediate; only search settled text outside an IME composition. */
export function useLibrarySearch(initialValue = "") {
  const [searchText, setSearchText] = useState(initialValue);
  const [query, setQuery] = useState(initialValue.trim());
  const [composing, setComposing] = useState(false);
  const pending = composing || searchText.trim() !== query;
  useEffect(() => {
    if (composing) return;
    const timer = window.setTimeout(() => setQuery(searchText.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [searchText, composing]);
  return { searchText, setSearchText, query, pending, inputProps: {
    value: searchText,
    onChange: (event: React.ChangeEvent<HTMLInputElement>) => setSearchText(event.currentTarget.value),
    onCompositionStart: () => setComposing(true),
    onCompositionEnd: (event: React.CompositionEvent<HTMLInputElement>) => {
      setSearchText(event.currentTarget.value);
      setComposing(false);
    },
  } };
}

/** One sequence for foreground loads, pagination and polling; invalidate on scope changes. */
export function useLatestLibraryRequest(dependencies: DependencyList) {
  const sequence = useRef(0);
  useEffect(() => () => { sequence.current += 1; }, dependencies); // eslint-disable-line react-hooks/exhaustive-deps
  return useCallback(() => {
    const request = ++sequence.current;
    return () => request === sequence.current;
  }, []);
}
