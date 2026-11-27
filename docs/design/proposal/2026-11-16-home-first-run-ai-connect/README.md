# Connect an AI tool: a quick guide first, one dialog for every entry point

Status: proposal — implemented; pending review
Date: 2026-11-16
Updated: 2026-11-17

## Problem

A person who signs up through SSO arrives on Home with no Vaults. That account
saw only the "Create your first vault" panel and a compact "Connect an AI tool"
launcher. The launcher's setup guide is written around terminal commands and
configuration files, which is a large step for someone who has just signed in.

A first version added a separate first-run dialog on Home. That made three
surfaces for one job (the first-run dialog, Connect an AI tool, and Help, which
sent people to Settings), and the first-run dialog could not be reopened once
closed.

## Decision

### One dialog for acting, three depths of content

Connecting is one action with many entry points, but people need different
amounts of explanation at different times. The content is split by depth, and
only the action is shared:

| Depth | Where | Answers | Length |
| --- | --- | --- | --- |
| Act | Connect an AI tool (dialog) | What do I press now? | One line and one large action per step |
| Understand | Help › Use AKB in an AI tool | What is this, why this way, what if it fails? | Five short questions, folded |
| Reference | `docs/guides/connecting-ai-apps.md` | Everything: every app, manual setup, keys, installations, troubleshooting | A complete guide |

