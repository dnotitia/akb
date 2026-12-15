"""AKB Help System — progressive disclosure documentation for MCP tools.

Call akb_help() for overview, akb_help(topic='...') to drill down.
"""

from __future__ import annotations

# Canonical vault-skill path. Single source of truth is the policy module
# (it imports only app.exceptions, so no cycle) — re-exported here because
# this module's public API has always carried the name.
from app.services.skill_policy import VAULT_SKILL_PATH

HELP = {
    # ── Root ──────────────────────────────────────────────────
    None: """# AKB — Agent Knowledge Base

A team knowledge base where AI agents are first-class citizens.
Three data types live in **vaults**: documents (Markdown/Git), tables (PostgreSQL), and files (S3).
All connected via a unified knowledge graph with AKB URI scheme.

## Quick Start (3 steps)

1. `akb_list_vaults` → see what vaults you have access to
2. `akb_browse(vault="...")` → explore ALL vault content (documents, tables, files)
3. `akb_search(query="...")` → find documents by meaning

## Tool Categories — drill down with `akb_help(topic="...")`

| Topic | Tools | What it does |
|-------|-------|--------------|
| `quickstart` | — | Step-by-step first session guide |
| `documents` | put, get, update, delete, browse, drill_down | Create and manage documents |
| `search` | search, browse, drill_down | Find and read documents |
| `tables` | create_table, sql, alter_table, drop_table | Structured data (real PG tables + SQL) |
| `files` | put_file, get_file, delete_file | Binary files (S3-backed) |
| `images` | put_image, discard_image | Inline images for Markdown documents |
| `access` | grant, revoke, vault_members, explain_access, ... | Permissions and vault management |
| `history` | activity, diff, history | Vault activity + git-based change history |
| `publishing` | publish, unpublish, publications, publication_snapshot | Public sharing for docs/tables/files |
| `relations` | link, unlink, relations, graph, provenance | Knowledge graph — cross-type connections |

## AKB URI Scheme (for cross-type linking)

Every resource has a URI: `akb://{vault}/{type}/{id}`
- `akb://eng/doc/specs/api-v2.md` → document
- `akb://eng/table/experiments` → table
- `akb://eng/file/abc123-def456` → file

Use these URIs with `akb_link` and `akb_relations` to connect resources within
the same vault. Cross-vault citations stay ordinary Markdown links.

## Workflows — drill down with `akb_help(topic="...")`

| Workflow | Description |
|----------|-------------|
| `link-resources` | Connect documents, tables, and files |
| `research` | Search → read → summarize pattern |
| `onboarding` | Set up a new vault for a project |
| `data-tracking` | Track structured data (expenses, tasks) |

💡 Tip: Use `akb_help(topic="akb_link")` to see any tool's full parameters and examples.""",

    # ── Categories ────────────────────────────────────────────
    "quickstart": """# Quick Start Guide

## Your first AKB session

### Step 1: Discover
```
akb_list_vaults()
→ [{"name": "engineering", "description": "Engineering docs", ...}]
```

### Step 2: Explore
```
akb_browse(vault="engineering")
→ collections: ["api-specs", "decisions", "meeting-notes"]

akb_browse(vault="engineering", collection="decisions")
→ items: [{name: "use-grpc.md", path: "decisions/use-grpc.md", type: "document", ...}]
```

### Step 3: Read
```
akb_get(uri="akb://engineering/doc/decisions/use-grpc.md")
→ full document with metadata

akb_drill_down(uri="akb://engineering/doc/decisions/use-grpc.md", section="Background")
→ just the Background section
```
The `uri` is an AKB URI of the form `akb://{vault}/{type}/{identifier}`.

### Step 4: Search
```
akb_search(query="authentication flow")
→ ranked results (documents + tables + files) with source_type, uri, score
```

### Step 5: Write
```
akb_put(
  vault="engineering",
  collection="decisions",
  title="Switch to OAuth2",
  content="## Decision\\n\\nWe're switching...",
  type="decision",
  tags=["auth", "security"],
  related_to=["akb://engineering/doc/decisions/oauth-research.md"]  # link to related doc
)
```

💡 Next: `akb_help(topic="documents")` for full CRUD details""",

    "documents": """# Document Tools

## Overview
Documents are Markdown files stored in Git with structured metadata.
Each document has: vault, collection (directory), title, content, type, tags, status.

## Tools

| Tool | Use when... |
|------|-------------|
| `akb_put` | Creating a new document |
| `akb_get` | Reading a document by ID or path |
| `akb_update` | Changing content, title, status, or tags |
| `akb_edit` | Applying a partial edit via exact string replacement (saves tokens) |
| `akb_delete` | Removing a document |
| `akb_browse` | Exploring what exists (tree view) |
| `akb_drill_down` | Reading specific sections of a long document |
| `akb_put_image` | Uploading a local image to embed in Markdown |
| `akb_create_collection` | Creating an empty collection (folder) in a vault |
| `akb_delete_collection` | Deleting a collection (with optional `recursive=true` cascade) |

## Document Types
Free-form — any string is accepted, EXCEPT `skill`, which is reserved for the
system-managed vault-skill document. Recommended vocabulary:
`note` (default), `report`, `decision`, `spec`, `plan`, `session`, `task`, `reference`.
Use a custom value when none fit (e.g. an OKF concept type).

## Document Status
`draft` (default) → `active` → `archived`. Soft lifecycle signal; `archived`
docs are excluded from default search/browse (pass `include_archived` to
include them). Set on create with `akb_put(status=...)` or change later with
`akb_update`.

## Key Patterns

**Create with relationships:**
```
akb_put(..., related_to=["akb://v/doc/path/to/related.md"], depends_on=["akb://v/doc/path/to/prereq.md"])
```

**Partial read (save tokens):**
```
akb_browse(vault="v")            # default depth=1 — root + first level of collection contents
akb_browse(vault="v", depth=0)   # narrowest — root contents only, no descent
akb_browse(vault="v", depth=-1)  # heaviest — entire subtree of the vault
akb_drill_down(uri="akb://v/doc/path/to/file.md", section="API")  # one section
```

**Update only what changed:**
```
akb_update(uri="akb://v/doc/path/to/file.md", tags=["urgent"], message="Mark as urgent")
```

**Partial content edit (exact text replacement):**
```
akb_edit(uri="akb://v/doc/path/to/file.md", old_string="old text", new_string="new text")
```

💡 Details: `akb_help(topic="akb_put")`, `akb_help(topic="akb_edit")`, `akb_help(topic="akb_browse")`""",

    "search": """# Search & Discovery

## akb_grep — Exact Text Search & Replace
Find exact strings or regex patterns across documents. Use when you need precision, not meaning.
Add `replace` to find-and-replace across all matching documents in one call.
`limit` controls only the returned preview; `max_replacements` is the separate
write budget and rejects the call before any write when the scope is larger.

```
akb_grep(pattern="PostgreSQL 14")                                      # Find exact string
akb_grep(pattern="api/v1/.*users", regex=true, vault="eng")           # Regex search
akb_grep(pattern="TODO", collection="specs")                           # Search in collection
akb_grep(pattern="PostgreSQL 14", vault="eng", replace="PostgreSQL 16") # Find & replace
```

## akb_search — Hybrid Search
Combines **vector similarity** (semantic meaning) with **keyword matching**.

```
akb_search(query="how does authentication work")
akb_search(query="gRPC vs REST", vault="engineering", type="decision")
akb_search(query="gRPC", doc_types=["spec", "decision"], archive_scope="archived")
akb_search(query="invoice", tags=["finance"])
# restrict to a known set of resources (hybrid retrieval runs only inside them):
akb_search(query="auth flow", source_uris=[
    "akb://engineering/coll/specs/doc/auth.md",
    "akb://engineering/coll/decisions/doc/oauth.md",
])
```

**Results include:**
- `score`: relevance (0-1)
- `title`, `summary`: overview
- `matched_section`: the most relevant chunk
- `source_type`: `"document"`, `"table"`, or `"file"` — **dispatch follow-up tool accordingly**
- `uri`: pass to `akb_get` / `akb_drill_down` for documents,
        `akb_sql` for tables, `akb_get_file` for files
- `vault`, `path`, `tags`, `doc_type`: metadata

`akb_search` surfaces documents **and** tables **and** files in one
ranked list. Use `source_type="document"`, `"table"`, or `"file"` to select a resource kind.
For documents, `time_range` can restrict creation or last update time. Supply
`gte` for an inclusive start and/or `lt` for an exclusive end.

## akb_browse — Tree Navigation
When you want to **see everything** rather than search:

```
akb_browse(vault="v")                        # Root + first collection level (default depth=1)
akb_browse(vault="v", collection="specs")    # Drill into specs/, direct children only
akb_browse(vault="v", depth=-1)              # Entire vault subtree in one call
```

## akb_drill_down — Section Reader
When a document is long and you only need one part:

```
akb_drill_down(uri="akb://v/doc/path/to/file.md")                    # All sections
akb_drill_down(uri="akb://v/doc/path/to/file.md", section="Setup")   # Body chunks matching "Setup"
akb_drill_down(uri="akb://v/doc/path/to/file.md", mode="outline", section="# Setup")  # Heading and descendants
```

## Search → Read Pattern
```
results = akb_search(query="deployment process")
r = results[0]

# Dispatch by source_type — documents, tables, and files share the search
# surface but need different read tools.
if r.source_type == "document":
    doc = akb_get(uri=r.uri)
    section = akb_drill_down(uri=r.uri, section="Steps")
elif r.source_type == "table":
    rows = akb_sql(vault=r.vault, sql=f"SELECT * FROM {r.title}")
elif r.source_type == "file":
    file = akb_get_file(uri=r.uri)
```

💡 Tip: search works across ALL vaults you have access to. Use `vault=` to narrow down.""",

    "tables": """# Structured Data Tables

Tables are **real PostgreSQL tables** — full SQL support including
GROUP BY, JOIN, subqueries, window functions, proper type sorting.
Tables appear in `akb_browse` alongside documents and files.

## Tools

| Tool | Description |
|------|-------------|
| `akb_create_table` | Create table (DDL) |
| `akb_browse(content_type="tables")` | List tables in a vault |
| `akb_sql` | Execute any SQL (SELECT/INSERT/UPDATE/DELETE) |
| `akb_alter_table` | Add/remove/rename columns (DDL) |
| `akb_drop_table` | Delete table (DDL) |
| `akb_link` | Connect table to documents or files |

## Column Types
`text`, `number`, `boolean`, `date`, `json`

## Example
```
akb_create_table(vault="finance", name="expenses",
  columns=[
    {"name": "description", "type": "text"},
    {"name": "amount", "type": "number"},
    {"name": "category", "type": "text"},
    {"name": "date", "type": "date"}
  ])

akb_sql(vault="finance",
  sql="INSERT INTO expenses (description, amount, category) VALUES ('서버 비용', 500000, 'infra')")

akb_sql(vault="finance",
  sql="SELECT category, SUM(amount), COUNT(*) FROM expenses GROUP BY category")

akb_sql(vault="finance",
  sql="SELECT * FROM expenses WHERE amount > 100000 ORDER BY date DESC")
```""",

    "access": """# Access Control & Vault Management

## Roles (highest → lowest)
`owner` → `admin` → `writer` → `reader`

| Role | Read | Write | Manage members | Delete vault |
|------|------|-------|----------------|-------------|
| reader | ✓ | | | |
| writer | ✓ | ✓ | | |
| admin | ✓ | ✓ | ✓ | ✓ |
| owner | ✓ | ✓ | ✓ | ✓ |

## Tools

```
akb_search_users(query="kim")           # Find a user
akb_grant(vault="v", user="kim", role="writer")  # Grant access
akb_revoke(vault="v", user="kim")       # Remove access
akb_vault_members(vault="v")            # List the owner and explicit members
akb_explain_access(vault="v", user="kim")  # Inspect membership and other access paths
akb_vault_info(vault="v")               # Vault stats
akb_transfer_ownership(vault="v", new_owner="kim")
akb_archive_vault(vault="v")            # Make read-only
```

## Create a Vault with Template
```
akb_create_vault(name="my-project", description="...", template="engineering")
```
Templates: `engineering`, `qa`, `hr`, `finance`, `management`, `issue-tracking`, `product`""",

    "history": """# Activity & Diff — Vault History

Audit who changed what and when via Git history. Use `akb_diff` to
inspect the actual content change for a specific commit.

## Activity History (Git-based)
```
akb_activity(vault="eng")                              # What happened in this vault?
akb_activity(vault="eng", collection="specs")          # Only specs/ changes
akb_activity(vault="eng", author="김영로")              # What did 김영로 do?
akb_activity(vault="eng", since="2026-04-01", limit=5) # Recent 5 since April
```

## Content Diff
```
akb_diff(uri="akb://eng/doc/specs/api.md", commit="abc123")  # What changed in this commit?
```""",

    "publishing": """# Public Sharing — Documents, Tables, and Files

Create shareable URLs accessible without authentication. Supports
expiration, password protection, view limits, snapshot mode, and
section filters.

Every CRUD call returns the same canonical publication dict — `slug`
is the only identifier you need, `share_url` is always absolute.

## Document share (default)
```
akb_publish(uri="akb://eng/doc/specs/api.md")
→ {
    "slug": "abc123",
    "share_url": "https://akb.example.com/p/abc123",
    "resource_type": "document",
    "resource_uri": "akb://eng/doc/specs/api.md",
    "vault": "eng",
    "mode": "live",
    "password_protected": false,
    ...
  }
```

## Document share with options
```
akb_publish(
    uri="akb://eng/doc/specs/api.md",
    expires_in="7d",          # auto-expire
    password="secret",        # bcrypt-hashed
    max_views=100,            # limit
    section_filter="Architecture",  # render only this heading section
    title="Custom title"
)
```

## Table query share (canned SQL with URL parameters)
```
akb_publish(
    vault="sales", resource_type="table_query",
    query_sql="SELECT * FROM pipeline WHERE region = :region AND amount >= :min",
    query_params={
        "region": {"type": "text", "default": "ALL"},
        "min": {"type": "number", "default": 0, "required": false}
    }
)
# Visitors call: /p/{slug}?region=KR&min=1000
# Output formats: ?format=json (default), ?format=csv, ?format=html
# Read-only: only SELECT/WITH allowed
```

## File share
```
akb_publish(uri="akb://docs/file/<file_uuid>", resource_type="file")
# /p/{slug} returns metadata; /p/{slug}/download streams the bytes
```

## List + manage shares
```
akb_publications(vault="eng")                            # All publications in vault
akb_publications(vault="eng", resource_type="file")      # Filter by type

akb_unpublish(slug="abc123")                       # Remove one specific share
akb_unpublish(uri="akb://eng/doc/specs/api.md")    # Remove every share for a doc
akb_unpublish(uri="akb://docs/file/<uuid>")        # Remove every share for a file
# → {"deleted": N}
```

## Snapshot mode (table_query only)
Freeze a query result to S3 — survives backend restarts and reduces
load. Subsequent /p/{slug} returns the cached snapshot. Snapshot is a
state transition, not a publish-time option:
```
akb_publication_snapshot(slug="abc123")
# → publication dict with mode='snapshot', snapshot_at set
```

💡 Shares can be embedded via `<iframe src="/p/{slug}/embed">` or
via oEmbed at `/api/v1/oembed?url=/p/{slug}`. Disable embedding with
`allow_embed=false`.""",

    "relations": """# Knowledge Graph — Cross-Type Relations

## URI Scheme
Every resource has an AKB URI: `akb://{vault}/{type}/{identifier}`
- Document: `akb://eng/doc/specs/api-v2.md`
- Table: `akb://eng/table/experiments`
- File: `akb://eng/file/abc123`

Browse results include the `uri` field for each resource.

## Relation Types
- `depends_on` — prerequisite dependency
- `related_to` — bidirectional association
- `implements` — implements a spec/decision
- `references` — references data in another resource
- `attached_to` — file attachment (e.g. diagram → doc)
- `derived_from` — data lineage

## Creating Links

Structured relations are vault-local: every source and target below must use
the same vault. To cite content in another vault, keep the `akb://` URI as an
ordinary Markdown link. AKB preserves that authored link but does not query the
target or add it to either vault's graph.

**Explicit (any resource type):**
```
akb_link(
  source="akb://eng/doc/specs/api.md",
  target="akb://eng/table/api-endpoints",
  relation="references")

akb_link(
  source="akb://eng/file/abc123",
  target="akb://eng/doc/specs/api.md",
  relation="attached_to")
```

A new explicit link is `strong` unless you pass `edge_type="weak"` for a looser
connection. Linking the same edge again with an `edge_type` sets it; linking it
again with none leaves its strength as it is.
Links AKB derives from document metadata or Markdown body content are always
`weak`.

**When creating a document (doc→doc only):**
```
akb_put(..., depends_on=["akb://eng/doc/specs/spec1.md"], related_to=["akb://eng/doc/notes/note2.md"])
```

**Via markdown links in content:**
```
See the [experiment results](akb://eng/table/experiments) for details.
```

## Removing Links
```
akb_unlink(
  source="akb://eng/doc/specs/api.md",
  target="akb://eng/table/api-endpoints",
  relation="references")

akb_unlink(
  source="akb://eng/doc/specs/api.md",
  target="akb://eng/table/api-endpoints")  # removes all explicit relations between them
```

## Querying Relations
```
akb_relations(uri="akb://eng/doc/specs/api.md")
akb_relations(uri="akb://eng/table/experiments", direction="incoming")
```
Each returned row has `kind="explicit"` for an `akb_link` edge or
`kind="implicit"` when it is managed by document metadata/body content, and an
`edge_type` of `strong` or `weak` (implicit rows are always `weak`).
Remove explicit rows with `akb_unlink`; edit the source document to remove an
implicit row.

## Graph View
```
akb_graph(vault="eng")                           # Full vault graph (all types)
akb_graph(uri="akb://eng/doc/specs/api.md", hops=2)
akb_graph(uri="akb://eng/doc/specs/api.md", direction="outward")   # Outgoing edges + what was derived from it and what depends on it
```

## Provenance
```
akb_provenance(uri="akb://eng/doc/specs/api.md")
→ who created it, when, and visible same-vault relations (including cross-type)
```""",

    # ── Workflows ─────────────────────────────────────────────
    "link-documents": """# Workflow: Linking Documents (legacy — see link-resources)
Use `akb_help(topic="link-resources")` for the updated cross-type linking guide.""",

    "link-resources": """# Workflow: Linking Resources (Documents, Tables, Files)

## Goal: Build a connected knowledge graph across all data types

### Step 1: Browse to find resources and their URIs
```
akb_browse(vault="eng")
→ collections, tables, files — each with a `uri` field
```

### Step 2: Create explicit links with akb_link
```
# Link a design doc to the experiment results table
akb_link(
  source="akb://eng/doc/specs/experiment-design.md",
  target="akb://eng/table/experiment-results",
  relation="references")

# Attach a diagram file to a spec
akb_link(
  source="akb://eng/file/arch-diagram-abc123",
  target="akb://eng/doc/specs/architecture.md",
  relation="attached_to")

# Mark a report as derived from a data table
akb_link(
  source="akb://eng/doc/reports/q1-summary.md",
  target="akb://eng/table/quarterly-metrics",
  relation="derived_from")
```

### Step 3: Create document with doc→doc links
```
result = akb_put(vault="eng", collection="decisions", title="API Redesign",
  content="Based on [experiment results](akb://eng/table/experiments)...",
  depends_on=["akb://eng/doc/specs/spec1.md"], related_to=["akb://eng/doc/reviews/review.md"])
# result["uri"] → "akb://eng/doc/decisions/api-redesign.md"
```

### Step 4: Verify the graph
```
akb_relations(uri="akb://eng/doc/specs/experiment-design.md")
akb_graph(uri="akb://eng/doc/specs/experiment-design.md", hops=2)
```

### Step 5: Remove a link if needed
```
akb_unlink(
  source="akb://eng/doc/specs/experiment-design.md",
  target="akb://eng/table/experiment-results",
  relation="references")
```

💡 When a resource is deleted, its edges are automatically cleaned up.""",

    "research": """# Workflow: Research a Topic

## Goal: Find everything about X, summarize, create a new document

### Step 1: Broad search
```
results = akb_search(query="authentication")
# Each result has a `uri` field — pass that to follow-up tools.
```

### Step 2: Read the top results
```
akb_get(uri="akb://eng/doc/specs/top1.md")
akb_drill_down(uri="akb://eng/doc/specs/top2.md", section="Implementation")
```

### Step 3: Check related documents
```
akb_relations(uri="akb://eng/doc/specs/top1.md")
# Follow the links for more context
```

### Step 4: Write a summary
```
summary = akb_put(vault="eng", collection="reports",
  title="Authentication System Overview",
  type="report",
  content="## Summary\\n\\nBased on ...",
  related_to=["akb://eng/doc/specs/top1.md", "akb://eng/doc/specs/top2.md"],
  tags=["auth", "research"])
# summary["uri"] → use with akb_link, akb_relations, akb_publish, etc.
```""",

    "onboarding": """# Workflow: Set Up a New Project Vault

### Step 1: Create vault with template
```
akb_create_vault(name="my-project", description="Project X knowledge base", template="engineering")
```
Templates pre-create useful collections (specs, decisions, guides, etc.)

### Step 2: Browse the template structure
```
akb_browse(vault="my-project", depth=-1)  # see the entire template subtree
```

### Step 3: Invite team members
```
akb_search_users(query="kim")
akb_grant(vault="my-project", user="kim-dev", role="writer")
akb_grant(vault="my-project", user="pm-lee", role="reader")
```

### Step 4: Add initial documents
```
akb_put(vault="my-project", collection="decisions",
  title="Tech Stack Decision", type="decision", ...)
```

### Step 5: Set up data tracking (optional)
```
akb_create_table(vault="my-project", name="tasks",
  columns=[{"name":"task","type":"text"}, {"name":"status","type":"text"}, {"name":"assignee","type":"text"}])
```""",

    "data-tracking": """# Workflow: Track Structured Data

## Use tables for data that doesn't fit in documents

### Example: Sprint Task Board
```
akb_create_table(vault="v", name="tasks",
  columns=[
    {"name": "task", "type": "text"},
    {"name": "assignee", "type": "text"},
    {"name": "status", "type": "text"},
    {"name": "priority", "type": "number"},
    {"name": "due_date", "type": "date"}
  ])

akb_sql(vault="v",
  sql="INSERT INTO tasks (task, assignee, status, priority, due_date) VALUES ('Implement login', 'kim', 'in_progress', 1, '2026-04-10')")

# Who's overdue?
akb_sql(vault="v",
  sql="SELECT * FROM tasks WHERE status='in_progress' AND due_date < '2026-04-03'")

# Summary stats
akb_sql(vault="v",
  sql="SELECT status, COUNT(*) FROM tasks GROUP BY status")
```""",

    # ── Individual Tools ──────────────────────────────────────
    "akb_help": """# akb_help

Get help on AKB tools and workflows.

```
akb_help()                          # Overview + all categories
akb_help(topic="quickstart")        # Step-by-step first session
akb_help(topic="documents")         # Document CRUD tools
akb_help(topic="akb_put")           # Specific tool details
akb_help(topic="link-resources")    # Workflow guide
```""",

    "akb_put": """# akb_put — Store a Document

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| vault | ✓ | Target vault name |
| collection | ✓ | Directory path (e.g. "api-specs", "meeting-notes"). `overview` is a reserved system collection (vault-skill only) |
| title | ✓ | Document title |
| title_conflict_policy | | `allow` (default) keeps duplicate titles. `reject` checks for an existing title in the target collection before creating the document. |
| slug | | Optional filename slug. When omitted, the path is derived from `title`; pass this to pin a stable URI filename independently of the display title. |
| content | ✓ | Markdown body |
| type | | free-form except reserved `skill`; recommended: note, report, decision, spec, plan, session, task, reference |
| tags | | ["auth", "api"] |
| domain | | engineering, product, ops, legal, etc. |
| summary | | Brief summary (auto-generated if omitted) |
| depends_on | | Same-vault URIs of prerequisite documents |
| related_to | | Same-vault URIs of related documents |

## Examples

**Simple note:**
```
akb_put(vault="eng", collection="notes", title="Meeting Notes 2026-04-03",
  content="## Attendees\\n- Kim, Lee\\n\\n## Discussion\\n...")
```

**Stable path, friendly title:**
```
akb_put(vault="eng", collection="issues", title="Fix login redirect loop",
  slug="github-issue-123",
  content="## Context\\n...")
# uri: akb://eng/coll/issues/doc/github-issue-123.md
```

**Decision record with links:**
```
akb_put(vault="eng", collection="decisions", title="Adopt gRPC",
  type="decision", tags=["grpc", "api"],
  content="## Context\\n...\\n## Decision\\n...\\n## Consequences\\n...",
  depends_on=["akb://eng/doc/specs/api-spec.md"],
  related_to=["akb://eng/doc/analysis/rest-analysis.md"])
```

## Returns
```json
{"uri": "akb://eng/doc/decisions/adopt-grpc.md", "path": "decisions/adopt-grpc.md", "chunks_indexed": 5}
```""",

    "akb_get": """# akb_get — Retrieve a Document

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Document AKB URI — `akb://{vault}[/coll/{coll_path}]/doc/{filename}` |

## Returns
Full document: title, content, metadata (type, tags, status, created_by, dates), relations.

## Examples
```
akb_get(uri="akb://eng/doc/decisions/adopt-grpc.md")
```

💡 For large documents, use `akb_drill_down` to read specific sections.""",

    "akb_update": """# akb_update — Update a Document

Only send fields you want to change. Unspecified fields remain unchanged.
`content` is the exception: when present, it replaces the **entire Markdown
body**. Never pass only a newly uploaded image or another partial fragment as
`content`; use a targeted `akb_edit` for that.

Any non-null `content`, including an empty string, requires `expected_commit`
or `expected_content_hash` from the read used to compose it. Both supplied
conditions must match. Missing/null conditions do not authorize a full rewrite;
blank or malformed tokens are invalid arguments.

`expected_commit` protects the exact revision. A body hash protects only body
equality: metadata-only changes and intermediate A→B→A body changes may pass.
Use the revision for a combined body/metadata change. On conflict, read and
review/merge the latest document; never fetch a fresh token solely to resend
an already-composed stale body. No automatic merge or force overwrite occurs.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Document AKB URI |
| content | | New Markdown body (replaces existing) |
| title | | New title |
| title_conflict_policy | | `allow` (default) or `reject`. When supplying a title, `reject` checks other documents in this collection. |
| status | | draft (default), active, archived |
| tags | | New tag list (replaces existing) |
| summary | | New summary |
| depends_on | | Update same-vault dependency list (akb:// URIs) |
| related_to | | Update same-vault related list (akb:// URIs) |
| message | | Git commit message |
| expected_commit | One for content | Original-read full revision; rejects any revision change |
| expected_content_hash | One for content | Original-read body hash; does not protect metadata |

## Examples
```
doc = akb_get(uri="akb://eng/doc/specs/api.md")
akb_update(uri=doc.uri, content=doc.content + "\nReviewed additions",
  expected_commit=doc.current_commit)

akb_update(uri="akb://eng/doc/specs/api.md", tags=["urgent", "reviewed"],
  message="Mark as urgent and reviewed")

akb_update(uri="akb://eng/doc/specs/api.md", status="archived",
  message="Superseded by akb://eng/doc/specs/api-v2.md")
```""",

    "akb_edit": """# akb_edit — Edit a Document by Exact Text Replacement

Apply a partial edit to a document's body by replacing exact text.
Much more efficient than akb_update(content=...) for small changes to large documents,
and much more reliable than line-based patching because LLMs don't have to count lines.

The edit is applied to the **Markdown body only** — frontmatter is unchanged.
Use akb_update for metadata changes (title, tags, status, etc.).

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Document AKB URI |
| old_string | ✓ | Exact text to find (must be unique unless replace_all=true) |
| new_string | ✓ | Replacement text (can be empty to delete) |
| replace_all | | If true, replaces every occurrence (default: false) |
| message | | Git commit message |
| base_commit | | Reject if the document moved since it was read |

## Uniqueness Rule
By default, `old_string` must match **exactly one** place in the document body.
If it appears multiple times, include more surrounding context to make it unique,
or set `replace_all=true` to replace every occurrence.

## Workflow
1. `akb_get(uri)` → read current content
2. Pick a distinctive piece of text you want to change
3. `akb_edit(uri, old_string="...", new_string="...")` → apply

For an inline image, upload it first with `akb_put_image`, then use the exact
returned `markdown` as part of `new_string`. Pass the `current_commit` returned
by `akb_get` as `base_commit` when concurrent writers are possible.

## Error Handling
Errors return `error: "edit_failed"` with a message explaining:
- `old_string cannot be empty`
- `old_string not found` — fetch fresh content and retry
- `old_string appears N times` — add context or set replace_all=true

## Examples
```
# Fix a typo
akb_edit(uri="akb://eng/doc/notes/notes.md",
  old_string="teh old typo",
  new_string="the old typo",
  message="Fix typo")

# Replace a whole paragraph (include enough context to be unique)
akb_edit(uri="akb://eng/doc/notes/notes.md",
  old_string="## Section A\\n\\nOriginal content of section A.",
  new_string="## Section A\\n\\nUpdated content with more details.",
  message="Rewrite section A")

# Delete a line (empty new_string)
akb_edit(uri="akb://eng/doc/notes/notes.md",
  old_string="\\nTODO: remove this line\\n",
  new_string="\\n")

# Replace every occurrence of a term
akb_edit(uri="akb://eng/doc/notes/notes.md",
  old_string="PostgreSQL 14",
  new_string="PostgreSQL 16",
  replace_all=true,
  message="Upgrade Postgres version")
```

💡 Tip: for whole-document rewrites use akb_update; for find-and-replace across many documents use akb_grep with `replace`.""",

    "akb_browse": """# akb_browse — Browse ALL Vault Content

Shows documents (by collection), tables, and files in one unified view.
Each item includes its `uri` for use with akb_link, akb_relations, etc.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | | Vault or collection URI. Takes precedence over vault and collection. |
| vault | | Required when uri is omitted |
| collection | | Collection path (omit for top-level) |
| depth | | 0 = direct children; N = descend N collection levels; -1 = entire subtree |
| content_type | | all (default), collections, documents, tables, files, or resources. Resources lists documents, tables and files without collection rows. |
| name_query | | Literal case-insensitive name/path substring, up to 200 characters. Uses cursor paging, as do resources and collections. Default page size is 100. |
| filter | | Filter the returned list or page by name/path. Choose filter or name_query. |
| archive_scope | | unarchived, archived, or all. Overrides include_archived. Archived scope excludes files and tables. Collection navigation depends on content_type. |
| include_archived | | Include archived documents when true (default false). |
| page_size | | Opt into identity-bounded pages (1–200); do not combine with legacy limit/offset |
| cursor | | Previous next_cursor for the same Vault, collection, depth, kind, archive scope and name query |

## Examples
```
akb_browse(vault="eng")                         # Default: root + 1 collection level (depth=1)
akb_browse(vault="eng", content_type="tables")  # Only tables (collections suppressed)
akb_browse(vault="eng", collection="specs")     # Drill into specs/, direct children
akb_browse(vault="eng", depth=-1)               # Entire vault subtree (unbounded)
akb_browse(vault="eng", depth=0)                # Strict: vault root contents only
akb_browse(uri="akb://eng/coll/specs", name_query="설계", content_type="resources", archive_scope="all")
```

## Large Vaults
Start with `akb_browse(vault="eng", depth=0, page_size=100)`, then follow
`next_cursor` until `complete=true`, or drill into a returned Collection URI.
Paged depth applies to collection rows too. `scanned` is the number of identities
examined on this page; archive/name filters can leave an empty page with a cursor.
There is no exact total. Stable order is kind, bytewise path, then identity;
concurrent changes require a refresh, not a snapshot guarantee. Page size bounds
identities/body reads, not encoded response bytes: request fewer items or omit
hashes/summaries when your client has a response budget. A client budget failure
after HTTP 200 is not a server failure. Legacy limit/offset only slices the full
listing after materialization and is not suitable for bounded database work.

💡 Use content_type to filter when you only need one data type.""",

    "akb_search": """# akb_search — Hybrid Search

Combines vector similarity (meaning) with keyword matching.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| query | ✓ | Natural language search query |
| vault | | Limit to specific vault |
| collection | | Limit to specific collection |
| type | | Existing single type filter, e.g. `note`, `report`, or `decision` |
| doc_types | | Match documents of any listed type. An empty list adds no restriction. |
| source_type | | Restrict the resource kind to `document`, `file`, or `table`. |
| time_range | | Requires `source_type="document"`. Select `field` (`created_at` or `updated_at`) and supply at least one of `gte` (inclusive) or `lt` (exclusive). Use RFC 3339 timestamps with a UTC offset and up to six fractional digits. |
| archive_scope | | `unarchived`, `archived`, or `all`. An explicit scope overrides `include_archived`. Archived-only searches return documents. |
| include_archived | | Include archived documents when true (default false). |
| source_uris | | Restrict candidates to these resource URIs. Omit or pass an empty list for the usual search scope. |
| tags | | Filter by tags |
| limit | | Max results (default 10, max 50) |

## Examples
```
akb_search(query="deployment process")
akb_search(query="인증 흐름", vault="eng", type="spec")
akb_search(query="budget", tags=["finance"], limit=5)
akb_search(query="release", source_type="document", doc_types=["decision", "report"], archive_scope="all")
akb_search(query="release", source_type="document", time_range={
    "field": "updated_at", "gte": "2026-11-10T00:00:00+09:00", "lt": "2026-11-11T00:00:00+09:00"
})
```

Filters intersect with the caller's readable vaults and with each other. For example,
`type="report"` together with `doc_types=["report", "note"]` selects only reports.
When a time range is supplied, the response includes the applied `time_range` in UTC,
even for an empty page. Hits are ranked by relevance.

## Result Fields
- `uri`: AKB URI — pass to akb_get / akb_drill_down (docs), akb_get_file (files), akb_sql (tables)
- `title`, `summary`: overview
- `score`: relevance (0.0-1.0)
- `matched_section`: the most relevant chunk
- `source_type`: `"document"`, `"table"`, or `"file"`
- `vault`, `collection`, `doc_type`, `tags`: metadata""",

    "akb_move": """# akb_move — Move a Document

Supply the document's `uri` and a new `collection`, `slug`, or both.
Use `title_conflict_policy="reject"` to check the document's display title in
the destination collection. A match returns `document_title_conflict` with
the existing path and title. The source document stays at its original path.
The default `allow` permits duplicate titles. An explicitly chosen slug
must still be free.

```
akb_move(uri="akb://eng/coll/drafts/doc/api-guide.md", collection="guides",
         title_conflict_policy="reject")
```""",

    "akb_grep": """# akb_grep — Exact Text / Regex Search & Replace

Find exact strings or regex patterns across document content.
Unlike akb_search (semantic), this finds **exact matches** — use it for
specific terms, URLs, code snippets, version numbers, error codes, etc.

Optionally pass `replace` to find-and-replace across all matching documents.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| pattern | ✓ | Non-empty text or regex to search for |
| vault | | Limit to a specific vault (required for replace) |
| collection | | Limit to a specific collection |
| regex | | Treat pattern as regex (default: false) |
| case_sensitive | | Case-sensitive match (default: false) |
| replace | | Replacement string — literal unless `regex=true`, which enables backreferences |
| limit | | Max documents to return (default 20; does not limit writes) |
| max_replacements | | Replace write budget (default 50, maximum 1000); larger scopes fail before writing |
| count_only | | Return exact per-resource counts without snippets |
| measurement_include_text_files | | Native mode: include admitted searchable text Files; binary Files stay excluded |

## When to use akb_grep vs akb_search
| Need | Tool |
|------|------|
| Find docs about "authentication" (concept) | `akb_search` |
| Find docs containing "JWT_SECRET" (exact string) | `akb_grep` |
| Find all references to a URL or API path | `akb_grep` |
| Find docs related to a topic | `akb_search` |
| Find docs with a specific version number | `akb_grep` |

## Search Examples
```
akb_grep(pattern="PostgreSQL")
akb_grep(pattern="api/v1/users", vault="eng")
akb_grep(pattern="TODO|FIXME", regex=true)
akb_grep(pattern="Bearer", case_sensitive=true)
akb_grep(pattern="Bearer", vault="eng", collection="specs", limit=25)
```

## Protective scope limits
On Native storage, candidate resources (10,000) and canonical search bytes
(128 MiB) are checked before bodies are read. `limit` caps returned previews,
not the scanned corpus; `count_only` does not bypass this protection either.
HTTP 422 / `grep_scope_too_large` means narrow the Vault or supported `collection`
scope (including descendants). `path` is not a supported grep parameter.
Do not retry an unchanged oversized scope or report it as zero matches/service
unavailable. An unknown client-side response-byte budget is separate from these
server scan limits and from 5xx backend/dependency failures.

## Replace Examples
```
# Simple text replace across a vault
akb_grep(pattern="PostgreSQL 14", vault="eng", replace="PostgreSQL 16")

# Regex replace with capture groups
akb_grep(pattern="v(\\d+)\\.1", vault="eng", regex=true, replace="v\\1.2")
```

**Tip:** Run grep WITHOUT replace first to preview matches, then add replace with
`max_replacements` set high enough for the intended scope.
Each changed document gets its own revision. If a write fails, replacement
stops. Earlier writes remain committed and are listed in `replacements`.
`details.failed_uri` identifies the document that stopped the batch, and
`details.partially_applied` is true when earlier writes committed. Then do not
send the same request again, which would replace the text again in a replaced
document that still matches; replace only the documents not replaced yet.
Bulk replacement cannot edit the vault guide. Its owner can edit it with `akb_update`.

## Result Structure
Each result includes `uri`, `vault`, `path`, `title`, and `matches` — a list of
`{section, text}` showing the section path and matched line.
File results additionally include `resource_type: "file"`, their canonical URI,
`revision`, and `content_hash`. On the native measurement backend every result
also carries `payload_placement` — which body placement the matched bytes were
read from; it names a storage strategy, never an address. If snippets hit
response safety bounds,
`truncated` is true and `truncation` reports the applied match/byte limits.
When replace is used, response also includes `replaced_docs` count and `replacements` list.""",

    "akb_drill_down": """# akb_drill_down — Section-Level Reader

Read specific sections of a document without loading everything.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Document AKB URI |
| mode | | `sections` (default) reads body chunks. `outline` lists distinct heading paths. |
| section | | In `sections`, match a heading substring. In `outline`, pass the exact path of a heading to include it and its descendants. |
| pattern | | Case-insensitive literal within one section body. A match can span multiple source chunks. |

## Examples
```
akb_drill_down(uri="akb://eng/doc/specs/api.md", mode="outline")
akb_drill_down(uri="akb://eng/doc/specs/api.md", mode="outline", section="# Guide > ## Setup")
akb_drill_down(uri="akb://eng/doc/specs/api.md", section="API", pattern="token")
```

Outline returns up to 50 matching paths in document order. When truncated,
use a more specific heading path. An unmatched outline returns an empty list.
In `sections` mode an empty match includes an outline to help you retry.
With `pattern`, `returned` counts the source chunks that contain matching text.
Each is returned once, in document order. Its `chunk_index` is the chunk's
position in the source body, which can differ from its search-index position.""",


    "akb_create_table": """# akb_create_table — Create a Table

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| vault | ✓ | Vault name |
| name | ✓ | Table name |
| description | | What this table is for |
| columns | ✓ | Column definitions |
| unique_keys | | Declarative UNIQUE keys: `[{name?, columns}]` |
| indexes | | Declarative lookup indexes: `[{name?, columns}]` |
| if_not_exists | | `true` → an existing table is not an error. Default `false`. |

## Column Types
`text`, `number`, `boolean`, `date`, `json`

## if_not_exists — "ensure this table exists"

Default (`false`) is unchanged: creating a table that already exists is a
`conflict` error.

With `if_not_exists=true` the request becomes "ensure this table exists":

| Table | Result |
|---|---|
| absent | created → `created: true` |
| present | **nothing is altered** → `created: false`, `outcome: "already_exists"` |

Must be a real boolean — the string `"true"` is rejected, not coerced.

**It never reconciles a schema.** If the stored table differs from what you
asked for, you get the STORED shape back plus:

- `matches_request` — `false` when anything differs
- `mismatches` — which of `columns` / `unique_keys` / `indexes` /
  `collection` / `description` differ

so you can decide whether to follow up with `akb_alter_table`. Do NOT assume
the columns you passed exist just because the call succeeded.

If your credential has write but not read access to the vault, the response is
only `{kind, name, created, outcome}` — the stored schema, `matches_request`
and `mismatches` are all withheld, because they would disclose a schema you are
not authorised to read. Their absence means "not disclosed", not "no
divergence".

Only a table already in THIS vault is suppressed. A name that collides with
another vault's physical table still conflicts.

## Unique keys & indexes
- `unique_keys` — single or composite UNIQUE constraints. Each item is
  `{name?, columns}`; `columns` is a list of existing column names.
  Omit `name` and AKB generates a deterministic, stable name. Use this
  (NOT `indexes`) when you want uniqueness enforced.
- `indexes` — plain lookup (btree) indexes. Each item is `{name?, columns}`;
  a column is a bare string or `{name, order}` with order `asc` (default)
  or `desc`.
- Declarative only — no raw SQL. Reserved bookkeeping columns
  (id/created_at/updated_at/created_by) cannot be referenced.

## Example
```
akb_create_table(vault="finance", name="invoices",
  description="Client invoice tracking",
  columns=[
    {"name": "client", "type": "text"},
    {"name": "amount", "type": "number"},
    {"name": "status", "type": "text"},
    {"name": "due_date", "type": "date"},
    {"name": "metadata", "type": "json"}
  ],
  unique_keys=[{"columns": ["client", "due_date"]}],
  indexes=[{"columns": ["status", {"name": "due_date", "order": "desc"}]}])
```""",

    "akb_list_vaults": """# akb_list_vaults — List Accessible Vaults

Lists accessible vaults with your effective `role` on each one. Archived vaults are
excluded by default. Use `include_archived=true` to include them, `filter` to
match names or descriptions, and `limit` / `offset` to page through matches.

```
akb_list_vaults(filter="eng", limit=10)
→ {"vaults": [{"name": "eng", "description": "...", "role": "writer"}], "total": 1, "returned": 1}
```""",

    "akb_create_vault": """# akb_create_vault — Create a Vault

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| name | ✓ | Unique across this AKB installation; lowercase letters and digits with single hyphens between words. Becomes part of the canonical `akb://` URI |
| description | | What this vault is for |
| template | | Pre-populate with collections |

## Templates
`engineering`, `qa`, `hr`, `finance`, `management`, `issue-tracking`, `product`

## Example
```
akb_create_vault(name="project-x", description="Project X docs", template="engineering")
```

If the name cannot be assigned, the tool returns the stable
`vault_name_unavailable` conflict without revealing another Vault's owner,
visibility, or state.""",

    "akb_create_collection": """# akb_create_collection — Create an Empty Collection

Creates a collection (folder) in a vault. Idempotent — returns
`{created: false}` if it already exists. No git side effect (empty
collections don't materialize as directories).

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| vault | ✓ | Vault name |
| path | ✓ | Collection path, e.g. 'api-specs', 'docs/guides' |
| summary | | Optional one-line description |

## Example
```
akb_create_collection(vault="eng", path="api-specs", summary="Public API contracts")
```

Requires writer role.""",

    "akb_delete_collection": """# akb_delete_collection — Delete a Collection

The `path` is treated as a **prefix**, not a single row. Deleting `P`
covers the row at `P` (if any) plus every sub-collection, document,
file, and table under `P/`.

- Empty mode (default): succeeds only if the row at `P` exists and
  nothing else lives under the prefix. Any sub-collection, document,
  file, or table rejects with `not_empty` and the counts.
- `recursive=true`: cascade-delete the row at `P` (if any), every
  sub-collection row beneath it, all documents (one git commit), and
  all files (s3 outbox). If any table is included, admin or owner role
  is required and the physical PostgreSQL tables are dropped.
- A path with no row and no descendants returns a NotFound error.
- On a Vault cut over to the Native authority, a collection that preserved
  pre-cutover documents reference keeps its row; the response counts it in
  `retained_collection_count`, with a `hint`, and lists it in
  `retained_collections` if you can read the Vault.
- If a recursive delete fails after some documents went, those stay deleted
  and the error says so, whatever its code, `internal` included
  (`details.partially_applied`, `details.deleted_docs`, and
  `details.deleted_uris` if you can read the Vault); act on its code as
  usual, and the same call continues with the rest. `details.uncertain_docs`
  (and `uncertain_uris`) counts deletions whose commit went unanswered:
  read those documents to see whether they went. `final_step_uncertain`
  says the last step's commit went unanswered (collections, files, tables,
  and the documents in `final_step_uris` on a Bare Git Vault); what the
  prefix holds now does not settle it. The same call sent again is checked
  as the first was and may be refused; only if it succeeds does it finish
  the delete. A recursive retry also deletes whatever was written under the
  prefix since, and with the first call may record `collection.delete`
  twice; a non-recursive one is refused if the collection is no longer
  empty. If the step went, a retry may answer not found: a non-recursive
  one, a recursive one on a Bare Git Vault, and on a Native one when no
  recursive delete of the prefix ever deleted a document. If a table appears
  under the prefix while a writer's delete runs, only an admin or owner can
  finish that delete.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| vault | ✓ | Vault name |
| path | ✓ | Collection path (prefix) |
| recursive | | Default `false`. Set `true` to cascade sub-collections + docs + files + tables. |

## Examples
```
akb_delete_collection(vault="eng", path="old-specs")
akb_delete_collection(vault="eng", path="legacy", recursive=True)
```

Requires writer role, or admin/owner when the collection contains tables.""",

    "akb_delete": """# akb_delete — Delete a Document

⚠️ Permanent. Removes from Git, search index, and knowledge graph edges.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Document AKB URI |

## Example
```
akb_delete(uri="akb://eng/doc/specs/api.md")
```

Requires writer role. All edges referencing this document are automatically cleaned up.""",

    "akb_relations": """# akb_relations — Resource Relations (Cross-Type)

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Resource AKB URI (from akb_browse results) |
| direction | | incoming, outgoing, both (default) |
| type | | depends_on, related_to, implements, references, attached_to, derived_from |

## Examples
```
akb_relations(uri="akb://eng/doc/specs/api.md")
akb_relations(uri="akb://eng/table/experiments", direction="incoming")
```

Every returned row includes `kind`: `explicit` rows are removable with
`akb_unlink`; `implicit` rows must be removed by editing the document metadata
or Markdown link that generated them. Each row also includes `edge_type`
(`strong` or `weak`): implicit rows are always `weak`, and an explicit row is
`strong` unless it was linked as `weak`. Relations never cross vaults.

Each row names the resource at the other end: `name` is its title. A document
row also carries `title`, `doc_type`, `tags` and `path`; a table or file row
carries `title`. Each row also has `updated_at` (UTC, e.g.
`2026-10-20T13:08:25Z`): when that resource last changed; absent if unknown.""",

    "akb_graph": """# akb_graph — Knowledge Graph (Cross-Type)

Shows nodes (documents, tables, files) and edges (all relation types).

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| vault | | Vault name (use for full-vault graph) |
| uri | | Center node AKB URI (use to anchor on a specific resource) |
| hops | | BFS traversal radius (1-5, default 2) |
| limit | | Max nodes (1-200, default 50) |
| edge_type | | `strong` or `weak`, with `uri` only: walk and return just edges of that strength (default: every edge) |
| direction | | `both` (default) or `outward`, with `uri` only: `outward` follows each node's outgoing edges plus incoming `derived_from` and `depends_on` edges |

Pass either `vault` (full vault graph) or `uri` (graph anchored on one resource).

Each edge carries `kind` (`explicit` | `implicit`) and `edge_type` (`strong` |
`weak`; implicit edges are always `weak`).

Each node's `name` is its title. A document node also carries `title`,
`doc_type`, `tags` and `path`; a table or file node carries `title`. Each node
also has `updated_at` (UTC, e.g. `2026-10-20T13:08:25Z`): when its resource
last changed; absent when unknown.

`edge_type` restricts the walk itself: a neighbour reachable only through an
edge of the other strength is not visited, so `limit` is spent on the
neighbours you asked for. The vault graph (`vault`, no `uri`) always returns
every edge; combining it with `edge_type` is refused. A `uri` result reports
`truncated: true` when `limit` cut the walk short.

`direction` chooses which edges of a reached node the walk follows. `both`
takes every edge touching it, so a hub (a cluster many documents point at)
pulls in everything that points at it. `outward` takes its outgoing edges, its
own context (the cluster, node, service or owner it names), plus two kinds of
incoming edge: `derived_from` (what was derived from it, such as a postmortem
derived from an incident) and `depends_on` (what depends on it and so is
affected by it: from a service, the services that depend on it, then the ones
that depend on those, a level per hop). Any other incoming edge (`related_to`,
`references`, `links_to`, ...) is some other resource's context, and the walk
stops there instead of fanning out through it. A resource many others depend on
still pulls those dependents in; `limit` and `truncated` apply as usual. It
combines with `edge_type`, and only the edges the walk followed are returned.
With `vault` and no `uri`, `outward` is refused.

## Examples
```
akb_graph(vault="eng")                                            # Full vault graph
akb_graph(uri="akb://eng/table/experiments", hops=2)              # From a table
akb_graph(uri="akb://eng/doc/specs/api.md", hops=3)               # 3-hop from doc
akb_graph(uri="akb://eng/doc/specs/api.md", edge_type="strong")   # Strong links only
akb_graph(uri="akb://eng/doc/incidents/inc-42.md",
  edge_type="strong", direction="outward")                        # Its own context + what was derived from it and what depends on it
```""",

    "akb_provenance": """# akb_provenance — Document Provenance

Shows who created a document, when, and its visible same-vault relations
(including cross-type).

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Document AKB URI |

## Example
```
akb_provenance(uri="akb://eng/doc/specs/api.md")
→ {doc_id, title, path, vault, uri, created_by, created_at, updated_at, current_commit, relations: [...]}
```""",

    "akb_history": """# akb_history — Document Version History

```
akb_history(uri="akb://eng/doc/specs/api.md")
→ [{"hash": "abc123def456", "date": "2026-04-03T12:00:00", "author": "admin", "message": "Update specs"}]

akb_get(uri="akb://eng/doc/specs/api.md", version="abc123def456")
→ content at that specific version
```

Each document change creates a Git commit. Use akb_history to see all versions, then akb_get with version= to read any past version.""",

    "akb_activity": """# akb_activity — Vault Activity History

Shows document revision activity, newest first. An author filter matches a
case-insensitive substring of either the author or the recorded agent.

```
akb_activity(vault="eng")                              # All activity
akb_activity(vault="eng", collection="specs")          # Only specs/ changes
akb_activity(vault="eng", author="김영로")              # By author
akb_activity(vault="eng", since="2026-04-01", limit=5) # Since date
akb_activity(vault="eng", author="김", since="2026-04-01", until="2026-05-01T00:00:00Z")
```

When using `until`, supply an RFC 3339 timestamp with an offset and up to six fractional
digits. The end is exclusive. A paired `since` is inclusive; a date or a
timezone-free start uses UTC. `truncated` indicates additional matching entries.

Each entry includes:
- hash: commit hash (use with akb_diff)
- subject: commit message
- author/agent: who made the change
- action: create/update/delete
- summary: change description
- files: [{path, change: added/modified/deleted}]

Use `akb_diff(uri, commit=hash)` to see the actual content diff.""",

    "akb_diff": """# akb_diff — Document Content Diff

Shows what was added/removed in a specific commit.

```
akb_diff(uri="akb://eng/doc/specs/api.md", commit="abc123def456")
```

Returns:
- file: document path
- type: added/modified/deleted
- diff: unified diff (+ for additions, - for removals)

Find commit hashes via:
- akb_history(uri) → per-document versions
- akb_activity(vault) → vault-wide activity""",

    "akb_publish": """# akb_publish — Create a Public Share

Create a shareable URL accessible without authentication. Supports
documents, files, and table queries. Returns the canonical publication
dict — `slug` is the only identifier you need, `share_url` is always
absolute and ready to paste.

## Document
```
akb_publish(uri="akb://v/doc/specs/api.md")
→ {
    "slug": "abc123",
    "share_url": "https://akb.example.com/p/abc123",
    "resource_type": "document",
    "resource_uri": "akb://v/doc/specs/api.md",
    "vault": "v",
    "mode": "live",
    "view_count": 0,
    "password_protected": false,
    ...
  }

# With options
akb_publish(uri="akb://v/doc/specs/api.md",
            expires_in="7d", password="secret",
            max_views=100, section_filter="Architecture")
```

## Table query (canned SQL with URL parameters)
```
akb_publish(vault="sales", resource_type="table_query",
            query_sql="SELECT * FROM pipeline WHERE region = :region",
            query_params={"region": {"type": "text", "default": "ALL"}})
# /p/{slug}?region=KR  → JSON  (or ?format=csv|html)
```

## File
```
akb_publish(uri="akb://docs/file/<uuid>", resource_type="file")
# /p/{slug} returns metadata; /p/{slug}/download streams the file bytes
```

## Options
| Field | Description |
|-------|-------------|
| `expires_in` | '1h', '7d', '30d', or 'never' (default) |
| `password` | bcrypt-hashed; visitors must POST /p/{slug}/auth |
| `max_views` | auto-expire after N views |
| `title` | display title override |
| `section_filter` | (document) filter to a heading section |
| `allow_embed` | true (default) — set false to block iframe/oEmbed |

Note: publications are always created in `mode='live'`. To freeze a
table_query publication's result, call `akb_publication_snapshot` afterwards.""",

    "akb_unpublish": """# akb_unpublish — Delete Publication(s)

```
akb_unpublish(slug="abc123")                       # Remove this one publication
akb_unpublish(uri="akb://v/doc/specs/api.md")      # Remove every share for a doc
akb_unpublish(uri="akb://v/file/<uuid>")           # Remove every share for a file
→ {"deleted": N}
```

Removing by `uri` is handy when you re-publish a resource and want to
clear stale shares first. table_query publications have no resource
URI — remove them by `slug`.""",

    "akb_publications": """# akb_publications — List Publications

```
akb_publications(vault="v")                          # All publications in a vault
akb_publications(vault="v", resource_type="document") # Filter by type
akb_publications(vault="v", resource_type="file")
akb_publications(vault="v", resource_type="table_query")
```

Each item is the canonical publication dict — same shape `akb_publish`
returns. The fields you'll typically read: `slug`, `share_url`, `title`,
`resource_type`, `view_count`, `expires_at`, `mode`, `password_protected`.""",

    "akb_publication_snapshot": """# akb_publication_snapshot — Freeze a Table Query Publication

Execute a table_query share's SQL once and store the result in S3.
Subsequent /p/{slug} returns the cached snapshot — survives backend
restarts and reduces DB load. Identified by `slug` alone; the owning
vault is resolved automatically and writer access is verified.

```
akb_publication_snapshot(slug="abc123")
→ publication dict with mode='snapshot' and snapshot_at set
```

Only applies to resource_type='table_query'.""",

    "akb_grant": """# akb_grant — Grant Vault Access

```
akb_grant(vault="v", user="kim", role="writer")
```
Roles: reader, writer, admin. Must be owner or admin.""",

    "akb_revoke": """# akb_revoke — Remove Vault Access

```
akb_revoke(vault="v", user="kim")
```

Requires owner or admin role. Cannot revoke the owner.""",

    "akb_vault_info": """# akb_vault_info — Vault Statistics

```
akb_vault_info(vault="v")
→ {name, description, owner, member_count, document_count, table_count, file_count, edge_count, last_activity, created_at}
```""",

    "akb_vault_members": """# akb_vault_members — List Members

```
akb_vault_members(vault="v")
→ [{username, display_name, role, granted_at}, ...]
```

Roles: owner, admin, writer, reader.""",

    "akb_explain_access": """# akb_explain_access — Explain a User’s Vault Access

```
akb_explain_access(vault="eng", user="kim")
```

Pass the vault name and the target username. You need reader access to look up
yourself and admin access to look up another user.

`effective_role` is the stored membership role. `derived_role` is computed from
the grants in `contributions`. Both roles can be null, including for a vault
owner with no explicit membership. `non_member_paths` reports ownership,
system administration, the vault’s public access level and its write policy.""",

    "akb_search_users": """# akb_search_users — Find Users

```
akb_search_users(query="kim")
akb_search_users(query="kim", limit=5)
```

Search by username, display name, or email. Use before `akb_grant`.""",

    "akb_transfer_ownership": """# akb_transfer_ownership — Transfer Vault Ownership

```
akb_transfer_ownership(vault="v", new_owner="kim")
```

⚠️ Only the current owner can do this. You become admin after transfer.""",

    "akb_archive_vault": """# akb_archive_vault — Archive Vault (Read-Only)

```
akb_archive_vault(vault="v")
```

⚠️ Makes vault read-only. No new documents, table writes, or file uploads. Owner only.""",

    "akb_set_public": """# akb_set_public — Set Vault Public Access

```
akb_set_public(vault="v", level="reader")
```

Levels:
- `none` — grants no access through the public level
- `reader` — gives authenticated users read access
- `writer` — gives authenticated users read and write access

Requires owner access to an active vault. To share a resource through a link
that people can open without signing in, use `akb_publish`.""",

    "akb_whoami": """# akb_whoami — Check Your Identity

```
akb_whoami()
```

Returns your current profile: username, display name, email, admin status, account creation date.
Use this to verify who you are authenticated as.""",

    "akb_delete_vault": """# akb_delete_vault — Delete Vault

⚠️ **Permanent and irreversible.** Deletes ALL data: documents, tables, files, edges, Git history.

```
akb_delete_vault(vault="v")
```

Requires vault admin or owner access. The call deletes the named vault immediately, including an archived vault.""",

    "akb_alter_table": """# akb_alter_table — Modify Table Schema

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Table AKB URI — `akb://{vault}[/coll/{coll_path}]/table/{name}` |
| add_columns | | Columns to add, including rich specs: [{"name": "col", "type": "text", "default": "...", "check": {...}, "references": {...}}] |
| alter_columns | | Rich column ops: [{"name": "col", "set_default": "...", "drop_default": true, "set_check": {...}, "drop_check": true, "set_not_null": true, "drop_not_null": true, "set_enum": [...]}] |
| drop_columns | | Column names to remove: ["old_col"] |
| rename_columns | | Rename map: {"old_name": "new_name"} |
| add_unique_keys | | UNIQUE keys to add: [{name?, columns}] |
| drop_unique_keys | | UNIQUE-key names to drop: ["uk_name"] |
| add_indexes | | Lookup indexes to add: [{name?, columns}] |
| drop_indexes | | Index names to drop: ["idx_name"] |

## Unique keys & indexes
- `add_unique_keys` / `add_indexes` mirror the `akb_create_table` shape.
- Adding a UNIQUE key on a table that already has data PREFLIGHTS for
  duplicate rows; if any are found the whole alter fails BEFORE any DDL
  (schema + metadata unchanged) and the error names the duplicate key
  columns.
- Drop by the resolved name shown in the table's `unique_keys` /
  `indexes` metadata.

## Example
```
akb_alter_table(uri="akb://eng/table/tasks",
  add_columns=[{"name": "priority", "type": "number", "default": 0}],
  alter_columns=[{"name": "priority", "set_check": {"op": "gte", "value": 0}}],
  drop_columns=["old_field"],
  rename_columns={"desc": "description"},
  add_unique_keys=[{"name": "uq_slug", "columns": ["slug"]}],
  add_indexes=[{"columns": [{"name": "priority", "order": "desc"}]}],
  drop_indexes=["vt_eng__tasks__old_field__idx"])
```

Requires admin role.""",

    "akb_drop_table": """# akb_drop_table — Delete a Table

⚠️ **Permanent.** Deletes the table, all rows, and all edges referencing it.

```
akb_drop_table(uri="akb://eng/table/old-experiments")
```

Requires admin role.""",

    "akb_get_file": """# akb_get_file — Download a File

Downloads from S3 to a local path. Handled by akb-mcp stdio proxy.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | File AKB URI (`akb://{vault}/file/{id}`, from akb_browse) |
| save_to | ✓ | Local directory or file path |

## Example
```
akb_get_file(uri="akb://eng/file/abc123", save_to="/tmp/downloads/")
→ {"name": "diagram.png", "save_to": "/tmp/downloads/diagram.png", "size_bytes": 45000,
   "content_hash": "…", "version": "…"}
```""",

    "akb_update_file": """# akb_update_file — Replace a File

Replaces an existing file's bytes while preserving its AKB URI. Handled by the
akb-mcp stdio proxy. The proxy hashes the local file first, so an identical
replacement returns `unchanged=true` without uploading bytes.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| uri | ✓ | Existing file AKB URI |
| file_path | ✓ | Absolute path to the local replacement file |
| expected_content_hash | | Hash returned by `akb_get_file`; stale values return 409 |
| expected_version | | Opaque `version` returned by `akb_get_file`; stale values return 409 |
| mime_type | | New MIME type; existing type is preserved when omitted |

## Example
```
current = akb_get_file(uri="akb://eng/file/abc123", save_to="/tmp/current.pdf")
akb_update_file(
  uri="akb://eng/file/abc123",
  file_path="/tmp/revised.pdf",
  expected_content_hash=current["content_hash"],
  expected_version=current["version"])
```

When both preconditions are supplied, both must still match at confirmation.
Re-read the file before retrying a 409 conflict.""",

    "akb_delete_file": """# akb_delete_file — Delete a File

Removes from S3, database, and cleans up all edges referencing the file.

```
akb_delete_file(uri="akb://eng/file/abc123")
```

Requires writer role.""",


    "akb_sql": """# akb_sql — Execute SQL on Vault Tables

Tables are real PostgreSQL tables. Use standard SQL.

```
akb_sql(vault="sales", sql="SELECT * FROM pipeline WHERE probability >= 60")

akb_sql(vault="sales", sql="SELECT stage, COUNT(*), SUM(amount) FROM pipeline GROUP BY stage")

akb_sql(vault="sales", sql="INSERT INTO pipeline (deal_name, customer, amount) VALUES ('New Deal', 'ACME', 1000000)")

akb_sql(vault="sales", sql="UPDATE pipeline SET stage='closed-won' WHERE deal_name='New Deal'")

akb_sql(vault="sales", sql="DELETE FROM pipeline WHERE deal_name='New Deal'")
```

Cross-vault (use vault prefix):
```
akb_sql(vaults=["sales","external-projects"],
  sql="SELECT * FROM sales__pipeline p JOIN sales__partners c ON ...")
```

Permissions: SELECT requires a Vault reader role; writes require a writer role.
A credential with read authority but no write authority runs SQL in a PostgreSQL
read-only transaction. Database mutations are denied even when the account has
write privileges. Write-authorized credentials retain the existing write path.

`read_only=true` runs the statement in a PostgreSQL read-only transaction
without waiting for the vault's write admission; use it for queries, so they
are not held back while the vault is busy with writes. Without it (the default)
the statement runs once as a write, admitted for the vaults it names and those
whose tables it changes.
```
akb_sql(vault="sales", sql="SELECT stage, COUNT(*) FROM pipeline GROUP BY stage", read_only=true)
```""",

    "images": """# Inline Document Images

Availability: `akb_put_image` and `akb_discard_image` are local-filesystem
tools supplied by the `akb-mcp` stdio proxy version 2.2 or newer. Use this
workflow only when those names are present in the client's tool list.

Use `akb_put_image` when a local raster image should render inside an AKB
Markdown document. This is different from `akb_put_file`: an inline image is a
hidden, vault-owned document attachment and does not appear as a standalone
resource in browse, search, or File publication surfaces.

## Recommended workflow

```
image = akb_put_image(
  parent="akb://eng/coll/specs",
  file_path="/workspace/architecture.png",
  alt_text="Request processing architecture")

akb_put(
  parent="akb://eng/coll/specs",
  title="Request Processing",
  content="# Architecture\n\n" + image.markdown)
```

For an existing document, first read the current body and commit, then make a
targeted edit. Do not send an image fragment to `akb_update(content=...)`; that
field replaces the complete document body.

```
doc = akb_get(uri="akb://eng/coll/specs/doc/request-processing.md")
image = akb_put_image(
  parent="akb://eng/coll/specs",
  file_path="/workspace/architecture.png",
  alt_text="Request processing architecture")

akb_edit(
  uri=doc.uri,
  old_string="## Architecture",
  new_string="## Architecture\n\n" + image.markdown,
  base_commit=doc.current_commit)
```

The upload result contains:

- `url`: stable `/api/assets/{uuid}` reference stored in Markdown
- `markdown`: ready-to-paste `![alt](/api/assets/{uuid})` expression
- decoded MIME type, dimensions, and size

The backend accepts PNG, JPEG, GIF, and WebP up to 10 MiB and verifies the
decoded content before storing it. A document write atomically claims every
available same-vault image for Git revision history. A new unavailable,
expired, or cross-vault asset URL is rejected by `akb_put`, `akb_update`, and
`akb_edit`; upload it to the same vault first. The rejection has code
`unavailable_image_reference`, and `details.asset_ids` lists the rejected ids.
Existing broken references from
an imported or previously stored document remain as unavailable placeholders
so unrelated edits are still possible. Always use the exact `markdown`
returned by `akb_put_image` rather than constructing an asset URL.

If the document write fails or is abandoned, clean up the uncommitted upload:

```
akb_discard_image(parent="akb://eng", url=image.url)
```

## Insert, replace, remove, and reuse

- **Insert:** upload once, then insert `image.markdown` with `akb_put` or a
  targeted `akb_edit`.
- **Replace:** image bytes are immutable. Upload the replacement, replace the
  old Markdown expression with the new one, and discard the new upload if the
  edit fails.
- **Remove:** delete the complete `![alt](/api/assets/{uuid})` expression with
  `akb_edit`; do not call `akb_discard_image` for a committed image.
- **Reuse:** the same returned Markdown may be referenced by multiple
  documents in the same vault. A cross-vault document must upload its own
  image.
- **Publish:** no separate image publication is required. The image inherits
  the exact document publication and section filter.

## Lifecycle defaults

| Event | Result |
|-------|--------|
| Upload abandoned before a document commit | Uploader-only preview; `akb_discard_image` can remove it, otherwise GC after 24 hours by default |
| Markdown link removed or replaced | Current access ends unless another document references it; matching Git revisions retain it for 30 days by default |
| Document or recursive collection deleted | Live references are revoked; unshared images follow the same bounded revision retention |
| Vault deleted | Access is revoked immediately and object deletion is queued |

Once any document commit claims an image, it cannot be discarded separately.
Retention values are deployment settings, so old Git revisions are not a
permanent image archive.

💡 Details: `akb_help(topic="akb_put_image")`,
`akb_help(topic="akb_discard_image")`""",

    "akb_put_image": """# akb_put_image — Upload an Inline Document Image

Availability: proxy-local in `akb-mcp` 2.2 or newer; it is not exposed by a
direct connection to the backend MCP endpoint.

Reads a local PNG, JPEG, GIF, or WebP through the akb-mcp stdio proxy and
uploads it to AKB's authenticated document-image endpoint. The backend verifies
the actual bytes and returns a stable Markdown reference; no S3 URL is stored
in the document.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| parent | one of parent/vault | `akb://{vault}` or `akb://{vault}/coll/{path}` |
| vault | one of parent/vault | Vault name |
| file_path | ✓ | Absolute path to a local PNG/JPEG/GIF/WebP, maximum 10 MiB |
| alt_text | | Accessible alt text; defaults to the filename |
| mime_type | | Optional allowlisted override for an extensionless file |

## Create a document
```
image = akb_put_image(vault="eng", file_path="/workspace/flow.webp",
  alt_text="Authentication flow")
# image.markdown == "![Authentication flow](/api/assets/<uuid>)"

akb_put(parent="akb://eng/coll/specs", title="Authentication",
  content="# Authentication\n\n" + image.markdown)
```

## Insert into an existing document

Read the document first so the edit can be pinned to the observed commit:

```
doc = akb_get(uri="akb://eng/coll/specs/doc/auth.md")
akb_edit(uri=doc.uri,
  old_string="## Architecture",
  new_string="## Architecture\n\n" + image.markdown,
  base_commit=doc.current_commit)
```

`akb_update(content=...)` replaces the complete body. Use it only when sending
the complete fetched-and-merged content with an OCC pin. If the document write
fails, pass `image.url` to `akb_discard_image`.""",

    "akb_discard_image": """# akb_discard_image — Clean Up an Uncommitted Image

Availability: proxy-local in `akb-mcp` 2.2 or newer; it is not exposed by a
direct connection to the backend MCP endpoint.

Deletes a caller-owned image upload only when no document commit has claimed
it. This is a failure-recovery tool, not a way to remove historical document
content. The result reports `discarded=true` only when an owned upload was
removed; `false` is a non-disclosing no-op for a missing or non-owned URL.

```
akb_discard_image(vault="eng", url="/api/assets/<uuid>")
```

To remove a rendered image from a document, update the Markdown body and remove
the `![alt](/api/assets/<uuid>)` expression. Claimed bytes are retained only
for the configured revision window (30 days by default), then collected when
no live document still references them. Uncommitted uploads are collected
after 24 hours by default even if this cleanup call is missed.""",

    "files": """# File Storage (S3-backed)

Binary files (images, PDFs, exports) stored in S3 with metadata in PostgreSQL.
Files appear in `akb_browse` alongside documents and tables.

For an image that should render *inside* Markdown, use `akb_put_image` instead.
That path creates a hidden document attachment and returns the Markdown to embed.

File tools (`akb_put_file`, `akb_get_file`, `akb_update_file`, `akb_delete_file`) work with local file paths —
they are handled by the akb-mcp stdio proxy which streams files directly to/from S3.

## Tools

| Tool | Description |
|------|-------------|
| `akb_put_file` | Upload a local file to vault storage |
| `akb_get_file` | Download a file to a local path |
| `akb_update_file` | Replace a file with optional hash/version preconditions |
| `akb_delete_file` | Delete a file |
| `akb_browse` | Files appear in unified browse |
| `akb_link` | Connect file to documents or tables |

## Upload
```
result = akb_put_file(vault="eng", file_path="/path/to/diagram.png", collection="diagrams",
  description="Architecture diagram")
# → {uri: "akb://eng/file/abc123", name: "diagram.png", s3_key: "eng/diagrams/abc_diagram.png", size_bytes: 45000}
```

## Download
```
akb_get_file(uri="akb://eng/file/abc123", save_to="/tmp/downloads/")
# → {name: "diagram.png", save_to: "/tmp/downloads/diagram.png", size_bytes: 45000}
```

## Replace without clobbering a concurrent update
```
current = akb_get_file(uri="akb://eng/file/abc123", save_to="/tmp/diagram.png")
akb_update_file(uri="akb://eng/file/abc123", file_path="/tmp/new-diagram.png",
  expected_content_hash=current["content_hash"], expected_version=current["version"])
```

## Link a file to a document
```
akb_link(
  source="akb://eng/file/abc123",
  target="akb://eng/doc/specs/architecture.md",
  relation="attached_to")
```""",

    "akb_put_file": """# akb_put_file — Upload a Local File

Uploads a file from local disk to vault storage. Handled by akb-mcp proxy (streams directly to S3).

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| vault | ✓ | Vault name |
| file_path | ✓ | Absolute path to the local file |
| collection | | Logical grouping (e.g. 'diagrams') |
| description | | Brief description of the file |

## Example
```
akb_put_file(vault="eng", file_path="/path/to/report.pdf", collection="reports",
  description="Q1 analysis report")
→ {"uri": "akb://eng/file/abc123", "name": "report.pdf", "collection": "reports", "size_bytes": 128000}
```

After upload, the file appears in `akb_browse` and can be linked with `akb_link` (use the returned `uri`).""",

    "akb_link": """# akb_link — Connect Any Two Resources

Create a typed relation between documents, tables, and/or files using AKB URIs.
The vault is inferred from the URIs — no separate `vault` arg.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| source | ✓ | Source AKB URI |
| target | ✓ | Target AKB URI |
| relation | ✓ | depends_on, related_to, implements, references, attached_to, derived_from |
| edge_type | | strong or weak; body links are always weak. Omit it to keep an existing link's strength (a new link is strong) |

## URI Format
- `akb://{vault}/doc/{path}` — document
- `akb://{vault}/table/{name}` — table
- `akb://{vault}/file/{id}` — file

## Examples
```
# Link a document to a data table
akb_link(
  source="akb://eng/doc/reports/analysis.md",
  target="akb://eng/table/experiment-results",
  relation="references")

# Attach a file to a document
akb_link(
  source="akb://eng/file/diagram-abc123",
  target="akb://eng/doc/specs/architecture.md",
  relation="attached_to")

# Mark data lineage
akb_link(
  source="akb://eng/table/summary-stats",
  target="akb://eng/table/raw-data",
  relation="derived_from")

# A looser connection
akb_link(
  source="akb://eng/doc/specs/api.md",
  target="akb://eng/doc/notes/ideas.md",
  relation="related_to",
  edge_type="weak")
```

Linking an edge that already exists updates it. A given `edge_type` sets its
strength, up or down; an omitted one leaves the stored strength as it is (a new
edge is `strong`), so a link that only adds metadata cannot promote a weak edge.

💡 Browse results include `uri` for each item — use those directly.""",

    "akb_unlink": """# akb_unlink — Remove a Relation

The vault is inferred from the URIs — no separate `vault` arg.
Both URIs must be in that same vault. This command removes explicit
`akb_link` edges only; edit the source document to remove an implicit edge.

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| source | ✓ | Source AKB URI |
| target | ✓ | Target AKB URI |
| relation | | Specific type to remove (omit = remove ALL between source/target) |

## Examples
```
akb_unlink(
  source="akb://eng/doc/specs/api.md",
  target="akb://eng/table/endpoints",
  relation="references")

akb_unlink(
  source="akb://eng/doc/specs/api.md",
  target="akb://eng/table/endpoints")  # removes all explicit relations
```""",

    # ── Vault skill ───────────────────────────────────────────
    "vault-skill": "",  # populated after VAULT_SKILL_TOPIC_BODY is defined below

}



