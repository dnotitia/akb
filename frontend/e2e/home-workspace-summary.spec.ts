import { expect, test, type Page } from "@playwright/test";

// The real-mode CI runtime runs these browser-owned HTTP fixtures. MSW owns
// responses in mock mode and would bypass page.route's authenticated fixtures.
test.skip(process.env.AKB_FE_E2E_MODE === "mock", "Uses isolated authenticated HTTP fixtures.");

async function fixture(page: Page, dark = false) {
  const userId = "00000000-0000-4000-8000-000000000001";
  const tokenId = "00000000-0000-4000-8000-000000000002";
  const state = {
    legacy: false, vaults: 20, tokens: 0, summaries: 0, details: 0,
    authGate: null as Promise<void> | null,
    directoryGate: null as Promise<void> | null,
    summaryGate: null as Promise<void> | null,
  };
  await page.addInitScript(({ dark }) => {
    localStorage.setItem("akb_token", "home-summary-isolated-fixture");
    localStorage.setItem("akb_theme", dark ? "dark" : "light");
  }, { dark });
  await page.route("**/health/vault/**", route => route.fulfill({ json: { vector_store: { backfill: { upsert: { pending: 0 } } } } }));
  await page.route("**/api/v1/**", route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path.endsWith("/auth/config")) return route.fulfill({ json: { schema_version: 2, auth_mode: "local", local_auth: { enabled: true }, keycloak: { enabled: false, browser_session_ready: false }, providers: [], mcp_oauth: { enabled: false } } });
    if (path.endsWith("/auth/me")) return Promise.resolve(state.authGate).then(() => route.fulfill({ json: { user_id: userId, username: "reviewer", display_name: "임근우", email: "review@example.invalid", is_admin: false, auth_method: "local" } }));
    if (path.endsWith("/auth/tokens/capabilities")) return route.fulfill({ json: {
      contract_version: 1, user_id: userId, name_max_length: 255,
      permission_presets: [["read"], ["read", "write"]], expiration_modes: ["none", "days", "absolute"],
      vault_scope_semantics: "write_restriction_sql_read_write",
    } });
    if (path.endsWith("/auth/tokens/issuance") && route.request().method() === "POST") {
      const request = route.request().postDataJSON();
      expect(request).toEqual({ contract_version: 1, expected_user_id: userId,
        name: "Example work laptop", scopes: ["read", "write"], vault_scope: null });
      state.tokens++;
      return route.fulfill({ json: {
        contract_version: 1, user_id: userId, token_id: tokenId, name: "Example work laptop",
        token: "akb_isolated_secret_save_before_closing", prefix: "akb_isolated", key_class: "pat",
        scopes: ["read", "write"], vault_scope: null, expires_at: null, issued_at: new Date().toISOString(),
      } });
    }
    if (path.endsWith("/auth/tokens")) {
      expect(route.request().method()).toBe("GET");
      return route.fulfill({ json: { tokens: state.tokens ? [{ token_id: tokenId, name: "Existing" }] : [] } });
    }
    if (path.endsWith("/my/workspace-summary")) {
      state.summaries++;
      return Promise.resolve(state.summaryGate).then(() => state.legacy ? route.fulfill({ status: 404, json: { detail: "Not found" } })
        : route.fulfill({ json: { version: 1, scope: "accessible", observed_at: new Date().toISOString(), vault_count: state.vaults, document_count: state.vaults ? 1284 : 0, table_count: state.vaults ? 12 : 0, file_count: state.vaults ? 86 : 0 } }));
    }
    if (path.endsWith("/my/vaults")) return Promise.resolve(state.directoryGate).then(() => route.fulfill({ json: { vaults: Array.from({ length: state.vaults }, (_, i) => ({ id: `vault-${i}`, name: ["Product knowledge", "Research", "Engineering", "Team handbook"][i] ?? `Workspace ${i}`, role: i % 2 ? "reader" : "owner", description: ["Decisions, project notes, and release plans.", "Evidence and recommendations for upcoming work.", "Architecture and operational guides.", "People, practices, and shared context."][i] })) } }));
    if (path.endsWith("/info")) {
      state.details++;
      return route.fulfill({ json: { document_count: 21, table_count: 2, file_count: 3, role: "reader" } });
    }
    const summary = { supported: true, unread_count: 0, snapshot: "fixture", retention_days: 90 };
    if (path.endsWith("/notifications/unread-count")) return route.fulfill({ json: summary });
    if (path.endsWith("/notifications")) return route.fulfill({ json: { ...summary, category: "all", items: [] } });
    if (path.endsWith("/recent")) return route.fulfill({ json: { scope: url.searchParams.get("scope") ?? "all", changes: Array.from({ length: state.vaults ? 4 : 0 }, (_, i) => ({
      doc_id: `doc-${i}`, vault: "Product knowledge", path: `notes/update-${i}.md`, title: ["Release readiness checklist", "How we organize shared knowledge", "API integration notes", "Weekly team decisions"][i], updated_by_name: "Mina Park", changed_at: new Date().toISOString(), excerpt: "Project context and practical next steps, kept together for the team.",
    })) } });
    if (path.endsWith("/vaults/templates")) return route.fulfill({ json: [] });
    return route.fulfill({ json: { items: [], changes: [], vaults: [], results: [] } });
  });
  return state;
}

