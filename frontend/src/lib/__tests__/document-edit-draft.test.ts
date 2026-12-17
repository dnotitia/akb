import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  clearDocumentEditDraft,
  clearUnchangedDocumentEditDrafts,
  documentEditDraftStorageKey,
  loadDocumentEditDraft,
  documentDraftStorageKey,
  saveDocumentDraft,
  saveDocumentEditDraft,
  type DocumentEditDraftInput,
} from "@/lib/document-draft";

const USER = "user-1";
const VAULT = "team";
const DOCUMENT = "akb://team/coll/notes/doc/hello.md";
const ATTACHMENT_TARGET = "/api/assets/123e4567-e89b-42d3-a456-426614174000";

// Draft recovery is time-relative: saveDocumentEditDraft clamps a draft's
// expiry down to the earliest attachment expiry, and loadDocumentEditDraft
// compares that against `now`. So pin "now" to a fixed instant and build every
// date as an offset from it, the way time-ago.test.ts does.
//
// Naming instants on the calendar instead is what made this file fail on every
// branch from 2026-09-10: the fixture's attachment expiry became a past
// instant, the draft was then correctly classified `expired`, and every
// `restored` assertion here broke at once. A fixture that says "an hour from
// now" cannot rot; one that says "2026-09-10T01:00Z" always eventually does.
const NOW = Date.UTC(2026, 8, 11, 12, 0, 0); // 2026-09-11T12:00:00Z
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const at = (offsetMs: number) => new Date(NOW + offsetMs).toISOString();

const baseDetails = {
  summary: "Original summary",
  type: "future-type",
  domain: "engineering",
  tags: ["original"],
  status: "future-status",
};
const details = {
  ...baseDetails,
  summary: "Local summary",
  tags: ["original", "local"],
};