def _help_for_backend(topic: str | None) -> str:
    from app.services.vault_creation_capabilities import get_vault_creation_capabilities

    if get_vault_creation_capabilities().templates:
        return HELP[topic]
    if topic == "access":
        return HELP[topic].split("## Create a Vault with Template")[0] + """## Create a Vault
```
akb_create_vault(name="my-project", description="Project X knowledge base")
```
This deployment supports empty vault creation. Vault templates and external
Git mirrors are unavailable; add collections and documents after creation."""
    if topic == "onboarding":
        return """# Workflow: Set Up a New Project Vault

### Step 1: Create an empty vault
```
akb_create_vault(name="my-project", description="Project X knowledge base")
```
Vault templates and external Git mirrors are unavailable on this deployment.

### Step 2: Add collections
```
akb_create_collection(vault="my-project", path="decisions")
akb_create_collection(vault="my-project", path="specs")
```

### Step 3:""" + HELP[topic].split("### Step 3:", 1)[1]
    if topic == "akb_create_vault":
        return """# akb_create_vault — Create a Vault

## Parameters
| Param | Required | Description |
|-------|----------|-------------|
| name | ✓ | Unique across this AKB installation; lowercase letters and digits with single hyphens between words. Becomes part of the canonical `akb://` URI |
| description | | What this vault is for |
| public_access | | none (default), reader, or writer |

This deployment supports empty vault creation. Vault templates and external
Git mirrors are unavailable. Explicit requests for these options return
`native_revision_surface_unsupported`; omit them to create an empty vault.

## Example
```
akb_create_vault(name="project-x", description="Project X docs")
```

If the name cannot be assigned, the tool returns the stable
`vault_name_unavailable` conflict without revealing another Vault's owner,
visibility, or state."""
    return HELP[topic]