async function expectPaperHome(page: Page) {
  const surfaces = await page.evaluate(() => {
    const header = document.querySelector("header")!;
    const sidebar = document.querySelector("aside")!;
    let canvas: Element | null = document.querySelector("main");
    while (canvas && ["transparent", "rgba(0, 0, 0, 0)"].includes(getComputedStyle(canvas).backgroundColor)) {
      canvas = canvas.parentElement;
    }
    return {
      header: getComputedStyle(header).backgroundColor,
      sidebar: getComputedStyle(sidebar).backgroundColor,
      canvas: canvas && getComputedStyle(canvas).backgroundColor,
      divider: getComputedStyle(header).borderBottomWidth,
      height: header.getBoundingClientRect().height,
    };
  });
  expect(surfaces.header, "Home header should connect to the paper surface").toBe(surfaces.sidebar);
  expect(surfaces.canvas, "Home canvas should retain the same paper surface").toBe(surfaces.sidebar);
  expect(surfaces.divider).toBe("1px");
  expect(surfaces.height).toBe(56);
}

for (const width of [375, 2560]) for (const dark of [false, true]) {
  test(`Home paper surface stays stable through session loading at ${width}px ${dark ? "dark" : "light"}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const state = await fixture(page, dark);
    let release!: () => void;
    state.authGate = new Promise<void>(resolve => { release = resolve; });
    try {
      await page.goto("/");
      await expect(page.getByRole("status", { name: "Verifying session", exact: true })).toBeVisible();
      await expectPaperHome(page);
      await page.screenshot({ path: testInfo.outputPath("home-loading.png"), fullPage: true });
    } finally {
      state.authGate = null;
      release();
    }
    await expect(page.getByRole("region", { name: "Workspace summary" })).toContainText("1,284");
    await expectPaperHome(page);
    if (width >= 1024) {
      await page.getByRole("button", { name: "Collapse sidebar", exact: true }).click();
      await expect(page.getByTestId("app-sidebar")).toHaveAttribute("data-compact", "true");
      await expectPaperHome(page);
      await page.getByRole("button", { name: "Expand sidebar", exact: true }).click();
      await expectPaperHome(page);
    }
  });
}

for (const width of [375, 768, 1440, 2560]) for (const dark of [false, true]) {
  test(`Home summary and connection ${width}px ${dark ? "dark" : "light"}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: width === 768 ? 375 : 1000 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    const state = await fixture(page, dark);
    await page.goto("/");
    const totals = page.getByRole("region", { name: "Workspace summary" });
    await expect(totals).toContainText("1,284");
    await expect(totals).toContainText("20");
    const dimensions = await totals.locator("dl").evaluate(element => {
      const rows = Array.from(element.children).map(item => {
        const label = item.querySelector("dt")!.getBoundingClientRect();
        const value = item.querySelector("dd")!.getBoundingClientRect();
        return { labelBottom: label.bottom, valueTop: value.top, valueLeft: value.left, valueRight: value.right };
      });
      return { width: element.getBoundingClientRect().width, rows };
    });
    // Keep totals grouped by resource kind instead of a sentence-like baseline.
    for (const row of dimensions.rows) expect(row.valueTop - row.labelBottom).toBeGreaterThanOrEqual(4);
    expect(dimensions.width).toBeLessThanOrEqual(672);
    if (width < 640) {
      expect(dimensions.rows[2].valueTop).toBeGreaterThan(dimensions.rows[0].valueTop);
      expect(dimensions.rows[0].valueRight).toBeLessThan(dimensions.rows[1].valueLeft);
    } else {
      expect(Math.abs(dimensions.rows[0].valueTop - dimensions.rows[3].valueTop)).toBeLessThanOrEqual(1);
      expect((await totals.boundingBox())!.height).toBeLessThanOrEqual(80);
    }
    await expectPaperHome(page);
    await expect(totals.getByText("Available to you", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "View all vaults", exact: true })).toBeVisible();
    const invitation = page.getByTestId("home-connection-invitation");
    await expect(invitation).toBeVisible();
    await expect(invitation).toBeInViewport({ ratio: 1 });
    if (width >= 1024) {
      await expect(invitation.getByRole("heading", { name: "Use AKB in your AI tools" })).toBeVisible();
      expect((await invitation.boundingBox())!.width).toBeLessThanOrEqual(305);
    } else {
      await expect(invitation.getByRole("heading")).toHaveCount(0);
      expect((await invitation.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
    await expect(page.getByRole("dialog")).toHaveCount(0);
    expect(state.summaries).toBe(1);
    expect(state.details).toBeLessThanOrEqual(4);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: testInfo.outputPath("home-workspace.png"), fullPage: true });
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const footer = page.getByRole("contentinfo");
    // scrollHeight rounds to CSS pixels; the footer edge may retain a subpixel.
    await expect(footer).toBeInViewport({ ratio: 0.99 });
    await expect(footer).not.toContainText("Seahorse");
    const copyright = footer.getByText("© Dnotitia");
    const product = footer.getByText("Agent Knowledgebase");
    await expect(product).toBeVisible();
    const left = (await copyright.boundingBox())!;
    const right = (await product.boundingBox())!;
    const mainBounds = await page.getByRole("main").locator(":scope > div").evaluate(element => {
      const bounds = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return { left: bounds.left + parseFloat(style.paddingLeft), right: bounds.right - parseFloat(style.paddingRight) };
    });
    expect(left.x).toBeCloseTo(mainBounds.left, 0);
    expect(right.x + right.width).toBeCloseTo(mainBounds.right, 0);
    expect(left.y).toBeCloseTo(right.y, 0);
    const invitationBounds = (await invitation.boundingBox())!;
    for (const label of [copyright, product]) {
      await expect(label).toBeInViewport({ ratio: 1 });
      const bounds = (await label.boundingBox())!;
      expect(bounds.x + bounds.width <= invitationBounds.x || bounds.y + bounds.height <= invitationBounds.y || bounds.y >= invitationBounds.y + invitationBounds.height).toBe(true);
    }
    await page.screenshot({ path: testInfo.outputPath("home-footer.png") });
  });
}

