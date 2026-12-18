from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.util.text import NFCModel
from app.models.document_preconditions import BODY_UPDATE_CONDITION, ContentHashToken, RevisionToken, VersionedDocumentRequest

# Allowed document lifecycle statuses. A soft signal:
#   draft  — default on create; work-in-progress, promote when ready
#   active — promoted / live
#   archived — retired; excluded from default search + browse (opt back in
#              with include_archived=true)
# Status does not gate access (read/write permissions are independent), but
# archived now influences default discovery, and the set is constrained so a
# typo can't silently land in the frontmatter and DB. ("superseded" was a
# never-operationalized 4th state and was removed in 0.4.4.)
DOC_STATUSES = ("draft", "active", "archived")
TitleConflictPolicy = Literal["allow", "reject"]


class DocumentFrontmatter(NFCModel):
    """Canonical frontmatter schema parsed from YAML."""

    id: str | None = None
    title: str
    type: str = "note"  # free-form; recommended: note, report, decision, spec, plan, session, task, reference, skill
    status: str = "draft"  # draft, active, archived
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    tags: list[str] = Field(default_factory=list)
    domain: str | None = None
    summary: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    related_to: list[str] = Field(default_factory=list)
    implements: list[str] = Field(default_factory=list)


class DocumentPutRequest(NFCModel):
    """Request body for akb_put."""

    vault: str
    collection: str
    title: str
    content: str
    type: str = "note"
    # Lifecycle status stamped into the frontmatter + DB row on create.
    # Defaults to "draft" (the historical behaviour); pass e.g. "active" to
    # publish on create instead of having to follow up with akb_update.
    # Validated against DOC_STATUSES in DocumentService.put.
    status: str = "draft"
    tags: list[str] = Field(default_factory=list)
    domain: str | None = None
    summary: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    related_to: list[str] = Field(default_factory=list)
    # Optional explicit slug for the file path under the collection.
    # When omitted, the slug is derived from `title`. The seed flow and
    # frontend "Create from template" both pass an explicit slug so the
    # path stays stable (overview/vault-skill.md) even when the title
    # is friendly text like "{vault} Guide".
    slug: str | None = None
    # Compatibility-safe soft uniqueness. Existing MCP/API/import callers omit
    # this field and retain AKB's historical lossless behaviour. Interactive UI
    # flows opt into `reject`, surface the existing document, then retry with
    # `allow` only after the user explicitly chooses to keep a duplicate title.
    title_conflict_policy: TitleConflictPolicy = "allow"
    idempotency_key: UUID | None = Field(
        default=None, description="Native only: reuse the same UUID and identical request to retrieve the original write receipt.",
    )


class DocumentUpdateRequest(VersionedDocumentRequest):
    """Request body for akb_update.

    Compatibility contract: omitted fields and explicit null retain existing
    values. Send an empty string to clear summary/domain; null is not removal.
    """

    model_config = ConfigDict(json_schema_extra={"allOf": [BODY_UPDATE_CONDITION]})

    content: str | None = None
    title: str | None = None
    type: str | None = None
    status: str | None = None
    tags: list[str] | None = None
    domain: str | None = None
    summary: str | None = None
    depends_on: list[str] | None = None
    related_to: list[str] | None = None
    message: str | None = None  # commit message
    # Optimistic concurrency: when provided, the update is rejected with
    # 409 unless the document's current_commit matches. Use to detect a
    # concurrent writer between read and write.
    expected_commit: RevisionToken | None = Field(
        default=None, description="Original-read revision; required with content unless expected_content_hash is provided.",
    )
    # Optional body-level precondition. Unlike current_commit, this only
    # tracks the document body returned by akb_get; frontmatter-only
    # metadata changes do not change it.
    expected_content_hash: ContentHashToken | None = Field(
        default=None, description="Original-read body hash; protects body equality, not concurrent metadata changes.",
    )
    title_conflict_policy: TitleConflictPolicy = "allow"
    idempotency_key: UUID | None = Field(
        default=None, description="Native only: reuse the same UUID, request and original-read conditions after a lost response.",
    )


class DocumentMoveRequest(NFCModel):
    """Request body for moving or renaming a document."""

    collection: str | None = None
    slug: str | None = None
    message: str | None = None
    title_conflict_policy: TitleConflictPolicy = "allow"


class DocumentEditRequest(VersionedDocumentRequest):
    """Request body for akb_edit. Mirrors the MCP tool schema."""

    old_string: str
    new_string: str
    replace_all: bool = False
    message: str | None = None
    # Optimistic concurrency — same semantics as DocumentUpdateRequest.expected_commit.
    base_commit: RevisionToken | None = None


