import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { VaultRefreshProvider } from "@/contexts/vault-refresh-context";
import { CurrentUserProvider } from "@/contexts/current-user-context";
import { ResourceNavigationProvider } from "@/contexts/resource-navigation-context";
import DocumentPage from "@/pages/document";
import { DocumentCreateDialog } from "@/components/document-create-dialog";
import {
  DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
  DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
  documentEditDraftStorageKey,
  documentEditDraftTabId,
  listDocumentEditDrafts,
  saveDocumentDraft,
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
    putDocument: vi.fn(),
    discardAsset: vi.fn(),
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
  discardAsset,
  getAssetBlob,
  getAttachmentMetadata,
  getDocument,
  getDocumentHistoryWithFallback,
  getRelations,
  getVaultInfo,
  putDocument,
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

// A delete is sent from an effect or an unmount cleanup, so the negative
// assertions on discardAsset depend on this wait.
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
  vi.mocked(discardAsset).mockResolvedValue(undefined);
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
    await settle();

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
    await settle();

    expect(discardAsset).not.toHaveBeenCalled();
    // Unchanged since the restore, so the discard removes it as well.
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
  });
});

describe("DocumentPage deletes only the uploads made during this visit", () => {
  it("keeps another tab's upload when this tab, showing no changes, moves to another document", async () => {
    const user = userEvent.setup();
    const second = "v:notes/second.md";
    vi.mocked(getDocument).mockImplementation(async (_vault: string, id: string) => {
      const isSecond = id.includes("second");
      return {
        path: isSecond ? "notes/second.md" : "notes/hello.md",
        title: isSecond ? "Second" : "DocTitle",
        content: isSecond ? "Second body" : BASE_BODY,
        current_commit: isSecond ? "second-commit" : BASE_COMMIT,
        type: null,
        status: null,
        tags: [],
        is_public: false,
        public_slug: null,
        created_by: null,
        updated_at: null,
      };
    });
    saveDocumentEditDraft({
      draftId: "second-draft",
      tabId: OTHER_TAB,
      userId: USER.user_id,
      vault: "v",
      document: second,
      baseCommit: "second-commit",
      baseTitle: "Second",
      baseBody: "Second body",
      title: "Second",
      body: `Second body\n\n![diagram](/api/assets/${ASSET_ID})`,
      assetIds: [ASSET_ID],
      editorVersion: DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
      markdownProfile: DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
    });
    const { queryClient } = renderEditor("/vault/v/doc/notes%2Fsecond.md?view=edit");

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    // With no changes left, leaving stores no draft, so the editor's unmount
    // does not keep its uploads; only the identity change protects this one.
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await screen.findByText("No changes");

    // With the other document already cached, the page renders it at once and
    // the editor is still mounted in the commit where the identity changes.
    // Otherwise the page would show loading and unmount the editor first.
    const hello = await getDocument("v", "notes/hello.md");
    for (const [key] of queryClient.getQueriesData({ queryKey: ["document", "v", "notes/second.md"] })) {
      queryClient.setQueryData(["document", "v", "notes/hello.md", ...key.slice(3)], hello);
    }
    // The page stays mounted while the route moves to the other document.
    await act(async () => navigateTo("/vault/v/doc/notes%2Fhello.md?view=edit"));
    await user.click(await screen.findByRole("button", { name: "Leave document" }));
    await waitFor(() =>
      expect(screen.getByRole("textbox", { name: "Document title" })).toHaveValue("DocTitle"),
    );
    await settle();

    expect(discardAsset).not.toHaveBeenCalled();
    expect(listDocumentEditDrafts(USER.user_id, "v", second)).toEqual([
      expect.objectContaining({ tabId: OTHER_TAB, assetIds: [ASSET_ID] }),
    ]);
  });

  it("keeps another tab's upload when the document is moved while this tab shows no changes", async () => {
    seedDraft(OTHER_TAB, BASE_BODY);
    const { queryClient } = renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await screen.findByText("No changes");
    await settle();
    expect(discardAsset).not.toHaveBeenCalled();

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

    expect(discardAsset).not.toHaveBeenCalled();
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

  it("keeps an upload whose image was removed, so undo can bring it back", async () => {
    const { container } = renderEditor();
    await uploadImage(container);
    await screen.findByText("Draft saved locally");

    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    // The body equals the saved text again.
    await screen.findByText("No changes");
    await settle();

    expect(discardAsset).not.toHaveBeenCalled();
  });

  it("stores no draft when the document is left with only a removed upload", async () => {
    const user = userEvent.setup();
    const { container } = renderEditor();
    await uploadImage(container);
    await screen.findByText("Draft saved locally");
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await screen.findByText("No changes");

    await act(async () => navigateTo("/vault/v"));
    await user.click(await screen.findByRole("button", { name: "Leave document" }));
    await screen.findByText("Elsewhere");
    await settle();

    // A stored draft equal to the saved text would be restored on the next
    // visit for nothing.
    expect(listDocumentEditDrafts(USER.user_id, "v", DOCUMENT)).toEqual([]);
    // The upload was made in this visit and is in no body or draft.
    expect(discardAsset).toHaveBeenCalledWith("v", ASSET_ID);
  });

  it("keeps the upload of this tab's own restored draft when it is discarded", async () => {
    const user = userEvent.setup();
    // A duplicated browser tab has the same tab id, so the tab it was copied
    // from can still be showing this draft's upload.
    seedDraft(documentEditDraftTabId());
    renderEditor();

    expect(await screen.findByText("Local draft restored")).toBeInTheDocument();
    await screen.findByRole("img", { name: "diagram" });
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await screen.findByRole("button", { name: "Edit" });
    await settle();

    expect(discardAsset).not.toHaveBeenCalled();
  });

  it("keeps the upload of an expired draft that is opened and then discarded", async () => {
    const user = userEvent.setup();
    seedOtherTabDraft();
    const draft = otherTabDraft()!;
    localStorage.setItem(
      documentEditDraftStorageKey(draft.userId, draft.vault, draft.document, draft.tabId, draft.draftId),
      JSON.stringify({ ...draft, expiresAt: new Date(Date.now() - 60_000).toISOString() }),
    );
    renderEditor();

    await screen.findByText("This draft has expired");
    await settle();
    expect(discardAsset).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await screen.findByRole("button", { name: "Edit" });
    await settle();
    expect(discardAsset).not.toHaveBeenCalled();
  });

  it("deletes an upload made in this visit when the edit is discarded", async () => {
    const user = userEvent.setup();
    const { container } = renderEditor();
    await uploadImage(container);

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await screen.findByRole("button", { name: "Edit" });

    await waitFor(() => expect(discardAsset).toHaveBeenCalledWith("v", ASSET_ID));
  });

  it("keeps an upload made in this visit while another stored draft references it", async () => {
    const user = userEvent.setup();
    const { container } = renderEditor();
    await uploadImage(container);
    // Another tab restored this draft and stored its copy.
    seedOtherTabDraft();

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await screen.findByRole("button", { name: "Edit" });
    await settle();

    expect(discardAsset).not.toHaveBeenCalled();
  });

  it("deletes an upload made in this visit after a save that does not include it", async () => {
    const user = userEvent.setup();
    const { container } = renderEditor();
    await uploadImage(container);
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await waitFor(() => expect(screen.queryByRole("img", { name: "diagram" })).toBeNull());
    await user.type(screen.getByRole("textbox", { name: "Document title" }), " renamed");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateDocument).toHaveBeenCalledTimes(1));
    expect(JSON.stringify(vi.mocked(updateDocument).mock.calls[0][2])).not.toContain(ASSET_ID);
    await waitFor(() => expect(discardAsset).toHaveBeenCalledWith("v", ASSET_ID));
  });
});

