import { parseMarkdown, type MarkdownNode } from "@akb/markdown-editor";
import { ApiError } from "@/lib/api";
import { assetIdFromUrl } from "@/lib/image-assets";

/** The uploads a rejected document write referenced but the server no longer has. */
export function unavailableImageIdsFromError(error: unknown): string[] | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const detail = error.detail as {
    code?: unknown;
    details?: { asset_ids?: unknown };
  } | null;
  const ids = detail?.details?.asset_ids;
  if (
    detail?.code !== "unavailable_image_reference" ||
    !Array.isArray(ids) ||
    ids.length === 0 ||
    !ids.every((id): id is string => typeof id === "string")
  ) {
    return null;
  }
  return ids;
}

/**
 * Tell the author which images to fix. An image is named by its position among
 * all images in the document, the one thing visible in both the rich and the
 * source editor, plus its alt text when it has one.
 */
export function unavailableImageMessage(
  markdown: string,
  assetIds: readonly string[],
): string {
  const unavailable = new Set(assetIds.map((id) => id.toLowerCase()));
  const located = new Set<string>();
  const names: string[] = [];
  let position = 0;

  const visit = (node: MarkdownNode) => {
    if (node.type === "image") {
      position += 1;
      const target = typeof node.attrs?.target === "string" ? node.attrs.target : "";
      const id = assetIdFromUrl(target);
      if (id && unavailable.has(id)) {
        located.add(id);
        const alt = typeof node.attrs?.alt === "string" ? node.attrs.alt.trim() : "";
        names.push(alt ? `image ${position} ("${alt}")` : `image ${position}`);
      }
    }
    for (const child of node.content ?? []) visit(child);
  };
  for (const node of parseMarkdown(markdown).content ?? []) visit(node);

  // An id the text does not show as an image (written as raw HTML, say) is
  // still counted so the total matches what the server refused.
  const unlocated = unavailable.size - located.size;
  const count = names.length + unlocated;
  if (names.length > 0 && unlocated > 0) names.push(`${unlocated} other`);
  const one = count === 1;
  return (
    `${count} ${one ? "image" : "images"} in this draft ${one ? "is" : "are"} no longer available on the server` +
    `${names.length > 0 ? `: ${names.join(", ")}` : ""}. ` +
    `Remove or replace ${one ? "it" : "them"}, then save again.`
  );
}