class DocumentResponse(BaseModel):
    """Response for a single document. Internal IDs are never exposed — `uri`
    is the sole identifier for the resource."""

    kind: Literal["document"] = "document"
    uri: str  # canonical akb://{vault}/doc/{path} — single source of truth
    vault: str
    path: str
    title: str
    type: str
    status: str
    summary: str | None = None
    domain: str | None = None
    created_by: str | None = None
    # Human display name resolved from `created_by` (a username, or a UUID on
    # older rows) at read time, so the UI can show an author name instead of a
    # raw token. Null for external-git imports (non-user author strings) or
    # unknown tokens.
    created_by_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    current_commit: str | None = None
    content_hash: str | None = None
    hash_algorithm: str | None = None
    tags: list[str] = Field(default_factory=list)
    content: str | None = None  # included only for akb_get, not for browse/search
    is_public: bool = False
    public_slug: str | None = None
    # True when fields other than `content` reflect the live DB row even
    # though `content` was read at a historical commit. Set by
    # `get_at_commit` so the caller (UI banner, agent prompt) can warn
    # that title/type/tags/etc. may not match the body.
    metadata_is_current: bool = False


class DocumentPutResponse(BaseModel):
    """Response after akb_put."""

    kind: Literal["document_write"] = "document_write"
    uri: str  # canonical akb://{vault}/doc/{path}
    vault: str
    path: str
    commit_hash: str
    current_commit: str | None = None
    previous_commit: str | None = None
    content_hash: str | None = None
    previous_content_hash: str | None = None
    hash_algorithm: str | None = None
    action: str | None = None
    chunks_indexed: int
    entities_found: int


class DocumentDeleteResponse(BaseModel):
    """Response after deleting a document."""

    kind: Literal["document"] = "document"
    deleted: bool


class BrowseItem(BaseModel):
    """Single item in browse results — documents, collections, tables, or files.

    For document / table / file rows the canonical handle is `uri`; the
    pre-URI `id`/`doc_id`/`file_id` columns are intentionally omitted
    so callers cannot drift back into UUID-shaped references.
    Collections do not have a URI (they are not addressable resources);
    callers reference a collection by its `path` and the parent `vault`.
    """

    name: str
    path: str
    type: str  # "collection", "document", "table", "file"
    uri: str | None = None  # akb:// URI for this resource (null for collections)
    summary: str | None = None
    # Collection membership — set on tables/files (documents encode it
    # in `path`). NULL for resources at vault root. Frontend tree
    # builder uses this to place tables/files under their collection.
    collection: str | None = None
    # Document fields
    doc_count: int | None = None  # for collections
    doc_type: str | None = None  # for documents
    status: str | None = None  # for documents
    tags: list[str] = Field(default_factory=list)
    last_updated: datetime | None = None
    current_commit: str | None = None
    content_hash: str | None = None
    hash_algorithm: str | None = None
    # Table fields
    row_count: int | None = None
    columns: list[dict] | None = None
    # SQL identifier the caller should pass to `akb_sql` — the right
    # half of `vt_<vault>__<table>`. The display ``name`` can contain
    # hyphens or non-ASCII characters that the sanitiser collapses to
    # underscores; ``sql_name`` is what survives that transform and is
    # what the rewriter keys off. Issue #110.
    sql_name: str | None = None
    # File fields
    mime_type: str | None = None
    # For a file, the stored object's size. For a document, the UTF-8 size of
    # its body (the text `content_hash` is taken over, without frontmatter):
    # what reading the whole document returns. A document row has it on the
    # PostgreSQL Native backend, which reads the body to list the document;
    # Bare Git keeps bodies in Git and leaves it null rather than read each.
    size_bytes: int | None = None
    etag: str | None = None
    storage_version: str | None = None
    version: str | None = None


class BrowseContext(BaseModel):
    """Metadata for the browse root itself.

    Collection summaries describe why a collection exists; they are context
    for the resources beneath it, not searchable resources of their own.
    Vault descriptions serve the same purpose at the vault root.
    """

    type: Literal["vault", "collection"]
    uri: str
    name: str
    path: str
    summary: str | None = None
    description: str | None = None
    ancestry: list[dict[str, str]] | None = None


class BrowseResponse(BaseModel):
    """Response for akb_browse."""

    kind: Literal["document"] = "document"
    vault: str
    archive_scope: Literal["unarchived", "archived", "all"] | None = None
    path: str
    context: BrowseContext | None = None
    items: list[BrowseItem]
    hint: str | None = None
    # Present only for opt-in identity-bounded pages. None means this server
    # has not supplied a completeness receipt; it never means complete.
    scanned: int | None = None
    complete: bool | None = None
    next_cursor: str | None = None
    name_query: str | None = None


