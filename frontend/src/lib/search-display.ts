const CHUNK_CONTEXT_PREFIX = /^\s*\[#[\s\S]*?\]\s*/;
const MARKDOWN_HEADING = /(^|\n)\s*#{1,6}\s+/g;
const MARKDOWN_LIST_MARKER = /(^|\n)\s*[*+-]\s+/g;

export function cleanSearchContext(value?: string | null): string | null {
  if (!value) return null;
  const cleaned = value
    .replace(CHUNK_CONTEXT_PREFIX, "")
    .replace(MARKDOWN_HEADING, "$1")
    .replace(MARKDOWN_LIST_MARKER, "$1")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || null;
}

export function safeSearchTags(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const normalized = value
    .filter((tag): tag is string => typeof tag === "string")
    .map((tag) => tag.trim())
    .filter(Boolean);
  return [...new Set(normalized)];
}

/**
 * Words for a degraded search response, by cause. A failed query embedding
 * still ran keyword retrieval, so its empty page is a real keyword zero-match
 * and only meaning-based matches are unknown; every other cause may have lost
 * matches of any kind.
 */
export function degradedSearchCopy(
  reason: string | null | undefined,
  hasResults: boolean,
  query: string,
): { title: string; body: string } {
  if (reason === "query_embedding_failed") {
    return hasResults
      ? { title: "Keyword matches only", body: "Meaning-based search is temporarily unavailable, so related documents may be missing." }
      : { title: "No keyword matches", body: `Keyword search found nothing for “${query}” here. Meaning-based search is temporarily unavailable, so related documents could not be checked.` };
  }
  if (reason === "sparse_encoder_degraded") {
    return { title: "Search is incomplete", body: "Keyword retrieval is temporarily unavailable, so exact-word matches may be missing." };
  }
  return hasResults
    ? { title: "Search is incomplete", body: "Some matches may be missing." }
    : { title: "Search is incomplete", body: "The retrieval service is temporarily unavailable, so matches could not be checked." };
}
