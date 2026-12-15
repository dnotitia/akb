import { describe, expect, it } from "vitest";
import { ApiError, throwJsonApiError } from "@/lib/api";

function jsonResponse(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("throwJsonApiError", () => {
  it("keeps the top-level code when the server also sends a legacy string detail", async () => {
    // The shape the backend emits for an error raised without its own code,
    // such as a save rejected because the document's revision moved.
    const message = "current_commit moved: expected aaa, actual bbb";
    const error = await throwJsonApiError(
      jsonResponse(409, { message, error: message, code: "conflict", detail: message }),
    ).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, message, detail: { code: "conflict" } });
  });

  it("keeps a structured detail as the detail", async () => {
    const detail = { message: "duplicate title", code: "document_title_conflict", details: { title: "A" } };
    const error = await throwJsonApiError(
      jsonResponse(409, { message: detail.message, error: detail.message, code: detail.code, detail }),
    ).catch((caught: unknown) => caught);

    expect(error).toMatchObject({ status: 409, message: "duplicate title", detail });
  });

  it("leaves a string-only legacy error without a code", async () => {
    const error = await throwJsonApiError(jsonResponse(404, { detail: "Not Found" })).catch((caught: unknown) => caught);

    expect(error).toMatchObject({ status: 404, message: "Not Found", detail: "Not Found" });
  });
});
