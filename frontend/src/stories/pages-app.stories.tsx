import type { Meta, StoryObj } from "@storybook/react-vite";
import { expect, within } from "storybook/test";
import { delay, http, HttpResponse } from "msw";
import {
  API,
  activePatTokens,
  adminUsers,
  currentUser,
  defaultAnyVaultInfoHandler,
  defaultVaultListHandler,
  localAuthConfig,
  nonAdminUser,
  recentChanges,
  stagedSsoAuthConfig,
  vaultHealth,
} from "./page-story-fixtures";
import { AkbRouteTree } from "./page-route-shell";

const meta = {
  title: "Pages/App",
  parameters: {
    layout: "fullscreen",
  },
} satisfies Meta;

export default meta;
type Story = StoryObj<typeof meta>;

const chromeWithTokens = [
  http.get("/health", () => HttpResponse.json(vaultHealth)),
  http.get(`${API}/auth/me`, () => HttpResponse.json(currentUser)),
  http.get(`${API}/auth/config`, () => HttpResponse.json(localAuthConfig)),
  http.get(`${API}/auth/tokens`, () => HttpResponse.json({ tokens: activePatTokens })),
];

const chromeWithUser = (user: typeof currentUser) => [
  http.get("/health", () => HttpResponse.json(vaultHealth)),
  http.get(`${API}/auth/me`, () => HttpResponse.json(user)),
  http.get(`${API}/auth/config`, () => HttpResponse.json(localAuthConfig)),
  http.get(`${API}/auth/tokens`, () => HttpResponse.json({ tokens: activePatTokens })),
];

const appHomeHandlers = [
  ...chromeWithTokens,
  defaultVaultListHandler,
  defaultAnyVaultInfoHandler,
  http.get(`${API}/recent`, () => HttpResponse.json(recentChanges)),
];

export const HomeWorkspace: Story = {
  name: "Home / workspace summary",
  parameters: {
    router: { initialEntries: ["/"] },
    msw: {
      handlers: appHomeHandlers,
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByRole("heading", { name: "Home" }),
    ).toBeInTheDocument();
    await expect(await canvas.findByText("Recent updates")).toBeInTheDocument();
    await expect(await canvas.findByText("Your vaults")).toBeInTheDocument();
    await expect(await canvas.findByRole("link", { name: "View all vaults" })).toBeInTheDocument();
    await expect(canvas.queryByRole("button", { name: "Show more vaults" })).not.toBeInTheDocument();
    await expect(await within(document.body).findByRole("button", { name: "Connect an AI tool" })).toBeInTheDocument();
    await expect(await canvas.findByRole("navigation", { name: "Workspace navigation" })).toBeInTheDocument();
    await expect(canvas.queryByRole("navigation", { name: "Vaults" })).not.toBeInTheDocument();
  },
};

const expandableRecent = Array.from({ length: 16 }, (_, index) => ({
  ...recentChanges.changes[index % recentChanges.changes.length],
  doc_id: `d-expand-${index + 1}`,
  title: `Expandable change ${index + 1}`,
  changed_at: new Date(Date.UTC(2026, 6, 6, 4, 12 - index)).toISOString(),
}));