class SearchResult(BaseModel):
    """Single search result. Unifies document / table / file results;
    `source_type` discriminates how the frontend renders the row.
    `uri` is the only canonical handle — internal IDs are not exposed.
    `collection` is the containing collection path (null at vault
    root). Surfaced explicitly so a client can group or filter hits by
    collection without parsing the URI."""

    source_type: str                                  # 'document' | 'table' | 'file'
    uri: str                                          # canonical akb:// URI
    vault: str
    path: str
    title: str
    status: str | None = None
    collection: str | None = None                     # containing collection (null at vault root)
    collection_summary: str | None = None             # parent collection intent; not part of search scoring
    vault_description: str | None = None              # containing vault intent; not part of search scoring
    doc_type: str | None = None
    summary: str | None = None
    tags: list[str] = Field(default_factory=list)
    score: float
    matched_section: str | None = None                # the chunk that matched
    # Where the matched chunk sits in the document. Additive, and never a
    # substitute for `matched_section`: that is the chunk body, these say
    # which section it came from and which chunk of the document it was, so
    # a caller can follow up with `akb_drill_down(section=...)` instead of
    # re-searching. Null when the chunk row is gone (a delete racing the
    # vector index) or the driver could not name it.
    section_path: str | None = None                   # heading path of that chunk
    chunk_index: int | None = None                    # its ordinal in the document


class SearchResponse(BaseModel):
    """Response for akb_search.

    `returned` is the number of items in `results` (post-limit / post-rerank).

    `total_matches` is how many unique sources the prefetch window saw
    before the limit was applied. **It is NOT a corpus-wide hit count.**
    Vector ANN is fundamentally top-K; the backend pulls a fixed-size
    pool (driven by `rerank_prefetch`, default 30) and dedupes
    source-level. When `total_matches` equals that pool ceiling the
    corpus may contain many more hits — see `truncated` / `hint`. For
    an exact corpus-wide count, use `akb_grep` with `count_only=true`
    (literal substrings only — semantic queries can't be exhaustively
    enumerated).

    `truncated` is true when `total_matches` hit the prefetch ceiling
    (i.e. the pool was filled and there might be more in the corpus).
    `hint` carries a one-line follow-up suggestion when truncated.

    `excluded` is how many candidates a FILTER removed on the way to this
    page, keyed by cause — `{"archived": 1}`. It is what explains a page
    shorter than the requested `limit` without claiming anything went wrong:
    the cause names which part of the request did it, so "your scope removed
    it" never has to be guessed from a count. Empty (`{}`) when nothing was
    excluded, and always present, so a caller never distinguishes absent from
    zero.

    Three boundaries on it. It is page-relative — candidates considered while
    assembling THIS page, including the refills that replaced a filtered hit —
    not a property of the pool or the corpus, which is why it carries no name
    from the `total_*` family. It holds only causes that are not faults; a
    component that failed or a hit lost to a stale row is `degraded` /
    `degradation_reason` instead, and no cause appears in both. And its keys
    are public vocabulary, translated from the internal counter names in
    `search_service.PUBLIC_DROP_CAUSE_NAMES`, so renaming a diagnostic string
    is not a breaking API change.

    `recovered` is the fault counterpart of `excluded`: how many candidates a
    FAULT removed on the way to this page **after** the refill loop replaced
    every one of them, keyed by cause. It is the corpus-integrity signal a
    complete page would otherwise hide — a chunk that pointed at a row that is
    gone is worth chasing whether or not the page filled — and it is a count
    rather than a flag precisely because nothing about the response is wrong.
    Empty (`{}`) when the page needed no repair, and always present.

    It is populated only when the response is NOT short, which is what keeps a
    fault in exactly one place: a fault that cost the caller a result is named
    by `degradation_reason` and is absent from here; a fault that cost nothing
    is counted here and does not raise `degraded` (akb#611). Its keys are the
    same internal cause names `degradation_reason` already publishes for these
    five causes — a second public word for them would make one fault answer to
    two names depending on whether the page happened to fill — so callers test
    it for emptiness and read the keys as diagnostics, not as a vocabulary to
    branch on.

    `total` is kept as a deprecated alias of `returned` for backward
    compatibility with existing UI / agent prompts.
    """

    kind: Literal["search"] = "search"
    archive_scope: Literal["unarchived", "archived", "all"] | None = None
    query: str
    total: int
    returned: int = 0
    total_matches: int = 0
    truncated: bool = False
    hint: str | None = None
    # `degraded` is true when something FAILED **and the result set is
    # therefore incomplete** — distinct from a genuine zero-match. Both halves
    # are load-bearing, and the second is checked, not assumed (akb#611). Two
    # families raise it: a retrieval leg (vector-store outage, a filter-size
    # overflow on the seahorse drivers, a sparse encoder that is down), and a
    # hit lost between retrieval and hydration because its source row is gone
    # or stale. Previously such failures were swallowed into a silent `[]`
    # (issue #189).
    # Two things never set it. A FILTER is not a failure: a document the
    # request asked to exclude — the default `unarchived` archive scope, for
    # one — is part of the query, and is reported in `excluded` (akb#604).
    # And a hydration fault the refill loop replaced from the prefetch pool
    # cost the caller nothing, so it leaves the response complete and is
    # reported in `recovered` (akb#611); a fault that left the page short of
    # the requested `limit` still raises this flag, which is the case the
    # signal exists for.
    # `degradation_reason` is a short cause.
    degraded: bool = False
    degradation_reason: str | None = None
    # The counterpart to `degraded`, for the exclusions that are NOT faults
    # (akb#608): public cause name -> how many candidates it removed from this
    # page. `degraded` says something broke; `excluded` says the request itself
    # took documents out, which is the only other reason a page comes back
    # short. Never both for one drop — see the docstring above.
    excluded: dict[str, int] = Field(default_factory=dict)
    # The third and last place a drop can be reported (akb#611): internal cause
    # name -> how many candidates a fault removed from this page that the refill
    # loop then replaced. Non-empty only on a COMPLETE page, so it never
    # overlaps `degradation_reason`, which names the faults that made a page
    # short. Read it as corpus health, not as a problem with this response.
    recovered: dict[str, int] = Field(default_factory=dict)
    results: list[SearchResult]