def _resolve_help(topic: str | None) -> str:
    """Resolve help topic with fuzzy matching."""
    if topic is None:
        return _help_for_backend(None)

    t = topic.strip().lower()

    # Exact match
    if t in HELP:
        return _help_for_backend(t)

    # Try with akb_ prefix
    if not t.startswith("akb_") and f"akb_{t}" in HELP:
        return _help_for_backend(f"akb_{t}")

    # Fuzzy: find topics containing the query
    matches = [k for k in HELP if k and t in k]
    if len(matches) == 1:
        return _help_for_backend(matches[0])
    if matches:
        listing = "\n".join(f"- `{m}`" for m in sorted(matches))
        return f"# Multiple matches for \"{topic}\"\n\nDid you mean one of these?\n{listing}\n\nUse `akb_help(topic=\"...\")` with the exact name."

    # List all available topics
    categories = [k for k in HELP if k and not k.startswith("akb_") and "-" not in k]
    workflows = [k for k in HELP if k and "-" in k and not k.startswith("akb_")]
    tools = [k for k in HELP if k and k.startswith("akb_")]

    return f"""# No help found for "{topic}"

## Available topics

**Categories:** {", ".join(sorted(categories))}

**Workflows:** {", ".join(sorted(workflows))}

**Tools:** {", ".join(sorted(tools))}

Use `akb_help(topic="...")` with any of the above."""


