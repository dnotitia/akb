import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { VaultRefreshProvider } from "@/contexts/vault-refresh-context";
import { CurrentUserProvider } from "@/contexts/current-user-context";
import { ResourceNavigationProvider } from "@/contexts/resource-navigation-context";
import DocumentPage from "@/pages/document";
import {
  DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
  DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
  documentEditDraftStorageKey,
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
    uploadAsset: vi.fn(),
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
  getAssetBlob,
  getAttachmentMetadata,
  getDocument,
  getDocumentHistoryWithFallback,
  getRelations,
  getVaultInfo,
  updateDocument,
  uploadAsset,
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

function seedDraft(tabId: string, editedBody = `${BASE_BODY} with a local edit`) {
  saveDocumentEditDraft({
    draftId: `${tabId}-draft`,
    tabId,
    userId: USER.user_id,
    vault: "v",
    document: DOCUMENT,
    baseCommit: BASE_COMMIT,
    baseTitle: "DocTitle",
    baseBody: BASE_BODY,
    title: "DocTitle",
    body: `${editedBody}\n\n![diagram](/api/assets/${ASSET_ID})`,
    assetIds: [ASSET_ID],
    editorVersion: DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
    markdownProfile: DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
  });
}

function seedOtherTabDraft() {
  seedDraft(OTHER_TAB);
}

function otherTabDraft() {
  return listDocumentEditDrafts(USER.user_id, "v", DOCUMENT).find(
    (draft) => draft.tabId === OTHER_TAB,
  );
}

let navigateTo: (to: string) => void = () => {};
function NavigationProbe() {
  const navigate = useNavigate();
  navigateTo = navigate;
  return null;
}

function renderEditor(url = "/vault/v/doc/notes%2Fhello.md?view=edit") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[url]}>
        <CurrentUserProvider user={USER}>
          <VaultRefreshProvider refetchVaults={vi.fn()} refetchTree={vi.fn()}>
            <ResourceNavigationProvider>
              <NavigationProbe />
              <Routes>
                <Route path="/vault/:name/doc/:id" element={<DocumentPage />} />
                <Route path="*" element={<p>Elsewhere</p>} />
              </Routes>
            </ResourceNavigationProvider>
          </VaultRefreshProvider>
        </CurrentUserProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...result, queryClient };
}

// Uploads one image through the real editor's file picker.
async function uploadImage(container: HTMLElement) {
  await screen.findByRole("textbox", { name: "Document body (markdown)" });
  fireEvent.change(container.querySelector('input[type="file"]')!, {
    target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
  });
  await screen.findByRole("img", { name: "diagram" });
}

// Drafts are written and removed from effects and unmount cleanups, so the
// assertions that nothing changed depend on this wait.
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 50));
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
  vi.mocked(uploadAsset).mockResolvedValue({
    id: ASSET_ID,
    url: `/api/assets/${ASSET_ID}`,
    name: "diagram.png",
    mime_type: "image/png",
    size_bytes: 5,
  } as never);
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
  it("settles the other tab's unchanged draft when this tab saves its restored copy without the image", async () => {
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
    await settle();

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

  it("removes the other tab's unchanged draft when this tab discards its restored copy", async () => {
    const user = userEvent.setup();
    seedOtherTabDraft();
    renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await screen.findByRole("button", { name: "Edit" });
    await settle();

    // Unchanged since the restore, so the discard removes it as well.
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
  });
});

