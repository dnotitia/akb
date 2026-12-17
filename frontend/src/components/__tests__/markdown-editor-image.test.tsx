import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MarkdownEditor } from "@/components/markdown-editor";
import { EDITOR_IMAGE_MAX_BYTES, validateEditorImage } from "@/lib/image-assets";

const apiMocks = vi.hoisted(() => ({
  uploadAsset: vi.fn(),
  discardAsset: vi.fn(),
  getAssetBlob: vi.fn(),
  getAttachmentMetadata: vi.fn(),
  publicationAssetUrl: vi.fn(),
  refreshPublicationViewGrant: vi.fn(),
  ApiError: class ApiError extends Error {
    status = 400;
  },
}));

vi.mock("@/lib/api", () => apiMocks);

const ASSET_ID = "6d04dc8a-0302-4a85-a314-e7485ff5a610";

describe("MarkdownEditor image insertion", () => {
  beforeEach(() => {
    apiMocks.uploadAsset.mockReset();
    apiMocks.discardAsset.mockReset();
    apiMocks.discardAsset.mockResolvedValue(undefined);
    apiMocks.getAssetBlob.mockReset();
    apiMocks.getAssetBlob.mockResolvedValue(new Blob(["image"], { type: "image/png" }));
    apiMocks.getAttachmentMetadata.mockReset();
    apiMocks.getAttachmentMetadata.mockResolvedValue({ status: "claimed" });
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: vi.fn(() => "blob:editor-image"),
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: vi.fn(),
    });
  });

  it("renders the composer canvas without a nested editor frame", () => {
    render(
      <MarkdownEditor
        value="Draft"
        vault="team"
        appearance="canvas"
        ariaLabel="Document content"
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("textbox", { name: "Document content" })).toHaveClass(
      "border-0",
      "focus-visible:ring-0",
      "focus-within:ring-0",
    );
    expect(screen.getByRole("toolbar", { name: "Text formatting" })).toHaveClass(
      "backdrop-blur-sm",
    );
    expect(screen.getByRole("group", { name: "Block type" })).not.toHaveClass(
      "bg-surface-2",
    );
  });

  it("renders a compact workspace editor inside a parent-owned frame", () => {
    render(
      <MarkdownEditor
        value="Draft"
        vault="team"
        appearance="workspace"
        ariaLabel="Workspace content"
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("textbox", { name: "Workspace content" })).toHaveClass(
      "border-0",
      "focus-visible:ring-0",
      "!min-h-96",
    );
    expect(screen.getByRole("toolbar", { name: "Text formatting" })).toHaveClass(
      "px-3",
      "py-2",
    );
    expect(screen.getByRole("group", { name: "Block type" })).not.toHaveClass(
      "bg-surface-2",
    );
  });

  it("rejects unsupported and oversized files before upload", () => {
    expect(validateEditorImage(new File(["svg"], "vector.svg", { type: "image/svg+xml" }))).toMatch(/PNG/);
    expect(
      validateEditorImage(
        new File([new Uint8Array(EDITOR_IMAGE_MAX_BYTES + 1)], "large.png", {
          type: "image/png",
        }),
      ),
    ).toMatch(/10 MB/);
    expect(validateEditorImage(new File(["png"], "ok.png", { type: "image/png" }))).toBeNull();
  });

  it("keeps valid images and reports invalid files in a partial batch", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "first.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const valid = new File(["png"], "first.png", { type: "image/png" });
    const invalid = new File(["svg"], "vector.svg", { type: "image/svg+xml" });

    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files: [valid, invalid] },
    });

    expect(await screen.findByText(/Choose a PNG/)).toBeVisible();
    expect(await screen.findByRole("img", { name: "first" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(apiMocks.uploadAsset).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Choose a PNG/)).toBeNull();
    expect(apiMocks.uploadAsset).toHaveBeenCalledTimes(1);
  });

  it("keeps the combined toolbar connected to uploads and locks mode changes until complete", async () => {
    let finishUpload!: (asset: { id: string; url: string; name: string; mime_type: string; size_bytes: number }) => void;
    apiMocks.uploadAsset.mockImplementation(() => new Promise((resolve) => { finishUpload = resolve; }));
    const user = userEvent.setup();
    const { container } = render(<MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />);
    const picker = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    const openPicker = vi.spyOn(picker, "click");
    await user.click(screen.getByRole("button", { name: "Insert image" }));
    expect(openPicker).toHaveBeenCalledOnce();
    fireEvent.change(picker, { target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Editor mode: Visual" })).toBeDisabled());
    finishUpload({ id: ASSET_ID, url: `/api/assets/${ASSET_ID}`, name: "diagram.png", mime_type: "image/png", size_bytes: 5 });
    await waitFor(() => expect(screen.getByRole("button", { name: "Editor mode: Visual" })).toBeEnabled());
    await user.click(screen.getByRole("button", { name: "Editor mode: Visual" }));
    await user.click(screen.getByRole("menuitemradio", { name: "Markdown" }));
    expect((screen.getByRole("textbox", { name: "Markdown source" }) as HTMLTextAreaElement).value).toContain(`/api/assets/${ASSET_ID}`);
  });

  it("uploads a picked image and serializes its private asset URL", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "diagram.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const onChange = vi.fn();
    const { container } = render(
      <MarkdownEditor value="Start here" vault="team" onChange={onChange} />,
    );
    const file = new File(["image"], "diagram.png", { type: "image/png" });
    const picker = container.querySelector<HTMLInputElement>('input[type="file"]');
    expect(picker).not.toBeNull();

    fireEvent.change(picker!, { target: { files: [file] } });

    await waitFor(() => expect(apiMocks.uploadAsset).toHaveBeenCalledWith("team", file, expect.any(AbortSignal)));
    await waitFor(() =>
      expect(onChange.mock.calls.some(
        ([markdown, assetIds]) =>
          markdown.includes(`![diagram](/api/assets/${ASSET_ID})`) &&
          assetIds.length === 1 &&
          assetIds[0] === ASSET_ID,
      )).toBe(true),
    );
    expect(await screen.findByRole("img", { name: "diagram" })).toHaveAttribute(
      "src",
      "blob:editor-image",
    );
  });

  it("deletes an existing image node and removes its markdown link", async () => {
    const onChange = vi.fn();
    render(
      <MarkdownEditor
        value={`Before deletion\n\n![diagram](/api/assets/${ASSET_ID})`}
        vault="team"
        onChange={onChange}
      />,
    );

    await screen.findByRole("img", { name: "diagram" });
    const removeButton = screen.getByRole("button", { name: "Remove image: diagram" });
    expect(removeButton.querySelector(".lucide-x")).not.toBeNull();
    expect(removeButton.parentElement).toHaveClass("absolute", "z-20");
    expect(removeButton.parentElement?.style.top).not.toBe("");
    expect(removeButton.parentElement?.style.left).not.toBe("");
    expect(removeButton).not.toHaveClass("opacity-0");
    fireEvent.click(removeButton);

    await waitFor(() => expect(screen.queryByRole("img", { name: "diagram" })).toBeNull());
    await waitFor(() =>
      expect(
        onChange.mock.calls.some(
          ([markdown, assetIds]) =>
            markdown.includes("Before deletion") &&
            !markdown.includes(`/api/assets/${ASSET_ID}`) &&
            assetIds.length === 0,
        ),
      ).toBe(true),
    );
    // An existing image may already be referenced by Git history, so removing
    // its current link must not physically delete the retained bytes.
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();
  });

  it("edits the image description used by alt text and markdown", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(
      <MarkdownEditor
        value={`![diagram](/api/assets/${ASSET_ID})`}
        vault="team"
        onChange={onChange}
      />,
    );

    await user.click(
      await screen.findByRole("button", { name: "Edit image description: diagram" }),
    );
    const field = screen.getByLabelText("Description");
    await user.clear(field);
    await user.click(screen.getByRole("button", { name: "Save description" }));
    expect(screen.getByRole("alert")).toHaveTextContent(/describe the image/i);

    await user.type(field, "System architecture diagram");
    await user.click(screen.getByRole("button", { name: "Save description" }));

    expect(
      await screen.findByRole("img", { name: "System architecture diagram" }),
    ).toBeVisible();
    await waitFor(() =>
      expect(
        onChange.mock.calls.some(([markdown]) =>
          markdown.includes(`![System architecture diagram](/api/assets/${ASSET_ID})`),
        ),
      ).toBe(true),
    );
  });

  it("edits and removes only the selected location when the target is repeated", async () => {
    const otherId = "3e17f5aa-0953-4dce-9042-5cd714a839da";
    const markdown = [
      `![first](/api/assets/${ASSET_ID})`,
      `![second](/api/assets/${ASSET_ID})`,
      `![other](/api/assets/${otherId})`,
    ].join("\n\n");
    const onChange = vi.fn();
    const user = userEvent.setup();
    const { container } = render(
      <MarkdownEditor value={markdown} vault="team" onChange={onChange} />,
    );

    await waitFor(() => {
      expect(container.querySelectorAll('[data-markdown-image-controls="true"]')).toHaveLength(3);
    });
    await user.click(await screen.findByRole("button", { name: "Edit image description: second" }));
    const description = screen.getByLabelText("Description");
    await user.clear(description);
    await user.type(description, "second updated");
    await user.click(screen.getByRole("button", { name: "Save description" }));

    expect(await screen.findByRole("img", { name: "second updated" })).toBeVisible();
    expect(screen.getByRole("img", { name: "first" })).toBeVisible();
    expect(screen.getByRole("img", { name: "other" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Remove image: first" }));

    await waitFor(() => expect(screen.queryByRole("img", { name: "first" })).toBeNull());
    expect(screen.getByRole("img", { name: "second updated" })).toBeVisible();
    expect(screen.getByRole("img", { name: "other" })).toBeVisible();
    await waitFor(() => expect(onChange.mock.calls.some(([next]) =>
      next.includes(`![second updated](/api/assets/${ASSET_ID})`) &&
      !next.includes(`![first](/api/assets/${ASSET_ID})`) &&
      next.includes(`![other](/api/assets/${otherId})`),
    )).toBe(true));
  });

  it("replaces an image in place instead of inserting a duplicate", async () => {
    const replacementId = "1de35742-b719-42ed-b140-623ed81151a2";
    apiMocks.uploadAsset.mockResolvedValue({
      id: replacementId,
      url: `/api/assets/${replacementId}`,
      name: "replacement.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const onChange = vi.fn();
    const { container } = render(
      <MarkdownEditor
        value={`![diagram](/api/assets/${ASSET_ID})`}
        vault="team"
        onChange={onChange}
        initialUnclaimedAssetIds={[ASSET_ID]}
      />,
    );

    fireEvent.click(
      await screen.findByRole("button", { name: "Replace image: diagram" }),
    );
    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: {
        files: [new File(["replacement"], "replacement.png", { type: "image/png" })],
      },
    });

    expect(await screen.findByRole("img", { name: "replacement" })).toBeVisible();
    await waitFor(() =>
      expect(
        onChange.mock.calls.some(
          ([markdown, ids]) =>
            markdown.includes(`/api/assets/${replacementId}`) &&
            !markdown.includes(`/api/assets/${ASSET_ID}`) &&
            ids.length === 1,
        ),
      ).toBe(true),
    );
    expect(screen.getAllByRole("img")).toHaveLength(1);
  });

  it("keeps a replaced upload until a save leaves it out, so undo can bring it back", async () => {
    const replacementId = "1de35742-b719-42ed-b140-623ed81151a2";
    apiMocks.uploadAsset
      .mockResolvedValueOnce({
        id: ASSET_ID,
        url: `/api/assets/${ASSET_ID}`,
        name: "diagram.png",
        mime_type: "image/png",
        size_bytes: 5,
      })
      .mockResolvedValueOnce({
        id: replacementId,
        url: `/api/assets/${replacementId}`,
        name: "replacement.png",
        mime_type: "image/png",
        size_bytes: 5,
      });
    const user = userEvent.setup();
    const { container, rerender } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const picker = container.querySelector('input[type="file"]')!;
    fireEvent.change(picker, {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    await screen.findByRole("img", { name: "diagram" });

    fireEvent.click(screen.getByRole("button", { name: "Replace image: diagram" }));
    fireEvent.change(picker, {
      target: {
        files: [new File(["replacement"], "replacement.png", { type: "image/png" })],
      },
    });
    await screen.findByRole("img", { name: "replacement" });
    await Promise.resolve();
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();

    // Undo puts the first upload's reference back; it must still exist.
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByRole("img", { name: "diagram" })).toBeVisible();
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();

    // A save that keeps only the replacement deletes the first upload.
    rerender(
      <MarkdownEditor
        value="Draft"
        vault="team"
        onChange={vi.fn()}
        claimedAssetIds={[replacementId]}
      />,
    );
    await waitFor(() => expect(apiMocks.discardAsset).toHaveBeenCalledWith("team", ASSET_ID));
    expect(apiMocks.discardAsset).toHaveBeenCalledTimes(1);
  });

  it("uses the exact document revision when resolving an existing image", async () => {
    render(
      <MarkdownEditor
        value={`![diagram](/api/assets/${ASSET_ID})`}
        vault="team"
        document="notes/weekly.md"
        commit="aaaaaaaaaaaa"
        onChange={vi.fn()}
      />,
    );

    await screen.findByRole("img", { name: "diagram" });
    expect(apiMocks.getAssetBlob).toHaveBeenCalledWith(
      ASSET_ID,
      "team",
      expect.any(AbortSignal),
      { document: "notes/weekly.md", commit: "aaaaaaaaaaaa" },
    );
  });

  it("discards a newly uploaded image when its node is removed before save", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "diagram.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container, unmount } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const file = new File(["image"], "diagram.png", { type: "image/png" });
    const picker = container.querySelector<HTMLInputElement>('input[type="file"]');

    fireEvent.change(picker!, { target: { files: [file] } });
    await screen.findByRole("img", { name: "diagram" });
    fireEvent.click(screen.getByRole("button", { name: "Remove image: diagram" }));

    // Physical cleanup is deferred until the edit session ends so Save and
    // Editor Undo should continue to reference the same asset.
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();
    unmount();
    await waitFor(() =>
      expect(apiMocks.discardAsset).toHaveBeenCalledWith("team", ASSET_ID),
    );
  });

  it("does not discard uploads when a document save owns the unmount", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "diagram.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container, rerender, unmount } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const file = new File(["image"], "diagram.png", { type: "image/png" });
    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files: [file] },
    });
    await screen.findByRole("img", { name: "diagram" });

    rerender(
      <MarkdownEditor
        value="Draft"
        vault="team"
        onChange={vi.fn()}
        preserveUploadsOnUnmount
      />,
    );
    unmount();

    await Promise.resolve();
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();
  });

  it("forgets uploaded cleanup candidates after a successful save", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "diagram.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container, rerender, unmount } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    await screen.findByRole("img", { name: "diagram" });

    rerender(
      <MarkdownEditor
        value="Draft"
        vault="team"
        onChange={vi.fn()}
        claimedAssetIds={[ASSET_ID]}
      />,
    );
    unmount();

    await Promise.resolve();
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();
  });

  it("keeps an upload that is kept elsewhere and stops tracking it after save", async () => {
    const unreferenced = "59acbf03-c67e-43b8-b512-c91d469950bf";
    const onUnclaimedAssetIdsChange = vi.fn();
    const props = {
      value: "Draft",
      vault: "team",
      onUnclaimedAssetIdsChange,
      isUploadKeptElsewhere: (assetId: string) => assetId === ASSET_ID,
    };
    const { rerender, unmount } = render(
      <MarkdownEditor {...props} initialUnclaimedAssetIds={[ASSET_ID, unreferenced]} />,
    );

    rerender(<MarkdownEditor {...props} claimedAssetIds={[]} />);

    await waitFor(() =>
      expect(apiMocks.discardAsset).toHaveBeenCalledWith("team", unreferenced),
    );
    // Nothing is left for this editor to report as unsaved work.
    await waitFor(() => expect(onUnclaimedAssetIdsChange).toHaveBeenLastCalledWith([]));
    unmount();
    await Promise.resolve();
    expect(apiMocks.discardAsset).toHaveBeenCalledTimes(1);
  });

  it("asks whether an upload is kept elsewhere at cleanup time, not when it was first seen", async () => {
    const first = render(
      <MarkdownEditor
        value="Draft"
        vault="team"
        initialUnclaimedAssetIds={[ASSET_ID]}
        isUploadKeptElsewhere={() => false}
      />,
    );
    // Another tab restores this draft before the save is accepted.
    first.rerender(
      <MarkdownEditor
        value="Draft"
        vault="team"
        claimedAssetIds={[]}
        isUploadKeptElsewhere={() => true}
      />,
    );
    first.unmount();

    const second = render(
      <MarkdownEditor
        value="Draft"
        vault="team"
        initialUnclaimedAssetIds={[ASSET_ID]}
        isUploadKeptElsewhere={() => true}
      />,
    );
    second.unmount();

    await Promise.resolve();
    expect(apiMocks.discardAsset).not.toHaveBeenCalled();
  });

  it("retries the failed image and every remaining file in a batch", async () => {
    const ids = [
      "4f18f05e-d1cf-44ce-a39e-74737fb88e7c",
      "e06049c1-6bb7-4c08-b649-3d8faf79c69f",
      "b17fc0f8-e100-4f5c-b688-996324896bc3",
    ];
    const result = (id: string, name: string) => ({
      id,
      url: `/api/assets/${id}`,
      name,
      mime_type: "image/png",
      size_bytes: 5,
    });
    apiMocks.uploadAsset
      .mockResolvedValueOnce(result(ids[0], "one.png"))
      .mockRejectedValueOnce(new Error("temporary upload failure"))
      .mockResolvedValueOnce(result(ids[1], "two.png"))
      .mockResolvedValueOnce(result(ids[2], "three.png"));
    const files = ["one.png", "two.png", "three.png"].map(
      (name) => new File([name], name, { type: "image/png" }),
    );
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const picker = container.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.click(screen.getByRole("button", { name: "Insert image" }));
    expect(picker).toHaveProperty("multiple", true);

    fireEvent.change(picker, {
      target: { files },
    });
    expect(await screen.findByText(/1 image remain/)).toBeVisible();
    expect(apiMocks.uploadAsset).toHaveBeenCalledTimes(3);

    expect(screen.getByText("Image upload failed")).toBeVisible();
    expect(screen.getByRole("button", { name: "Choose another" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(apiMocks.uploadAsset).toHaveBeenCalledTimes(4));
    expect(apiMocks.uploadAsset.mock.calls.map((call) => call[1])).toEqual([
      files[0],
      files[1],
      files[2],
      files[1],
    ]);
    await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(3));
  });

  it("does not offer a futile retry for a server size rejection", async () => {
    apiMocks.uploadAsset.mockRejectedValue(
      Object.assign(new Error("Image dimensions are too large"), { status: 413 }),
    );
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );

    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: {
        files: [new File(["small compressed image"], "phone.jpg", { type: "image/jpeg" })],
      },
    });

    expect(await screen.findByText(/10 MB, 12 MP, or 8,192 pixels/)).toBeVisible();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.getByRole("button", { name: "Choose another" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/10 MB, 12 MP, or 8,192 pixels/)).toBeNull();
  });

  it("prevents default file-drop navigation and retains a batch dropped during upload", async () => {
    const firstId = "4f18f05e-d1cf-44ce-a39e-74737fb88e7c";
    const secondId = "e06049c1-6bb7-4c08-b649-3d8faf79c69f";
    let finishFirst!: (value: {
      id: string;
      url: string;
      name: string;
      mime_type: string;
      size_bytes: number;
    }) => void;
    apiMocks.uploadAsset
      .mockImplementationOnce(
        () => new Promise((resolve) => {
          finishFirst = resolve;
        }),
      )
      .mockResolvedValueOnce({
        id: secondId,
        url: `/api/assets/${secondId}`,
        name: "second.png",
        mime_type: "image/png",
        size_bytes: 5,
      });
    const first = new File(["first"], "first.png", { type: "image/png" });
    const second = new File(["second"], "second.png", { type: "image/png" });
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );

    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files: [first] },
    });
    await waitFor(() => expect(apiMocks.uploadAsset).toHaveBeenCalledTimes(1));
    const dropResult = fireEvent.drop(container.querySelector('[contenteditable="true"]')!, {
      dataTransfer: { files: [second] },
    });
    expect(dropResult).toBe(false);

    finishFirst({
      id: firstId,
      url: `/api/assets/${firstId}`,
      name: "first.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    expect(await screen.findByText(/previous image batch finished/i)).toBeVisible();
    expect(screen.getByText("Images waiting to upload")).toBeVisible();

    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(apiMocks.uploadAsset).toHaveBeenCalledTimes(2));
    expect(apiMocks.uploadAsset.mock.calls[1][1]).toBe(second);
  });

  it("accepts a local image dropped on the toolbar without navigating away", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "toolbar-drop.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    render(<MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />);
    const file = new File(["image"], "toolbar-drop.png", { type: "image/png" });

    const dropResult = fireEvent.drop(screen.getByRole("toolbar", { name: "Text formatting" }), {
      dataTransfer: {
        files: [file],
        items: [{ kind: "file", type: "image/png" }],
      },
    });

    expect(dropResult).toBe(false);
    await waitFor(() =>
      expect(apiMocks.uploadAsset).toHaveBeenCalledWith("team", file, expect.any(AbortSignal)),
    );
    expect(await screen.findByRole("img", { name: "toolbar-drop" })).toHaveAttribute(
      "src",
      "blob:editor-image",
    );
  });

  it("uploads a copied image even when the clipboard also carries HTML", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "sheet.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const file = new File(["image"], "sheet.png", { type: "image/png" });
    const editor = container.querySelector('[contenteditable="true"]');

    const paste = new Event("paste", { bubbles: true, cancelable: true });
    Object.defineProperty(paste, "clipboardData", {
      value: {
        files: [file],
        getData: (type: string) =>
          type === "text/html" ? "<img src='copied.png'>" : "Copied image",
      },
    });
    fireEvent(editor!, paste);

    await waitFor(() => expect(apiMocks.uploadAsset).toHaveBeenCalledWith(
      "team",
      file,
      expect.any(AbortSignal),
    ));
  });

  it("uploads an image copied from a file manager with a plain filename flavor", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "finder.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    const file = new File(["image"], "finder.png", { type: "image/png" });
    const editor = container.querySelector('[contenteditable="true"]');

    const allowed = fireEvent.paste(editor!, {
      clipboardData: {
        files: [file],
        getData: (type: string) => type === "text/plain" ? "finder.png" : "",
      },
    });

    expect(allowed).toBe(false);
    await waitFor(() => expect(apiMocks.uploadAsset).toHaveBeenCalledWith(
      "team",
      file,
      expect.any(AbortSignal),
    ));
  });

  it("preserves unrelated plain text when a clipboard also exposes an image file", async () => {
    const onChange = vi.fn();
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={onChange} />,
    );
    const file = new File(["image"], "finder.png", { type: "image/png" });
    const editor = container.querySelector('[contenteditable="true"]');

    const allowed = fireEvent.paste(editor!, {
      clipboardData: {
        files: [file],
        getData: (type: string) =>
          type === "text/plain" ? "Keep this caption" : "",
      },
    });

    expect(allowed).toBe(false);
    await waitFor(() =>
      expect(
        onChange.mock.calls.some(([markdown]) =>
          markdown.includes("Keep this caption"),
        ),
      ).toBe(true),
    );
    expect(apiMocks.uploadAsset).not.toHaveBeenCalled();
  });

  it("preserves mixed rich-text clipboard content on the normal paste path", async () => {
    const onChange = vi.fn();
    const { container } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={onChange} />,
    );
    const file = new File(["image"], "sheet.png", { type: "image/png" });
    const editor = container.querySelector('[contenteditable="true"]');

    const allowed = fireEvent.paste(editor!, {
      clipboardData: {
        files: [file],
        getData: (type: string) =>
          type === "text/html"
            ? "<table><tr><td>Copied cell</td></tr></table>"
            : type === "text/plain"
              ? "Copied cell"
              : "",
      },
    });

    expect(allowed).toBe(false);
    await waitFor(() =>
      expect(
        onChange.mock.calls.some(([markdown]) =>
          markdown.includes("Copied cell"),
        ),
      ).toBe(true),
    );
    expect(apiMocks.uploadAsset).not.toHaveBeenCalled();
  });

  it("discards an uploaded image omitted from the accepted markdown", async () => {
    apiMocks.uploadAsset.mockResolvedValue({
      id: ASSET_ID,
      url: `/api/assets/${ASSET_ID}`,
      name: "diagram.png",
      mime_type: "image/png",
      size_bytes: 5,
    });
    const { container, rerender } = render(
      <MarkdownEditor value="Draft" vault="team" onChange={vi.fn()} />,
    );
    fireEvent.change(container.querySelector('input[type="file"]')!, {
      target: { files: [new File(["image"], "diagram.png", { type: "image/png" })] },
    });
    await screen.findByRole("img", { name: "diagram" });

    rerender(
      <MarkdownEditor
        value="Draft"
        vault="team"
        onChange={vi.fn()}
        claimedAssetIds={[]}
      />,
    );

    await waitFor(() => expect(apiMocks.discardAsset).toHaveBeenCalledWith("team", ASSET_ID));
  });
});
