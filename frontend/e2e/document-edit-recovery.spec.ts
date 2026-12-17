import { expect, test, type APIRequestContext, type Locator, type Page } from "@playwright/test";

const BLOCK_FORMATTING_BUTTONS = ["Blockquote", "Code block", "Horizontal rule"] as const;

type ToolbarButtonBounds = { x: number; y: number; width: number; height: number };

async function readBlockFormattingButtonBounds(page: Page) {
  const bounds = new Map<string, ToolbarButtonBounds>();
  for (const label of BLOCK_FORMATTING_BUTTONS) {
    const box = await page.getByRole("button", { name: label, exact: true }).boundingBox();
    if (!box) throw new Error(`Expected the ${label} toolbar button to be visible`);
    bounds.set(label, box);
  }
  return bounds;
}

function expectSameBlockFormattingButtonBounds(
  before: Map<string, ToolbarButtonBounds>,
  after: Map<string, ToolbarButtonBounds>,
) {
  for (const label of BLOCK_FORMATTING_BUTTONS) {
    const original = before.get(label);
    const current = after.get(label);
    if (!original || !current) throw new Error(`Missing bounds for the ${label} toolbar button`);
    expect(current.x, `${label} horizontal position`).toBeCloseTo(original.x, 1);
    expect(current.y, `${label} vertical position`).toBeCloseTo(original.y, 1);
    expect(current.width, `${label} width`).toBeCloseTo(original.width, 1);
    expect(current.height, `${label} height`).toBeCloseTo(original.height, 1);
  }
}

const ONE_PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
  "base64",
);

type MockOperation = {
  method: "GET" | "POST";
  url: string;
  body?: Record<string, unknown>;
};

type MockDescriptor = {
  scenario?: string;
  mock?: {
    fixture?: {
      identity?: { start_url?: string };
      operations?: Record<string, MockOperation>;
    } | null;
  };
};

