import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { render } from "@/test-query-client";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { DocumentCreateDialog } from "@/components/document-create-dialog";
import { CurrentUserProvider } from "@/contexts/current-user-context";

const putDocument = vi.fn();
const getDocument = vi.fn();
const discardAsset = vi.fn();
const ASSET_ID = "123e4567-e89b-42d3-a456-426614174000";
const vaultTreeState = vi.hoisted(() => ({ tree: [] as unknown[] }));

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    detail: unknown;
    constructor(message: string, status: number, detail: unknown) {
      super(message);
      this.status = status;
      this.detail = detail;
    }
  },
  putDocument: (...args: unknown[]) => putDocument(...args),
  getDocument: (...args: unknown[]) => getDocument(...args),
  discardAsset: (...args: unknown[]) => discardAsset(...args),
}));

vi.mock("@/hooks/use-vault-tree", () => ({
  useVaultTree: () => ({ tree: vaultTreeState.tree, complete: true }),
}));

vi.mock("@/contexts/vault-refresh-context", () => ({
  useVaultRefresh: () => ({ refetchTree: vi.fn(), refetchVaults: vi.fn() }),
}));

vi.mock("@/components/markdown-editor", () => ({
  default: ({
    value,
    onChange,
    onUploadingChange,
    onUnclaimedAssetIdsChange,
  }: {
    value: string;
    onChange: (body: string, ids: string[]) => void;
    onUploadingChange?: (uploading: boolean) => void;
    onUnclaimedAssetIdsChange?: (ids: string[]) => void;
  }) => (
    <>
      <textarea
        aria-label="Document body"
        value={value}
        onChange={(event) => onChange(event.target.value, [])}
      />
      <input
        aria-label="Local image"
        type="file"
        accept="image/*"
        onChange={(event) => {
          if (!event.currentTarget.files?.length) return;
          onUploadingChange?.(true);
          onChange(`![Local image](/api/assets/${ASSET_ID})`, [ASSET_ID]);
          onUnclaimedAssetIdsChange?.([ASSET_ID]);
          onUploadingChange?.(false);
        }}
      />
    </>
  ),
}));

function renderPage(initialCollection = "overview") {
  const onOpenChange = vi.fn();
  const onCreated = vi.fn();
  const result = render(
    <MemoryRouter>
      <CurrentUserProvider user={{
        user_id: "composer-user", username: "composer", email: "composer@example.test",
        display_name: "Composer", is_admin: false, auth_method: "jwt", key_class: null,
      }}>
        <DocumentCreateDialog
          open
          vault="my-v"
          initialCollection={initialCollection}
          onOpenChange={onOpenChange}
          onCreated={onCreated}
        />
      </CurrentUserProvider>
    </MemoryRouter>,
  );
  return { ...result, onOpenChange, onCreated };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vaultTreeState.tree = [];
  window.localStorage.clear();
});

