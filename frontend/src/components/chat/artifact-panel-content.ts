export function shouldKeepOptimisticArtifactContent({
  fetchedContent,
  optimisticContent,
}: {
  fetchedContent: string;
  optimisticContent: string;
}): boolean {
  return fetchedContent === "" && optimisticContent.length > 0;
}

export function isSilentEmptyFetch(fetchedContent: string, optimisticContent: string): boolean {
  return fetchedContent === "" && optimisticContent.length === 0;
}