test.describe("document edit recovery mock contract", () => {
  test.skip(
    process.env.AKB_FE_E2E_SCENARIO !== "document-edit-recovery",
    "The recovery fixture is selected by AKB_FE_E2E_SCENARIO",
  );
  test.describe.configure({ mode: "serial" });

  async function fixture(request: APIRequestContext) {
    const response = await request.get("/__akb_mock__/discover");
    expect(response.ok()).toBeTruthy();
    const descriptor = (await response.json()) as MockDescriptor;
    expect(descriptor.scenario).toBe("document-edit-recovery");
    const recovery = descriptor.mock?.fixture;
    expect(recovery?.identity?.start_url).toBeTruthy();
    expect(recovery?.operations).toBeTruthy();
    return recovery!;
  }

  async function expectInstantKeyboardFocus(button: Locator) {
    await button.evaluate((element) => {
      const sentinel = document.createElement("span");
      sentinel.tabIndex = 0;
      sentinel.dataset.focusTestSentinel = "true";
      sentinel.style.cssText = "position:fixed;width:1px;height:1px;opacity:0;";
      element.before(sentinel);
    });
    await button.page().locator("[data-focus-test-sentinel]").last().focus();
    await button.page().keyboard.press("Tab");
    await expect(button).toBeFocused();
    await expect(button).toHaveClass(/focus-ring-instant/);
    const focusStyle = await button.evaluate((element) => {
      const style = getComputedStyle(element);
      return {
        focusVisible: element.matches(":focus-visible"),
        transitionDuration: style.transitionDuration,
        transitionProperty: style.transitionProperty,
      };
    });
    expect(focusStyle.focusVisible).toBe(true);
    expect(focusStyle.transitionDuration).toBe("0s");
    expect(focusStyle.transitionProperty).toBe("none");
  }

  async function reset(request: APIRequestContext) {
    const response = await request.post("/__akb_mock__/reset", {
      data: { scenario: "document-edit-recovery" },
    });
    expect(response.ok()).toBeTruthy();
  }

  async function operate(
    request: APIRequestContext,
    operation: MockOperation,
    body: Record<string, unknown> = {},
  ) {
    const response = operation.method === "GET"
      ? await request.get(operation.url)
      : await request.post(operation.url, {
          data: { ...(operation.body || {}), ...body },
        });
    expect(response.ok()).toBeTruthy();
    return response.json();
  }

  test.beforeEach(async ({ request }) => {
    await reset(request);
  });

  test("round-trips Source through WYSIWYG and saves the same Markdown draft", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    const wysiwygHeadingText = "Draft from WYSIWYG";
    const sourceMarkdown = `# ${wysiwygHeadingText}`;
    const editedMarkdown = "## Source revision\n\n- [x] same draft\n\n<!-- preserved -->";
    await page.goto(recovery.identity!.start_url!);

    const wysiwyg = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(
      wysiwyg.getByRole("heading", { level: 1, name: "Recovery document", exact: true }),
    ).toBeVisible();
    await wysiwyg.fill(wysiwygHeadingText);
    await expect(
      wysiwyg.getByRole("heading", { level: 1, name: wysiwygHeadingText, exact: true }),
    ).toBeVisible();
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const source = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(source).toBeVisible();
    await expect(source).toHaveValue(sourceMarkdown);
    await expect(page.getByRole("toolbar", { name: "Text formatting" })).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Bold" })).toBeDisabled();
    await expect(page.getByRole("button", { name: "Undo" })).toBeDisabled();
    await source.fill(editedMarkdown);
    await expect(page.getByText("Draft saved locally")).toBeVisible();
    await expect(page.getByRole("button", { name: "Undo" })).toBeEnabled();
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(source).toHaveValue(sourceMarkdown);
    await page.getByRole("button", { name: "Redo" }).click();
    await expect(source).toHaveValue(editedMarkdown);

    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    const editor = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(editor).toContainText("Source revision");
    await expect(editor).toContainText("same draft");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("button", { name: "Save changes" })).toHaveCount(0);

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await expect(
      page.getByRole("textbox", { name: "Document body (markdown)" }),
    ).toHaveValue(editedMarkdown);
    const state = await operate(request, recovery.operations!.state);
    expect(state.document.content).toBe(editedMarkdown);
  });

  test("preserves saved reference Markdown across edit mode switches and reload", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    const savedMarkdown = [
      "# Recovery document",
      "",
      "The original body is safe to edit.",
      "",
      "[Canonical recovery][canon]",
      "",
      "<!-- preserved: recovery-fixture -->",
      "",
      "[canon]: https://example.test/canonical-existing",
    ].join("\n");
    await operate(request, recovery.operations!.remote_revision, {
      actor: "editor-b",
      title: "Recovery document",
      content: savedMarkdown,
    });
    const seededState = await operate(request, recovery.operations!.state);
    expect(seededState.document.content).toBe(savedMarkdown);

    await page.setViewportSize({ width: 1440, height: 900 });
    const readUrl = new URL(recovery.identity!.start_url!);
    readUrl.searchParams.delete("view");
    await page.goto(readUrl.toString());
    await page.getByRole("button", { name: "Edit", exact: true }).click();

    await expect(page.getByText("No changes", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();

    const modeButton = page.getByRole("button", { name: /^Editor mode:/ });
    const switchMode = async (mode: "Visual" | "Markdown") => {
      await modeButton.click();
      await page.getByRole("menuitemradio", { name: mode, exact: true }).click();
    };
    const desktopVisualBounds = await readBlockFormattingButtonBounds(page);
    await modeButton.click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const source = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(source).toHaveValue(savedMarkdown);
    expectSameBlockFormattingButtonBounds(
      desktopVisualBounds,
      await readBlockFormattingButtonBounds(page),
    );
    await modeButton.click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    await expect(page.getByText("No changes", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();

    await page.setViewportSize({ width: 390, height: 844 });
    const narrowVisualBounds = await readBlockFormattingButtonBounds(page);
    await switchMode("Markdown");
    expectSameBlockFormattingButtonBounds(
      narrowVisualBounds,
      await readBlockFormattingButtonBounds(page),
    );
    await switchMode("Visual");
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.reload();
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await expect(
      page.getByRole("textbox", { name: "Document body (markdown)" }),
    ).toHaveValue(savedMarkdown);
    await expect(page.getByText("No changes", { exact: true })).toBeVisible();
  });

  test("tabs through editable task checkboxes and code regions without changing list structure", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    const markdown = [
      "# Keyboard controls",
      "",
      "- [ ] TASK_PARENT_AKB330",
      "  - [x] TASK_NESTED_AKB330",
      "- [ ] TASK_POINTER_AKB330",
      "",
      "```text",
      "keyboard_code_AKB330_".repeat(12),
      "```",
    ].join("\n");

    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const source = page.getByRole("textbox", { name: "Document body (markdown)" });
    await source.fill(markdown);
    await expect(page.getByText("Draft saved locally")).toBeVisible();
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();

    const editor = page.getByRole("textbox", { name: "Document body (markdown)" });
    const parent = editor.getByRole("checkbox", { name: "Task item checkbox for TASK_PARENT_AKB330", exact: true });
    const nested = editor.getByRole("checkbox", { name: "Task item checkbox for TASK_NESTED_AKB330", exact: true });
    const pointer = editor.getByRole("checkbox", { name: "Task item checkbox for TASK_POINTER_AKB330", exact: true });
    const code = editor.getByRole("region", { name: "Scrollable text code block", exact: true });

    await expect(parent).toBeVisible();
    await expect(code).toBeVisible();
    await editor.focus();
    await expect(editor).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(parent).toBeFocused();
    await page.keyboard.press(" ");
    await expect(parent).toBeChecked();
    await expect(parent).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(nested).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(pointer).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(code).toBeFocused();

    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await expect(source).toHaveValue(/- \[x\] TASK(?:\\)?_PARENT(?:\\)?_AKB330/);
    await expect(source).toHaveValue(/- \[x\] TASK(?:\\)?_NESTED(?:\\)?_AKB330/);
    await expect(source).toHaveValue(/- \[ \] TASK(?:\\)?_POINTER(?:\\)?_AKB330/);
  });

  test("creates a Source draft and reopens the saved document", async ({ page, request }) => {
    const recovery = await fixture(request);
    const title = "Source created note";
    const sourceMarkdown = "## Created from Source\n\n- [x] persisted\n\n<!-- fixture preservation -->";
    await page.goto("/vault/fixture/doc/new?collection=notes");
    await expect(page.getByRole("heading", { name: "New document" })).toBeVisible();
    await page.getByRole("textbox", { name: "Title *" }).fill(title);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();

    const source = page.getByRole("textbox", { name: /Markdown source/ });
    await expect(page.getByRole("toolbar", { name: "Text formatting" })).toHaveCount(1);
    await expect(page.getByRole("button", { name: "Bold" })).toBeDisabled();
    await source.fill(sourceMarkdown);
    await expect(source).toHaveValue(sourceMarkdown);
    await expect(page.getByRole("button", { name: "Undo" })).toBeEnabled();
    await page.getByRole("button", { name: "Undo" }).click();
    await expect(source).toHaveValue("");
    await page.getByRole("button", { name: "Redo" }).click();
    await expect(source).toHaveValue(sourceMarkdown);

    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    await expect(page.getByRole("textbox", { name: /Content/ })).toContainText("Created from Source");
    await page.getByRole("button", { name: "Create document" }).click();
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    await expect(page.getByText("persisted", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await expect(
      page.getByRole("textbox", { name: "Document body (markdown)" }),
    ).toHaveValue(sourceMarkdown);
    const state = await operate(request, recovery.operations!.state);
    expect(state.created_documents).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ title, content: sourceMarkdown, path: "notes/source-created-note.md" }),
      ]),
    );
  });

  test("keeps a dirty body through refetch and reports a revision conflict", async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem("akb.vaultRailWidth.v2", "320");
      localStorage.setItem("akb.treeWidth.v2", "270");
    });
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const source = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(source).toBeVisible();
    await source.fill("Local draft before another editor saves");

    await operate(request, recovery.operations!.remote_revision, {
      actor: "editor-b",
      title: "Remote revision",
      content: "Remote editor body",
    });
    await operate(request, recovery.operations!.refetch);
    await expect(source).toHaveValue("Local draft before another editor saves");

    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    const editor = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(editor).toContainText("Local draft before another editor saves");
    await page.getByRole("button", { name: "Save changes" }).click();
    const conflict = page
      .getByRole("alert")
      .filter({ hasText: "This document changed on the server" });
    await expect(conflict).toBeVisible();
    await expect(conflict).toContainText("saving it will replace the body now on the server");
    const latestLink = conflict.getByRole("link", { name: /Open latest version/ });
    await expect(latestLink).toHaveAttribute("target", "_blank");
    expect(new URL(page.url()).pathname).toBe(await latestLink.getAttribute("href"));
    const actionStyles = await conflict.getByRole("button").evaluateAll((buttons) =>
      buttons.map((button) => getComputedStyle(button).whiteSpace),
    );
    expect(actionStyles.every((whiteSpace) => whiteSpace === "nowrap")).toBe(true);
    for (const width of [320, 634, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      await expect
        .poll(async () =>
          page.evaluate(
            () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
          ),
        )
        .toBe(true);
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await expectInstantKeyboardFocus(
      conflict.getByRole("button", { name: "Apply draft to latest" }),
    );

    await page.getByRole("button", { name: "Apply draft to latest" }).click();
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("button", { name: "Save changes" })).toHaveCount(0);
    await expect(page.getByText("This document changed on the server")).toHaveCount(0);
  });

  test("keeps a failed save draft across reload, retries an image, and claims it on success", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const source = page.getByRole("textbox", { name: "Document body (markdown)" });
    await source.fill("Draft retained after a retryable server failure");
    await expect(page.getByText("Draft saved locally")).toBeVisible();
    await operate(request, recovery.operations!.retryable_save_failure);
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("The server hit an error while saving. Please retry.")).toBeVisible();

    await page.reload();
    await expect(page.getByText("Local draft restored")).toBeVisible();
    const editor = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(editor).toContainText("Draft retained after a retryable server failure");

    const input = page.getByTestId("markdown-editor").locator('input[type="file"]');
    await operate(request, recovery.operations!.retryable_upload_failure);
    await input.setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    await expect(page.getByText("Image upload failed")).toBeVisible();
    await page.getByRole("button", { name: "Retry" }).click();
    await expect(page.getByRole("button", { name: /Remove image: recovery/ })).toBeVisible();

    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("This document changed on the server")).toHaveCount(0);
    await expect
      .poll(
        async () => {
          const state = await operate(request, recovery.operations!.state);
          return state.assets.some((asset: { status: string }) => asset.status === "claimed");
        },
        { timeout: 5_000 },
      )
      .toBe(true);
  });

  test("makes expiry and explicit draft discard observable without storage access", async ({
    page,
    request,
  }) => {
    const draftTitle = "AC7-TITLE-248";
    const markerOne = "AC7-ORIGINAL-ONE-248";
    const markerTwo = "AC7-ORIGINAL-TWO-248";
    const draftBody = `${markerOne}\n\n${markerTwo}\n`;
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("textbox", { name: "Document title" }).fill(draftTitle);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const editor = page.getByRole("textbox", { name: "Document body (markdown)" });
    await editor.fill(draftBody);
    await expect(page.getByText("Draft saved locally")).toBeVisible();
    await operate(request, recovery.operations!.expire_draft);
    await page.waitForTimeout(500);
    let beforeUnloadAccepted = false;
    page.once("dialog", async (dialog) => {
      expect(dialog.type()).toBe("beforeunload");
      beforeUnloadAccepted = true;
      await dialog.accept();
    });
    await page.reload();
    expect(beforeUnloadAccepted).toBe(true);
    await page.waitForTimeout(3_000);
    await expect(page.getByRole("textbox", { name: "Document title" })).toHaveValue(draftTitle);
    await expect(editor).toContainText(markerOne);
    await expect(editor).toContainText(markerTwo);
    await expect(page.getByText("Local draft restored")).toHaveCount(0);
    await expect(page.getByText("This draft has expired")).toBeVisible();
    await expect(page.getByText(/attached images are not guaranteed/)).toBeVisible();
    const expiredCopy = page.getByRole("button", { name: "Copy expired Markdown" });
    await expect(expiredCopy).toBeVisible();
    await expectInstantKeyboardFocus(expiredCopy);
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"], {
      origin: new URL(page.url()).origin,
    });
    await expiredCopy.click();
    await expect
      .poll(async () => page.evaluate(() => navigator.clipboard.readText()))
      .toBe(draftBody);
    await page.evaluate(() => {
      const target = document.createElement("textarea");
      target.dataset.clipboardPasteTarget = "true";
      target.style.cssText = "position:fixed;left:0;top:0;width:240px;height:40px;";
      document.body.append(target);
    });
    const pasteTarget = page.locator("[data-clipboard-paste-target]");
    await pasteTarget.focus();
    await pasteTarget.press(process.platform === "darwin" ? "Meta+V" : "Control+V");
    await expect(pasteTarget).toHaveValue(draftBody);

    await page.getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("button", { name: "Discard changes" }).click();
    // The editor shows the body's own top heading until the read view replaces
    // it. Only the read view has a button named exactly "Edit"; a looser match
    // also finds the editor's "Editor mode" button.
    await expect(page.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Recovery document", level: 1, exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Edit", exact: true }).click();
    await expect(page.getByRole("textbox", { name: "Document title" })).toHaveValue("Recovery document");
    const reopenedEditor = page.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(reopenedEditor).toContainText("The original body is safe to edit.");
    await expect(reopenedEditor).not.toContainText(markerOne);
    await expect(reopenedEditor).not.toContainText(markerTwo);
    await expect(page.getByText("This draft has expired")).toHaveCount(0);
    const state = await operate(request, recovery.operations!.state);
    expect(state.scenario).toBe("document-edit-recovery");
  });

  // Two pages of one browser context are two tabs of one profile: they share
  // localStorage, where drafts live, and each has its own sessionStorage,
  // where the tab identity lives.
  test("another tab saving without a shared image keeps the upload", async ({ page, request }) => {
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await page
      .getByRole("textbox", { name: "Document body (markdown)" })
      .fill("Text the first tab wrote before attaching an image");
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    const firstTabImage = page.getByRole("button", { name: /Remove image: recovery/ });
    await expect(firstTabImage).toBeVisible();
    await expect(page.getByText("Draft saved locally")).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
      status: string;
    }>;
    expect(uploaded).toHaveLength(1);
    expect(uploaded[0].status).toBe("unclaimed");
    const assetId = uploaded[0].id;
    // The notice may still be the one from the text typed earlier, so wait for
    // the stored draft that carries the image before another tab reads it.
    await expect
      .poll(() =>
        page.evaluate(
          (id) => Object.values(localStorage).some((value) => value.includes(id)),
          assetId,
        ),
      )
      .toBe(true);

    const second = await page.context().newPage();
    const deleteRequests: string[] = [];
    second.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await second.goto(recovery.identity!.start_url!);
    await expect(second.getByText("Local draft restored")).toBeVisible();
    const secondTabImage = second.getByRole("button", { name: /Remove image: recovery/ });
    await secondTabImage.click();
    await expect(secondTabImage).toHaveCount(0);
    await second.getByRole("button", { name: "Save changes" }).click();
    await expect(second.getByRole("button", { name: "Save changes" })).toHaveCount(0);
    await expect(second.getByRole("button", { name: "Edit", exact: true })).toBeVisible();

    // Any delete would be sent while the save completes, before the read view
    // is shown, so a request would have been sent by now.
    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);
    const afterSave = await operate(request, recovery.operations!.state);
    expect(afterSave.document.content).not.toContain(assetId);
    expect(afterSave.assets).toEqual([expect.objectContaining({ id: assetId, status: "unclaimed" })]);
    await expect(firstTabImage).toBeVisible();
    expect(
      await page.evaluate(
        async (url) => (await fetch(url, { cache: "no-store" })).status,
        `/api/assets/${assetId}`,
      ),
    ).toBe(200);

    // The first tab is still editing, so its draft outlives the other tab's
    // save and a reload brings the unsaved work back.
    page.once("dialog", (dialog) => void dialog.accept());
    await page.reload();
    await expect(page.getByText("Local draft restored")).toBeVisible();
    await expect(firstTabImage).toBeVisible();
  });

  test("discarding a draft restored from a closed tab does not bring it back", async ({
    page,
    request,
  }) => {
    const draftBody = "Draft left behind by a tab that was closed";
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await page.getByRole("textbox", { name: "Document body (markdown)" }).fill(draftBody);
    await expect(page.getByText("Draft saved locally")).toBeVisible();
    const second = await page.context().newPage();
    // Closing a page does not run the application's unmount cleanup, the same
    // as closing a real tab.
    await page.close();

    await second.goto(recovery.identity!.start_url!);
    await expect(second.getByText("Local draft restored")).toBeVisible();
    const editor = second.getByRole("textbox", { name: "Document body (markdown)" });
    await expect(editor).toContainText(draftBody);
    await second.getByRole("button", { name: "Cancel" }).click();
    await second.getByRole("button", { name: "Discard changes" }).click();
    await expect(second.getByRole("button", { name: "Edit", exact: true })).toBeVisible();

    await second.goto(recovery.identity!.start_url!);
    await expect(editor).toContainText("The original body is safe to edit.");
    await expect(editor).not.toContainText(draftBody);
    await expect(second.getByText("Local draft restored")).toHaveCount(0);
  });

  test("discarding a restored copy keeps the other tab's upload", async ({ page, request }) => {
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await page
      .getByRole("textbox", { name: "Document body (markdown)" })
      .fill("Text the first tab wrote before attaching an image");
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    const firstTabImage = page.getByRole("button", { name: /Remove image: recovery/ });
    await expect(firstTabImage).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
    }>;
    expect(uploaded).toHaveLength(1);
    const assetId = uploaded[0].id;
    await expect
      .poll(() =>
        page.evaluate(
          (id) => Object.values(localStorage).some((value) => value.includes(id)),
          assetId,
        ),
      )
      .toBe(true);

    const second = await page.context().newPage();
    const deleteRequests: string[] = [];
    second.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await second.goto(recovery.identity!.start_url!);
    await expect(second.getByText("Local draft restored")).toBeVisible();
    await expect(second.getByRole("button", { name: /Remove image: recovery/ })).toBeVisible();
    await second.getByRole("button", { name: "Cancel" }).click();
    await second.getByRole("button", { name: "Discard changes" }).click();
    await expect(second.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
    // The renders that follow the discard are where a delete would be sent.
    await second.waitForTimeout(500);

    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);
    const afterDiscard = await operate(request, recovery.operations!.state);
    expect(afterDiscard.assets).toEqual([
      expect.objectContaining({ id: assetId, status: "unclaimed" }),
    ]);
    await expect(firstTabImage).toBeVisible();
  });

  test("leaving a restored copy edited back to the saved text keeps the draft it came from", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await page
      .getByRole("textbox", { name: "Document body (markdown)" })
      .fill("Draft left behind by a tab that was closed");
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    await expect(page.getByRole("button", { name: /Remove image: recovery/ })).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
    }>;
    expect(uploaded).toHaveLength(1);
    const assetId = uploaded[0].id;
    // The stored draft carries the saved text it was started from.
    const draftBase = () =>
      page.evaluate((id) => {
        const stored = Object.values(localStorage).find((value) => value.includes(id));
        return stored ? (JSON.parse(stored).baseBody as string) : null;
      }, assetId);
    await expect.poll(draftBase).not.toBeNull();
    const savedBody = (await draftBase())!;
    const second = await page.context().newPage();
    await page.close();

    const deleteRequests: string[] = [];
    second.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await second.goto(recovery.identity!.start_url!);
    await expect(second.getByText("Local draft restored")).toBeVisible();
    await second.getByRole("button", { name: /^Editor mode:/ }).click();
    await second.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    const editor = second.getByRole("textbox", { name: "Document body (markdown)" });
    await editor.fill(savedBody);
    await expect(second.getByText("No changes", { exact: true })).toBeVisible();
    // Nothing in this tab differs from the saved text, so Cancel does not
    // ask. The draft it came from may belong to a tab that is still open,
    // so it stays, with its upload.
    await second.getByRole("button", { name: "Cancel" }).click();
    await expect(second.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
    await expect(second.getByRole("button", { name: "Discard changes" })).toHaveCount(0);

    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);
    await second.goto(recovery.identity!.start_url!);
    await expect(second.getByText("Local draft restored")).toBeVisible();
    await expect(second.getByRole("button", { name: /Remove image: recovery/ })).toBeVisible();
  });

  test("undo brings back an image removed from an otherwise unchanged document", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    const deleteRequests: string[] = [];
    page.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await page.goto(recovery.identity!.start_url!);
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    const image = page.getByRole("button", { name: /Remove image: recovery/ });
    await expect(image).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
    }>;
    expect(uploaded).toHaveLength(1);
    const assetId = uploaded[0].id;

    await image.click();
    await expect(image).toHaveCount(0);
    // The body equals the saved text again, so no draft is left to store.
    await expect(page.getByText("No changes", { exact: true })).toBeVisible();
    await page.getByRole("textbox", { name: "Document body (markdown)" }).focus();
    await page.keyboard.press("ControlOrMeta+z");
    await expect(image).toBeVisible();

    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);
    const afterUndo = await operate(request, recovery.operations!.state);
    expect(afterUndo.assets).toEqual([
      expect.objectContaining({ id: assetId, status: "unclaimed" }),
    ]);
    expect(
      await page.evaluate(
        async (url) => (await fetch(url, { cache: "no-store" })).status,
        `/api/assets/${assetId}`,
      ),
    ).toBe(200);
  });

  test("undo brings back an image replaced by another upload", async ({ page, request }) => {
    const recovery = await fixture(request);
    const deleteRequests: string[] = [];
    page.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await page.goto(recovery.identity!.start_url!);
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    const image = page.getByRole("button", { name: /Remove image: recovery/ });
    await expect(image).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
    }>;
    expect(uploaded).toHaveLength(1);
    const assetId = uploaded[0].id;

    const chooser = page.waitForEvent("filechooser");
    await page.getByRole("button", { name: /^Replace image/ }).click();
    await (await chooser).setFiles({
      name: "replacement.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    const replacement = page.getByRole("button", { name: /Remove image: replacement/ });
    await expect(replacement).toBeVisible();
    await expect(image).toHaveCount(0);

    await page.getByRole("textbox", { name: "Document body (markdown)" }).focus();
    await page.keyboard.press("ControlOrMeta+z");
    await expect(image).toBeVisible();
    await expect(page.getByRole("img", { name: "recovery" })).toBeVisible();
    await expect(page.getByText("Image unavailable")).toHaveCount(0);
    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);

    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByRole("button", { name: "Save changes" })).toHaveCount(0);
    const afterSave = await operate(request, recovery.operations!.state);
    expect(afterSave.document.content).toContain(assetId);
  });

  test("discarding an edit leaves its own upload to the server's expiry", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    const deleteRequests: string[] = [];
    page.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await page.goto(recovery.identity!.start_url!);
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    await expect(page.getByRole("button", { name: /Remove image: recovery/ })).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
    }>;
    expect(uploaded).toHaveLength(1);
    const assetId = uploaded[0].id;

    await page.getByRole("button", { name: "Cancel", exact: true }).first().click();
    await page.getByRole("button", { name: "Discard changes" }).click();

    // The renders that follow the discard are where a delete would be sent.
    await expect(page.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);
    const afterDiscard = await operate(request, recovery.operations!.state);
    expect(afterDiscard.assets).toEqual([
      expect.objectContaining({ id: assetId, status: "unclaimed" }),
    ]);
  });

  // A browser's Duplicate Tab copies sessionStorage, so the copy has the tab
  // identity of the tab it was made from and restores that tab's own draft.
  test("discarding in a duplicated tab keeps the upload the original tab shows", async ({
    page,
    request,
  }) => {
    const recovery = await fixture(request);
    await page.goto(recovery.identity!.start_url!);
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Markdown", exact: true }).click();
    await page
      .getByRole("textbox", { name: "Document body (markdown)" })
      .fill("Text the original tab wrote before attaching an image");
    await page.getByRole("button", { name: /^Editor mode:/ }).click();
    await page.getByRole("menuitemradio", { name: "Visual", exact: true }).click();
    await page.getByTestId("markdown-editor").locator('input[type="file"]').setInputFiles({
      name: "recovery.png",
      mimeType: "image/png",
      buffer: ONE_PIXEL_PNG,
    });
    const originalTabImage = page.getByRole("button", { name: /Remove image: recovery/ });
    await expect(originalTabImage).toBeVisible();
    const uploaded = (await operate(request, recovery.operations!.state)).assets as Array<{
      id: string;
    }>;
    expect(uploaded).toHaveLength(1);
    const assetId = uploaded[0].id;
    await expect
      .poll(() =>
        page.evaluate(
          (id) => Object.values(localStorage).some((value) => value.includes(id)),
          assetId,
        ),
      )
      .toBe(true);
    const tabId = await page.evaluate(() => sessionStorage.getItem("akb:document-edit-tab-id"));
    expect(tabId).toBeTruthy();

    const duplicate = await page.context().newPage();
    await duplicate.addInitScript(
      (id) => sessionStorage.setItem("akb:document-edit-tab-id", id),
      tabId!,
    );
    const deleteRequests: string[] = [];
    duplicate.on("request", (sent) => {
      if (sent.method() === "DELETE") deleteRequests.push(sent.url());
    });
    await duplicate.goto(recovery.identity!.start_url!);
    await expect(duplicate.getByText("Local draft restored")).toBeVisible();
    await expect(duplicate.getByRole("button", { name: /Remove image: recovery/ })).toBeVisible();
    await duplicate.getByRole("button", { name: "Cancel", exact: true }).click();
    await duplicate.getByRole("button", { name: "Discard changes" }).click();
    await expect(duplicate.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
    // The renders that follow the discard are where a delete would be sent.
    await duplicate.waitForTimeout(500);

    expect(deleteRequests.filter((url) => url.includes(assetId))).toEqual([]);
    const afterDiscard = await operate(request, recovery.operations!.state);
    expect(afterDiscard.assets).toEqual([
      expect.objectContaining({ id: assetId, status: "unclaimed" }),
    ]);
    await expect(originalTabImage).toBeVisible();
    expect(
      await page.evaluate(
        async (url) => (await fetch(url, { cache: "no-store" })).status,
        `/api/assets/${assetId}`,
      ),
    ).toBe(200);
  });
});
