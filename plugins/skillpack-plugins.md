# AKB agent plugins

Plugins that turn [AKB](https://github.com/dnotitia/akb) into an agent-native
knowledgebase you can drive from **Claude Code** and **Codex** — ingest sources
into a vault and query across it without leaving your agent.

## Plugins

- **akb-wiki** — the foundational layer for any AKB vault. `/akb-ingest` takes
  whatever you point it at — a local file, a web URL, a GitHub PR / release /
  commit, a Confluence page, or a Jira issue — classifies it, and writes a
  structured document into your vault. `/akb-query` answers questions from the
  vault with grounded, cited synthesis (read-only).
- **akb-sessions** — capture a coding session as structured notes: a session
  report plus parallel-drafted TIL / task / idea / decision sub-notes, written
  straight into your vault.
- **akb-claude-code** *(Claude Code only)* — a lifecycle bridge wired through
  Claude Code hooks (no slash command): it anchors each session to your AKB
  memory vault, injecting your preferences and recent learnings at session
  start, snapshotting before context compaction, and writing a recap at the end.

## Install

### Connect AKB first

The plugins do not include an MCP server. `akb-wiki` and `akb-sessions` use the
AKB connection you register yourself. Name it exactly `akb`: the skills and
agents look for tools named `mcp__akb__*`, and under any other name the agents
start without AKB tools and report no error. Use the `akb-mcp` stdio proxy,
because file uploads need its local file tools.

```bash
npx akb-mcp login --url https://akb.example.com/mcp/

# Claude Code
claude mcp add --scope user akb -- npx akb-mcp --url https://akb.example.com/mcp/

# Codex
codex mcp add akb -- npx akb-mcp --url https://akb.example.com/mcp/
```

To use a personal access token instead of OAuth, see the
[proxy README](../packages/akb-mcp-client/README.md#connect-with-a-pat).

`akb-claude-code` does not use MCP. Its hooks call AKB directly and read these
environment variables:

- `AKB_MCP_URL` — your AKB MCP server URL (ends in `/mcp/`)
- `AKB_PAT` — a personal access token from your AKB instance

### Claude Code

```
/plugin marketplace add dnotitia/akb
/plugin install akb-wiki@akb-skillpack
/plugin install akb-sessions@akb-skillpack
/plugin install akb-claude-code@akb-skillpack
```

### Codex

```bash
codex plugin marketplace add dnotitia/akb
codex plugin install akb-wiki
codex plugin install akb-sessions
```

Pin a revision with `codex plugin marketplace add … --ref <sha>`; refresh with
`codex plugin marketplace upgrade akb-skillpack`.

Every skill takes `--vault {name}` per invocation to choose the target vault.