export const HomeRecentExpandable: Story = {
  name: "Home / recent show more",
  parameters: {
    router: { initialEntries: ["/"] },
    msw: {
      handlers: [
        ...chromeWithTokens,
        defaultVaultListHandler,
        defaultAnyVaultInfoHandler,
        http.get(`${API}/recent`, ({ request }) => {
          const params = new URL(request.url).searchParams;
          if (params.get("scope") === "watching") {
            return HttpResponse.json({ scope: "watching", changes: [] });
          }
          const page = params.get("cursor") === "page-2" ? expandableRecent.slice(6, 12) : expandableRecent.slice(0, 6);
          return HttpResponse.json({
            scope: "all",
            changes: page,
            next_cursor: params.get("cursor") === "page-2" ? null : "page-2",
          });
        }),
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(await canvas.findByText("Expandable change 6")).toBeInTheDocument();
    await expect(canvas.queryByText("Expandable change 7")).not.toBeInTheDocument();
    const showMore = await canvas.findByRole("button", { name: "Show more" });
    await expect(showMore).toBeEnabled();
  },
};

const patCapabilities = http.get(`${API}/auth/tokens/capabilities`, () => HttpResponse.json({
  contract_version: 1, user_id: "00000000-0000-0000-0000-000000000001", name_max_length: 255,
  permission_presets: [["read"], ["read", "write"]], expiration_modes: ["none", "days", "absolute"],
  vault_scope_semantics: "write_restriction_sql_read_write",
}));

// The first-run dialog opens once per account; start each story as a new visit.
function forgetFirstRunGuide() {
  try {
    Object.keys(localStorage).filter(key => key.startsWith("akb.homeFirstRunGuideSeen:")).forEach(key => localStorage.removeItem(key));
  } catch { /* Browser storage is optional. */ }
}

export const HomeEmptyWorkspace: Story = {
  name: "Home / empty workspace",
  parameters: {
    router: { initialEntries: ["/"] },
    msw: {
      handlers: [
        ...chromeWithTokens,
        patCapabilities,
        http.get(`${API}/my/vaults`, () => HttpResponse.json({ vaults: [] })),
        http.get(`${API}/recent`, () => HttpResponse.json({ changes: [] })),
      ],
    },
  },
  beforeEach: forgetFirstRunGuide,
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const page = within(document.body);
    // Home itself is unchanged; the first-run guide opens over it as a dialog.
    await expect(await canvas.findByText("Nothing updated yet")).toBeInTheDocument();
    await expect(await canvas.findByText("Create your first vault")).toBeInTheDocument();
    const dialog = within(await page.findByRole("dialog", { name: "Connect an AI tool" }));
    await expect(await dialog.findByRole("button", { name: "Create a 30-day key" })).toBeInTheDocument();
    await expect(await canvas.findByRole("navigation", { name: "Workspace navigation", hidden: true })).toBeInTheDocument();
    await expect(canvas.queryByRole("navigation", { name: "Vaults", hidden: true })).not.toBeInTheDocument();
  },
};

export const HomeFirstRunSignIn: Story = {
  name: "Home / first run with SSO sign-in",
  parameters: {
    router: { initialEntries: ["/"] },
    msw: {
      handlers: [
        http.get(`${API}/auth/config`, () => HttpResponse.json(stagedSsoAuthConfig)),
        ...chromeWithTokens,
        http.get(`${API}/my/vaults`, () => HttpResponse.json({ vaults: [] })),
        http.get(`${API}/recent`, () => HttpResponse.json({ changes: [] })),
      ],
    },
  },
  beforeEach: forgetFirstRunGuide,
  render: () => <AkbRouteTree />,
  play: async () => {
    const dialog = within(await within(document.body).findByRole("dialog", { name: "Connect an AI tool" }));
    await expect(await dialog.findByRole("link", { name: "Open Claude Code" })).toBeInTheDocument();
    await expect(dialog.getByText("Press Send in Claude Code, then sign in with Company SSO within 5 minutes.")).toBeInTheDocument();
  },
};

export const HomeRecentLoading: Story = {
  name: "Home / recent loading",
  parameters: {
    router: { initialEntries: ["/"] },
    msw: {
      handlers: [
        ...chromeWithTokens,
        defaultVaultListHandler,
        defaultAnyVaultInfoHandler,
        http.get(`${API}/recent`, async () => {
          await delay("infinite");
          return HttpResponse.json({ changes: [] });
        }),
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByRole("heading", { name: "Home" }),
    ).toBeInTheDocument();
    await expect(await canvas.findByText("Recent updates")).toBeInTheDocument();
    await expect(await canvas.findByRole("navigation", { name: "Workspace navigation" })).toBeInTheDocument();
  },
};

export const HomeRecentError: Story = {
  name: "Home / recent error",
  parameters: {
    router: { initialEntries: ["/"] },
    msw: {
      handlers: [
        ...chromeWithTokens,
        defaultVaultListHandler,
        defaultAnyVaultInfoHandler,
        http.get(`${API}/recent`, () =>
          HttpResponse.json({ detail: "Recent API unavailable" }, { status: 503 }),
        ),
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const recent = await canvas.findByRole("region", { name: "Recent document updates" });
    await expect(await within(recent).findByText("Could not load recent updates.")).toBeInTheDocument();
    await expect(await canvas.findByRole("navigation", { name: "Workspace navigation" })).toBeInTheDocument();
  },
};

export const SettingsProfile: Story = {
  name: "Settings / profile",
  parameters: {
    router: { initialEntries: ["/settings"] },
    msw: {
      handlers: [
        ...chromeWithTokens,
        defaultVaultListHandler,
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const body = within(canvasElement.ownerDocument.body);
    const dialog = await body.findByTestId("account-settings-dialog", {}, { timeout: 5000 });
    await expect(await within(dialog).findByRole("heading", { name: /^Profile$/ })).toBeVisible();
    await expect(within(dialog).getByLabelText("Display name")).toHaveValue(currentUser.display_name);
    await expect(canvas.queryByRole("navigation", { name: "Vaults" })).not.toBeInTheDocument();
  },
};

export const SettingsTokensError: Story = {
  name: "Settings / tokens error",
  parameters: {
    router: { initialEntries: ["/settings?tab=tokens"] },
    msw: {
      handlers: [
        http.get("/health", () => HttpResponse.json(vaultHealth)),
        http.get(`${API}/auth/me`, () => HttpResponse.json(currentUser)),
        http.get(`${API}/auth/config`, () => HttpResponse.json(localAuthConfig)),
        http.get(`${API}/auth/tokens`, () =>
          HttpResponse.json({ detail: "Token store unavailable" }, { status: 503 }),
        ),
        defaultVaultListHandler,
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const dialog = await within(canvasElement.ownerDocument.body).findByTestId("account-settings-dialog", {}, { timeout: 5000 });
    await expect(await within(dialog).findByText("Couldn't load tokens")).toBeVisible();
    await expect(within(dialog).getByRole("button", { name: /^Retry$/ })).toBeEnabled();
    await expect(canvas.queryByRole("navigation", { name: "Vaults" })).not.toBeInTheDocument();
  },
};

export const SettingsAdminRoster: Story = {
  name: "Settings / admin roster",
  parameters: {
    router: { initialEntries: ["/settings?tab=admin"] },
    msw: {
      handlers: [
        ...chromeWithTokens,
        defaultVaultListHandler,
        http.get(`${API}/admin/users`, () => HttpResponse.json({ users: adminUsers })),
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    await expect(await within(canvasElement.ownerDocument.body).findByRole("heading", { name: /^Users$/ }, { timeout: 5000 })).toBeInTheDocument();
    await expect(await within(canvasElement.ownerDocument.body).findByText("writer")).toBeInTheDocument();
  },
};

export const SettingsAdminPermissionFallback: Story = {
  name: "Settings / non-admin admin tab fallback",
  parameters: {
    router: { initialEntries: ["/settings?tab=admin"] },
    msw: {
      handlers: [
        ...chromeWithUser(nonAdminUser),
        defaultVaultListHandler,
      ],
    },
  },
  render: () => <AkbRouteTree />,
  play: async ({ canvasElement }) => {
    const dialog = await within(canvasElement.ownerDocument.body).findByTestId("account-settings-dialog", {}, { timeout: 5000 });
    await expect(await within(dialog).findByRole("heading", { name: /^Profile$/ })).toBeVisible();
    await expect(within(dialog).getByLabelText("Display name")).toHaveValue(nonAdminUser.display_name);
    await expect(within(dialog).queryByRole("tab", { name: "Administration" })).not.toBeInTheDocument();
  },
};