for (const reducedMotion of ["no-preference", "reduce"] as const) {
  test(`Connection launcher clears the footer and returns to its viewport anchor (${reducedMotion})`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 700 });
    await page.emulateMedia({ reducedMotion });
    const state = await fixture(page);
    state.tokens = 1;
    await page.goto("/");
    const invitation = page.getByTestId("home-connection-invitation");
    await expect(invitation).toHaveAttribute("data-expanded", "false");
    await expect(invitation).toBeInViewport({ ratio: 1 });
    const initial = (await invitation.boundingBox())!;
    expect(700 - initial.y - initial.height).toBeCloseTo(24, 0);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    await expect(invitation).toBeInViewport({ ratio: 1 });
    await expect.poll(async () => {
      const floating = (await invitation.boundingBox())!;
      const footer = (await page.getByRole("contentinfo").boundingBox())!;
      return footer.y - floating.y - floating.height;
    }).toBeGreaterThanOrEqual(16);
    const scrolled = (await invitation.boundingBox())!;
    expect(scrolled.x).toBeCloseTo(initial.x, 0);
    await page.evaluate(() => window.scrollTo(0, 0));
    await expect.poll(async () => (await invitation.boundingBox())!.y).toBeCloseTo(initial.y, 0);
    await page.getByRole("button", { name: "Connect an AI tool", exact: true }).click();
    await expect(page.getByRole("dialog", { name: "Connect an AI tool", exact: true })).toBeVisible();
  });
}

test("Connection invitation minimizes, survives reload, and preserves a new secret", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await fixture(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Minimize connection guide" }).click();
  const launcher = page.getByRole("button", { name: "Connect an AI tool", exact: true });
  await expect(launcher).toBeFocused();
  await page.reload();
  await expect(launcher).toBeVisible();
  await expect(page.getByRole("button", { name: "Minimize connection guide" })).toHaveCount(0);
  await launcher.click();
  const dialog = page.getByRole("dialog", { name: "Connect an AI tool", exact: true });
  await expect(dialog).toBeVisible();
  await expect(page.getByTestId("home-connection-invitation")).toBeHidden();
  // The quick guide opens first; Other tools leads to the complete setup.
  await dialog.getByRole("radio", { name: "Other tools", exact: true }).locator("..").click();
  await dialog.getByRole("button", { name: "Set up another tool", exact: true }).click();
  await dialog.getByRole("button", { name: "Continue with Claude Code" }).click();
  await dialog.getByLabel("Connection key name", { exact: true }).fill("Example work laptop");
  await dialog.getByRole("button", { name: "Create connection key", exact: true }).click();
  await expect(dialog.getByText("Connection key created")).toBeVisible();
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Have you saved your connection key?" })).toBeVisible();
  await page.getByRole("button", { name: "Keep setup open" }).click();
  await expect(dialog.getByText("Connection key created")).toBeVisible();
  await dialog.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "I've saved it — close" }).click();
  await expect(dialog).toHaveCount(0);
  await expect(launcher).toBeVisible();
  await expect(launcher).toBeFocused();
});