Facts that change with the code (commands, app list, which apps need a key)
live once in `lib/mcp-snippets.ts`, `lib/ai-app-handoff.ts` and
`lib/connection-guide.ts`; the dialog and Help read them. The reference guide is
written by hand, so a change to a command updates it in the same pull request.
Installation-specific names (an identity provider's display name) never appear
in docs; the dialog reads them from `/api/v1/auth/config`.

### Connect an AI tool opens on the quick guide

When this AKB can describe its sign-in (`/api/v1/auth/config` is available),
the dialog opens on the quick guide. Each step is one line and one large action:

1. **Pick an app**: Claude Code, Codex, Claude Desktop, or Other tools. Easiest
   first: Claude Code and Codex sign in through AKB when it offers MCP sign-in;
   Claude Desktop chats always need a connection key.
2. **Create a key, only when one is needed**: one "Create a 30-day key" button.
3. **Open the app with a prepared setup request.** The link puts the request in
   the app's composer. The person reviews it and presses Send; nothing is sent
   automatically. With sign-in, the line says which sign-in to expect.
   - Claude Code: `claude://code/new?q=…` (the Claude desktop app's Code tab).
   - Codex: `codex://new?prompt=…` (the Codex app, or the Codex mode of the
     ChatGPT app).
   - Claude Desktop chats: a Claude Code session configures the desktop app's
     local MCP server; later requests open in a new chat
     (`claude://claude.ai/new?q=…`).
4. **Then, depending on the account:**
   - no Vaults: **Create my first vault** through a prepared request. When the
     Vault appears, the dialog says so and offers one request to try and a
     link to open it;
   - Vaults already: **Try it in …** with one request to try.

   After a first try with Claude Code or Codex, "Also use AKB in Claude chats"
   switches to the setup that needs a key, without leaving the dialog.

**Other tools** shows the complete, tool-by-tool setup (Cursor, VS Code,
OpenClaw, and the manual commands) in the same dialog, with "Back to the quick
guide". Leaving it with a key on screen asks first, exactly as closing does.
Without the auth config, the dialog shows the complete setup directly, as
before.

Each step keeps a collapsed "Link not opening? Copy the request instead"
fallback. The line is the dialog's description, and the large action is the
teal primary button.

### Every entry point opens the same dialog

- **Home, first visit of a new account with no Vaults:** the dialog opens by
  itself once per account in this browser; its close button reads "Skip for
  now" until the person starts. Home underneath is unchanged.
- **Home launcher** ("Connect an AI tool"), at any time.
- **Home empty Vault panel:** "Or ask your AI app to create it" next to the
  orange "Create a vault".
- **Help › Use AKB in an AI tool:** the primary button opens the dialog; links
  lead to AI connections in Settings and to the reference guide.
- **An empty Vault's "Connect an AI tool" step**, which used to open Settings.

Settings › AI connections stays the place to manage keys and run the complete
setup with every option.

### The sign-in follows the deployment

| Deployment | Claude Code and Codex | Claude Desktop chats |
| --- | --- | --- |
| `mcp_oauth.enabled` with an external identity provider | OAuth; copy names the provider's `display_name` | Connection key |
| `mcp_oauth.enabled` with only the Keycloak realm login | OAuth; copy says "your AKB account" | Connection key |
| MCP OAuth disabled, or local login | Connection key | Connection key |

Claude Desktop chats reach remote MCP servers from Anthropic's cloud, which
cannot reach an AKB on a private network, so they always use the local
`akb-mcp` proxy with a key.

A connection key is created in place with the existing issuance contract.
`PatIssuanceForm` gains a `quick` mode: no name field, options or summary, one
large button that states what it creates. The key is named after the app,
expires in 30 days and can read and write; Settings keeps every option.
Server errors still show, and a rejected field reappears.

### What the page can observe

The guide advances only on signals AKB already has:

- A connection key reports its first use through `last_used_at` in the key list.
  The guide re-checks every five seconds and when the window regains focus.
- An OAuth sign-in is not visible to the browser, so the next request is the
  next step it shows.
- The guide reads the same Vault directory query as Home. While it waits for
  the first Vault it re-reads it every five seconds and on focus, and Home
  refreshes its summary once when that Vault appears.

A server-side record of connected AI apps (planned separately) would let the
guide confirm an OAuth connection by app name. Until then, copy never claims a
connection the page has not observed.

## Constraints and risks

- `claude://code/new?q=` is the route the Claude desktop app uses for its own
  "New Claude Code Session" action; it is not documented. Every step therefore
  keeps the copy fallback.
- `claude mcp login` requires a terminal. The Claude Code request falls back to
  running it in a real terminal (`script` on macOS and Linux, a new window with
  `Start-Process` on Windows), and asks the person to finish the sign-in within
  the five-minute window.
- A link's target is read after its click handlers have run, and React
  re-renders at the end of a click. The guide therefore moves to the next step
  only after the browser has followed the link. Moving inside the handler
  swapped the setup link for the next step's link, and the app opened with the
  first-vault request instead of the setup request.
- "Seen" for the automatic opening lives in browser storage, so it can open
  once more on another browser or after site data is cleared. The dialog is
  reachable from Home, Help and an empty Vault either way.
- The reference guide links to the public repository, so an installation
  without internet access cannot open it; Help still answers the common
  questions in place.

## Acceptance

- `src/lib/__tests__/ai-app-handoff.test.ts`: links, requests per app and
  credential, sign-in labels, Claude Desktop key-only setup.
- `src/components/__tests__/connect-ai-guide.test.tsx`: OAuth and key flows,
  one-click key creation and the key-use signal, the first Vault and the first
  try, Claude chats offered afterwards, Skip for now only on the automatic
  opening, and Other tools.
- `src/components/__tests__/quickstart-dialog.test.tsx`: the quick guide first,
  the complete setup and back, the confirmation before leaving a shown key, and
  the complete setup alone without the auth config.
- `src/pages/__tests__/home-working-set.test.tsx`: the dialog opens once over an
  unchanged Home for a new account, reopens from the empty Vault panel, never
  opens by itself for an account with Vaults, and shows the first Vault.
- `e2e/agent-connection-setup.spec.ts`: the quick guide fits 1440 and 375
  pixels and leads with sign-in; the complete setup paths still pass. A real
  click records the link the browser would follow, so the setup button is
  checked to open the setup request and not the next step's.
