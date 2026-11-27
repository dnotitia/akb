# Connecting AI apps to AKB

This is the complete reference for connecting an AI app to AKB: every
supported app, both ways to authenticate, the settings each app reads, and
what to check when a connection does not work.

Most people do not need it. In AKB, **Connect an AI tool** (on Home, in Help,
and on an empty Vault) prepares the setup and opens the app for you; Help
answers the common questions. Use this guide when you set up an app by hand,
support other people, or run an AKB installation.

## Short answer

An AI app reaches AKB over the Model Context Protocol (MCP) at
`https://<your-akb>/mcp/`. It authenticates in one of two ways:

- **Sign-in (OAuth).** The app opens your browser, you sign in to AKB, and the
  app stores its own token. No key to copy. Available when the installation
  turns on MCP sign-in.
- **Connection key.** You create a key in AKB, and a small local helper,
  `akb-mcp`, uses it to connect. Works on every installation and with apps
  that cannot sign in.

Either way the app acts as you: it reads and writes only the Vaults your
account can access, and AKB enforces that on every request.

## Which path your AKB offers

The path follows how the installation signs people in. AKB reads this from
its public sign-in configuration (`GET /api/v1/auth/config`), so the app
shows the right steps on its own.

| Installation | Claude Code, Codex | Claude Desktop chats | Cursor, VS Code |
| --- | --- | --- | --- |
| MCP sign-in on, with an external identity provider | Sign in with that provider | Connection key | Sign in or key |
| MCP sign-in on, with AKB accounts only | Sign in with your AKB account | Connection key | Sign in or key |
| MCP sign-in off (for example email and password only) | Connection key | Connection key | Connection key |

Claude Desktop chats always use a key. Claude reaches online connectors from
Anthropic's servers, which cannot reach an AKB on a private network, so the
desktop app runs `akb-mcp` on your computer instead.

## The quick way: Connect an AI tool

Connect an AI tool opens on a short guide for Claude Code, Codex and Claude
Desktop. Each step is one line and one button:

1. **Pick the app.** Apps that can sign in come first.
2. **Create a key, only if the app needs one.** One button creates a key named
   after the app that expires in 30 days and can read and write.
3. **Open the app.** The button opens a new session or chat with a prepared
   setup request already in the composer. Nothing runs until you press Send,
   and the app asks before it runs each command.
4. **Create the first Vault**, or **try it** when you already have Vaults,
   again through a prepared request.

The guide notices when a key is first used and when the first Vault appears.
It cannot see an OAuth sign-in, so it never claims a connection it has not
observed.

The buttons use the apps' own links:

| App | Link |
| --- | --- |
| Claude Code (the Code tab in the Claude desktop app) | `claude://code/new?q=<request>` |
| Codex (the Codex app, or Codex in the ChatGPT app) | `codex://new?prompt=<request>` |
| Claude Desktop chats | `claude://claude.ai/new?q=<request>` |

`claude://code/new` is the route the Claude desktop app uses for its own New
session action; it is not formally documented. When a link does not open,
expand **Link not opening? Copy the request instead** and paste the request
into the app yourself. **Other tools** leads to the complete, tool-by-tool
setup in the same dialog.

Each setup request tells the app to leave an existing MCP server named `akb`
unchanged and to say so instead, so running it twice never overwrites a
working connection.

## Claude Code

Claude Code reads the same settings whether you use the Code tab in the
Claude desktop app or the `claude` command in a terminal.

**With sign-in:**

```bash
claude mcp add --scope user --transport http akb https://<your-akb>/mcp/
claude mcp login akb
```

`claude mcp login` needs a real terminal. When Claude Code runs it for you
and it fails because there is no terminal, run it in one: on macOS or Linux
`script -q /dev/null claude mcp login akb`; on Windows, open a new window
with `Start-Process claude -ArgumentList "mcp login akb"`. Finish the browser
sign-in within five minutes; after that the local callback stops listening
and the browser shows a connection error. You can also sign in from inside
Claude Code: enter `/mcp`, select `akb`, and follow the prompt.

**With a connection key:**

```bash
claude mcp add --scope user akb -- npx akb-mcp --url https://<your-akb>/mcp/ --pat <key> --insecure
```

Start a new session so Claude Code loads AKB, enter `/mcp` to check that
`akb` is connected, then ask: *Use AKB to list the vaults I can access.*

## Codex

The Codex app, Codex in the ChatGPT app and the `codex` command share one
configuration file (`~/.codex/config.toml`), so connecting one connects all.

**With sign-in** (adding the server opens the browser sign-in):

```bash
codex mcp add akb --url https://<your-akb>/mcp/
```

**With a connection key:**

```bash
codex mcp add akb -- npx akb-mcp --url https://<your-akb>/mcp/ --pat <key> --insecure
```

Start a new chat so Codex loads AKB. `codex mcp list` prints the configured
command, including a key, so avoid sharing its output.

## Claude Desktop chats