function draft(overrides: Partial<DocumentEditDraftInput> = {}): DocumentEditDraftInput {
  return {
    draftId: "draft-1",
    tabId: "tab-1",
    userId: USER,
    vault: VAULT,
    document: DOCUMENT,
    baseCommit: "base-commit",
    baseTitle: "Original title",
    baseBody: "Original body",
    title: "Local title",
    body: "Local body",
    assetIds: ["asset-1"],
    assetExpiresAt: { "asset-1": at(HOUR) },
    editorVersion: "0.2.0",
    markdownProfile: "preserve",
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("existing-document draft storage", () => {
  it("round-trips both detail snapshots, including unknown server type and status values", () => {
    expect(saveDocumentEditDraft(draft({ baseDetails, details }))).toBe(true);

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "restored",
      draft: { baseDetails, details, baseBody: "Original body", body: "Local body" },
    });
  });

  it("restores legacy body/title drafts without inventing metadata snapshots", () => {
    expect(saveDocumentEditDraft(draft())).toBe(true);

    const result = loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1");
    expect(result.status).toBe("restored");
    if (result.status !== "restored") throw new Error("Expected a restored legacy draft");
    expect(result.draft).not.toHaveProperty("baseDetails");
    expect(result.draft).not.toHaveProperty("details");
    expect(result.draft.body).toBe("Local body");
  });

  it("round-trips the drafts a restored copy supersedes", () => {
    const supersedes = [{ tabId: "tab-2", draftId: "draft-2", updatedAt: at(-MINUTE) }];
    expect(saveDocumentEditDraft(draft({ supersedes }))).toBe(true);

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "restored",
      draft: { supersedes },
    });
  });

  it("restores a draft that supersedes nothing", () => {
    expect(saveDocumentEditDraft(draft())).toBe(true);

    const result = loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1");
    expect(result.status).toBe("restored");
    if (result.status !== "restored") throw new Error("Expected a restored draft");
    expect(result.draft).not.toHaveProperty("supersedes");
  });

  it.each([
    { supersedes: "tab-2" },
    { supersedes: [null] },
    { supersedes: [{ tabId: "tab-2", draftId: "draft-2" }] },
  ])("keeps a draft with a malformed supersedes list copyable: %j", (malformed) => {
    const key = documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1");
    window.localStorage.setItem(key, JSON.stringify({
      ...draft(),
      ...malformed,
      version: 2,
      kind: "document-edit",
      updatedAt: at(0),
      expiresAt: at(HOUR),
    }));

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "incompatible",
      draft: { copyTitle: "Local title", copyBody: "Local body" },
    });
  });

  it.each([
    { details },
    { baseDetails },
    { baseDetails: null, details },
    { baseDetails, details: null },
    { baseDetails, details: { ...details, tags: "local" } },
    { baseDetails: { ...baseDetails, tags: [1] }, details },
    { baseDetails, details: { ...details, status: 123 } },
    { baseDetails, details: { summary: "Incomplete" } },
  ])("keeps malformed or unpaired details copyable: %j", (metadata) => {
    const key = documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1");
    const stored = {
      ...draft(),
      ...metadata,
      version: 2,
      kind: "document-edit",
      updatedAt: at(0),
      expiresAt: at(HOUR),
    };
    const raw = JSON.stringify(stored);
    window.localStorage.setItem(key, raw);

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "incompatible",
      draft: { copyTitle: "Local title", copyBody: "Local body", raw: stored },
    });
    expect(window.localStorage.getItem(key)).toBe(raw);
  });

  it("keeps detail drafts isolated by account and tab and retains attachment expiry", () => {
    saveDocumentEditDraft(draft({ baseDetails, details }));
    saveDocumentEditDraft(draft({
      draftId: "draft-2", tabId: "tab-2", baseDetails,
      details: { ...details, summary: "Other tab summary" },
    }));

    expect(loadDocumentEditDraft("other-user", VAULT, DOCUMENT, "tab-1")).toEqual({ status: "none" });
    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "restored", draft: { details: { summary: "Local summary" }, expiresAt: at(HOUR) },
    });
    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-2", new Date(NOW + HOUR))).toMatchObject({
      status: "expired", draft: { details: { summary: "Other tab summary" }, assetIds: ["asset-1"] },
    });
  });

  it("isolates drafts by user, vault, document, and tab without overwriting another tab", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-09-09T00:00:00.000Z"));
    try {
      expect(saveDocumentEditDraft(draft())).toBe(true);
      expect(
        saveDocumentEditDraft(
          draft({ draftId: "draft-2", tabId: "tab-2", title: "Other tab" }),
        ),
      ).toBe(true);

      expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
        status: "restored",
        draft: { draftId: "draft-1", title: "Local title" },
      });
      expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-2")).toMatchObject({
        status: "restored",
        draft: { draftId: "draft-2", title: "Other tab" },
      });
      expect(window.localStorage.length).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not mix a document draft across user, vault, or document identity", () => {
    expect(saveDocumentEditDraft(draft())).toBe(true);

    expect(loadDocumentEditDraft("other-user", VAULT, DOCUMENT, "tab-1").status).toBe("none");
    expect(loadDocumentEditDraft(USER, "other-vault", DOCUMENT, "tab-1").status).toBe("none");
    expect(loadDocumentEditDraft(USER, VAULT, "akb://team/doc/other.md", "tab-1").status).toBe("none");
  });

  it("returns an expired draft for recovery without deleting its original text", () => {
    const stored = {
      ...draft(),
      version: 2,
      kind: "document-edit",
      updatedAt: at(-DAY),
      expiresAt: at(-DAY + HOUR),
    };
    window.localStorage.setItem(
      documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1"),
      JSON.stringify(stored),
    );

    const result = loadDocumentEditDraft(
      USER,
      VAULT,
      DOCUMENT,
      "tab-1",
      new Date(NOW),
    );
    expect(result).toMatchObject({ status: "expired", draft: { body: "Local body" } });
    expect(window.localStorage.getItem(documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1"))).toContain("Local body");
  });

  it("bounds draft recovery by the earliest server-provided attachment expiry", () => {
    expect(saveDocumentEditDraft(draft({
      assetExpiresAt: { "asset-1": at(30 * MINUTE) },
    }))).toBe(true);
    const stored = JSON.parse(
      window.localStorage.getItem(
        documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1"),
      ) ?? "{}",
    ) as { expiresAt?: string };
    expect(stored.expiresAt).toBe(at(30 * MINUTE));
  });

  it("preserves incompatible records for copying instead of migrating or discarding them", () => {
    const key = documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "old-draft");
    window.localStorage.setItem(
      key,
      JSON.stringify({ version: 99, title: "Old title", body: "Old body" }),
    );

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "incompatible",
      draft: { copyTitle: "Old title", copyBody: "Old body" },
    });
    expect(window.localStorage.getItem(key)).toContain("Old body");
  });

  it("reports local-storage write failure instead of claiming persistence", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementationOnce(() => {
      throw new Error("quota exceeded");
    });

    expect(saveDocumentEditDraft(draft())).toBe(false);
    expect(window.localStorage.length).toBe(0);
  });

  it("skips a stored draft with no changes and restores the next one, removing nothing", () => {
    // Older versions stored one when an edit was left with only an upload.
    saveDocumentEditDraft(draft({ title: "Original title", body: "Original body" }));
    vi.setSystemTime(NOW + MINUTE);
    saveDocumentEditDraft(draft({ draftId: "draft-2", tabId: "tab-2" }));

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "restored",
      draft: { draftId: "draft-2", body: "Local body" },
    });
    // Loading only reads: the sidebar loads drafts while it renders.
    expect(window.localStorage.getItem(documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1"))).not.toBeNull();
  });

  it("removes only the stored drafts with no changes", () => {
    // Whitespace around the title is no change, as on the edit page.
    saveDocumentEditDraft(draft({ title: " Original title ", body: "Original body" }));
    saveDocumentEditDraft(draft({ draftId: "draft-2", tabId: "tab-2" }));

    clearUnchangedDocumentEditDrafts(USER, VAULT, DOCUMENT);

    expect(window.localStorage.getItem(documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1"))).toBeNull();
    expect(window.localStorage.getItem(documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-2", "draft-2"))).not.toBeNull();
  });

  it("does not offer an expired draft that has no changes", () => {
    const stored = {
      ...draft({ title: " Original title ", body: "Original body" }),
      version: 2,
      kind: "document-edit",
      updatedAt: at(-DAY),
      expiresAt: at(-DAY + HOUR),
    };
    const key = documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1");
    window.localStorage.setItem(key, JSON.stringify(stored));

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1").status).toBe("none");
  });

  it("restores a draft that changes only the document details", () => {
    saveDocumentEditDraft(draft({ title: "Original title", body: "Original body", baseDetails, details }));

    expect(loadDocumentEditDraft(USER, VAULT, DOCUMENT, "tab-1")).toMatchObject({
      status: "restored",
      draft: { details },
    });
  });

  it("clears only the selected draft record", () => {
    const first = draft();
    const second = draft({ draftId: "draft-2", tabId: "tab-2" });
    saveDocumentEditDraft(first);
    saveDocumentEditDraft(second);

    clearDocumentEditDraft(first);

    expect(window.localStorage.getItem(documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-1", "draft-1"))).toBeNull();
    expect(window.localStorage.getItem(documentEditDraftStorageKey(USER, VAULT, DOCUMENT, "tab-2", "draft-2"))).not.toBeNull();
  });

  it("keeps a new-document draft expiry at the server attachment boundary", () => {
    expect(saveDocumentDraft({
      userId: USER,
      vault: VAULT,
      title: "New",
      collection: "notes",
      type: "note",
      domain: "",
      summary: "",
      tags: [],
      body: `![image](${ATTACHMENT_TARGET})`,
      assetIds: ["asset-1"],
      assetExpiresAt: { "asset-1": at(15 * MINUTE) },
    })).toBe(true);
    const stored = JSON.parse(
      window.localStorage.getItem(documentDraftStorageKey(USER, VAULT)) ?? "{}",
    ) as { expiresAt?: string };
    expect(stored.expiresAt).toBe(at(15 * MINUTE));
  });
});