class DrillDownSection(BaseModel):
    """Single indexed document section returned by drill-down."""

    section_path: str | None = None
    content: str | None = None
    chunk_index: int


class DrillDownResponse(BaseModel):
    """Response for REST drill-down."""

    kind: Literal["drill_down"] = "drill_down"
    uri: str
    sections: list[DrillDownSection]


class GrepMatch(BaseModel):
    """Single matched line within a grep result."""

    section: str | None = None
    # One-based searched-body line; Documents exclude parsed frontmatter.
    line: int | None = Field(default=None, ge=1)
    text: str


class GrepResult(BaseModel):
    """Single Document or text File returned by grep."""

    uri: str
    vault: str
    path: str
    title: str
    status: str | None = None
    # Native Document and text File results identify the Head that was read.
    # Legacy chunk-based grep leaves this additive identity unset.
    resource_type: str | None = None
    revision: str | None = None
    content_hash: str | None = None
    # Which body placement the matched Head bytes were read from, from the
    # closed native set. Native rows (Document and File alike) carry it; the
    # legacy Document grep branch leaves it None and `response_model_exclude_none`
    # keeps that response byte-identical. Never an address — no payload id,
    # no locator.
    payload_placement: str | None = None
    matches: list[GrepMatch] = Field(default_factory=list)


class GrepReplacement(BaseModel):
    """Single replacement result from grep replace."""

    uri: str | None = None
    path: str | None = None
    title: str | None = None
    commit: str | None = None
    error: str | None = None


class GrepTruncationLimits(BaseModel):
    """Bounded native grep materialization limits exposed by REST."""

    resources: int
    matches_per_resource: int
    total_matches: int
    snippet_bytes: int
    snippet_bytes_per_resource: int
    total_snippet_bytes: int


class GrepTruncation(BaseModel):
    """Why a native grep response was truncated and the applied ceilings."""

    reasons: list[str] = Field(default_factory=list)
    limits: GrepTruncationLimits


class GrepResponse(BaseModel):
    """Response for REST grep.

    grep has mutually exclusive output modes (default, count-only,
    files-with-matches, and replace); optional fields keep the REST contract
    typed without forcing unrelated mode fields into every response body.
    """

    kind: Literal["grep"] = "grep"
    archive_scope: Literal["unarchived", "archived", "all"] | None = None
    pattern: str
    regex: bool
    error: str | None = None
    returned_docs: int | None = None
    returned_matches: int | None = None
    total_docs: int | None = None
    total_resources: int | None = None
    returned_resources: int | None = None
    total_matches: int | None = None
    truncated: bool | None = None
    truncation: GrepTruncation | None = None
    hint: str | None = None
    results: list[GrepResult] | None = None
    by_doc: dict[str, int] | None = None
    by_resource: dict[str, int] | None = None
    resources: list[dict[str, str]] | None = None
    n_resources: int | None = None
    n_files: int | None = None
    files: list[str] | None = None
    replace: str | None = None
    replaced_docs: int | None = None
    replacements: list[GrepReplacement] | None = None