describe("DocumentPage with an upload no longer in the body", () => {
  it("keeps another tab's draft when the document is moved while this tab shows no changes", async () => {
    seedDraft(OTHER_TAB, BASE_BODY);
    const { queryClient } = renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await screen.findByText("No changes");
    await settle();

    // The document is moved elsewhere, so the page now shows another path.
    vi.mocked(getDocument).mockResolvedValue({
      path: "notes/moved.md",
      title: "DocTitle",
      content: BASE_BODY,
      current_commit: "moved-commit",
      type: null,
      status: null,
      tags: [],
      is_public: false,
      public_slug: null,
      created_by: null,
      updated_at: null,
    });
    await act(() => queryClient.refetchQueries({ queryKey: ["document"] }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Document title" })).toHaveValue("DocTitle"),
    );
    await settle();

    expect(otherTabDraft()).toEqual(expect.objectContaining({ assetIds: [ASSET_ID] }));
  });

  it("builds no draft for the moved document from the previous document's unsaved body", async () => {
    const user = userEvent.setup();
    const { queryClient } = renderEditor();
    await user.type(await screen.findByRole("textbox", { name: "Document body (markdown)" }), " dirty");
    await screen.findByText("Draft saved locally");
    const movedKeyPrefix = `${documentEditDraftStorageKey(USER.user_id, "v", "v:notes/moved.md", "", "").slice(0, -2)}:`;
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const removeItem = vi.spyOn(Storage.prototype, "removeItem");
    // Every text the page shows, including one replaced in the next commit.
    const shownTexts: string[] = [];
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if (record.oldValue) shownTexts.push(record.oldValue);
        for (const node of record.addedNodes) shownTexts.push(node.textContent ?? "");
      }
    });
    observer.observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      characterDataOldValue: true,
    });

    vi.mocked(getDocument).mockResolvedValue({
      path: "notes/moved.md",
      title: "DocTitle",
      content: BASE_BODY,
      current_commit: "moved-commit",
      type: null,
      status: null,
      tags: [],
      is_public: false,
      public_slug: null,
      created_by: null,
      updated_at: null,
    });
    await act(() => queryClient.refetchQueries({ queryKey: ["document"] }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Document title" })).toHaveValue("DocTitle"),
    );
    await settle();

    // In the commit that changes the identity the page state still holds the
    // previous document's edited body; a draft built from it would belong to
    // the moved document, and its own clean state would then remove it.
    const touchesMoved = ([key]: unknown[]) => String(key).startsWith(movedKeyPrefix);
    const written = setItem.mock.calls.filter(touchesMoved);
    const removed = removeItem.mock.calls.filter(touchesMoved);
    setItem.mockRestore();
    removeItem.mockRestore();
    observer.disconnect();
    expect(written).toEqual([]);
    expect(removed).toEqual([]);
    // Nor is a local save of it started, even one a later commit cancels.
    expect(shownTexts.filter((text) => text.includes("Saving draft locally"))).toEqual([]);
  });

  it("leaves without asking and stores no draft when only a removed upload is left", async () => {
    const { container } = renderEditor();
    await uploadImage(container);
    await screen.findByText("Draft saved locally");
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await screen.findByText("No changes");

    // An upload in no body is nothing to lose, so leaving does not ask.
    await act(async () => navigateTo("/vault/v"));
    await screen.findByText("Elsewhere");
    expect(screen.queryByRole("button", { name: "Leave document" })).not.toBeInTheDocument();
    await settle();

    // A stored draft equal to the saved text would be restored on the next
    // visit for nothing.
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
  });

  it("cancels without asking and stores no draft when only a removed upload is left", async () => {
    const user = userEvent.setup();
    const { container } = renderEditor();
    await uploadImage(container);
    await screen.findByText("Draft saved locally");
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await screen.findByText("No changes");

    // Neither the page nor the browser warns about losing changes there are none of.
    const beforeUnload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnload);
    expect(beforeUnload.defaultPrevented).toBe(false);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Discard unsaved changes?")).not.toBeInTheDocument();
    await screen.findByRole("button", { name: "Edit" });
    await settle();

    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
  });

  it("removes this tab's stored draft that has no changes instead of restoring it", async () => {
    // Older versions stored one when an edit was left with only an upload.
    seedDraft(documentEditDraftTabId(), BASE_BODY);
    const stored = listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)[0];
    saveDocumentEditDraft({ ...stored, body: BASE_BODY });
    renderEditor();
    await screen.findByText("No changes");
    await settle();

    expect(screen.queryByText("Local draft restored")).not.toBeInTheDocument();
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
  });
});