Chats in the Claude desktop app use `akb-mcp` with a key. Add an `akb` entry
under `mcpServers` in the desktop configuration file and keep every other
entry:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "akb": {
      "command": "/full/path/to/npx",
      "args": ["akb-mcp", "--url", "https://<your-akb>/mcp/", "--pat", "<key>", "--insecure"],
      "env": { "PATH": "/folder/that/contains/node:/usr/bin:/bin" }
    }
  }
}
```

The desktop app does not read your shell profile, so on macOS use full paths
for `npx` and the folder that contains `node`. On Windows, use
`"command": "cmd"` with `"args": ["/c", "npx", "akb-mcp", …]`. Quit and reopen
the Claude app afterwards; it reads its MCP servers only when it starts.

`akb-mcp` needs Node.js 22.23.4 or later on the 22 line, or a current 24 or
26 release. The quick guide's setup request installs the current Node.js LTS
release when it is missing.

## Cursor, VS Code and OpenClaw

Add one `akb` entry and keep the other servers in the file.

| App | File | With sign-in | With a key |
| --- | --- | --- | --- |
| Cursor | `~/.cursor/mcp.json` | `{"mcpServers": {"akb": {"url": "https://<your-akb>/mcp/"}}}` | `{"mcpServers": {"akb": {"command": "npx", "args": ["akb-mcp", "--url", "https://<your-akb>/mcp/", "--pat", "<key>", "--insecure"]}}}` |
| VS Code | user MCP configuration (*MCP: Open User Configuration*) | `{"servers": {"akb": {"type": "http", "url": "https://<your-akb>/mcp/"}}}` | `{"servers": {"akb": {"type": "stdio", "command": "npx", "args": [ …same as Cursor… ]}}}` |
| OpenClaw | `openclaw.json` | not supported | `{"mcp": {"servers": {"akb": {"command": "npx", "args": [ …same as Cursor… ]}}}}` |

The complete setup in Connect an AI tool generates these entries with your
AKB address filled in.

## Web connectors

claude.ai and ChatGPT custom connectors connect from the provider's cloud, so
they work only when that cloud can reach your AKB over the internet. The
setup, including the identity-provider configuration, is in
[Connecting AKB to a web LLM client](../mcp-clients/web-connectors.md).

## Connection keys

- **Create** a key in Connect an AI tool (one click, 30 days, read and write)
  or in **Settings › AI connections**, which also offers other expirations,
  read-only keys and Vault write limits.
- **Keep it private.** AKB shows a key once. A key in an app's configuration
  file is as sensitive as a password.
- **Replace or revoke** it in Settings › AI connections. The key list shows
  when each key was last used. Revoking stops every app that uses that key.
- **`--insecure`** makes `akb-mcp` skip TLS certificate checks so it works
  with installations that use a private certificate. Remove it when your AKB
  uses a certificate your computer already trusts.

## What a connected app can do

A connected app can do what your account can do in the Vaults you can
access, through AKB's MCP tools: search, read, write, and manage what your
role allows. It cannot see Vaults you cannot see. A sign-in token is issued
for MCP only and is not accepted by the website's REST API. Signing in to the
AKB website does not connect any app; you connect each app once.

## Check, update or disconnect

- **Check:** ask the app *Use AKB to list the vaults I can access* and look at
  its actual answer.
- **Update:** remove the `akb` entry, then add it again with the new address
  or key.
- **Disconnect:** `claude mcp remove akb`, `codex mcp remove akb`, or delete
  the `akb` entry from the app's configuration file. For a key, also revoke it
  in Settings › AI connections.

## When it does not work

| What you see | Likely cause | What to do |
| --- | --- | --- |
| The button does not open the app | The app is not installed, or the browser blocked the link | Allow the link, or copy the request and paste it into the app |
| The app says an `akb` server already exists | AKB is already set up in that app, possibly for another installation | Check it with `/mcp` or `codex mcp list`; remove it first if it points elsewhere |
| The browser shows a connection error after you sign in | The sign-in took longer than five minutes | Run `claude mcp login akb` again and finish within five minutes |
| `npx` is missing, or `akb-mcp` reports an unsupported Node.js version | Node.js is missing or too old | Install the current Node.js LTS release, then try again |
| Claude Desktop chats do not show AKB | The app was not restarted, or it cannot find `npx` or `node` | Quit and reopen Claude; use full paths in the configuration |
| The app connects but sees no Vaults | Your account has no Vaults yet, or it signed in as another account | Create a Vault, or check which account the app signed in with |

For sign-in, key and access problems from the website side, open
**Help › Solve a problem** in AKB.

## For administrators

- **Turn on MCP sign-in** with `mcp_oauth_enabled: true` and an OIDC provider;
  see [Connecting AKB to a web LLM client](../mcp-clients/web-connectors.md)
  for the realm, scope and client-registration settings. Without it, every app
  uses connection keys, and the in-app guide shows that path automatically.
- **Sign-in names come from your configuration.** When people sign in through
  an external identity provider, the guide names it using the provider's
  display name, so the steps read the way your login page does.
- **Desktop apps sign in through a local callback** (`localhost` or
  `127.0.0.1`), so those hosts must be allowed for dynamic client
  registration.
