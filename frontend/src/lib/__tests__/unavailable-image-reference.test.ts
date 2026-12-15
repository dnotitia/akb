import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api";
import {
  unavailableImageIdsFromError,
  unavailableImageMessage,
} from "@/lib/unavailable-image-reference";

const A = "123e4567-e89b-42d3-a456-426614174000";
const B = "223e4567-e89b-42d3-a456-426614174000";
const MESSAGE = "Document contains an unavailable image reference; upload the image to this vault first";

function rejection(status: number, detail: unknown) {
  return new ApiError(MESSAGE, status, detail);
}

describe("unavailableImageIdsFromError", () => {
  it("returns the ids the server could not find", () => {
    expect(
      unavailableImageIdsFromError(
        rejection(422, { message: MESSAGE, code: "unavailable_image_reference", details: { asset_ids: [A, B] } }),
      ),
    ).toEqual([A, B]);
  });

  it("ignores another status, another code and other errors", () => {
    const detail = { code: "unavailable_image_reference", details: { asset_ids: [A] } };
    expect(unavailableImageIdsFromError(rejection(409, detail))).toBeNull();
    expect(unavailableImageIdsFromError(rejection(422, { ...detail, code: "validation_error" }))).toBeNull();
    expect(unavailableImageIdsFromError(new Error(MESSAGE))).toBeNull();
  });

  it("ignores a response whose details are missing or malformed", () => {
    const code = "unavailable_image_reference";
    expect(unavailableImageIdsFromError(rejection(422, null))).toBeNull();
    expect(unavailableImageIdsFromError(rejection(422, MESSAGE))).toBeNull();
    expect(unavailableImageIdsFromError(rejection(422, { code }))).toBeNull();
    expect(unavailableImageIdsFromError(rejection(422, { code, details: { asset_ids: [] } }))).toBeNull();
    expect(unavailableImageIdsFromError(rejection(422, { code, details: { asset_ids: [A, 7] } }))).toBeNull();
    expect(unavailableImageIdsFromError(rejection(422, { code, details: { asset_ids: A } }))).toBeNull();
  });
});

describe("unavailableImageMessage", () => {
  it("names one image by its position and alt text", () => {
    const markdown = `![logo](https://example.test/logo.png)\n\nText ![diagram](/api/assets/${A}) more.`;
    expect(unavailableImageMessage(markdown, [A])).toBe(
      '1 image in this draft is no longer available on the server: image 2 ("diagram"). Remove or replace it, then save again.',
    );
  });

  it("lists several images in document order, with or without alt text", () => {
    const markdown = [
      `![diagram](/api/assets/${A})`,
      "![kept](/api/assets/323e4567-e89b-42d3-a456-426614174000)",
      `![](/api/assets/${B})`,
    ].join("\n\n");
    expect(unavailableImageMessage(markdown, [B, A])).toBe(
      '2 images in this draft are no longer available on the server: image 1 ("diagram"), image 3. Remove or replace them, then save again.',
    );
  });

  it("names every place the same image is used", () => {
    const markdown = `![first](/api/assets/${A})\n\n![second](/api/assets/${A})`;
    expect(unavailableImageMessage(markdown, [A])).toBe(
      '2 images in this draft are no longer available on the server: image 1 ("first"), image 2 ("second"). Remove or replace them, then save again.',
    );
  });

  it("matches an id whatever its letter case", () => {
    const upper = "ABCDEF01-E89B-42D3-A456-426614174000";
    expect(unavailableImageMessage(`![shot](/api/assets/${upper})`, [upper.toLowerCase()])).toContain(
      'image 1 ("shot")',
    );
  });

  it("still counts an image it cannot find in the text", () => {
    expect(unavailableImageMessage("No images here.", [A])).toBe(
      "1 image in this draft is no longer available on the server. Remove or replace it, then save again.",
    );
    expect(unavailableImageMessage(`![diagram](/api/assets/${A})`, [A, B])).toBe(
      '2 images in this draft are no longer available on the server: image 1 ("diagram"), 1 other. Remove or replace them, then save again.',
    );
  });

  it("does not count an image target shown inside a code block", () => {
    const markdown = `\`\`\`\n![sample](/api/assets/${B})\n\`\`\`\n\n![diagram](/api/assets/${A})`;
    expect(unavailableImageMessage(markdown, [A])).toContain('image 1 ("diagram")');
  });
});
