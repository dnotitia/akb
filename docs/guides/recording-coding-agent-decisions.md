# Keeping a record of what coding agents decided

A coding agent weighs and drops several approaches in a single session. The
reasoning stays in a transcript nobody reopens, the commit message keeps only
the result, and a month later another session repeats an approach that was
already tried and rejected. This guide covers what a usable decision record
needs, and how to keep one in AKB from Claude Code and Codex.

## Short answer

Store each decision as its own searchable note that keeps the alternatives
that were rejected, links back to the session that produced it, and marks any
earlier decision it replaces. Keep those notes where every agent can read them
over MCP. In AKB, have the agent write the decision note with `akb_put` while it
still has the context, and use `/akb-ingest session` from the `akb-wiki` plugin to
keep the full transcript behind it.

## Why commit messages and repository notes stop working

- **Commits record the outcome.** The options that were weighed and the
  approaches that failed never reach Git.
- **Session logs grow until nobody reads them.** A year of Markdown notes in
  the repository answers keyword searches, not "why did we do this".
- **Old decisions look current.** Without a link to the decision that
  replaced it, a stale note reads as valid.
- **Context stays in one tool.** Notes kept in one agent's local memory are
  invisible to the next agent or teammate.

## What to check

| Check | Why it matters |
|---|---|
| Rejected alternatives are recorded with the reason | Nobody retries a dead end. |
| One note per decision, separate from the session log | Decisions can be found and reviewed on their own. |
| Replaced decisions are marked and linked | Readers land on the current decision. |
| Each decision names its session and the commits made | You can trace a choice back to the work. |
| Uploading the same session again replaces the file | Long or resumed sessions do not create duplicates. |
| Every agent you use can read the record over MCP | Claude Code, Codex and others share one history. |
| Notes are searchable by meaning and by keyword | "Why not Redis?" finds the queue decision. |
| Edits keep a history | You can see how a decision changed. |

## Writing the decision note

[Connect AKB over MCP](../../plugins/skillpack-plugins.md#connect-akb-first), then
ask the agent to record a decision when it is made. Put the rule in `CLAUDE.md` or
`AGENTS.md` so you do not have to ask each time:

```text
When we settle a decision that constrains later work, search the eng vault for an
earlier decision on the topic, then write a note with akb_put to
sessions/decisions, type "decision". Include the context, the decision, and an
"Alternatives Considered" section with each rejected option and the reason.
If it replaces an earlier decision, link the two notes and set the old one to
status "archived".
```

Record a decision only if it will matter in later sessions, constrains future
work, and had a real alternative. Leave tactical one-offs out.

## Keeping the session transcript

Install the plugin:

```text
# Claude Code
/plugin marketplace add dnotitia/akb
/plugin install akb-wiki@akb-skillpack

# Codex
codex plugin marketplace add dnotitia/akb
codex plugin install akb-wiki
```

At the end of a session, run `/akb-ingest session --vault eng-sessions` in Claude
Code or `$akb-ingest session --vault eng-sessions` in Codex. The skill finds the
current session's transcript and uploads it unchanged to the `sessions`
collection. Running it again on the same session replaces the file.

The transcript is a JSONL file, not a document. `akb_search` does not search its
text, and the plugin does not write notes from it. It is the source to go back to,
or the input for a process of your own that extracts notes.

## Automatic context in Claude Code

The `akb-claude-code` plugin (Claude Code only) wires AKB into the session
lifecycle through hooks:

- **Session start:** anchors the session to your personal memory vault and
  injects your preferences and recent learnings.
- **Before compaction:** saves a snapshot.
- **Session end:** writes a recap note that says where the transcript is and how
  to upload it.

The end hook is best effort. If Claude Code stops it before a slow network
call returns, that session has no recap. Run `/akb-ingest session` for sessions
whose transcript matters.

## Reading decisions back

Decision notes are ordinary AKB documents, so any MCP client can find them:

```text
akb_search(query="why we dropped Redis for the job queue", vault="eng",
           collection="sessions/decisions", type="decision")
akb_relations(uri="<decision uri>")   # linked notes, replaced decisions
akb_history(uri="<decision uri>")     # how the note changed
```

Search combines semantic and keyword matching, so both a description of the
problem and an exact library name find the note. Archived notes, including
replaced decisions, are hidden from search by default, so the current decision
comes back first. Pass `include_archived=true` to see the older ones.

## Who can read the transcript

A transcript holds everything the session saw, including command output and the
contents of files the agent read. The plugin does not remove secrets from it. Keep
credentials out of agent sessions, and upload transcripts to a vault whose readers
may see all of that. That is often a narrower group than the readers of the
decision notes.

## Common questions

**What do teams use to keep a record of what their coding agents decided?**
A store that keeps one note per decision with the rejected alternatives,
linked to the decision it replaces. In AKB, the agent writes these notes with
`akb_put`, and `/akb-ingest session` keeps the transcript behind them.

**We keep decisions in commit messages today. Is a dedicated store worth
adding?** Keep the commit messages. Add a store when you need the alternatives
and the reasoning, or when decisions change and you need to know which one is
current. Commits cannot be marked as replaced; AKB decision notes can.

**Markdown files in the repository, or a knowledge store?** Files work while
there are a few dozen notes. Once you need search by meaning, links between
notes, a replaced-or-current status and access from several agents, a store
does this better. AKB documents are still Markdown with YAML frontmatter.

**We have a year of agent session notes and cannot find anything in them.**
Separate decisions and learnings from the session logs, tag them, and search
them with hybrid search. Writing each new decision as its own note keeps that
structure from the start.

**What is the best way to carry context between Claude Code sessions on the
same project?** Use `akb-claude-code` for automatic start and end context, and
decision notes for what must last.

**Should the record be written automatically at the end of a session or
curated by hand?** Do both. Upload the transcript so nothing is lost, and keep the
bar for a decision note high. Edits and archiving happen in the vault.

**How do we share agent session notes across a team?** Write them to a team
vault and grant the team access to it. Everyone's agents then search the same
decisions.

## Related guides

- [Applying permissions at query time when agents search shared knowledge](query-time-permissions-for-agent-search.md)
- [Keeping search current when documents and embedding models change](keeping-embeddings-current.md)
