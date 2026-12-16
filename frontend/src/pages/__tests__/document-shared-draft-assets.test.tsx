import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { VaultRefreshProvider } from "@/contexts/vault-refresh-context";
import { CurrentUserProvider } from "@/contexts/current-user-context";
import { ResourceNavigationProvider } from "@/contexts/resource-navigation-context";
import DocumentPage from "@/pages/document";
import {
  DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
  DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
  documentEditDraftTabId,
  listDocumentEditDrafts,
  saveDocumentEditDraft,
} from "@/lib/document-draft";

// The real editor is used on purpose: the upload cleanup under test lives in
// it, and the page decides which drafts still reference an upload.
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    getDocument: vi.fn(),
    updateDocument: vi.fn(),
    discardAsset: vi.fn(),
    getAssetBlob: vi.fn(),
    getAttachmentMetadata: vi.fn(),
    getVaultInfo: vi.fn(),
    getRelations: vi.fn(),
    getDocumentHistoryWithFallback: vi.fn(),
    browseVault: vi.fn(),
  };
});

import {
  browseVault,
  discardAsset,
  getAssetBlob,
  getAttachmentMetadata,
  getDocument,
  getDocumentHistoryWithFallback,
  getRelations,
  getVaultInfo,
  updateDocument,
} from "@/lib/api";

const ASSET_ID = "6d04dc8a-0302-4a85-a314-e7485ff5a610";
const BASE_BODY = "Shared draft body";
const BASE_COMMIT = "base-commit";
const DOCUMENT = "v:notes/hello.md";
const OTHER_TAB = "other-tab";
const USER = {
  user_id: "document-writer",
  username: "writer",
  email: "writer@example.com",
  display_name: "Document Writer",
  is_admin: false,
  auth_method: "local",
  key_class: null,
};

function seedOtherTabDraft() {
  saveDocumentEditDraft({
    draftId: "other-tab-draft",
    tabId: OTHER_TAB,
    userId: USER.user_id,
    vault: "v",
    document: DOCUMENT,
    baseCommit: BASE_COMMIT,
    baseTitle: "DocTitle",
    baseBody: BASE_BODY,
    title: "DocTitle",
    body: `${BASE_BODY} with a local edit\n\n![diagram](/api/assets/${ASSET_ID})`,
    assetIds: [ASSET_ID],
    editorVersion: DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
    markdownProfile: DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
  });
}

function otherTabDraft() {
  return listDocumentEditDrafts(USER.user_id, "v", DOCUMENT).find(
    (draft) => draft.tabId === OTHER_TAB,
  );
}

function renderEditor() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/vault/v/doc/notes%2Fhello.md?view=edit"]}>
        <CurrentUserProvider user={USER}>
          <VaultRefreshProvider refetchVaults={vi.fn()} refetchTree={vi.fn()}>
            <ResourceNavigationProvider>
              <Routes>
                <Route path="/vault/:name/doc/:id" element={<DocumentPage />} />
              </Routes>
            </ResourceNavigationProvider>
          </VaultRefreshProvider>
        </CurrentUserProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function leavingIsBlocked() {
  const event = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(event);
  return event.defaultPrevented;
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(getDocument).mockResolvedValue({
    path: "notes/hello.md",
    title: "DocTitle",
    content: BASE_BODY,
    current_commit: BASE_COMMIT,
    type: null,
    status: null,
    tags: [],
    is_public: false,
    public_slug: null,
    created_by: null,
    updated_at: null,
  });
  vi.mocked(updateDocument).mockResolvedValue({
    current_commit: "saved-commit",
    commit_hash: "saved-commit",
  } as never);
  vi.mocked(discardAsset).mockResolvedValue(undefined);
  vi.mocked(getAssetBlob).mockResolvedValue(new Blob(["image"], { type: "image/png" }));
  vi.mocked(getAttachmentMetadata).mockResolvedValue({ status: "pending" } as never);
  vi.mocked(getVaultInfo).mockResolvedValue({ role: "writer" } as never);
  vi.mocked(getRelations).mockResolvedValue({ relations: [] } as never);
  vi.mocked(getDocumentHistoryWithFallback).mockResolvedValue({
    kind: "document_history",
    uri: "akb://v/coll/notes/doc/hello.md",
    source: "document",
    history: [],
  } as never);
  vi.mocked(browseVault).mockResolvedValue({ items: [] } as never);
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => "blob:editor-image"),
  });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({ ok: true, json: async () => ({ activity: [] }) }),
  );
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("DocumentPage uploads shared with another tab's draft", () => {
  it("keeps an upload the other tab's draft still references after this tab saves without it", async () => {
    const user = userEvent.setup();
    seedOtherTabDraft();
    renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await waitFor(() => expect(screen.queryByRole("img", { name: "diagram" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateDocument).toHaveBeenCalledTimes(1));
    expect(vi.mocked(updateDocument).mock.calls[0][2].content).not.toContain(ASSET_ID);
    await screen.findByRole("button", { name: "Edit" });
    // Give the editor's post-save and unmount cleanup time to issue a delete.
    // The negative assertion on discardAsset below depends on this wait.
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(discardAsset).not.toHaveBeenCalled();
    // The other tab's draft was unchanged since this tab restored it, so the
    // save settles it too and a reload does not bring it back.
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
    // After the save this tab has no unsaved work left to warn about.
    expect(leavingIsBlocked()).toBe(false);
  });

  it("leaves the other tab's draft alone when that tab wrote it again after the restore", async () => {
    const user = userEvent.setup();
    seedOtherTabDraft();
    const restoredAt = otherTabDraft()!.updatedAt;
    renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    // The other tab is still open and saves its draft again.
    await waitFor(() => expect(Date.now()).toBeGreaterThan(Date.parse(restoredAt)));
    seedOtherTabDraft();
    expect(otherTabDraft()!.updatedAt).not.toBe(restoredAt);

    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await waitFor(() => expect(screen.queryByRole("img", { name: "diagram" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateDocument).toHaveBeenCalledTimes(1));
    await screen.findByRole("button", { name: "Edit" });

    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([
      expect.objectContaining({ tabId: OTHER_TAB, assetIds: [ASSET_ID] }),
    ]);
  });

  it("stores nothing under this tab for a restore that is never edited", async () => {
    seedOtherTabDraft();
    renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });

    expect(
      listDocumentEditDrafts(USER.user_id, "v", DOCUMENT).filter(
        (draft) => draft.tabId === documentEditDraftTabId(),
      ),
    ).toEqual([]);
  });

  it("keeps the other tab's upload when this tab discards its restored copy", async () => {
    const user = userEvent.setup();
    seedOtherTabDraft();
    renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await screen.findByRole("button", { name: "Edit" });
    // The negative assertion on discardAsset below depends on this wait.
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(discardAsset).not.toHaveBeenCalled();
    // Unchanged since the restore, so the discard removes it as well.
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
  });
});