# ── Vault skill router ────────────────────────────────────

VAULT_SKILL_TOPIC_BODY = """# Vault skill

Every AKB vault states its writing conventions in a system-managed `vault-skill`
document at `overview/vault-skill.md` (`type="skill"`, one per vault).

It is seeded at vault creation, so normal vaults always have one. It cannot be
deleted, moved, or retyped — to start over, reset it to the template. Edit it
as the vault owner with `akb_update` on `overview/vault-skill.md`, or from the
vault settings UI. Generic writers can read the guide but cannot change these
trusted instructions. The `overview` collection and `type="skill"` are
reserved for it.

Agents do not have to ask for it: the first touch in a session carries the
skill as a `vault_skill` payload, re-attached whenever the skill changes. A
client that negotiated write preflight receives `vault_skill_required` before
performing the mutation; apply the payload and retry with the same
OCC/idempotency inputs. Capability-v2 direct clients copy the returned
`vault_skill.ack_token` to the retry's `_vault_skill_ack` argument; the bundled
proxy binds it to the exact retry automatically. Concurrent writes without the
acknowledgement all remain non-mutating. Other clients receive the payload
additively without a breaking result change. Read-only external git mirror
vaults have no skill and never emit the payload, including through explicit
vault help.

For the full text (the payload may be truncated) call:

    akb_help(topic="vault-skill", vault="<vault>")

When a vault has no skill, agents follow these fallback rules:
- akb_browse before writing to learn the existing collection layout
- akb_search / akb_grep before writing to avoid duplicates
- Never inline secrets; use ${{secrets.X}} placeholders
"""

