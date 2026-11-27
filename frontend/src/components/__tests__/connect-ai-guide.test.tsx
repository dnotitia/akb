import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { ConnectAiGuideView } from "@/components/connect-ai-guide";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { configureAuthTransport, listPATs, setToken, type AuthConfig } from "@/lib/api";
import { getPatCapabilities, issuePat } from "@/lib/api-pat-issuance";

vi.mock("@/lib/api", async () => ({ ...await vi.importActual<typeof import("@/lib/api")>("@/lib/api"), listPATs: vi.fn() }));
vi.mock("@/lib/api-pat-issuance", async () => ({ ...await vi.importActual<typeof import("@/lib/api-pat-issuance")>("@/lib/api-pat-issuance"), issuePat: vi.fn(), getPatCapabilities: vi.fn() }));

const sso: AuthConfig = {
  available: true, schema_version: 2, auth_mode: "sso",
  local_auth: { enabled: false }, keycloak: { enabled: true, browser_session_ready: true },
  providers: [{ provider_type: "oidc", alias: "workforce", display_name: "Company SSO", login_url: "/api/v1/auth/sso/workforce/login" }],
  mcp_oauth: { enabled: true },
};
const keyOnly: AuthConfig = { ...sso, mcp_oauth: { enabled: false } };

function renderGuide(config: AuthConfig, vaults: { name: string }[] = []) {
  const props = { onRefreshVaults: vi.fn(), onStarted: vi.fn(), onClose: vi.fn(), onManual: vi.fn(), onTokenCreated: vi.fn() };
  const ui = (list: { name: string }[]) => <MemoryRouter><Dialog open><DialogContent>
    <ConnectAiGuideView authConfig={config} vaults={list} {...props} />
  </DialogContent></Dialog></MemoryRouter>;
  const view = render(ui(vaults));
  return { ...props, view, setVaults: (list: { name: string }[]) => view.rerender(ui(list)) };
}
const decoded = (link: HTMLElement) => decodeURIComponent(link.getAttribute("href")!.split(/prompt=|q=/)[1]);

beforeEach(() => {
  vi.clearAllMocks();
  configureAuthTransport("local"); setToken("fixture-session");
  vi.mocked(getPatCapabilities).mockResolvedValue({ contract_version: 1, user_id: "00000000-0000-0000-0000-000000000001", name_max_length: 255, permission_presets: [["read"], ["read", "write"]], expiration_modes: ["none", "days", "absolute"], vault_scope_semantics: "write_restriction_sql_read_write" });
  vi.mocked(listPATs).mockResolvedValue({ tokens: [] });
});
afterEach(cleanup);

