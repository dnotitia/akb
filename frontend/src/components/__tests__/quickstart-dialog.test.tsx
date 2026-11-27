import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { QuickstartDialog } from "@/components/quickstart-dialog";
import type { AuthConfig } from "@/lib/api";

vi.mock("@/components/connection-setup", async () => ({
  ...await vi.importActual<typeof import("@/components/connection-setup")>("@/components/connection-setup"),
  ConnectionSetup: ({ onDirtyChange, onSecretCreated }: { onDirtyChange: (dirty: boolean) => void; onSecretCreated?: () => void }) => <>
    <p>Complete tool-by-tool setup</p>
    <button onClick={() => { onDirtyChange(true); onSecretCreated?.(); }}>Create test token</button>
  </>,
}));

const sso: AuthConfig = {
  available: true, schema_version: 2, auth_mode: "sso",
  local_auth: { enabled: false }, keycloak: { enabled: true, browser_session_ready: true },
  providers: [{ provider_type: "oidc", alias: "workforce", display_name: "Company SSO", login_url: "/api/v1/auth/sso/workforce/login" }],
  mcp_oauth: { enabled: true },
};

function renderDialog(authConfig: AuthConfig | null) {
  const onOpenChange = vi.fn();
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter>
    <QuickstartDialog open onOpenChange={onOpenChange} authConfig={authConfig} mcpOauthEnabled />
  </MemoryRouter></QueryClientProvider>);
  return { onOpenChange };
}
afterEach(cleanup);

describe("Connect an AI tool", () => {
  it("opens on the quick guide and keeps the complete setup one step away", async () => {
    const user = userEvent.setup();
    renderDialog(sso);
    expect(screen.getByRole("dialog", { name: "Connect an AI tool" })).toHaveAccessibleDescription("Press Send in Claude Code, then sign in with Company SSO within 5 minutes.");
    await user.click(screen.getByRole("radio", { name: /Other tools/ }));
    await user.click(screen.getByRole("button", { name: "Set up another tool" }));
    expect(screen.getByText("Complete tool-by-tool setup")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Back to the quick guide" }));
    expect(screen.getByRole("link", { name: "Open Claude Code" })).toBeInTheDocument();
  });

  it("asks before leaving a key shown in the complete setup, then goes back without closing", async () => {
    const user = userEvent.setup();
    const { onOpenChange } = renderDialog(sso);
    await user.click(screen.getByRole("radio", { name: /Other tools/ }));
    await user.click(screen.getByRole("button", { name: "Set up another tool" }));
    await user.click(screen.getByRole("button", { name: "Create test token" }));
    await user.click(screen.getByRole("button", { name: "Back to the quick guide" }));
    await user.click(await screen.findByRole("button", { name: "I've saved it — go back" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Open Claude Code" })).toBeInTheDocument());
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });

  it("shows the complete setup directly when this AKB cannot describe its sign-in", () => {
    renderDialog(null);
    expect(screen.getByText("Complete tool-by-tool setup")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Back to the quick guide" })).toBeNull();
  });
});