describe("DocumentCreateDialog reserved collection feedback", () => {
  it("rejects overview before submit and enables create after a valid replacement", async () => {
    const user = userEvent.setup();
    renderPage();

    const collection = screen.getByLabelText(/^collection/i);
    const create = screen.getByRole("button", { name: /create document/i });
    expect(await screen.findByText(/system collection reserved/i)).toBeInTheDocument();
    expect(collection).toHaveAttribute("aria-invalid", "true");
    expect(create).toBeDisabled();
    expect(putDocument).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText(/^title/i), "A note");
    await user.type(await screen.findByLabelText(/document body/i), "Body");
    await user.clear(collection);
    await user.type(collection, "notes");

    expect(screen.queryByText(/system collection reserved/i)).toBeNull();
    expect(screen.getByText(/new collection/i)).toBeInTheDocument();
    expect(collection).not.toHaveAttribute("aria-invalid");
    expect(create).toBeEnabled();
  });

  it("guards a dirty draft before closing", async () => {
    const user = userEvent.setup();
    const { onOpenChange } = renderPage("notes");

    await user.type(screen.getByLabelText(/^title/i), "Unfinished note");
    await user.click(screen.getByRole("button", { name: /close document composer/i }));

    expect(screen.getByRole("dialog", { name: /discard this draft/i })).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: /discard draft/i }));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("does not dismiss the authoring workbench from a background interaction", () => {
    const { onOpenChange } = renderPage("notes");

    fireEvent.pointerDown(document.body);

    expect(screen.getByRole("dialog", { name: /new document/i })).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalled();
  });

  it("stays open when focus returns from a native image picker", () => {
    const { onOpenChange } = renderPage("notes");
    const dialog = screen.getByRole("dialog", { name: /new document/i });
    const picker = screen.getByLabelText(/local image/i);

    fireEvent.focusOut(dialog, { relatedTarget: document.body });
    fireEvent.change(picker, {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    fireEvent.pointerDown(document.body);

    expect(screen.getByRole("dialog", { name: /new document/i })).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });

  it("still closes a clean workbench through Escape", async () => {
    const user = userEvent.setup();
    const { onOpenChange } = renderPage("notes");

    await user.keyboard("{Escape}");

    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("groups the required destination and all metadata in a separate document details sidebar", async () => {
    const user = userEvent.setup();
    renderPage("notes");

    const details = screen.getByRole("complementary", { name: "Document details" });
    expect(within(details).getByLabelText(/^collection/i)).toBeRequired();
    expect(within(details).getByLabelText(/^summary/i)).toBeVisible();
    expect(within(details).getByRole("button", { name: "Document type" })).toBeVisible();
    expect(within(details).getByLabelText(/^domain/i)).toBeVisible();
    expect(within(details).getByLabelText(/^tags/i)).toBeVisible();
    expect(within(screen.getByRole("main", { name: "Document composition" })).queryByLabelText(/^collection/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit collection: notes" }));
    expect(within(details).getByLabelText(/^collection/i)).toHaveFocus();
  });

  it("submits metadata from the details sidebar with the document body", async () => {
    const user = userEvent.setup();
    putDocument.mockResolvedValueOnce({ path: "notes/a-note.md" });
    const { onCreated } = renderPage("notes");
    await user.type(screen.getByLabelText(/^title/i), "A note");
    await user.type(await screen.findByLabelText(/document body/i), "Knowledge worth keeping");
    await user.type(screen.getByLabelText(/^summary/i), "A useful summary");
    await user.type(screen.getByLabelText(/^domain/i), "engineering");
    await user.click(screen.getByRole("button", { name: "Document type" }));
    await user.click(screen.getByRole("menuitemradio", { name: "decision" }));
    await user.type(screen.getByLabelText(/^tags/i), "product{Enter}");
    await user.click(screen.getByRole("button", { name: /create document/i }));
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith("notes/a-note.md"));
    expect(putDocument).toHaveBeenCalledWith(expect.objectContaining({
      title: "A note", collection: "notes", summary: "A useful summary", domain: "engineering",
      type: "decision", tags: ["product"],
    }));
  });

  it("creates through the existing API contract and returns the document path", async () => {
    const user = userEvent.setup();
    putDocument.mockResolvedValueOnce({ path: "notes/a-note.md" });
    const { onCreated } = renderPage("notes");

    await user.type(screen.getByLabelText(/^title/i), "A note");
    await user.type(screen.getByLabelText(/document body/i), "Knowledge worth keeping");
    await user.click(screen.getByRole("button", { name: /create document/i }));

    await waitFor(() => {
      expect(putDocument).toHaveBeenCalledWith(
        expect.objectContaining({
          vault: "my-v",
          collection: "notes",
          title: "A note",
          content: "Knowledge worth keeping",
          type: "note",
          title_conflict_policy: "reject",
        }),
      );
      expect(onCreated).toHaveBeenCalledWith("notes/a-note.md");
    });
  });

  it("blocks an exact same-Collection title until duplicate creation is explicit", async () => {
    vaultTreeState.tree = [
      {
        kind: "collection",
        name: "notes",
        path: "notes",
        children: [
          {
            kind: "document",
            name: "A note",
            path: "notes/a-note.md",
          },
        ],
      },
    ];
    getDocument.mockResolvedValueOnce({ content: "Same body" });
    putDocument.mockResolvedValueOnce({ path: "notes/a-note-abcd1234.md" });
    const user = userEvent.setup();
    const { onCreated } = renderPage("notes");

    await user.type(screen.getByLabelText(/^title/i), "A note");
    await user.type(screen.getByLabelText(/document body/i), "Same body");

    expect(screen.getByRole("alert")).toHaveTextContent("already exists here");
    expect(putDocument).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: /create document/i }));
    expect(await screen.findByText("This document already exists")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Create duplicate" }));

    await waitFor(() =>
      expect(putDocument).toHaveBeenCalledWith(
        expect.objectContaining({
          title: "A note",
          collection: "notes",
          title_conflict_policy: "allow",
        }),
      ),
    );
    expect(onCreated).toHaveBeenCalledWith("notes/a-note-abcd1234.md");
  });

  it("restores an autosaved local draft and clears it on explicit discard", async () => {
    const user = userEvent.setup();
    const first = renderPage("notes");
    await user.type(screen.getByLabelText(/^title/i), "Recovered note");
    await user.type(screen.getByLabelText(/document body/i), "Recovered body");
    await screen.findByText(/draft saved locally/i);
    first.unmount();

    const second = renderPage("notes");
    expect(screen.getByLabelText(/^title/i)).toHaveValue("Recovered note");
    expect(screen.getByText(/local draft restored/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /close document composer/i }));
    await user.click(screen.getByRole("button", { name: /discard draft/i }));
    expect(second.onOpenChange).toHaveBeenCalledWith(false);
    expect(window.localStorage.length).toBe(0);
  });

  it("restores temporary image ids and leaves them to the server's expiry on discard", async () => {
    const user = userEvent.setup();
    const first = renderPage("notes");
    await user.type(screen.getByLabelText(/^title/i), "Draft with image");
    fireEvent.change(screen.getByLabelText(/local image/i), {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    await screen.findByText(/draft saved locally/i);
    first.unmount();

    const second = renderPage("notes");
    expect(screen.getByLabelText(/document body/i)).toHaveValue(
      `![Local image](/api/assets/${ASSET_ID})`,
    );

    await user.click(screen.getByRole("button", { name: /close document composer/i }));
    await user.click(screen.getByRole("button", { name: /discard draft/i }));
    await waitFor(() => expect(second.onOpenChange).toHaveBeenCalledWith(false));

    // The stored draft is shared by every tab, so the tab that made the upload
    // may still be showing it.
    expect(discardAsset).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
  });

  it("deletes an upload made since the form opened when the draft is discarded", async () => {
    const user = userEvent.setup();
    const { onOpenChange } = renderPage("notes");
    await user.type(screen.getByLabelText(/^title/i), "Draft with image");
    fireEvent.change(screen.getByLabelText(/local image/i), {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });

    await user.click(screen.getByRole("button", { name: /close document composer/i }));
    await user.click(screen.getByRole("button", { name: /discard draft/i }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));

    expect(discardAsset).toHaveBeenCalledWith("my-v", ASSET_ID);
  });

  it("closes without asking and deletes this visit's upload when only a removed upload is left", async () => {
    const user = userEvent.setup();
    const { onOpenChange } = renderPage("notes");
    fireEvent.change(screen.getByLabelText(/local image/i), {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    await user.clear(screen.getByLabelText(/document body/i));

    await user.click(screen.getByRole("button", { name: /close document composer/i }));

    expect(screen.queryByRole("button", { name: /discard draft/i })).not.toBeInTheDocument();
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(discardAsset).toHaveBeenCalledWith("my-v", ASSET_ID);
  });

  it("closes without asking and keeps a restored draft's upload once its image is removed", async () => {
    const user = userEvent.setup();
    const first = renderPage("notes");
    await user.type(screen.getByLabelText(/^title/i), "Draft with image");
    fireEvent.change(screen.getByLabelText(/local image/i), {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    await screen.findByText(/draft saved locally/i);
    first.unmount();

    const second = renderPage("notes");
    await user.clear(screen.getByLabelText(/^title/i));
    await user.clear(screen.getByLabelText(/document body/i));
    await user.click(screen.getByRole("button", { name: /close document composer/i }));

    expect(screen.queryByRole("button", { name: /discard draft/i })).not.toBeInTheDocument();
    await waitFor(() => expect(second.onOpenChange).toHaveBeenCalledWith(false));
    // The stored draft is shared by every tab, so the tab that made it may still show it.
    expect(discardAsset).not.toHaveBeenCalled();
  });
});