test("Nonmodal notifications keep background actions usable; global search suspends floating chrome", async ({ page }) => {
  await fixture(page);
  await page.goto("/");
  const invitation = page.getByTestId("home-connection-invitation");
  await expect(invitation).toBeVisible();
  await page.getByRole("button", { name: /^Notifications,/ }).click();
  await expect(page.getByTestId("notification-panel")).toBeVisible();
  await expect(invitation).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(invitation).toBeVisible();
  await page.getByRole("button", { name: "Search knowledge", exact: true }).click();
  await expect(page.getByTestId("global-search-dialog")).toBeVisible();
  await expect(invitation).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(invitation).toBeVisible();
});

test("Legacy totals stay unknown; an empty workspace keeps creation primary", async ({ page }) => {
  const state = await fixture(page);
  state.legacy = true;
  await page.goto("/");
  const totals = page.getByRole("region", { name: "Workspace summary" });
  await expect(totals).toContainText("Totals unavailable");
  await expect(totals).toContainText("20");
  await expect(totals.locator("dd", { hasText: "—" })).toHaveCount(3);
  expect(state.details).toBeLessThanOrEqual(4);
  state.vaults = 0;
  await page.reload();
  // A new, empty workspace gets Connect an AI tool once, over Home.
  const guide = page.getByRole("dialog", { name: "Connect an AI tool", exact: true });
  await guide.getByRole("button", { name: "Skip for now", exact: true }).click();
  await expect(guide).toHaveCount(0);
  await expect(totals).toContainText("0");
  await expect(totals.locator("dd")).toHaveCount(1);
  await expect(page.getByRole("button", { name: "Create a vault", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Minimize connection guide" })).toHaveCount(0);
});

test("Local account foreground proof hides and refreshes totals after access changes", async ({ page }) => {
  const state = await fixture(page);
  await page.goto("/");
  const totals = page.getByRole("region", { name: "Workspace summary" });
  await expect(totals).toContainText("1,284");
  const before = state.summaries;
  let release!: () => void;
  state.authGate = new Promise<void>(resolve => { release = resolve; });
  state.vaults = 2;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await expect(totals.getByRole("status", { name: "Loading workspace totals" })).toBeVisible();
  await expect(totals).not.toContainText("1,284");
  expect(state.summaries).toBe(before);
  state.authGate = null;
  release();
  await expect(totals).toContainText("1,284");
  await expect(totals.locator("dd").first()).toHaveText("2");
  expect(state.summaries).toBe(before + 1);
});

test("Workspace totals do not wait for a slow Vault directory or refetch when it finishes", async ({ page }) => {
  const state = await fixture(page);
  let release!: () => void;
  state.directoryGate = new Promise<void>(resolve => { release = resolve; });
  await page.goto("/");
  const totals = page.getByRole("region", { name: "Workspace summary" });
  await expect(totals).toContainText("1,284");
  await expect(page.getByRole("status", { name: "Loading your vaults" })).toBeVisible();
  expect(state.summaries).toBe(1);
  expect(state.details).toBe(0);
  state.directoryGate = null;
  release();
  await expect(page.getByRole("status", { name: "Loading your vaults" })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Your vaults" }).getByRole("link", { name: /Product knowledge/ })).toBeVisible();
  expect(state.summaries).toBe(1);
});

test("Verified Vault count appears while the aggregate is slow without hiding it from screen readers", async ({ page }) => {
  const state = await fixture(page);
  let release!: () => void;
  state.summaryGate = new Promise<void>(resolve => { release = resolve; });
  await page.goto("/");
  const totals = page.getByRole("region", { name: "Workspace summary" });
  const count = totals.getByRole("definition").first();
  await expect(count).toHaveText("20");
  await expect(totals.getByLabel("Loading", { exact: true })).toHaveCount(3);
  await expect(totals.getByRole("status", { name: "Loading workspace totals" })).toHaveCount(1);
  await expect(totals).not.toContainText("Totals unavailable");
  const before = await totals.locator("dl").boundingBox();
  state.summaryGate = null;
  release();
  await expect(totals).toContainText("1,284");
  const after = await totals.locator("dl").boundingBox();
  expect(after?.height).toBeCloseTo(before!.height, 1);
  expect(state.summaries).toBe(1);
});
