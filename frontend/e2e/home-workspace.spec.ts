import { expect, test } from "@playwright/test";

test("Personal navigation imports favorites and restores a browser draft", async ({ page }, testInfo) => {
  test.skip(process.env.AKB_FE_E2E_MODE === "mock", "Uses isolated HTTP fixtures.");
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.addInitScript(() => {
    localStorage.setItem("akb_token", "personal-nav-fixture");
    localStorage.setItem("akb_theme", "light");
    localStorage.setItem("akb-vault-favorites", JSON.stringify(["team-id", "revoked-id"]));
    localStorage.setItem("akb.workspaceShortcuts.v1:personal-user", JSON.stringify([{ kind: "collection", vault: "team", path: "guides", title: "Guides" }]));
    localStorage.setItem("akb.recentDocumentViews.v1:personal-user", JSON.stringify([{ vault: "team", path: "guides/a.md", title: "Recently read guide", type: "note", viewedAt: new Date().toISOString() }]));
    localStorage.setItem("akb:document-draft:account:personal-user:team", JSON.stringify({ version: 2, userId: "personal-user", vault: "team", collection: "guides", title: "A recoverable draft", body: "Unsaved writing remains available.", type: "note", domain: "", summary: "", tags: [], assetIds: [], updatedAt: new Date().toISOString(), expiresAt: new Date(Date.now() + 86400000).toISOString() }));
  });
  await page.route("**/health/**", route => route.fulfill({ json: {} }));
  await page.route("**/api/v1/**", route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/auth/config")) return route.fulfill({ json: { schema_version: 2, auth_mode: "local", local_auth: { enabled: true }, keycloak: { enabled: false, browser_session_ready: false }, providers: [], mcp_oauth: { enabled: false } } });
    if (path.endsWith("/auth/me")) return route.fulfill({ json: { user_id: "personal-user", username: "personal", display_name: "Personal User", is_admin: false, auth_method: "local" } });
    if (path.endsWith("/vaults")) return route.fulfill({ json: { vaults: [{ id: "team-id", name: "team", role: "owner" }] } });
    if (path.endsWith("/info")) return route.fulfill({ json: { name: "team", role: "owner", document_count: 0 } });
    if (path.endsWith("/notifications/unread-count")) return route.fulfill({ json: { supported: true, unread_count: 3, snapshot: "test", retention_days: 90 } });
    return route.fulfill({ json: { tokens: [], items: [], changes: [], templates: [] } });
  });
  await page.goto("/");
  const sidebar = page.getByTestId("app-sidebar");
  await sidebar.getByRole("button", { name: "Import saved favorites" }).click();
  const confirmation = page.getByRole("dialog", { name: "Import saved favorites?" });
  await expect(confirmation.getByText("team", { exact: true })).toBeVisible();
  await confirmation.getByRole("button", { name: "Import favorites", exact: true }).click();
  await expect(sidebar.getByText("Favorites", { exact: true })).toBeVisible();
  await expect(sidebar.getByRole("navigation", { name: "Favorite vaults" }).getByRole("link", { name: "team", exact: true })).toBeVisible();
  await expect(sidebar.getByRole("link", { name: /Inbox/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Notifications, 3 unread", exact: true })).toBeVisible();
  await sidebar.locator("summary").filter({ hasText: "Recently viewed" }).click();
  await expect(sidebar.getByRole("link", { name: "Recently read guide" })).toBeVisible();
  await sidebar.locator("summary").filter({ hasText: "Pinned" }).click();
  await expect(sidebar.getByRole("link", { name: "Guides", exact: true })).toHaveAttribute("href", "/vault/team?collection=guides");
  await sidebar.getByRole("button", { name: "Help", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Help" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sidebar.getByRole("button", { name: "Help", exact: true })).toBeFocused();
  await sidebar.locator("summary").filter({ hasText: "Drafts" }).click();
  await page.screenshot({ path: testInfo.outputPath("personal-sidebar.png"), fullPage: true });
  await sidebar.getByRole("link", { name: "A recoverable draft" }).click();
  await expect(page.getByPlaceholder("Document title", { exact: true })).toHaveValue("A recoverable draft");
  const visibleBodyEditor = page
    .getByTestId("markdown-editor")
    .locator('[data-markdown-mode-panel="wysiwyg"] .ProseMirror');
  await expect(
    visibleBodyEditor.getByText("Unsaved writing remains available.", { exact: true }),
  ).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("restored-draft.png"), fullPage: true });
});

for (const width of [2560, 1440, 768, 375]) for (const dark of [false, true]) {
  test(`Home workspace ${width}px ${dark ? "dark" : "light"}`, async ({ page }, testInfo) => {
    test.skip(process.env.AKB_FE_E2E_MODE === "mock", "Uses isolated HTTP fixtures, not MSW.");
    await page.setViewportSize({ width, height: 1000 });
    await page.emulateMedia({ reducedMotion: "reduce", colorScheme: dark ? "dark" : "light" });
    const vaults = ["platform", "research", "team-handbook", "customer-knowledge"]
      .map((name, index) => ({ id: `vault-${index}`, name, role: index === 1 ? "reader" : "writer", description: ["Deployment decisions and operating guides.", "Research reports and technical comparisons.", "The team's processes, policies, and getting-started guides.", "Customer questions and product knowledge."][index] }));
    await page.addInitScript(({ vaults, dark }) => {
      localStorage.setItem("akb_token", "home-workspace-fixture");
      localStorage.setItem("akb_theme", dark ? "dark" : "light");
      localStorage.setItem("akb-vault-favorites:v2:workspace-user", JSON.stringify(vaults.map(v => v.id)));
      localStorage.setItem("akb.recentDocumentViews.v1:workspace-user", JSON.stringify(vaults.map((vault, index) => ({
        vault: vault.name, path: "guides/start.md", title: ["Production deployment and recovery checklist", "검색 품질 개선을 위한 실험 결과와 후속 계획", "Welcome to the team", "Getting started with AKB"][index],
        type: "note", viewedAt: new Date(Date.now() - index * 3600000).toISOString(),
      }))));
    }, { vaults, dark });
    let empty = false;
    await page.route("**/health/**", route => route.fulfill({ json: {} }));
    await page.route("**/api/v1/**", async route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/auth/config")) return route.fulfill({ json: { schema_version: 2, auth_mode: "local", local_auth: { enabled: true }, keycloak: { enabled: false, browser_session_ready: false }, providers: [], mcp_oauth: { enabled: false } } });
      if (path.endsWith("/auth/me")) return route.fulfill({ json: { user_id: "workspace-user", username: "fixture", display_name: "임근우", email: "fixture@example.invalid", is_admin: false, auth_method: "local" } });
      if (path.endsWith("/vaults")) return route.fulfill({ json: { vaults: empty ? [] : vaults } });
      if (path.endsWith("/info")) return route.fulfill({ json: { document_count: 24, table_count: 2, file_count: 3, role: "writer" } });
      if (path.endsWith("/recent")) return route.fulfill({ json: { scope: new URL(route.request().url()).searchParams.get("scope") || "all", next_cursor: null, changes: empty ? [] : vaults.map((vault, i) => ({
        doc_id: `doc-${i}`, title: ["Updated deployment checklist", "Research notes — retrieval quality", "Team onboarding guide", "Frequently asked questions"][i],
        vault: vault.name, path: "guides/start.md", changed_at: new Date().toISOString(), updated_by_name: "Mina Park",
        excerpt: "A short document preview helps you recognize the topic before opening it.",
      })) } });
      if (path.endsWith("/notifications/unread-count")) return route.fulfill({ json: { supported: true, unread_count: 0, snapshot: "fixture", retention_days: 90 } });
      if (path.endsWith("/vaults/templates")) return route.fulfill({ json: [] });
      return route.fulfill({ json: { tokens: [], templates: [], items: [], changes: [] } });
    });
    await page.goto("/");
    const globalVaults = width >= 1024
      ? page.getByTestId("app-sidebar").getByRole("link", { name: "Vaults", exact: true })
      : page.getByRole("navigation", { name: "Primary mobile navigation", exact: true }).getByRole("link", { name: "Vaults", exact: true });
    await expect(globalVaults).toHaveAttribute("href", "/vault");

    if (width >= 1024) {
      await expect(page.getByRole("navigation", { name: "Current page", exact: true })).toHaveText("Home");
    }
    await page.evaluate(value => document.documentElement.classList.toggle("dark", value), dark);
    const viewed = page.getByRole("region", { name: "Recently viewed" });
    const directory = page.getByRole("region", { name: "Your vaults" });
    await expect(viewed.getByRole("link")).toHaveCount(4);
    await expect(directory.getByRole("heading", { level: 3 })).toHaveCount(4);
    await expect(directory.getByText("Documents", { exact: true }).first()).toBeVisible();
    await expect(page.getByTestId("home-connection-invitation")).toHaveAttribute("data-expanded", String(width >= 1024));
    await expect(page.getByRole("button", { name: "Connect an AI tool", exact: true })).toBeVisible();
    // Check explicit minimization before sidebar focus and screenshot scrolling
    // can legitimately minimize the invitation through overlap protection.
    const connectionLauncher = page.getByRole("button", { name: "Connect an AI tool", exact: true });
    if (width >= 1024) {
      await page.getByRole("button", { name: "Minimize connection guide" }).click();
      await expect(connectionLauncher).toBeFocused();
    }
    await expect(page.getByRole("tablist", { name: "Recent updates scope" })).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Watched documents", exact: true })).toBeVisible();
    const homePaper = await page.locator("#main").evaluate(element => getComputedStyle(element.closest(".min-h-screen")!).backgroundColor);
    expect(homePaper).toBe(dark ? "rgb(18, 24, 33)" : "rgb(255, 255, 255)");
    if (width >= 1024) {
      const sidebar = page.getByTestId("app-sidebar");
      const title = page.getByRole("navigation", { name: "Current page", exact: true });
      const assertHomeAlignment = async () => {
        expect((await title.boundingBox())!.x - (await page.locator("header.app-header").boundingBox())!.x).toBe(20);
      };
      await assertHomeAlignment();
      const searchRight = (await page.locator("#global-search-trigger").boundingBox())!;
      const favorites = sidebar.getByRole("navigation", { name: "Favorite vaults" });
      await expect(favorites.getByRole("link")).toHaveCount(4);
      await sidebar.getByRole("button", { name: "Collapse favorite vaults" }).click();
      await expect(favorites).toBeHidden();
      await sidebar.getByRole("button", { name: "Expand favorite vaults" }).click();
      await expect(favorites).toBeVisible();
      const sidebarColor = dark ? "rgb(18, 24, 33)" : "rgb(255, 255, 255)";
      await expect(sidebar).toHaveCSS("background-color", sidebarColor);
      await expect(sidebar.getByRole("link", { name: /^AKB home\b/ })).toBeVisible();
      expect((await sidebar.boundingBox())!.y).toBe(0);
      const logoRow = (await sidebar.locator(":scope > div").first().boundingBox())!;
      const appHeader = (await page.locator("header.app-header").boundingBox())!;
      expect(logoRow.y + logoRow.height).toBe(appHeader.y + appHeader.height);
      expect((await page.locator("header.app-header").boundingBox())!.x).toBe(208);
      await expect(sidebar.getByRole("link", { name: "Home", exact: true })).toHaveCSS("color", dark ? "rgb(159, 212, 230)" : "rgb(0, 64, 89)");
      const search = sidebar.getByRole("link", { name: "Search", exact: true });
      await search.hover();
      await expect(search).toHaveCSS("background-color", dark ? "rgb(31, 41, 53)" : "rgb(240, 242, 245)");
      await search.focus();
      await expect(search).toBeFocused();
      await page.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
      await expect(sidebar).toHaveAttribute("data-compact", "true");
      await expect(sidebar).toHaveCSS("background-color", sidebarColor);
      await expect(sidebar.getByRole("link", { name: /^AKB home\b/ })).toBeVisible();
      await expect.poll(async () => (await page.locator("header.app-header").boundingBox())!.x).toBe(56);
      await assertHomeAlignment();
      const collapsedSearch = (await page.locator("#global-search-trigger").boundingBox())!;
      expect(collapsedSearch.x + collapsedSearch.width).toBe(searchRight.x + searchRight.width);
      await page.screenshot({ path: testInfo.outputPath("home-sidebar-collapsed.png"), fullPage: true });
      await page.getByRole("button", { name: "Expand sidebar", exact: true }).click();
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const cards = directory.locator("li");
    const first = (await cards.nth(0).boundingBox())!;
    const fourth = (await cards.nth(3).boundingBox())!;
    if (width >= 1280) {
      expect(Math.abs(first.y - fourth.y)).toBeLessThan(2);
      expect(first.width).toBeGreaterThan(200);
    } else expect(fourth.y).toBeGreaterThan(first.y);
    expect((await viewed.boundingBox())!.y).toBeLessThan((await directory.boundingBox())!.y);
    await page.screenshot({ path: testInfo.outputPath("home-workspace.png"), fullPage: true });
    await connectionLauncher.click();
    const connection = page.getByRole("dialog", { name: "Connect an AI tool" });
    // The quick guide opens first; Other tools leads to the complete setup.
    await connection.getByRole("radio", { name: "Other tools", exact: true }).locator("..").click();
    await connection.getByRole("button", { name: "Set up another tool", exact: true }).click();
    await expect(connection.getByRole("group", { name: "AI tool", exact: true })).toBeVisible();
    await connection.getByRole("button", { name: "Continue with Claude Code" }).click();
    await connection.getByRole("radio", { name: "Use an existing key" }).locator("..").click();
    await connection.getByLabel("Full connection key").fill("akb_fixture_example_only");
    await connection.getByRole("button", { name: "Check in Claude Code" }).click();
    await expect(connection.getByRole("heading", { name: "3. Check the connection" })).toBeVisible();
    await expect(connection.getByText(/This browser cannot verify/)).toBeVisible();
    await page.screenshot({ path: testInfo.outputPath("connection-setup.png"), fullPage: true });
    await page.keyboard.press("Escape");
    const closeConfirmation = page.getByRole("dialog", { name: "Leave connection setup?" });
    await expect(closeConfirmation).toBeVisible();
    await closeConfirmation.getByRole("button", { name: "Keep setup open" }).click();
    await connection.getByRole("button", { name: "Back to setup" }).click();
    await expect(connection.getByLabel("Full connection key")).toHaveValue("akb_fixture_example_only");
    await connection.getByRole("button", { name: "Close", exact: true }).click();
    await closeConfirmation.getByRole("button", { name: "Leave setup" }).click();
    await expect(connection).not.toBeVisible();
    await expect(connectionLauncher).toBeFocused();
    await expect(page.getByTestId("home-connection-invitation")).toHaveAttribute("data-expanded", "false");
    await page.addInitScript(() => {
      const key = "akb.recentDocumentViews.v1:workspace-user";
      const views = JSON.parse(localStorage.getItem(key) || "[]");
      localStorage.setItem(key, JSON.stringify(views.slice(0, 1)));
    });
    await page.reload();
    await expect(viewed.getByRole("link")).toHaveCount(1);
    await expect(page.getByRole("heading", { level: 1, name: "Home" })).toHaveClass("sr-only");
    const single = (await viewed.getByRole("link").boundingBox())!;
    expect(Math.abs(single.width - (await viewed.boundingBox())!.width)).toBeLessThan(4);
    await page.screenshot({ path: testInfo.outputPath("home-single-recent.png"), fullPage: true });
    empty = true;
    await page.reload();
    // A new, empty workspace gets Connect an AI tool once, over an unchanged Home.
    const guide = page.getByRole("dialog", { name: "Connect an AI tool", exact: true });
    // This installation has no MCP sign-in, so the guide starts with a key.
    await expect(guide.getByRole("button", { name: "Create a 30-day key", exact: true })).toBeVisible();
    await guide.getByRole("button", { name: "Skip for now", exact: true }).click();
    await expect(guide).toHaveCount(0);
    await expect(page.getByRole("heading", { name: "Create your first vault" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Recently viewed" })).toHaveCount(0);
    await page.getByRole("button", { name: "Create a vault", exact: true }).click();
    await expect(page.getByRole("dialog", { name: "Create a vault" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Create a vault", exact: true })).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: testInfo.outputPath("home-first-run.png"), fullPage: true });
    await page.goto("/settings?tab=tokens");
    await expect(page.getByRole("dialog", { name: "Settings", exact: true })).toBeVisible();
    await page.evaluate(value => document.documentElement.classList.toggle("dark", value), dark);
    await expect(page.getByRole("heading", { name: "AI connections", exact: true })).toBeVisible();
    await expect(page.getByRole("group", { name: "AI tool", exact: true })).toBeVisible();
    await expect(page.getByTestId("account-settings-dialog")).toHaveCSS("background-color", dark ? "rgb(11, 15, 20)" : "rgb(246, 247, 249)");
    if (width >= 1024) {
      const expectedNavigation = dark ? "rgb(18, 24, 33)" : "rgb(255, 255, 255)";
      await expect(page.getByTestId("app-sidebar")).toHaveCSS("background-color", expectedNavigation);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: testInfo.outputPath("settings-unchanged.png"), fullPage: true });
    if (width >= 1024) {
      empty = false;
      await page.goto("/vault/platform/search");
      const pageLocation = page.getByRole("navigation", { name: "Current page", exact: true });
      await expect(pageLocation).toHaveText("platform/Search");
      await expect(pageLocation.getByRole("link", { name: "platform" })).toHaveAttribute("href", "/vault/platform");
      await expect(page.getByRole("navigation", { name: "Breadcrumb", exact: true })).toHaveCount(0);
      const nav = page.locator("#vault-workspace-navigation");
      await expect(nav).toBeVisible();
      await page.getByRole("button", { name: "Expand sidebar", exact: true }).click();
      await expect(page.getByTestId("app-sidebar")).toHaveAttribute("data-compact", "false");
      await expect.poll(async () => (await nav.boundingBox())!.x).toBe(208);
      await page.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
      await expect.poll(async () => (await nav.boundingBox())!.x).toBe(56);
      expect((await nav.boundingBox())!.y).toBe(0);
      const switcher = nav.getByRole("button", { name: "Switch vault: platform", exact: true });
      await expect(switcher).toHaveCSS("border-top-width", "0px");
      await switcher.click();
      const picker = page.getByRole("dialog", { name: "Vaults", exact: true });
      await expect(picker.getByRole("region", { name: "Favorite vaults" }).getByRole("link", { name: "research", exact: true })).toBeVisible();
      await expect(picker.getByRole("button", { name: "Create vault", exact: true })).toBeVisible();
      await expect(picker).not.toHaveAttribute("aria-modal", "true");
      await expect(page.locator('[data-slot="dialog-overlay"]')).toHaveCount(0);
      await page.keyboard.press("Escape");
      await expect(switcher).toBeFocused();
      await page.getByRole("button", { name: "Close vault navigation", exact: true }).click();
      const open = page.getByRole("button", { name: "Open vault navigation", exact: true });
      await expect(open).toBeFocused();
      await expect(nav).toBeHidden();
      await open.click();
      await expect(nav).toBeVisible();
      await expect.poll(async () => {
        const current = (await nav.boundingBox())!;
        return Math.abs((await page.locator("header.app-header").boundingBox())!.x - (current.x + current.width + 1));
      }).toBeLessThanOrEqual(1);
      const resizer = page.getByRole("separator", { name: "Resize vault navigation" });
      await expect(resizer).toHaveCSS("width", "1px");
      const handle = (await resizer.boundingBox())!;
      await page.mouse.move(handle.x, handle.y + 140);
      await page.mouse.down();
      await page.mouse.move(handle.x + 32, handle.y + 140);
      await page.mouse.up();
      await expect.poll(async () => (await resizer.boundingBox())!.x).toBeGreaterThan(handle.x + 20);
      await page.screenshot({ path: testInfo.outputPath("vault-full-height-navigation.png"), fullPage: true });
      await expect(page.getByRole("navigation", { name: "Vault sections", exact: true })).toHaveCount(0);
      await pageLocation.getByRole("link", { name: "platform", exact: true }).click();
      const pages = page.getByRole("navigation", { name: "Vault pages", exact: true });
      await expect(pages.getByRole("link")).toHaveCount(4);
      await expect(pages.getByRole("link", { name: "Settings", exact: true })).toHaveAttribute("href", "/vault/platform/settings");
      await expect(page.getByRole("button", { name: "Add content", exact: true })).toHaveCount(1);
      await switcher.click();
      await picker.getByRole("link", { name: "research", exact: true }).click();
      await expect(page).toHaveURL(/\/vault\/research$/);
      await expect(nav).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await globalVaults.click();
      await expect(page).toHaveURL(/\/vault$/);
      await expect(page.getByRole("dialog", { name: "Vaults", exact: true })).toHaveCount(0);
      await expect(nav).toBeVisible();
      await expect(nav.getByRole("navigation", { name: "Vaults", exact: true })).toBeVisible();
      await expect.poll(async () => {
        const current = (await nav.boundingBox())!;
        return Math.abs((await page.locator("header.app-header").boundingBox())!.x - (current.x + current.width + 1));
      }).toBeLessThanOrEqual(1);
      await page.screenshot({ path: testInfo.outputPath("vault-unselected-lines.png"), fullPage: true });
    } else {
      await page.keyboard.press("Escape");
      await globalVaults.click();
      await expect(page).toHaveURL(/\/vault$/);
      // This branch retains the empty-directory fixture from the first-run flow.
      await expect(page.getByRole("heading", { name: "Create your first vault.", exact: true })).toBeVisible();
      await expect(page.getByRole("dialog", { name: "Vaults", exact: true })).toHaveCount(0);
    }
  });
}