describe("DocumentCreateDialog uploads of a restored new-document draft", () => {
  it("keeps an upload that came in with the restored draft when the document is created without it", async () => {
    const user = userEvent.setup();
    vi.mocked(putDocument).mockResolvedValue({ path: "notes/restored-note.md" } as never);
    // The stored new-document draft is shared by every tab, so the tab that
    // made this upload may still be showing it.
    saveDocumentDraft({
      userId: USER.user_id,
      vault: "v",
      title: "Restored note",
      collection: "notes",
      type: "note",
      domain: "",
      summary: "",
      tags: [],
      body: `Restored body\n\n![diagram](/api/assets/${ASSET_ID})`,
      assetIds: [ASSET_ID],
      assetExpiresAt: {},
    });
    const onCreated = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <CurrentUserProvider user={USER}>
            <VaultRefreshProvider refetchVaults={vi.fn()} refetchTree={vi.fn()}>
              <DocumentCreateDialog open vault="v" initialCollection="notes" onOpenChange={vi.fn()} onCreated={onCreated} />
            </VaultRefreshProvider>
          </CurrentUserProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await screen.findByRole("img", { name: "diagram" }, { timeout: 5_000 });
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));
    await waitFor(() => expect(screen.queryByRole("img", { name: "diagram" })).toBeNull());
    await user.click(screen.getByRole("button", { name: "Create document" }));
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("notes/restored-note.md"));
    expect(vi.mocked(putDocument).mock.calls[0][0].content).not.toContain(ASSET_ID);
    await settle();

    expect(discardAsset).not.toHaveBeenCalled();
  });
});
