import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Outlet, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import HomePage from "@/pages/home";
import { CurrentUserProvider } from "@/contexts/current-user-context";
import { recordRecentDocumentView } from "@/lib/recent-document-views";
import { getWorkspaceSummary } from "@/lib/workspace-summary";
import {
  createPAT,
  getAuthConfig,
  getRecent,
  getVaultInfo,
  listPATs,
  listVaults,
} from "@/lib/api";

vi.mock("@/lib/api", async () => ({
  ...await vi.importActual<typeof import("@/lib/api")>("@/lib/api"),
  createPAT: vi.fn(),
  createVault: vi.fn(),
  listVaultTemplates: vi.fn().mockResolvedValue([]),
  getAuthConfig: vi.fn(),
  getRecent: vi.fn(),
  getVaultInfo: vi.fn(),
  listPATs: vi.fn(),
  listVaults: vi.fn(),
}));
vi.mock("@/lib/workspace-summary", async () => ({
  ...await vi.importActual<typeof import("@/lib/workspace-summary")>("@/lib/workspace-summary"),
  getWorkspaceSummary: vi.fn(),
}));

const createPATMock = vi.mocked(createPAT);
const getAuthConfigMock = vi.mocked(getAuthConfig);
const getRecentMock = vi.mocked(getRecent);
const getVaultInfoMock = vi.mocked(getVaultInfo);
const listPATsMock = vi.mocked(listPATs);
const listVaultsMock = vi.mocked(listVaults);

const VAULTS = [
  {
    id: "vault-1",
    name: "platform",
    description: "Platform decisions and runbooks.",
    role: "owner",
    status: "active",
  },
  {
    id: "vault-2",
    name: "research",
    description: "Shared research notes.",
    role: "reader",
    status: "active",
  },
] as const;

const CURRENT_USER = {
  user_id: "user-home",
  username: "home-user",
  email: "home@example.com",
  display_name: "Home User",
  is_admin: false,
  auth_method: "local",
  key_class: null,
};

function TestLayout() {
  return (
    <CurrentUserProvider user={CURRENT_USER}>
      <Outlet context={{ indexingStatus: null }} />
    </CurrentUserProvider>
  );
}

function renderPage(path = "/") {
  return render(
    <QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<TestLayout />}>
          <Route path="/" element={<HomePage />} />
          {/* The Settings route renders Home behind its dialog. */}
          <Route path="/settings" element={<HomePage />} />
        </Route>
      </Routes>
    </MemoryRouter>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(getWorkspaceSummary).mockResolvedValue({ version: 1, scope: "accessible", observed_at: "2026-09-14T00:00:00Z", vault_count: 2, document_count: 300, table_count: 10, file_count: 25 });
  createPATMock.mockResolvedValue({ token: "akb_pat_test" });
  getAuthConfigMock.mockResolvedValue({
    available: false,
    schema_version: null,
    auth_mode: null,
    local_auth: { enabled: false },
    keycloak: { enabled: false, browser_session_ready: false },
    providers: [],
    mcp_oauth: { enabled: false },
  });
  listVaultsMock.mockResolvedValue({ vaults: [...VAULTS] });
  getVaultInfoMock.mockResolvedValue({
    document_count: 3,
    table_count: 1,
    file_count: 0,
    last_activity: "2026-08-25T00:00:00Z",
  });
  getRecentMock.mockResolvedValue({
    changes: [
      {
        doc_id: "doc-1",
        vault: "platform",
        path: "runbooks/deploy.md",
        title: "Deploy runbook",
        type: "document",
        commit: "1234567890",
        changed_at: "2026-08-25T00:00:00Z",
        updated_by_name: "Mina Park",
        action: "update",
        excerpt: "Deployment checks, rollback signals, and the recovery sequence.",
      },
    ],
  });
  listPATsMock.mockResolvedValue({
    tokens: [
      {
        token_id: "token-1",
        name: "agent-token",
        prefix: "akb_pat",
        last_used_at: null,
      },
    ],
  });
});

afterEach(cleanup);