# Patch the HELP dict now that the constant is defined
HELP["vault-skill"] = VAULT_SKILL_TOPIC_BODY


_MISSING_FALLBACK = """This vault has no `overview/vault-skill.md`.

Normal vaults always carry a vault-skill (seeded at creation and protected
from deletion). A missing skill usually means this is a read-only external
git mirror vault, which has no skill by design — follow the generic rules
below and the mirrored repository's own conventions.

First steps when writing into an unfamiliar vault:
1. akb_browse(vault="{vault}") — see top-level collections, tables, files
2. akb_browse(vault="{vault}", collection="<collection>") — look inside a target collection
3. akb_search(query="<keyword>", vault="{vault}") — find similar prior writes
4. Compose your doc with a title + collection + type that match the patterns above

When writing:
- Never inline secrets; use ${{secrets.X}} placeholders
- Reference resources by the akb:// URIs returned by tool calls — do not reassemble paths yourself
"""


async def render_vault_skill_response(vault, fetch_fn):
    """Render the akb_help(topic='vault-skill', vault?) response.

    Args:
        vault: Vault name (str) or None.
        fetch_fn: async callable (vault, doc_id) → dict|None. The dict carries
            at least 'content'; optional 'commit', 'updated_at' used for the
            source-attribution header. None means doc not found.

    Returns:
        Markdown string.
    """
    if not vault:
        return VAULT_SKILL_TOPIC_BODY

    doc = await fetch_fn(vault, VAULT_SKILL_PATH)
    if doc is None:
        body = _MISSING_FALLBACK.replace("{vault}", vault)
        return f"# Vault skill for {vault}\n\n{body}"

    version = doc.get("commit") or doc.get("updated_at") or "unknown"
    return (
        f"# Vault skill for {vault}\n"
        f"<!-- akb-skill-source -->\n\n"
        f"Source: vault owner ({VAULT_SKILL_PATH}, version {version})\n\n"
        f"{doc['content']}"
    )


# ── Tool Handlers ────────────────────────────────────────────