describe("Connect an AI tool: quick guide", () => {
  it("opens Claude Code with a sign-in setup request, then asks for the first vault", async () => {
    const { onStarted } = renderGuide(sso);
    const dialog = screen.getByRole("dialog", { name: "Connect an AI tool" });
    expect(screen.getByRole("radio", { name: /Claude Code/ })).toBeChecked();
    expect(dialog).toHaveAccessibleDescription("Press Send in Claude Code, then sign in with Company SSO within 5 minutes.");
    expect(screen.queryByRole("button", { name: /key/i })).toBeNull();
    const open = screen.getByRole("link", { name: "Open Claude Code" });
    expect(open.getAttribute("href")).toMatch(/^claude:\/\/code\/new\?q=/);
    expect(decoded(open)).toContain("claude mcp login akb");
    fireEvent.click(open);
    expect((await screen.findByRole("link", { name: "Create my first vault" })).getAttribute("href")).toMatch(/^claude:\/\/code\/new/);
    expect(onStarted).toHaveBeenCalled();
    expect(dialog).toHaveAccessibleDescription("When Claude Code says AKB is connected, ask it for your first vault.");
  });

  it("never changes a link's request in response to its own click", async () => {
    renderGuide(sso);
    const open = screen.getByRole("link", { name: "Open Claude Code" });
    const request = open.getAttribute("href");
    fireEvent.click(open);
    // The browser follows a link after its click handlers have run. If the guide
    // moved to the next step in the handler, this link would already point at the
    // first-vault request and the app would open with that instead of the setup.
    expect(open).toHaveAttribute("href", request);
    expect(decoded(open)).toContain("claude mcp login akb");
    expect(await screen.findByRole("link", { name: "Create my first vault" })).toBeInTheDocument();
  });

  it("goes straight to a first try for an account that already has vaults", async () => {
    renderGuide(sso, [{ name: "team-handbook" }]);
    fireEvent.click(screen.getByRole("link", { name: "Open Claude Code" }));
    const tryIt = await screen.findByRole("link", { name: "Try it in Claude Code" });
    expect(screen.getByRole("dialog", { name: "Connect an AI tool" })).toHaveAccessibleDescription("When Claude Code says AKB is connected, try it.");
    expect(decoded(tryIt)).toContain("List the AKB vaults I can read");
    expect(screen.queryByRole("link", { name: "Create my first vault" })).toBeNull();
  });

  it("switches to a Codex request that signs in while adding the server", async () => {
    const user = userEvent.setup();
    renderGuide(sso);
    await user.click(screen.getByRole("radio", { name: /Codex/ }));
    const open = screen.getByRole("link", { name: "Open Codex" });
    expect(open.getAttribute("href")).toMatch(/^codex:\/\/new\?prompt=/);
    expect(decoded(open)).toMatch(/codex mcp add akb --url \S+\/mcp\//);
    fireEvent.click(open);
    expect((await screen.findByRole("link", { name: "Create my first vault" })).getAttribute("href")).toMatch(/^codex:\/\/new/);
  });

  it("creates a connection key with one click, embeds it, and notices when the app uses it", async () => {
    const user = userEvent.setup();
    vi.mocked(issuePat).mockResolvedValue({ token: "akb_fresh_secret", token_id: "fresh-id", name: "Claude Code", prefix: "akb_fresh", key_class: "pat", scopes: ["read", "write"], vault_scope: null, expires_at: "2026-12-16T00:00:00Z", verified: true });
    const { onTokenCreated } = renderGuide(keyOnly);
    expect(screen.getByRole("dialog")).toHaveAccessibleDescription("This AKB connects Claude Code with a key.");
    expect(screen.queryByLabelText("Connection key name")).toBeNull();
    expect(screen.queryByRole("link", { name: "Open Claude Code" })).toBeNull();
    const create = await screen.findByRole("button", { name: "Create a 30-day key" });
    // One button only: the key's options stay folded away.
    expect(screen.getByText("Expiration")).not.toBeVisible();
    await user.click(create);
    expect(vi.mocked(issuePat).mock.calls[0][2]).toMatchObject({ name: "Claude Code", expires_days: 30, scopes: ["read", "write"] });
    expect(onTokenCreated).toHaveBeenCalled();
    const open = await screen.findByRole("link", { name: "Open Claude Code" });
    expect(decoded(open)).toContain("--pat akb_fresh_secret");
    vi.mocked(listPATs).mockResolvedValue({ tokens: [{ token_id: "fresh-id", name: "Claude Code", prefix: "akb_fresh", last_used_at: "2026-11-16T01:00:00Z" }] });
    fireEvent.click(open);
    expect(await screen.findByText("Claude Code is connected.")).toBeInTheDocument();
  });

  it("configures Claude Desktop chats from Claude Code with a key", async () => {
    const user = userEvent.setup();
    vi.mocked(issuePat).mockResolvedValue({ token: "akb_chat_secret", token_id: "chat-id", name: "Claude Desktop", prefix: "akb_chat", key_class: "pat", scopes: ["read", "write"], vault_scope: null, expires_at: "2026-12-16T00:00:00Z", verified: true });
    renderGuide(sso);
    await user.click(screen.getByRole("radio", { name: /Claude Desktop/ }));
    await user.click(await screen.findByRole("button", { name: "Create a 30-day key" }));
    expect(vi.mocked(issuePat).mock.calls[0][2]).toMatchObject({ name: "Claude Desktop" });
    const open = await screen.findByRole("link", { name: "Open Claude Code" });
    expect(decoded(open)).toContain("claude_desktop_config.json");
    fireEvent.click(open);
    expect((await screen.findByRole("link", { name: "Create my first vault" })).getAttribute("href")).toMatch(/^claude:\/\/claude\.ai\/new/);
  });

  it("waits for the first vault, then shows it with one request to try", async () => {
    const { onRefreshVaults, onClose, setVaults } = renderGuide(sso);
    fireEvent.click(screen.getByRole("link", { name: "Open Claude Code" }));
    fireEvent.click(await screen.findByRole("link", { name: "Create my first vault" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Press Send. This updates when your vault appears.");
    fireEvent(window, new Event("focus"));
    expect(onRefreshVaults).toHaveBeenCalled();
    setVaults([{ name: "home-user-notes" }]);
    const dialog = screen.getByRole("dialog", { name: "Your first vault is ready" });
    expect(dialog).toHaveAccessibleDescription("home-user-notes is in AKB. Try it in Claude Code.");
    expect(screen.getByRole("link", { name: "Open home-user-notes" })).toHaveAttribute("href", "/vault/home-user-notes");
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("offers Claude chats, which need a key, after the first try", async () => {
    const user = userEvent.setup();
    renderGuide(sso, [{ name: "home-user-notes" }]);
    fireEvent.click(screen.getByRole("link", { name: "Open Claude Code" }));
    await user.click(await screen.findByRole("button", { name: "Also use AKB in Claude chats" }));
    expect(screen.getByRole("radio", { name: /Claude Desktop/ })).toBeChecked();
    expect(screen.getByRole("dialog", { name: "Connect an AI tool" })).toHaveAccessibleDescription("Claude chats connect to AKB with a key.");
  });

  it("reads as Skip for now only when it opened by itself", () => {
    const first = renderGuide(sso);
    expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument();
    first.view.unmount();
    render(<MemoryRouter><Dialog open><DialogContent>
      <ConnectAiGuideView authConfig={sso} vaults={[]} onRefreshVaults={vi.fn()} onClose={vi.fn()} onManual={vi.fn()} firstRun />
    </DialogContent></Dialog></MemoryRouter>);
    expect(screen.getByRole("button", { name: "Skip for now" })).toBeInTheDocument();
  });

  it("sends other tools to the complete setup", async () => {
    const user = userEvent.setup();
    const { onManual } = renderGuide(sso);
    await user.click(screen.getByRole("radio", { name: /Other tools/ }));
    await user.click(screen.getByRole("button", { name: "Set up another tool" }));
    expect(onManual).toHaveBeenCalled();
  });
});