describe("Home working set", () => {
  it("keeps search global and presents Vaults, activity, summary and one floating connection entry", async () => {
    listPATsMock.mockResolvedValue({ tokens: [] });
    renderPage();

    expect(
      await screen.findByRole("heading", { level: 1, name: "Home" }),
    ).toHaveClass("sr-only");
    expect(screen.queryByText("Return to your documents and catch up on changes across your vaults.")).not.toBeInTheDocument();
    expect(screen.queryByRole("searchbox")).not.toBeInTheDocument();
    expect(screen.queryByText("Find what the team already knows.")).not.toBeInTheDocument();

    expect(screen.getByRole("heading", { name: "Your vaults" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Recent updates" })).toBeInTheDocument();
    expect(await screen.findByText(/Mina Park/)).toBeInTheDocument();
    expect(screen.getByText(/Deployment checks, rollback signals/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Hide connection guide" })).not.toBeInTheDocument();
    expect(screen.queryByText(/of 3 complete/)).not.toBeInTheDocument();
    expect(screen.queryByText("Knowledge index")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Workspace" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Finish setup" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Connect an AI tool" })).toBeInTheDocument();
    expect(await within(screen.getByRole("region", { name: "Workspace summary" })).findByText("300")).toBeInTheDocument();

    expect(screen.queryByText("Recent changes")).not.toBeInTheDocument();
    expect(screen.queryByText("Mint token")).not.toBeInTheDocument();
    expect(screen.queryByText("Client config")).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("offers a browser-local document as a compact continue-working entry", async () => {
    recordRecentDocumentView(CURRENT_USER.user_id, {
      vault: "platform",
      path: "incidents/august-review.md",
      title: "August incident review",
      type: "report",
      updatedAt: "2026-08-25T04:00:00Z",
    });

    renderPage();

    expect(
      await screen.findByRole("heading", { name: "Recently viewed" }),
    ).toBeInTheDocument();
    expect(screen.getByText("On this browser")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /August incident review/ }),
    ).toHaveAttribute(
      "href",
      "/vault/platform/doc/incidents%2Faugust-review.md",
    );
  });

  it("keeps recent updates compact when an older backend omits enrichment", async () => {
    getRecentMock.mockResolvedValue({
      changes: [
        {
          doc_id: "legacy-doc",
          vault: "platform",
          path: "legacy.md",
          title: "Legacy response",
          type: "note",
          commit: "abcdef0",
          changed_at: "2026-08-25T00:00:00Z",
        },
      ],
    });

    renderPage();

    expect(await screen.findByText("Legacy response")).toBeInTheDocument();
    expect(screen.queryByText(/updated this document/i)).toBeNull();
    expect(screen.queryByText(/^Created by /i)).toBeNull();
  });

  it("removes onboarding after an agent has actually used a token", async () => {
    listPATsMock.mockResolvedValue({
      tokens: [
        {
          token_id: "token-1",
          name: "agent-token",
          prefix: "akb_pat",
          last_used_at: "2026-08-25T01:00:00Z",
        },
      ],
    });

    renderPage();

    expect(await screen.findByRole("button", { name: "Connect an AI tool" })).toBeInTheDocument();
    expect(screen.queryByText("Agent connection active")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("heading", { name: "Use AKB with your AI tools" })).not.toBeInTheDocument();
    });
  });

  it("keeps vault creation primary and offers setup directly without an automatic dialog", async () => {
    const user = userEvent.setup();
    listVaultsMock.mockResolvedValue({ vaults: [] });
    getRecentMock.mockResolvedValue({ changes: [] });
    listPATsMock.mockResolvedValue({ tokens: [] });

    renderPage();

    expect(await screen.findByRole("button", { name: "Create a vault" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Minimize connection guide" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Connect an AI tool" }));
    expect(screen.getByRole("dialog", { name: "Connect an AI tool" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "1. Choose your AI tool" })).toBeInTheDocument();
  });

  it("caps a large favorite set and restores focus if an unpinned card leaves Home", async () => {
    const vaults = Array.from({ length: 8 }, (_, i) => ({ id: `v${i}`, name: `vault-${i}`, role: "reader" }));
    listVaultsMock.mockResolvedValue({ vaults });
    localStorage.setItem("akb-vault-favorites:v2:user-home", JSON.stringify(vaults.map(v => v.id)));
    renderPage();
    const section = screen.getByRole("region", { name: "Your vaults" });
    await screen.findByRole("heading", { name: "vault-0" });
    expect(within(section).getAllByRole("heading", { level: 3 })).toHaveLength(4);
    expect(screen.getByRole("link", { name: "View all vaults" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove vault-0 from favorites" }));
    expect(screen.queryByRole("heading", { name: "vault-0" })).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("link", { name: /View all vaults/ })).toHaveFocus());
    expect(within(section).getAllByRole("heading", { level: 3 })).toHaveLength(4);
  });

  it("does not invent absent counts or repeat generic descriptions", async () => {
    listVaultsMock.mockResolvedValue({ vaults: [{ id: "v1", name: "legacy", role: "reader" }] });
    getVaultInfoMock.mockResolvedValue({ document_count: 3 });
    renderPage();
    const card = within(await screen.findByRole("link", { name: /legacy/ }));
    await card.findByText("Documents");
    expect(card.queryByText("Tables")).not.toBeInTheDocument();
    expect(card.queryByText("Files")).not.toBeInTheDocument();
    expect(screen.queryByText(/A shared knowledge space for your team/)).not.toBeInTheDocument();
    expect(screen.getByText("Read only")).toBeInTheDocument();
    expect(getVaultInfoMock).toHaveBeenCalledTimes(1);
  });

  it("does not label a failed connection lookup as incomplete setup", async () => {
    listPATsMock.mockRejectedValue(new Error("Offline"));
    renderPage();
    expect(await screen.findByRole("button", { name: "Connect an AI tool" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Use AKB with your AI tools" })).not.toBeInTheDocument();
  });

  it("opens the AI app guide once, as a dialog over an unchanged Home, for a new account", async () => {
    getAuthConfigMock.mockResolvedValue({
      available: true, schema_version: 2, auth_mode: "sso",
      local_auth: { enabled: false }, keycloak: { enabled: true, browser_session_ready: true },
      providers: [{ provider_type: "oidc", alias: "workforce", display_name: "Company SSO", login_url: "/api/v1/auth/sso/workforce/login" }],
      mcp_oauth: { enabled: true },
    });
    listVaultsMock.mockResolvedValue({ vaults: [] });
    listPATsMock.mockResolvedValue({ tokens: [] });
    const view = renderPage();

    const dialog = await screen.findByRole("dialog", { name: "Connect an AI tool" });
    expect(within(dialog).getByRole("link", { name: "Open Claude Code" })).toBeInTheDocument();
    // Home underneath keeps its own first-run panel, orange action and launcher.
    expect(screen.getByRole("button", { name: "Create a vault", hidden: true })).toHaveClass("bg-accent-strong");
    // The launcher stays mounted; it only steps aside while a dialog is open.
    expect(screen.getByTestId("home-connection-invitation")).toHaveAttribute("aria-hidden", "true");

    await userEvent.click(within(dialog).getByRole("button", { name: "Skip for now" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Connect an AI tool" })).toBeInTheDocument();

    view.unmount();
    renderPage();
    expect(await screen.findByRole("button", { name: "Create a vault" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    // Closed is not gone: the empty vault panel reopens the same guide.
    await userEvent.click(screen.getByRole("button", { name: "ask your AI app to create it" }));
    const reopened = await screen.findByRole("dialog", { name: "Connect an AI tool" });
    expect(within(reopened).getByRole("link", { name: "Open Claude Code" })).toBeInTheDocument();
    expect(within(reopened).getByRole("button", { name: "Close" })).toBeInTheDocument();
  });

  it("does not open the AI app guide by itself behind Settings", async () => {
    getAuthConfigMock.mockResolvedValue({
      available: true, schema_version: 2, auth_mode: "sso",
      local_auth: { enabled: false }, keycloak: { enabled: true, browser_session_ready: true },
      providers: [], mcp_oauth: { enabled: true },
    });
    listVaultsMock.mockResolvedValue({ vaults: [] });
    listPATsMock.mockResolvedValue({ tokens: [] });
    renderPage("/settings");
    expect(await screen.findByRole("button", { name: "Create a vault" })).toBeInTheDocument();
    await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalled());
    expect(screen.queryByRole("dialog", { name: "Connect an AI tool" })).not.toBeInTheDocument();
  });

  it("does not open the AI app guide when the account already has vaults", async () => {
    getAuthConfigMock.mockResolvedValue({
      available: true, schema_version: 2, auth_mode: "sso",
      local_auth: { enabled: false }, keycloak: { enabled: true, browser_session_ready: true },
      providers: [], mcp_oauth: { enabled: true },
    });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Your vaults" })).toBeInTheDocument();
    await waitFor(() => expect(getAuthConfigMock).toHaveBeenCalled());
    expect(screen.queryByRole("dialog", { name: "Connect an AI tool" })).not.toBeInTheDocument();
  });

  it("keeps the dialog open in this visit to show the first vault once it appears", async () => {
    getAuthConfigMock.mockResolvedValue({
      available: true, schema_version: 2, auth_mode: "sso",
      local_auth: { enabled: false }, keycloak: { enabled: true, browser_session_ready: true },
      providers: [], mcp_oauth: { enabled: true },
    });
    listVaultsMock.mockResolvedValue({ vaults: [] });
    listPATsMock.mockResolvedValue({ tokens: [] });
    renderPage();

    fireEvent.click(await screen.findByRole("link", { name: "Open Claude Code" }));
    fireEvent.click(await screen.findByRole("link", { name: "Create my first vault" }));
    // The guide re-reads the vault directory only once it is waiting for the vault.
    await screen.findByText("Press Send. This updates when your vault appears.");
    const summaryReads = vi.mocked(getWorkspaceSummary).mock.calls.length;
    listVaultsMock.mockResolvedValue({ vaults: [{ id: "v-new", name: "home-user-notes", role: "owner", status: "active" }] });
    fireEvent(window, new Event("focus"));

    const dialog = await screen.findByRole("dialog", { name: "Your first vault is ready" });
    // The summary count is refreshed once the first vault appears, not left at zero.
    await waitFor(() => expect(vi.mocked(getWorkspaceSummary).mock.calls.length).toBeGreaterThan(summaryReads));
    expect(within(dialog).getByRole("link", { name: "Open home-user-notes" })).toHaveAttribute("href", "/vault/home-user-notes");
    // Having connected from the guide, the separate invitation never expands for this account.
    expect(localStorage.getItem("akb.homeConnectionInvitationSeen:user-home")).toBe("1");
  });

  it("opens the existing vault creation dialog from the first-run action", async () => {
    listVaultsMock.mockResolvedValue({ vaults: [] });
    renderPage();
    await userEvent.click(await screen.findByRole("button", { name: "Create a vault" }));
    expect(screen.getByRole("dialog", { name: "Create a vault" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.getByRole("button", { name: "Create a vault" })).toHaveFocus());
  });
});
