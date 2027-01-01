# AKB Backend — Changelog

The AKB backend ships as a Docker image and as the HTTP layer behind
the `akb-mcp` stdio proxy. This changelog tracks the backend
specifically; the proxy has its own log in
`packages/akb-mcp-client/CHANGELOG.md` and a separate version stream.

## Unreleased

- `akb_browse` rows now carry the fields of their own type only. One row model
  serves collections, documents, tables and files, so every row listed the
  other types' fields as nulls: a document row carried `row_count`, `columns`,
  `mime_type`, `etag` and so on. Those fields are no longer sent. A field that
  belongs to the row's type is still sent when it has no value, so `null`
  keeps meaning "applies, but empty": a document's `content_hash` without
  `include_hashes`, or the `collection` of a table at the vault root. This is
  the MCP result only; REST `GET /browse/{vault}` returns the whole model as before.
  A client that reads a field of another row type must test for the key.

  | Row type | Fields |
  |---|---|
  | every row | `name`, `path`, `type`, `uri`, `summary`, `last_updated` |
  | `collection` | `doc_count` |
  | `document` | `doc_type`, `status`, `tags`, `size_bytes`, `current_commit`, `content_hash`, `hash_algorithm` |
  | `table` | `collection`, `row_count`, `columns`, `sql_name` |
  | `file` | `collection`, `mime_type`, `size_bytes`, `content_hash`, `hash_algorithm`, `etag`, `storage_version`, `version` |

- A document row of `akb_browse` and of REST `GET /browse/{vault}` now gives the size
  of the document's body in `size_bytes` (UTF-8 bytes, without frontmatter), so
  a reader can choose between the whole document and one section before
  reading. PostgreSQL Native installations report it; Bare Git installations
  keep bodies in Git and report `null`. The field was already on the row, null
  for documents.

- `akb_sql` called with `read_only: true` is no longer turned back by the
  vault-guide check a session's first write gets (`vault_skill_required`). Such
  a statement runs in a READ ONLY transaction and cannot change anything, so it
  now runs at once and the guide comes attached to its result, as on any other
  read. It is also recorded as a read in the audit log and in tool usage. The
  scope the call needs is unchanged, and a statement sent without the
  declaration is still a write. When the check turns back an `akb_sql` call,
  its `hint` now names `read_only=true`, and the tool description asks for the
  declaration on statements that only read.

- `akb_help(topic="vault-skill", vault=...)` no longer returns the guide twice
  when it is the session's first call on that vault. The result is the guide;
  the same text was also attached as `vault_skill`. The session's later reads
  do not repeat it either, until the guide changes. A write still gets the
  write check.

- Chunks indexed while the embedding endpoint was failing are no longer left
  out of meaning-based search for good. The indexing worker still stores their
  keyword (BM25) vector, and now records the missing embedding in
  `chunks.vector_dense_missing_at` (migration 141). When its queue is idle it
  re-embeds those chunks and clears the record. While the endpoint keeps
  failing, each worker process retries at most once per 10 minutes. The count
  is reported as `keyword_only` in `vector_store.backfill.upsert` on
  `/health` and `/health/vault/{name}`, and on the `search_index` stage of
  `search_update_status`. The Vault page shows it. Chunks indexed this way
  before this release carry no record; a reindex recovers them.

- A document write that references an inline image the Vault cannot serve now
  fails with code `unavailable_image_reference` instead of `invalid_argument`,
  and lists the image ids in `details.asset_ids`. This holds on REST and on MCP
  (`akb_put`, `akb_update`, `akb_edit`). The status (422) and the message are
  unchanged.

- Deleting a Vault while its documents are indexed or written no longer fails
  with a deadlock (HTTP 500). The delete locks the Vault row and then deletes
  the Vault's rows. Several writers locked one of those rows first and needed
  a row the delete held only later:
  - the derived worker that indexes Native documents and Files;
  - a Native document's update or move, and the edge relink after a move;
  - a File's confirmation, replacement or delete;
  - the re-index of a File's or a table's metadata chunk.

  The delete and such a writer waited for each other until PostgreSQL failed
  one of them. These writers now take a per-Vault lifecycle lock first (a
  shared, transaction-level advisory lock), and the delete takes it
  exclusively before the Vault row. The delete waits for the writers already
  running; a writer that starts later waits for the delete and then finds the
  Vault gone (a Native document write answers not found). Access changes and
  the other locks of the Vault row do not take
  this lock, so they do not wait for these writers. The derived worker also no
  longer waits for an intent another transaction holds when it closes a
  document's older intents; a later pass closes it.

- Reading two of a Vault's tables through `akb_sql` while that Vault is being
  deleted no longer fails with a deadlock (HTTP 500). A read takes a share lock
  on each table it reads; the delete drops the Vault's tables. Taken in
  opposite orders, the read and the delete could each hold a table lock the
  other needed, and PostgreSQL failed one of them. A vault-scoped read now
  shares the same per-Vault lifecycle lock before any table lock, so it waits
  for a delete already in progress and a delete waits for a read already
  running, instead of forming a cycle. The lock is uncontended unless a delete
  is in progress; a read adds a bounded id lookup and one batched advisory-lock
  call on the connection it already holds, with no added connection and no
  steady-state lock contention.

- A burst of writes to one Vault no longer takes the whole database pool.
  Transactions that write a Vault's events wait for that Vault's event lock,
  and they used to wait holding their pool connection, so requests for other
  Vaults waited for a connection until the writers gave up at the lock's
  5-second deadline. Every event-writing path (documents, collections, Files,
  tables and their rows, `akb_sql`, access and Vault settings, app rollouts,
  external Git synchronization) is now admitted for its Vault before it takes
  a connection: each process admits at most `vault_write_concurrency`
  (default 4) transactions of one Vault at a time, and the others wait without
  a connection. A transaction of several Vaults is admitted for all of them at
  once. A wait longer than `vault_write_queue_timeout_secs` (default
  10 seconds) fails with a retryable `write_busy` (HTTP 429, `Retry-After: 1`)
  before the write's own event, Git commit, document or prepared Native
  payload; a File upload confirmation refused at its publication keeps the
  lease renewal it committed before, and a refused File replacement keeps its
  upload for the same confirmation to be sent again. An admin override's
  audit event, which the access check commits before the write, stays when the
  write is refused. A Native recursive collection delete refused after some of
  its documents went says so: `partially_applied`, `deleted_docs` and, to a
  caller who may read the Vault, `deleted_uris`, and a hint that sending it
  again continues it; MCP now keeps a `write_busy`'s details as REST does. A grep replacement refused after some documents were
  replaced sets `partially_applied` too, and its hint names those documents
  with their new revisions and asks to replace only the rest, not to send the
  same request again.

  A refused write's REST body now carries the `write_busy` code, with
  `retry_after_secs` (and `partially_applied` when it applies) in its
  details and a hint; it used to carry `internal`. Its legacy `detail` field
  is therefore an object (`message`, `code`, `hint`, `details`), as for
  other coded errors, where a plain refusal used to give the message as a
  string; the top-level `message` and `error` are unchanged.

  Contract change: raw SQL (`akb_sql`, `POST /api/v1/tables/{vault}/sql`)
  may write only the Vaults its request declares. A statement whose plan
  (`EXPLAIN`) modifies a dynamic table of an undeclared Vault is now refused
  before it runs, with `invalid_argument` naming that Vault in
  `undeclared_vaults`, administrators' statements included; it used to be
  admitted for that Vault as well and run.

  Compiled table reads (`GET /api/v1/tables/{vault}/{table}/rows` and its
  `query` form) run in a read-only transaction and are not admitted, and
  `akb_sql` and `POST /api/v1/tables/{vault}/sql` take a new `read_only`
  option, false by default, that runs the statement in a read-only
  transaction without admission. Without it a statement, a `SELECT`
  included, is a write: it waits for admission and runs once, admitted for the
  Vaults it declares.
  An MCP `akb_sql` call whose credential has read but not write scope always
  runs read-only. Reading the plan is limited by `akb_sql_plan_concurrency`
  (default 2) and to one plan per declared Vault, every declared Vault's
  token taken at once, so plans waiting for one Vault's locked table do not
  hold back another Vault; by `akb_sql_plan_lock_timeout_ms` (default 500)
  for each table lock; and by `akb_sql_plan_timeout_ms` (default 2000) in
  all, one deadline over everything after the plan slot, from the wait for a
  connection through the transaction's start and settings to the end of the
  plan. Past either the write fails with `write_busy` and gives its plan slot
  back (a plan read whose connection's release then fails reports that
  error instead), so a plan waiting for one lock after another, or whose
  statements each finish within their own limits, cannot keep the slots
  from other Vaults. At its deadline, or when cancelled, a plan closes its
  connection before any rollback or reset waits on it; it keeps its slot until its
  connection is back in the pool, closing it when the reset runs half a
  second past, and never closes a connection already back in the pool. Every
  admitted transaction likewise gives its connection back before its
  admission, cancelled or not, and so does code that runs inside an admission
  entered without a connection (a Native mutation preparing its payload,
  Vault creation through its seed) with each connection it takes, so a Vault
  never has more connections in use than admitted transactions. That release
  is asyncpg's own, bounded by the grace: a reset, or a cancelled statement's
  cancellation that does not complete, runs no longer than that before
  asyncpg closes the connection, and the connection is never closed under
  its release, so a late release cannot close another request's connection.
  A release that still has not ended is left to the pool with a warning,
  so it never keeps an admission or a Vault creation's lane gate; its error,
  and that of a release whose request was cancelled, before the connection
  went back or meanwhile, is logged. A release ending in a timeout without
  an errno, a slow reset whose connection asyncpg closed, is logged as a
  warning and never raised, so a committed write keeps its result; a
  socket's timeout, or any other release error, is reported.
  The plan slots and the admission alike serve waiters first come, first
  served, by capacity: the
  first waiter blocked on a Vault reserves one slot of each of its Vaults
  against later requests, which use the slots left, so waiters blocked on a
  full Vault hold at most one slot of another; and one that leaves the
  queue, at its deadline or cancelled, lets the requests behind it go on at
  once. Single-Vault requests therefore cannot starve a multi-Vault one. At
  most `vault_write_max_waiters` and `akb_sql_plan_max_waiters` (default
  1000 each) requests wait in each queue; one more fails at once with
  `write_busy`. A write that changes rows of an undeclared Vault
  through a function is rolled back with an `invalid_argument` error naming
  it. An unscoped system administrator's raw SQL runs under the backend's
  role and is admitted only for those Vaults, not for another Vault whose
  `events` it writes or whose event lock it takes directly.

  A new Bare Git Vault holds its write-lane gate and admission through its
  seed document but takes a global write-lane slot only for each Git
  operation; after its first Git commit, the seed and the compensation of a
  failed creation wait for their slot without the lane's deadline, so a busy
  lane no longer leaves a half-created Vault. A write whose Vault was replaced
  under its name starts again for the new Vault, or fails with a conflict when
  it was replaced twice. An app rollout waits at most
  `app_rollout_admission_wait_secs` (default 1 second) for a target's Vault;
  a refusal defers every pending target of that Vault for 5 seconds, and the
  worker claims the next eligible target at once instead of sleeping.
  Eligible targets are claimed first in, first out, by when they became
  ready: when its batch became claimable, the request or the end of the
  batch before, recorded when that batch really finished, or a deferral's
  end when later; a backfill's target when it was made pending again. A refused target therefore waits behind every target that
  became ready before its deferral ended, and goes before the rest. A File
  upload cancel is admitted for its Vault before it takes a connection, as a
  confirmation is.

- On the Native authority a recursive collection delete is now atomic per
  document and completes when run again. Each document's delete commits with
  its `document.delete` event in a short transaction that locks the Vault's
  row and then only that document, in the order a Vault delete locks them;
  the collections, files and tables follow with `collection.delete`
  once no live document is left under the prefix. The delete does not lock
  every document of the prefix before deleting the first. A failure part-way
  returns the error and leaves the documents deleted so far deleted, each with
  its event; the same delete run again continues with the rest. Whatever
  error ends a delete after it deleted documents says which ones:
  `partially_applied`, `deleted_docs` and `deleted_uris` in its details, with
  a hint, while the error keeps its own code, status and retry information (a
  busy Vault is still a retryable `write_busy`); an internal error, such as a
  deadlock, is reported as `internal` with exactly the generic message and
  the same details, MCP keeps them for any error, and the REST 404 keeps them
  too. A deletion counts as soon as its transaction commits, even if the
  connection then fails to reset; one whose COMMIT went unanswered is counted
  apart as `uncertain_docs` (and `uncertain_uris` for a reader), with a hint
  that its outcome is unknown, and a last transaction whose COMMIT went
  unanswered adds `final_step_uncertain: true` and a hint naming what that
  step deletes, with its Bare Git documents in `final_step_docs` (and
  `final_step_uris`); the hint says that what the prefix holds does not
  settle that step, which on a prefix an earlier delete emptied only records
  `collection.delete`, and that the same request sent again is checked as
  the first was: only if it succeeds does it finish the delete, a recursive
  retry also deletes whatever was written under the prefix since and may
  record `collection.delete` a second time, a non-recursive one is refused
  if the collection is no longer empty, and either may answer not found once
  the step went (a recursive one always on Bare Git, and on Native when no
  recursive delete of the prefix deleted a document). Only a server error response counts as an answer; a
  connection error (class 08) leaves the outcome unknown. Once the last transaction has committed, a failure while
  giving its connection back is logged and the delete answers with its
  result.
  `deleted_docs` counts a document restored and deleted again by the same
  call once. A writer's
  delete refused at a table that another request created under the prefix
  after the delete checked for one can be finished only by an admin or
  owner. The paths
  (`deleted_uris`, `retained_collections`) go only to a caller who may read
  the Vault; a write-only caller gets the counts. A document that
  another request deletes or moves out of the collection meanwhile is left as
  it is and not counted in `deleted_docs`; such a document used to fail the
  delete or be deleted at its new path. Run again after it deleted every
  document but stopped before its last transaction, it succeeds with zero
  counts and records `collection.delete`, instead of reporting the collection
  as not found; that event is at least once and can repeat for one prefix. A
  document's graph edges are removed in its own delete transaction, and its
  chunks by the derived worker, which skips a document restored or moved again
  since; the delete used to remove both right after its commit and could take
  a restored document's new links with them. Abandoned derived intents whose
  Revision is still the Head can be re-opened with
  `native_derived_worker.requeue_abandoned`, which closes those of earlier
  Revisions as superseded; a stalled claim of a re-opened intent can no
  longer abandon it again or replace the new claim's work. In a database cut
  over from Bare Git the delete used to fail every time on the preserved
  `documents` rows; it now leaves them, and the collection rows they
  reference, in place, and reports them in its response as
  `retained_collection_count`, with a hint, and to a reader as
  `retained_collections` (MCP, REST and the TypeScript client's type).

- A recursive collection delete no longer deletes the documents of a
  sub-collection that another request created under its prefix while it ran
  and leaves that collection behind, with its count unchanged. Creating a
  collection now locks its existing ancestor collections until the creating
  transaction ends, in id order with the other collections it locks, and the
  delete reads the collections under its prefix again after reading their
  contents, starting over when one appeared. This holds for what the delete
  selected, where a collection and its contents are created together; on the
  Native authority a collection's row is registered after its document and
  `docs/operations/change-events.md` lists the races that remain.

- The SSE event tail (`GET /api/v1/events/{vault}`) no longer skips an event
  whose transaction committed after an event with a larger id. Within a Vault,
  event ids now follow commit order, so the tail delivers every committed event
  of the Vault in commit order. Migration 132 adds a `BEFORE INSERT` trigger on
  `events` that locks the event's Vault until commit and then assigns the id.
  `events.id` loses its column default (an INSERT that names no id still
  works) and its sequence cache is set to 1. Events without a Vault take no
  lock. A dynamic table's `table.rows_changed` event is now inserted when its
  transaction commits. The cursor format, `Last-Event-ID` resume and
  `410 event_gap` are unchanged, and the Redis stream still makes no order
  promise.

  The cost: transactions that write events for the same Vault run one at a
  time from taking the Vault's lock to their commit, so writes insert their
  events after their other locking statements. Bare Git document writes
  instead lock their collection, then their document (the order of a
  recursive collection delete), then the edges they change (an update or edit
  rewrites its implicit edges here), then the Vault's lock, then commit to
  Git, so a busy Vault fails them before Git changes; they hold the lock
  through the Git work. Moves and recursive collection deletes lock several
  collections in id order, and a write whose document moved meanwhile
  retries from a released savepoint. A
  transaction waits at most 5 seconds in total for its Vault, also when the
  Vault's lock row has to be created; every Vault gets its row when it is
  created (and existing Vaults in the migration) and loses it when it is
  deleted. Past 5 seconds the wait fails with SQLSTATE 55P03 and the
  constraint name `akb_event_lock_timeout`, which alone returns a retryable
  `write_busy` (HTTP 429, `Retry-After: 1`) instead of an internal error.
  Other lock timeouts and deadlocks (`40P01`) stay internal errors. The
  Vault's lock is a row lock that no SQL role can take, and `akb_sql` refuses
  PostgreSQL's advisory lock functions. Waiting transactions keep their
  database connections for up to 5 seconds; the number of waiters is not
  bounded.

  The migration takes its table lock in short attempts, so event inserts keep
  flowing while a transaction of the previous release is open, and stops the
  start with an error after 40 attempts. During a rolling deployment,
  processes still on the previous release take the Vault lock too, their Bare
  Git document writes only after the Git commit, so until they are replaced
  a busy Vault can leave such a commit in Git and not in the database. An
  image rollback keeps the trigger and that exposure. A data-only restore
  needs writes stopped and `pg_restore --data-only --disable-triggers
  --single-transaction`; `docs/operations/change-events.md` lists the checks
  to run afterwards.

- The events sweeper removes the retention marks of Vaults that no longer
  exist. An ordinary Vault delete leaves the Vault's events behind, and
  sweeping them later wrote a mark for the deleted Vault, which then stayed
  for good: inert, as Vault ids are never reused, but one row for every such
  Vault. Once a pass has nothing left to delete, the sweeper deletes the
  marks of Vaults that are gone when its statement's snapshot holds no event
  of theirs; a mark whose Vault id still has an event there stays. An event of
  such a Vault id inserted after that snapshot can make a later delete write
  the mark again, for a later pass to remove. The delete locks the marks in
  Vault id order with SKIP LOCKED, so it waits for no other writer of marks.

- Without `redis_url`, `GET /health` no longer counts the `events` outbox's
  events as waiting to be published. Nothing publishes them, yet each was
  reported as pending, and the top-level `status` stayed `reconciling` for as
  long as any event existed. The `events` section now reports `publishing:
  "off"` with its counters at 0, and does not read the outbox; with Redis it
  reports `publishing: "on"` and the counters as before.

- An open `GET /api/v1/events/{vault}` tail no longer skips events deleted
  after it opened. It read on by cursor and checked the Vault's retention
  watermark only when it opened, so a tail behind a deletion, as of events
  the retention sweep removed while the tail caught up, sent the next event
  and a cursor past the gap, and its reconnect was not refused. Each batch
  read now reads the watermark in the same statement; when it is above the
  tail's position, the tail ends with no further frame, and the reconnect
  from the last cursor it received is refused with 410 `event_gap`.

- Without `redis_url`, the `events` outbox no longer grows without bound. Its
  sweep ran inside the Redis publisher, which starts only with Redis; it now
  has a worker of its own that every worker process runs either way. An event
  is kept for `event_retention_days` (new, default 7). With Redis the period
  starts when the publisher records the event as published, as before: when
  it writes it to the stream, or marks gardener bookkeeping published
  without writing it. An event not recorded as published is kept. Without
  Redis the period starts when the event occurred. Either way the sweeper
  reads events from the oldest id, at most 1,000 per statement and
  transaction, deletes those of the ids it read that are past retention, and
  locks them with SKIP LOCKED first: the Redis sweep no longer deletes every
  published event past the period in one statement, which could wait for,
  and deadlock with, an operator's delete of the same events, and a sweep
  waits for no event row another statement holds. A transaction that deletes
  events in more than one statement can still deadlock with a sweep, as with
  any other delete. Ids drawn before migration 133 may be out of order, which
  can only delay the deletion of such events, never make one early; workers
  that disagree about `redis_url` each apply their own rule, so set it alike
  on every worker. Every deletion raises the Vault's retention watermark
  through the `events` delete trigger, so a tail cursor that missed a deleted
  event is refused with 410 `event_gap`. On an installation that ran without
  Redis, the first pass deletes the backlog it can reach, in those batches; an
  event another statement holds, or one behind an event that is not yet old,
  waits for a later pass.

- Open `GET /api/v1/events/{vault}` SSE tails no longer hold request-pool
  connections. Each server process wakes them from one dedicated PostgreSQL
  `LISTEN` connection. A tail borrows one pooled connection to read a batch
  and, when the batch has rows, checks access on that same connection; it no
  longer runs an access query for every event it sends. All tail database work
  in a process shares at most `event_tail_db_concurrency` connections (default
  6, overridden by `AKB_EVENT_TAIL_DB_CONCURRENCY`), and a connection counts
  against it until it is back in the pool, even when its stream was cancelled;
  one that takes more than five seconds to go back is closed instead.
  Opening a tail checks access within the same budget, after admission is
  decided, so many open tails, a burst of events or a burst of reconnects can
  no longer exhaust the pool and fail readiness; a caller without access still
  gets 403 or 404 before any capacity error. An access check that took longer
  than a second is repeated before the next event, with heartbeats in the
  meantime. A tail whose checks keep taking that long, or keep failing on a
  transient database fault, ends after three in a row, the first check of a
  batch included, with no further frame. Every tail now starts with a
  checkpoint at its starting position, part of the response to the authorized
  open: built on the access check that opened it and sent before anything
  else, so a client that brought no cursor still has one to resume from. When
  access cannot be confirmed in time to build it, the open fails with a
  retryable 503 `event_tail_unavailable`; once the response has started, the
  checkpoint is always sent, and access is enforced from the first event on.
  Heartbeats also keep their interval while a batch is read, and each
  heartbeat sent during an empty read is followed by an access check before
  the tail waits again. A cursor is refused with 410 `event_gap` only when an
  event it never received was deleted: migration 133 adds a trigger that
  records the highest deleted event id per Vault in every statement that
  deletes, whichever release issues it. It asks for its lock on `events` with
  a 500 ms timeout and backs off between attempts, so a long transaction that
  wrote an event does not hold up other event writes during the upgrade; it
  takes the lock on `vaults` its other trigger needs only when it is free; and
  it reads no events under that lock: migration 134 sets the starting marks
  afterwards, without it. Recording a deletion reads and locks no Vault, so
  it never waits for a Vault's delete or cleanup; a Vault's delete removes its
  mark. A cursor taken before a Vault's first event, which other Vaults'
  events usually leave far below it, is no longer refused.
  A process serves at most `event_tail_max_streams` tails (default 256,
  `AKB_EVENT_TAIL_MAX_STREAMS`); past that a new tail gets 503
  `event_tail_capacity` with `Retry-After`. One account may hold at most
  `event_tail_max_streams_per_user` of them (default 48,
  `AKB_EVENT_TAIL_MAX_STREAMS_PER_USER`); past that its next tail gets 429
  `event_tail_user_quota`, on which the SDK's change channel stops instead of
  retrying. `GET /health` reports the tail counters under `event_tail`.
  Migration 131 makes the `events` trigger's notification name the event's
  Vault, so an event wakes only that Vault's tails instead of every open tail.
  Startup logs a warning when the pool leaves fewer than four connections
  beside the tail budget and `write_lane_concurrency`. The formats of frames,
  cursors and heartbeats are unchanged; only the start checkpoint is new.

- Migration 130 drops `idx_tokens_hash`, a plain index that duplicated the
  UNIQUE index PostgreSQL keeps on `tokens.token_hash`. Token lookups use the
  unique index. The drop runs in the migration transaction (not
  `CONCURRENTLY`) and briefly locks `tokens`; new installations never create
  the duplicate.

- `GET /health/vault/{name}` reuses each Vault's counts for 30 seconds per
  API process, so a console polling many Vaults from several tabs no longer
  repeats the full aggregate on every request. The reader-role check still
  runs on every request. Concurrent requests for one Vault share one
  computation, and neither a failed computation nor a response missing a part
  that failed is reused. Tune or disable it with
  `vault_health_cache_ttl_secs` (`0` disables) or the
  `AKB_VAULT_HEALTH_CACHE_TTL_SECS` environment variable. The response shape
  is unchanged; `search_update_status.observed_at` reports when the reused
  counts were taken.

- Security dependency updates: `pillow==13.0.0`, `pyjwt==2.15.1`,
  `gitpython==3.2.1`, `mcp[cli]==2.2.0` / `mcp-types==2.2.0`. Bearer routing
  by audience now reads the token payload directly, so a token with a
  malformed signature is still refused by the verifier its audience names
  instead of falling through to the REST verifier.

- SQL queries over a declared archived Vault or a managed Vault without write
  authority run in a PostgreSQL read-only transaction. Ordinary writes retain
  their existing receipts and policy errors. A pending call observes a grant
  revocation that commits before it acquires the Vault lock.

- Native `akb_grep` now enforces the same vault-guide edit policy as Bare Git.
  A replacement that would change the guide stops with `permission_denied`.
  The response lists any documents already committed before that point.

- MCP `akb_activity` accepts an exclusive RFC 3339 `until` bound. Author,
  collection, and time filters now select events before the result limit,
  including on migrated Native history. `truncated` reports whether another
  matching event exists.

- MCP `akb_put`, `akb_update`, and `akb_move` accept `title_conflict_policy`.
  The default `allow` preserves duplicate display titles. Use `reject` to
  check for an existing title in the destination collection on creation,
  title updates, and moves. A match returns `document_title_conflict`.

- MCP `akb_search` can filter documents by `created_at` or `updated_at` with
  `source_type="document"` and `time_range`. The start (`gte`) is inclusive
  and the end (`lt`) is exclusive. Dated responses echo the applied UTC
  bounds and keep relevance ordering.

- MCP `akb_browse` supports `name_query` to match names and paths, and
  `content_type="resources"` to list documents, tables and files without
  collection rows. Both use cursor paging with a default page size of 100.
  `archive_scope` overrides `include_archived` for both cursor and legacy
  listings. New name-query cursors bind the trimmed search text. Previously
  issued cursors still resume their original traversal.

- `akb_search` accepts `doc_types` (any listed document type), `source_type`
  (`document`, `file`, or `table`), and `archive_scope` (`unarchived`,
  `archived`, or `all`). These filters intersect with the caller's readable
  Vaults and existing search filters. An explicit archive scope overrides
  `include_archived`.

- Native document create/update accepts an optional UUID `idempotency_key`
  through MCP and REST. Matching retries return the original write receipt;
  reuse with different input conflicts. Keys bind the authenticated user,
  Vault, operation and normalized request, and reuse the immutable Native
  mutation record without a new request table. Current access is checked on
  every attempt; original-read conditions remain required for body updates.
  MCP advertises support per tool. Bare Git rejects keys explicitly, and
  keyless calls retain existing behavior. See
  [document retry semantics](../docs/operations/document-idempotency.md).

- MCP document creation rejects missing, null or non-string `content` with
  `invalid_argument` and `details.field=/content`. Updates reject non-string,
  non-null bodies before storage access. Metadata-only/null updates, empty
  body replacements and existing revision/hash preconditions retain their
  semantics. Local file input remains proxy-only.

- Cross-origin responses now expose `Retry-After` and `Date` through
  `Access-Control-Expose-Headers`, so a browser script on another origin can
  read when a refusal asks it to retry. The SDK's change channel waits at
  least that long and measures an HTTP-date from `Date`. Allowed origins,
  methods and headers are unchanged.

### Relations carry a strength: `edge_type` is strong or weak

- How strongly two resources are connected is now its own attribute, separate
  from the relation name (`related_to`, `derived_from`, … say what a link means
  and are too ambiguous to imply strength) and from `kind` (`implicit` = derived
  from a document's frontmatter or body, `explicit` = made with `akb_link`). A
  new explicit relation is `strong` by default; `akb_link` and `POST /relations`
  take an optional `edge_type` of `strong` or `weak`, and any other value is
  rejected with `invalid_argument` (REST: 422). An implicit edge is always
  `weak`; that value is computed when the edge is served and never stored.
- `akb_relations`, `akb_graph`, `akb_provenance` and the REST `/relations`,
  `/graph`, `/graph/overview` and `/provenance` routes return `edge_type` on every
  edge, next to `kind`, and the link result echoes the value it stored. The
  OpenAPI contract and the `@akb/client` types declare it, and the SDK's
  `graph.link` forwards it. The server always sends it; the `@akb/client` types
  mark it optional on the edges, relation rows and link result they read,
  because the SDK hands back a response unchanged and a server that predates
  this change omits it.
- No migration and no backfill. An explicit edge keeps the value in
  `edges.metadata->>'edge_type'`; a row without the key, which is every
  `akb_link` edge made before this change, reads as `strong`.
- Linking an edge that already exists updates it in place. A re-link that names
  an `edge_type` sets it, up or down. One that names none (the field left out, or
  `null`) says nothing about strength and leaves the stored value as it is, so a
  REST client that predates the field, an older MCP proxy, or a caller that only
  updates `metadata` cannot promote a weak edge by omission; a new edge that
  names none is `strong`. The link result reports the strength now stored, not
  the one asked for. For the same reason the REST `LinkRequest` and the
  `akb_link` tool schema advertise no default for `edge_type` and describe the
  omission instead: a client that fills schema defaults into a call would
  otherwise send `strong` every time. `edge_type` is nullable in the OpenAPI
  `LinkRequest` and the `@akb/client` type, and a REST `null`, which was a 422
  before, now means "not specified", as it always did for `akb_link`. Linking
  over an implicit edge makes a new explicit edge, which is `strong` unless
  named. The stored metadata object is now merged with the one sent, the new
  keys winning, instead of being replaced; this is what keeps a REST caller's
  `metadata` when only the strength changes. The reserved `edge_type` key in a
  request's `metadata` is ignored in favour of the `edge_type` argument.
- Rolling back to an earlier backend leaves the stored key unused, and that
  backend replaces an edge's whole metadata object when it re-links the edge.
  A weak edge re-linked there loses its key and reads as strong again once this
  version returns.

### Graph nodes and relation rows carry title, type, tags, path and time

- A node of `/graph` (neighbourhood and vault overview), `/graph/overview` and
  `akb_graph`, a row of `/relations` and `akb_relations`, and a hub in
  `/graph/health` now carry more than a `name`: a document adds `title`,
  `doc_type` (`note` when none is stated), `tags` and `path`, and a table or file
  adds `title` (the same as its `name`). They come from the lookup that already
  names the node (the current Native Head metadata, or the legacy catalog when
  that is the authority; see the Native graph entry under Fixed), in the same
  batched statement per resource type, so a 200-node neighbourhood is still not
  200 lookups. All of them are optional additions to the OpenAPI contract, the
  `@akb/client` types and the bundled web app's types; no existing field changes.
  The overview's orphan nodes carry the same fields; `/graph/health`'s orphan
  sample is unchanged.
- A node and a relation row also carry `updated_at`, when their resource last
  changed, so a client can offer a "changed in the last 1 / 7 / 30 days" view
  without asking per node. It is ISO 8601 in UTC to the second
  (`2026-10-20T13:08:25Z`, truncated, never rounded up), an optional addition to
  the OpenAPI contract, the `@akb/client` types and the bundled web app's types,
  and left out (never `null`) when the store has no time for the resource: the
  far end of a dangling edge, a resource the vault does not hold. It rides in the
  statements that already name the nodes, so it costs no statement, and the
  server filters nothing by it. Whose time it is depends on the resource:
  - a document on a native installation: the moment its head revision was
    published by a create, edit, restore or move (`native_resources.updated_at`),
    which is the value the native document API reports as `updated_at`. The row a
    document kept at cutover and any `updated_at` its body states do not date it;
  - a document on a legacy installation: `documents.updated_at` (create, update,
    edit and move);
  - a table: `vault_tables.updated_at`, set at creation and by every schema change
    (columns, unique keys, indexes). Writing rows does not move it, so a table whose
    rows change every day can read as old;
  - a file: `vault_files.updated_at` (upload confirmation, replaced bytes, size or
    integrity-metadata updates).
- The overview's orphan nodes carry it too, from the rows that enumerate them.
  `/graph/health`'s orphan sample is unchanged.

### The graph neighbourhood can follow one strength

- `GET /graph?uri=…` and `akb_graph(uri=…)` take an optional `edge_type` of
  `strong` or `weak`. The walk then follows, and returns, only edges of that
  strength, in whichever directions it follows (both, unless `direction` below
  says otherwise): a neighbour reachable only through an edge of the other
  strength is not visited, so the `limit` node cap is spent on the neighbours
  that were asked for rather than on edges that would be filtered away.
  Omitted, the walk is exactly what it was. Strength is the one `edge_type`
  already served on every edge (an implicit edge is always weak; an explicit
  edge is strong unless stored as weak, including every edge made before the
  attribute existed).
- The vault overview is not strength-aware and is unchanged. Pairing `edge_type`
  with a `vault` and no `uri` is refused (`invalid_argument`, REST 400) rather
  than answered with every edge. An `edge_type` outside `strong` / `weak` is
  rejected (REST 422).
- The neighbourhood response now carries `truncated`, true when the `limit`
  cap cut the walk short (more nodes qualified within `hops` than were
  returned), like the overview's. Reaching `hops`, or a result that fits `limit`
  exactly, is not a cut.
- No migration. The `@akb/client` `graph.neighbors` option is `edgeType`. A
  server without this change ignores the parameter, and its response has no
  `truncated`.
- The same two routes also take an optional `direction`: `both` (the default, and
  exactly the walk described above) or `outward`. An `outward` walk takes, from
  each node it reaches, that node's outgoing edges plus what was derived from it
  and what depends on it: its incoming `derived_from` edges (such as a postmortem
  derived from an incident) and its incoming `depends_on` edges (the services that
  depend on a failed service are affected by it, and so, a level per hop, are the
  ones that depend on those: the blast radius an incident review needs two or
  three hops out). No other incoming edge is taken. It therefore ends at shared
  context instead of fanning out through a hub: from an incident it reaches the
  cluster, node, service and owner it names, the postmortems derived from it and
  whatever depends on any of them, not every other incident that merely points at
  the same cluster (`related_to`, `references`, `links_to`, …), which with
  `edge_type=strong` and `both` filled the 200-node cap. A node many others
  depend on is still walked through, since those dependents are what the relation
  is followed for; `limit` and `truncated` apply to them as to any node.
  `direction` composes with `edge_type`, each narrowing what the other leaves.
  The edges returned are the ones the walk followed, so an edge between two
  returned nodes that the walk did not follow is not in the result. `truncated`
  means what it meant: a node the walk would have taken did not fit.
- `direction=outward` without `uri` is refused the way `edge_type` is
  (`invalid_argument`, REST 400), because the vault overview has no direction to
  restrict; `both` is what the overview does anyway and is accepted there. A value
  outside `both` / `outward` is rejected (REST 422). The `@akb/client`
  `graph.neighbors` option is `direction`; a server without this change ignores
  the parameter and walks both ways. This `direction` is not the one `akb_relations`
  and `GET /relations` take, whose values are `incoming` / `outgoing` / `both`.

### Breaking: retired authentication inputs

- Remove configuration inputs that `auth_mode` and server-custodied SSO
  sessions replaced. No code read them any more: `local_auth_enabled`,
  `keycloak_sso_only`, `keycloak_link_by_email`, `keycloak_redirect_uri`,
  `keycloak_post_login_path`, `keycloak_post_login_allowed_origins` and
  `keycloak_exchange_code_ttl_secs`. A config that still sets one fails to
  load and names the key; delete the line.
- `jwt_secret` is no longer read as a fallback for `system_hmac_secret`. A
  config that still sets it fails to load and says how to keep the secret in
  effect. If `system_hmac_secret` is set, delete `jwt_secret`; otherwise move
  the `jwt_secret` value, unchanged, to `system_hmac_secret`. A new value
  invalidates public links and event cursors signed with the old one.

- Add opt-in identity/Native-body-bounded Vault browse pages with scoped
  keyset cursors and explicit completeness. The web explorer requests pages
  rather than a full Vault, keeps prior rows on retry, and labels loaded-only
  counts. Collection/kind narrowing is applied before paging; breadcrumbs use
  a bounded ancestry lookup. Existing full-list callers remain supported.
- Keep Native grep scan ceilings unchanged, but return an actionable
  `grep_scope_too_large` error for protective scope rejections. Search and MCP
  help distinguish candidate limits, returned previews, client byte budgets
  and service failures. See the [large-Vault navigation guide](../docs/operations/large-vault-navigation.md).

### Reliability

- Return sanitized `503` dependency/timeout errors consistently over REST
  and MCP, rather than invalid-SQL errors, generic HTTP 500s, or false zero Table
  counts. Preserve connection-loss errors masked by asyncpg transaction cleanup.
- Cancel and drain abandoned bodyless document, recent-feed and Table GET
  requests. Keep writes, raw SQL, authentication callbacks and streams out of
  automatic disconnect cancellation; no operation is automatically replayed.
- Bound readiness DB initialization and ping together, preserve the successful
  30-second readiness cache and soft vector-store check, and omit connection
  details from public probe errors. See `docs/operations/database-recovery.md`.
- A briefly saturated request pool no longer makes every replica fail
  `/readyz` at once. The readiness ping runs on a dedicated connection
  (`application_name` `akb-readiness-probe`) instead of borrowing from the
  pool, so a pool that clients have fully checked out no longer times the
  probe out while the database is fine. Each API process holds one more
  PostgreSQL connection. A saturated pool (every connection open and checked
  out) whose connections keep changing hands stays ready. Readiness fails only
  when the pool has stayed saturated for `readyz_pool_saturation_grace_secs`
  (default 30) with no acquire completing in that time; the pool counts
  completed acquires in its `setup` hook, leaving out readiness's own. A value
  of 0 fails readiness at the first saturated probe and is not recommended.
  `detail.pool` adds `idle`,
  `saturated_for_secs` and `last_acquire_age_secs` and keeps `free`; it is
  reported whenever the probe obtained the pool, including when the database
  check fails. The acquire count stays internal. While the pool
  is saturated, a ready result is shared only for one second and the soft
  vector check is
  skipped as `skipped:pool_saturated`. See
  `docs/operations/database-recovery.md`.
- Every `/readyz` result, ready or not, now answers all callers for one
  second, and callers that arrive while an evaluation runs wait for it and
  reuse its result. The endpoint needs no authentication, and failures,
  saturated pools and pool-vouched results are not cached beyond that, so any
  number of callers now causes about one database evaluation per second per
  process. A plain success is still cached for 30 seconds.
- The soft vector-store check in `/readyz` runs as a task that the probe waits
  on for at most 5 seconds. A check that has not finished by then is reported
  as `degraded:timeout` and cancelled without waiting for its cleanup; asyncpg
  can wait without limit for the answer to a cancel request, which used to
  hold the readiness lock and every caller behind it past kubelet's 8-second
  timeout. At most one check is outstanding. The check no longer takes a
  request-pool connection, which readiness would then count against the
  pool: pgvector on the main database is checked on the probe's dedicated
  connection, which a failed check discards as a failed ping does. pgvector's
  health check also terminates a borrowed connection whose query fails or is
  cut off, instead of holding its pool slot, and bounds the return of one
  whose query answered. A check given up on during that return stays
  outstanding until the return ends, so the next probe does not start a
  second one.
- When the request pool shows nothing that proves it could serve a request (no
  idle connection, room to open one, and no acquire within the grace),
  readiness takes one connection through it within the probe's remaining
  budget and runs `SELECT 1`. A pool that cannot open that connection reports
  `db: error:pool_unavailable` or `db: error:pool_timeout` and is not ready,
  even while the probe's own connection still answers. An acquire that a
  request or background work completes after the probe decided to check the
  pool proves the pool and ends the wait, also when the server refuses the
  probe's extra connection at the same moment. A connection the probe already
  holds by then goes back to the pool in the background, bounded to 2 seconds
  of its own; the verdict does not wait for that return, and until it ends
  the connection does not count toward saturation.
- When the server refuses the readiness probe's connection at
  `max_connections`, readiness asks the pool instead. With an idle connection
  it runs `SELECT 1` on that connection within the probe's remaining budget
  and reports `db: ok:pool_idle`; the connection is given back within the same
  budget or terminated. A request that takes the idle connection first proves
  the pool instead, as `db: ok:pool_progress`. With none, it reports
  `db: ok:pool_progress` if an acquire has completed within the grace. Neither
  result is cached beyond one second. A failed ping on the idle connection, a
  pool with neither, and every other connection error still fail readiness.

### Search

- The bundled PostgreSQL image applies VChord-BM25's existing snapshot and SQL
  prefilter to growing-segment candidates before they enter the finite top-k.
  Invisible or out-of-scope rows no longer displace authorized results and
  trigger avoidable exact scans of common-term postings. Zero-score and
  below-threshold candidates still avoid heap checks. Exact completion,
  operator prefilter opt-out, ranking, timeouts, and ACL enforcement remain
  unchanged. Deploy the rebuilt PostgreSQL image to apply this fix; a backend
  restart alone is insufficient. No index rebuild or data migration is needed.

### Performance

- Bound routine Table browsing to a page plus one row, with an explicit exact
  count action and a schema-only catalog option. Existing counted API defaults
  and row/ACL contracts are unchanged; unknown counts are no longer rendered
  as zero in Table deletion warnings. A denied recount discards the previous
  count snapshot so a later transient failure cannot restore denied metadata.
- Index live document updates and the default stable Table page order, including
  existing registered tables (migrations 117–118). This avoids catalog-wide
  sorting and large-table sorts during ordinary navigation. Initial index builds
  can block writes; schedule large upgrades accordingly.

### Fixed

- File replacement upload capabilities now write to their own staging object
  instead of being mistaken for a confirmed-file replay. Obsolete original
  upload capabilities are rejected after a replacement, and every confirmation
  uses a fresh candidate so retries cannot overwrite or delete published bytes.
- Ordinary upload confirmation now transitions only the inspected pending
  reservation. Replays of confirmed Files return current metadata or a
  non-destructive hash conflict, and browser upload failures no longer issue a
  general File DELETE. Collection cascades lock current File rows before
  enqueueing object cleanup, preventing a concurrent replacement from leaking
  its newly published object.
- The S3 delete worker periodically inventories the private replacement-staging
  prefix, so an accepted upload completing after its original cleanup is
  rediscovered. The existing outbox still performs deletion; no timeout or
  upload-grant lifetime is increased. See
  [file-storage cleanup](../docs/operations/file-storage-cleanup.md) for the
  prefix-list permission and retention boundaries.

- Password-protected publications now share their attempt budget across API
  replicas and process restarts. PostgreSQL atomically reserves each attempt
  before verification; per-IP and publication-wide backoff retain their
  existing thresholds and quiet-hour decay. Manager/token access remains
  available during anonymous lockout. Reservation failures return 503 rather
  than silently disabling protection; failed refunds retain conservative state
  without failing an already-verified view. State is bounded per publication
  and removed with the publication. Migration 116 is required on every API;
  the shared guarantee begins once all API replicas run this version. Manager
  password requests also return 503 if reservations are unavailable; existing
  valid publication tokens continue to bypass password accounting.

- Apps can observe and resume their own rollout while its only installation
  is installing, upgrading, or blocked. Authority is checked against that
  job's live targets and current grants, including original request and resume replays;
  unrelated active installations no longer confer access to old jobs.
  New rollout requests, ordinary data and inventory access retain their active-only policy.

- Deleting a Vault no longer fails after a legacy app adoption plan or apply.
  Adoption plans and immutable audit evidence retain their original Vault and
  installation UUIDs after deletion. New writes still validate live references;
  stale plan replays return a conflict rather than recreating installations.
  Target projections expose `vault_deleted`, and history authorization remains
  bound to the original UUID even if a Vault name is reused.
  Forward migration 115 preserves existing evidence without rewriting migration 077.

- Native document provenance and graph orphan/name reads now use current,
  verified Native Heads instead of requiring a legacy document mirror.
  REST and MCP provenance share the same authorized, stable-identity lookup;
  deleted documents are excluded and archived documents remain excluded
  from orphan scans. Graph metadata is read in bounded pages on one
  connection and snapshot, preserving migrated metadata and graph totals.

- Table and Vault schema reads omit the optional `enum` field for
  unconstrained columns instead of returning `null`, matching the published
  OpenAPI response contract. Declared enum values, table data, constraints,
  and drift reporting are unchanged.

- A 2026-07-28 MCP client that sends `subscriptions/listen` now gets JSON-RPC
  `-32601 Method not found` with HTTP 404 instead of an empty HTTP 500. The
  MCP endpoint replays the request body it has already read, and used to
  report a client disconnect on the next read; the SDK's listen path watches
  for that and cancelled the request before answering. Later reads now go to
  the client's connection. AKB still serves no notification stream, and
  `server/discover` still advertises `tools.listChanged: false`.

- A client that disconnects while AKB is still reading its request body is
  now logged as one INFO line with the method and the path (the matched
  route's template where there is one), and the application gives it status
  499 (client closed request). It used to be logged as `Unhandled request
  error` with a traceback and given status 500, and the exception then left
  the application, so the server logged a second traceback. Neither status
  reaches the client, which has gone. This
  affects the requests whose body AKB reads itself: the MCP endpoint and the
  raw-body uploads. What each route does with a partly received body is
  unchanged.

### Documents

- **Breaking:** whole-body document updates, including empty bodies and proxy
  `file` input, now require `expected_commit` or `expected_content_hash` from
  the original read. Both supplied conditions must match. Metadata-only
  patches and exact-text edits retain their separate contracts. Empty,
  malformed and normalized-away version tokens are rejected. REST, MCP,
  help and SDK types describe the same rules; MCP rejects invalid input
  without echoing the rejected body. See `docs/operations/document-write-preconditions.md`.

### Build

- The backend image installs its third-party runtime packages from
  `uv.lock`, hash-checked and without resolving them at build time, so an
  image runs exactly the runtime versions its commit locks. It used to run
  `pip install .`, which took whatever was newest on the build day. The
  project itself is now installed with `--no-deps` and the build runs
  `pip check`, so a dependency missing from the lock fails the build instead
  of being fetched from the index. Build backends (`hatchling`, and the one
  for the source-only `kiwipiepy-model`) are still fetched unpinned into
  pip's isolated build environments; they build the wheels and do not ship in
  the image. The all-in-one image installs from the same lock, with uv pinned
  to 0.12.12. The unit and live-DB test jobs install from the same lock
  (`uv sync --locked --extra dev`), as the e2e job already did. The lock first
  moved 26 packages to the versions an unpinned image build was already
  installing (for example Starlette 1.10.0, anyio 4.16.0, websockets 17.4), so
  the image's versions do not change; the tests now run them. The image now
  also contains `/app/uv.lock`. `scripts/ci/check_image_lock.py IMAGE` reports
  any package in a built image that differs from the lock.

### PostgreSQL 16.16 and pgvector 0.8.7

- AKB's PostgreSQL image, `pgvector/pgvector:pg16`, is pinned to the digest
  that carries PostgreSQL 16.16 and pgvector 0.8.7, up from 16.15 and 0.8.6.
  The pin moves everywhere it is set: the Kubernetes StatefulSet, the Helm
  default `postgres.image`, `deploy/postgres/Dockerfile` (which Compose,
  `deploy/k8s/deploy.sh` and CI build), the all-in-one image, the LongMemEval
  Compose file and the CI service container. The standalone-SSO Keycloak
  database, `postgres:16-alpine`, moves from 16.14 to 16.16 in its Kubernetes
  manifest, the Helm default `sso.postgres.image` and the broker-chain fixture.
  The Keycloak image does not change.
- Both moves stay within PostgreSQL 16: the server starts on the existing
  data directory, and no dump and restore is needed. Each server restarts
  once, onto its new image, when the change is applied. With Compose, rebuild
  the `postgres` service (for example `docker compose build postgres`); the
  next `up` recreates its container on the same volume. `deploy/k8s/deploy.sh`
  builds the image under a new `akb-postgres` tag, the Kubernetes manifests
  and Helm defaults name the new digests, and the all-in-one image built from
  this version runs 16.16. Where you build `deploy/postgres` yourself and set
  the result (Helm `postgres.image`, the Native overlay's `images` entry),
  rebuild it from this checkout and set the new image; until then PostgreSQL
  stays on the old one.
- pgvector's [changelog](https://github.com/pgvector/pgvector/blob/v0.8.7/CHANGELOG.md)
  lists two changes in 0.8.7: "Fixed buffer overflow with IVFFlat index
  build" and "Fixed error with `avg` aggregate when no matching rows". AKB's
  pgvector driver builds an HNSW index, not IVFFlat. The upstream upgrade
  script from 0.8.6 to 0.8.7 only adds comments to the extension's objects, so
  both fixes come with the server library that the restarted PostgreSQL loads.
- An existing database keeps the version of the `vector` extension it already
  has (0.8.6 if it was created on the previous image): AKB runs
  `CREATE EXTENSION IF NOT EXISTS vector`, which leaves an installed extension
  as it is, and never runs `ALTER EXTENSION`. A new database gets 0.8.7. To
  record 0.8.7 in an existing database, run `ALTER EXTENSION vector UPDATE;`
  in each database that has the extension, as its owner or a superuser. The
  BM25 image keeps `vchord_bm25` 0.3.0 with the same patches, compiled against
  the 16.16 headers.
- The [16.16 release notes](https://www.postgresql.org/docs/release/16.16/)
  ask for a REINDEX of btree indexes on `bpchar` columns and of
  `gist_trgm_ops` indexes. AKB's schema has neither, and its table tools
  create neither. The notes also recommend a REINDEX of GIN indexes "if you
  suspect" that one of two GIN bugs the release fixes has damaged them: VACUUM
  leaving dead entries behind, and posting-tree page deletion after an
  incomplete page split. AKB's schema has two GIN indexes, `idx_documents_tags`
  and `idx_vault_table_rows_data`; `REINDEX INDEX CONCURRENTLY` rebuilds
  either without blocking writes. The release also fixes TOAST-table index
  entries that could go missing after a `REINDEX CONCURRENTLY`, seen as
  "missing chunk number" errors and repaired by a REINDEX. AKB never runs
  REINDEX, so that concerns only a database where someone ran it by hand.
- Keycloak creates its own schema; check its database against the same 16.16
  notes. Because it moves from 16.14, the
  [16.15 release notes](https://www.postgresql.org/docs/release/16.15/) apply
  to it too; their REINDEX items concern `btree_gist` indexes and indexes on
  `ltree` columns.

## 0.17.0 — 2026-10-19

### Accounts

- Add private profile photos for human local and SSO browser sessions. Upload,
  replace and remove a photo in Settings without changing SSO-managed identity
  fields. Photos use authenticated self-only reads, revision conflict checks,
  bounded image normalization and durable object cleanup. Migration 114 and
  matching API/worker versions are required; see
  [profile photo operations](../docs/operations/profile-photos.md).

### Documents

- Publish Native document image claims, current references and revision
  retention in the same transaction as the document Head. Concurrent saves,
  moves, deletes and replayed mutations cannot publish an older image set.
  Direct grep writes and seeded documents use the same authority boundary.
  The existing image-reference repair command now locks resource identity,
  clears stale references on empty/deleted documents and reports missing
  images without continually extending history retention. See
  `docs/operations/native-document-images.md` before repairing existing data.

### Authentication

- Complete a workspace SSO login after the person selects an enabled upstream
  on the realm's login page. The browser state records the allowed choices;
  both verified tokens must name the same allowed provider, which is checked
  again without the provider cache before admission. Admission/domain policy
  uses that actual provider. Direct-provider and legacy logins remain exactly
  pinned; rejected callbacks return to the sign-in page instead of a JSON error.
  Upgrade all callback-serving API processes together before issuing the new
  workspace states; see the standalone SSO deployment guide (#768).

### Identity and resource handling

- Separate stable account handles and UUIDs from mutable profile display names,
  including member selection, mentions and user-directory lookup (#738).
- Improve file-upload recovery and idempotent retries, document metadata clearing,
  and effective access reporting for public Vaults (#741).

### Bundled web application

- Reorganize workspace navigation, reading and editing flows, Settings, Vault
  management and accessible resource dialogs while preserving user state (#741).
- Center Search on its query and results, with compact filters and clearly
  separated recent searches, recently viewed items and suggestions (#772).
- Simplify the notifications dropdown and align document images (#770).

### Upgrade notes

- Apply additive migration 114 and replace the deletion worker before enabling
  the new API's photo writes; do not run an older deletion worker against live
  account photos. Retain photo-aware cleanup and the new tables during rollback.
- Replace all callback-serving API processes together, using Recreate or a
  drained fleet switch. Old callback readers reject the new workspace states.
  Keep the existing SSO session generation, epoch and Native installation
  identity for this ordinary image upgrade.
- Update the bundled frontend after the backend. The CI fixture/reset changes
  in #739 do not require a production data reset or search-index rebuild.

## 0.16.2 — 2026-10-13

### Authentication

- The bundled Keycloak's sign-in pages use AKB's login theme (`akb`, source in
  `frontend/keycloak-theme`): AKB's tokens and typeface, light and dark,
  English and Korean. Every page is one card laid out after Astryx's login
  card: the mark and name above it, a centred title, 36px controls, the
  account form with a monochrome primary button, then the identity providers
  under "Or continue with", and language and theme below the card. The frontend image now carries the assembled theme at
  `/usr/share/akb/keycloak-theme/akb`, outside nginx's web root. The
  `standalone-sso` overlay and the Helm `sso` template give the Keycloak
  StatefulSet a `login-theme` init container, using the frontend Deployment's
  image reference, that copies the theme into an `emptyDir` mounted read-only
  at `/opt/keycloak/themes/akb`; Keycloak's own image is unchanged. A new
  receipt profile, `bundled-keycloak-v6`, makes the realm use it: `loginTheme`
  `akb`, internationalization on with `en` and `ko` (default `en`), and the
  administration client attribute `akb.login.native-only=true`, with which the
  theme draws that client's sign-in page without identity-provider buttons.
  New installs record v6. Existing installs keep their receipt and converge
  read-only (`login_presentation=pending_upgrade`); the one-time upgrade client
  moves v1–v5 to v6 and sends only those settings, so the realm's other
  settings and the client's secret, redirects and other attributes stay as
  they are. The bootstrap report adds `login_presentation` (`converged`,
  `drift` with a warning, or `pending_upgrade`), which never blocks startup. A
  Keycloak without the theme serves its built-in pages. The v6 receipt is a new
  row, so an older image still reads its v5 receipt. On the theme's "Page has
  expired" page, a sign-in step the browser requested twice resumes once per
  tab by itself, and from the second time the page explains instead.

- The bundled Keycloak (the `standalone-sso` overlay and the Helm `sso`
  template) no longer serves Keycloak's own client-registration endpoint
  (`KC_SPI_CLIENT_REGISTRATION_DEFAULT_ENABLED=false`). That endpoint accepts
  a whole client representation, including an authentication-flow override,
  so a client registering itself could run a flow without the brokered-account
  guard. Clients that register themselves, such as MCP clients, use the OpenID
  Connect registration endpoint, which is unchanged and cannot set an
  override. The bootstrap report adds `native_client_registration`
  (`disabled`, `enabled`, or `unknown`), read with one anonymous request whose
  body is not JSON so it can register nothing; `enabled` and `unknown` are
  logged as warnings and never block startup.

- The bundled Keycloak realm's sign-in flows refuse a realm password to an
  account that arrived through an identity provider. Such an account could
  set one through Keycloak's `UPDATE_PASSWORD` action (also the account
  console's "set up password") and then sign in with it, without the
  upstream, at the realm's own form (the one AKB's `local` provider opens) or
  at the password grant, and AKB accepted that form's token as theirs. Every
  identity provider now grants the realm role `akb-brokered-account` on each
  brokered sign-in, and the realm binds `akb browser` and `akb direct grant`,
  copies of Keycloak's built-in flows in which a holder of that role is denied
  after the password step. The guard lives in these realm-bound flows; a
  client given its own authentication-flow override does not use them.
  Accounts without an identity-provider link, the product administrator
  included, sign in as before; creating the password is not blocked, using it
  is. New installs record a `bundled-keycloak-v5` receipt. Existing installs
  keep their receipt and converge read-only
  (`brokered_account_guard=pending_upgrade`); the one-time upgrade client
  moves a v1–v4 install to v5, adds the mapper to every existing provider,
  and grants the role to the accounts each provider already links. Moving
  from v4 leaves the event settings as they are. The upgrade stops before
  changing anything if the realm binds a browser or direct-grant flow other
  than Keycloak's built-in one or AKB's copy
  (`keycloak_authentication_flow_binding_unexpected`). The v5 receipt is a new
  row, so an older image still reads its v4 receipt after a rollback. The
  bootstrap report adds `brokered_account_guard`. On v5 the guard is a startup
  gate: a realm whose bound flows no longer deny the role fails with
  `keycloak_brokered_account_guard_readback_failed`, and one with an enabled
  provider that does not grant it fails with
  `keycloak_identity_provider_guard_mapper_missing`. Upgrade modes are now
  named `upgrade-vN-to-v5`, and a callback change on a v5 receipt
  `upgrade-v5-callback`. Configuring or enabling a provider writes the mapper
  when the realm has the role, and enabling fails closed when it cannot;
  disabling is unaffected, and realms without the role are left alone. The
  permanent `akb-sso-manager` gains no authority.

- The bundled Keycloak realm now keeps seven days of user events: login and
  broker outcomes, restarts of an expired login, and credential or broker-link
  changes. New installs record a `bundled-keycloak-v4` receipt with the events
  on. Existing installs stay on v3 and keep converging read-only; supplying the
  one-time upgrade client moves a v2 or v3 install to v4. The v4 receipt is a
  new row, so rolling back to an older image still reads its v3 receipt. The
  permanent `akb-sso-manager` gains no events authority. The bootstrap report
  adds `realm_events` (`converged`, `drift`, or `pending_upgrade`); drift is
  logged and never blocks startup.

- Settings → Security (sign out all sessions, delete account) is always
  available according to `auth_mode`; the `account_self_service_enabled`
  rollout flag is retired. Existing configs that still set the key keep
  loading, and the value is ignored. Account deletion still requires a healthy
  cleanup worker heartbeat and reports `cleanup_unavailable` otherwise.

- `POST /api/v1/auth/register` rejects passwords shorter than 8 characters
  with 422 `invalid_argument`, matching the existing change-password minimum.
  Registration and password change also reject passwords over 72 UTF-8 bytes
  (the bcrypt limit) as client errors instead of failing with 500.

### Search retrieval

- Scoped pgvector posting searches choose term-first, scope-first, or bounded
  point lookups while retaining the same filters and exact sparse scores.
  Explicit Native document scopes use separate indexed path and UUID lookups.
- pgvector dense candidates are sorted by actual distance before rank fusion,
  with iterative HNSW scans enabled for source-type-only filters too.
- `search_retrieval_timeout_secs` bounds pgvector pool acquisition, concurrent
  retrieval, payload loading and cleanup (default 30 seconds). Healthy peer
  results survive a timeout; cancellation drains queries without masking
  authorization or schema failures. This is a retrieval budget, not an HTTP
  request timeout.
- Incomplete search responses keep available hits usable, distinguish an
  incomplete empty response from no matches, and avoid definitive result counts.

### Vault-member app installation status

- Added `GET /api/v1/apps/{app_id}/installations/{vault_id}/active` for Vault
  owners and members with reader, writer, or admin access. It returns only the
  canonical active boolean, uses the authenticated user identity, checks live
  membership, and disables caching.

### Installation execution

- A newly accepted `install` or `fresh` command now persists one sealed,
  single-installation rollout job and its target in the same transaction as the
  command acknowledgement. The existing worker executes the schema plan, an
  app-wide request skips installations that already have a queued target, and
  a command cannot commit accepted without a job. The job records the
  authenticated owner/admin command path.

This compatible patch adds no schema migration. Existing SSO receipts remain
unchanged unless the separate one-time upgrade workflow is run; Keycloak and
frontend image updates are outside this installation rollout.

## 0.16.1 — 2026-09-27

### Fix search fallback, concurrent bootstrap, and PostgreSQL role convergence

- pgvector hybrid search retains a healthy retrieval leg after a transient
  failure in its sibling and reports incomplete results. The UI keeps partial
  hits usable and distinguishes an unavailable search from a healthy empty
  result. Query embedding failure is also reported. The driver never turns
  authorization, schema, vocabulary-epoch, or cancellation failures into
  sibling-leg partial success; existing service-level failure handling is
  unchanged.
- Concurrent schema bootstrap retries only deadlock and lock-timeout failures,
  with a five-second lock wait and at most five attempts. Each attempt rolls
  back atomically, and migrations run once after bootstrap succeeds.
- Catalog authority changes and role reconciliation share a transaction guard.
  Delayed callbacks re-read the catalog instead of restoring revoked access;
  reconciliation removes stale memberships and detects unsupported membership
  options or grantor dependencies. Public-owner checks run inside that guard.
  Full namespace pruning still requires an AKB-exclusive PostgreSQL role
  namespace; this release does not add multi-AKB shared-cluster isolation.
- Repeated migration imports no longer accumulate duplicate backend paths.
  Migration functions and SQL are unchanged. An already-running interpreter
  with duplicate paths needs a restart to benefit from the fix.
- The measurement-only Native capacity adapter cancels and joins delayed
  delivery after read failure, timeout, or parent cancellation, preserving its
  original failure and false-green checks.

This is a compatible patch release: no API, migration body, or data epoch
changes. The independently versioned `akb-mcp` proxy is unchanged.

## 0.16.0 — 2026-09-27

### The `vchord` shape refuses a term id of 2^30 or more instead of corrupting another term

A term id reaches the BM25 index in a `bm25vector`, and AKB refused only the ids
its text input cannot parse: negative ones and those past 4,294,967,295
(akb#665). The index's own limit is lower. `vchord_bm25` 0.3.0 addresses its
per-term arrays with 32-bit byte offsets at 4 bytes per id, and its release
build does not check the multiplication. An id of 1,073,741,824 (2^30) or more
therefore lands on the id 2^30 below it, and nothing reports an error:

- **Built over existing rows** (`CREATE INDEX`, `REINDEX`, every `pg_restore`):
  a search for the high id reads the lower id's entries, and the document that
  holds the high id cannot be found through it.
- **Inserted, then sealed**: the high id's posting joins the lower id's list and
  its document the lower id's count. Searches for the lower term rank a document
  that does not hold it, and both terms' IDF is wrong.

Measured on a patched 0.3.0 build. Term ids come from `bm25_term_id_seq`. No
installation is known to be past 2^30; one long-lived installation is at about
68% of it.

What changes:

- **The `vchord` shape writes term ids up to 1,073,741,823 (2^30 - 1).** A
  document holding a larger one is refused before anything reaches the index.
  The term is not dropped, because that would index the document under part of
  what it says.
- **A query term at or above 2^30 is dropped**, as one past u32 already was. No
  document can hold it.
- The other sparse shapes and drivers are unchanged.

**If it fires**: the indexing worker abandons the chunk on the first failure
(`TermIdOutOfRange`, a `ValueError` subclass, is deterministic — no retry can
index it while the vocabulary numbers ids this way). `/health` counts it under
`vector_store.backfill.upsert`. The chunk's `vector_last_error` names the id,
the range and the remedy, and `scripts/backfill_bm25_vector.py` stops with the
same message:

```
term id <id> is outside the range the vchord BM25 index holds (0 to 1,073,741,823): …
```

Once `bm25_term_id_seq` passes 2^30, every document holding a new term is
refused, and the vocabulary's ids have to be renumbered densely before such a
document can be indexed. This change does not renumber them.
`/health`'s `bm25.term_id_headroom` shows how close an installation is
(`last_drawn`, the 2^30 `vchord_limit`, the `used` share, and a `warning`
from 90% naming `scripts/compact_bm25_term_ids.py`); `SELECT last_value FROM
bm25_term_id_seq` shows the same number directly.

### The BM25 index's VACUUM no longer stalls search, and its counts survive a crash (akb#687)

`vchord_bm25` 0.3.0 held the index's metapage through both steps of VACUUM, and a
search reads the metapage for its whole scan.

- **The bulk delete** held it for a pass over every document id the index has
  assigned. A search that started meanwhile waited for the whole pass: 3 s for
  a million documents. The pass logged each delete mark on its own and the
  counts once, at the end. A backend killed mid-pass therefore left the counts
  too high until a rebuild; in one reproduction `doc_cnt` stayed at 419,689
  against 200,000 true.
- **The cleanup** recounted every term id below the largest one indexed, not
  just the terms that exist, with one page write and WAL record per id, and it
  could not be cancelled. With term ids reaching 728,984,818, one VACUUM
  stalled search for 44 minutes, wrote 35.4 GiB of WAL and allocated 2.72 GiB.

What changes:

- **Three more patches in `deploy/postgres/vchord_bm25/`.**
  - `0003` marks one delete bitmap page at a time. Each page's marks and the
    counts they take off go into one WAL record, so a crash keeps both or
    neither, and a VACUUM that runs again takes no document off twice.
  - `0004` recounts one term statistic page at a time. It holds no buffer lock
    from one page to the next, writes only pages whose counts changed, and stops
    at the next page when cancelled. While it runs, inserts skip sealing the
    growing segment. A recount that a cancel or a crash cuts short stays owed,
    and the next VACUUM that cleans up the index finishes it whatever it
    removes; upstream recounted only
    when that VACUUM removed documents itself, so the statistics could stay too
    high: 42,001 of them in one reproduction.
  - `0005` keeps the IDF positive while a term's statistic still counts deleted
    documents. It went negative, and a search for that term alone found
    nothing.
  - Measured on the same shapes: a search during the bulk delete took 0.001 s
    instead of 2.86 s. The cleanup at 728,984,818 term ids took 2.7 s, with no
    search waiting more than 0.002 s, 0.3 MiB of WAL and 3.4 MiB of memory.
- **`test_vchord_vacuum_postgres.py`, in the VChord lane**, cancels a bulk
  delete, searches through one, runs a cleanup over 20,000,001 term ids, and
  interrupts two VACUUMs before a third with nothing to remove. The image
  without 0003 and 0004 fails the first three; without the owed recount or
  without 0005, the fourth fails.
- **The docs describe the fixes** where they listed VACUUM as a known limit, and
  name a limit the extension still has: a term id at or above 2^30 reads
  another term's entries.
- `deploy/k8s/deploy.sh` gives `akb-postgres` a new tag, because its build
  inputs changed.

**Upgrading**: rebuild the PostgreSQL image. The fix itself needs no index
rebuild. Two kinds of damage an older build left keep until `REINDEX INDEX
CONCURRENTLY <vector_store_schema>.idx_vi_chunks_bm25`: counts a crash damaged
under the upstream binary, and block summaries sealed while a term's statistic
ran ahead of the document count, which hide their blocks from bounded searches.

### The BM25 statistics recompute draws term ids for new terms only (akb#687)

The recompute registered the terms it counted with
`INSERT … SELECT term, nextval('bm25_term_id_seq') … ON CONFLICT DO NOTHING`.
That draws an id for every term, including each one the vocabulary already
holds and the conflict then discards, so every pass advanced the sequence by
the whole vocabulary. One long-lived installation reached 728,985,301 ids for
955,060 terms. The `vchord` shape's index sizes its per-term arrays by the
largest id rather than by the number of terms, and its VACUUM cleanup walks
all of them (akb#687). Only terms missing from the vocabulary reach `nextval()`
now; a term an encoder inserts at the same moment still costs one id.

- Ids already drawn are kept; nothing is renumbered. An installation that has
  already drawn them keeps its largest id, and with it the `vchord` cleanup
  cost, until its ids are renumbered or the extension's cleanup no longer walks
  every id (akb#687). This change stops the growth. The same
  drawing used part of the range a term id must fit in the `vchord` index: 729M
  of the 1,073,741,824 ids below 2^30 at that installation.
- Where the recompute runs: the background refresher runs it wherever external
  statistics are consumed, which is every non-pgvector driver (Qdrant
  included), pgvector `arrays` and `posting`, pgvector `vchord` under
  `required` or, under `auto`, while a `posting` table exists, and any pgvector
  database whose shape is not decided yet. `scripts/init_bm25_vocab.py` runs it
  anywhere.

### A command renumbers BM25 term ids densely (akb#687)

The fix above stops ids being drawn and discarded; this renumbers the ones
already drawn. A term id is a label: BM25 scores come from tf, df, the document
count and the average length, never from the id. But the `vchord` shape's index
sizes its per-term arrays by the largest id. On a 2.11M-chunk copy of the
installation with 955,060 terms over ids up to 728,985,301, the index was
12.6 GB and built in 223 s; with dense ids, 6.7 GB and 88 s. Its VACUUM walks
the empty range too, and ids of 2^30 and more alias other terms in it.

`scripts/compact_bm25_term_ids.py` gives every term the rank of its id,
`0 .. terms - 1`. The mapping keeps the ids' order, so each vector keeps its
order and only its labels change.

What changes:

- **The command.**
  - With no flag it is a dry run. It shows the vocabulary, its id range, the
    indexes a rewrite rebuilds and their sizes, the baseline queries, and
    anything that forbids the rewrite.
  - `--apply` rewrites `bm25_vocab`, `bm25_term_id_seq` and the active shape's
    ids in one transaction: under `vchord`, `sparse_bm25` and its index;
    under `posting`, `posting.term_id`. It records the mapping in
    `bm25_term_id_remap`.
  - Before it commits, it checks three things. The ids are exactly
    `0 .. terms - 1`. The rebuilt index counts the same documents and lengths
    and spans no more ids than there are terms. Queries sampled from stored
    documents rank the same documents with the same scores, within 1e-6. Any
    failure rolls everything back and exits 1.
  - `--revert` puts the recorded numbering back.
    It refuses VChord mappings outside `0 .. 2^30-1`, including a formerly
    unindexed high-ID term indexed safely after compaction.
  - If IDs are already dense but the sequence was exhausted or advanced past
    them, `--apply` repairs only the sequence, preserving vectors, indexes,
    the epoch and an existing revert mapping.
- **It refuses (exit 2) where it cannot rewrite every copy.**
  - Qdrant and SeahorseDB keep their vectors outside PostgreSQL. Renumbering
    there means indexing every chunk again.
  - A vector index in a separate database (`vector_store_dsn`).
  - The `arrays` shape.
  - Term ids left in the inactive shape, such as a `posting` table kept under
    `vchord`.
  - An index whose statistics still count rows VACUUM has not removed. The
    baseline would not match a rebuild for reasons unrelated to the ids.
- **The rewrite is a table rewrite** (`ALTER TABLE … ALTER COLUMN … TYPE …
  USING`). It rebuilds every index on the vector table, a dense HNSW index
  included.
  - Updating the rows and building the BM25 index in one transaction does not
    work. The build also indexes the row versions that transaction deleted:
    measured, twice the documents, and `term_id_cnt` still at the old largest
    id.
  - On 20,000 chunks with 1024-dimension vectors, the rewrite took 16.5 s, of
    which the HNSW rebuild was 14.0 s. The update route took 51 s and left
    that broken index.
  - The vector table and `bm25_vocab` stay locked until the commit. Dense
    searches wait; sparse searches report `bm25_renumbering` while its fence
    is held. `--max-parallel-maintenance-workers 0` selects a serial rebuild
    in this session when `/dev/shm` cannot hold a parallel HNSW graph.
- **The vocabulary epoch (migration 113).** Encoding a chunk and storing it are
  separate transactions, so ids read before a renumbering could be stored after
  it, naming other terms. `bm25_vocab_epoch` counts renumberings.
  - The encoder reports the epoch its ids were read at.
  - The indexing worker and the `sparse_bm25` backfill store ids only under a
    shared advisory lock, and only if the epoch has not moved. A chunk encoded
    before a renumbering goes to the retry path and is encoded again.
  - While a renumbering runs, indexing hands its batch back without spending
    retries.
  - Query encodings carry their epoch through sparse execution too. The
    search transaction checks it under the shared fence, and the search
    service re-encodes a query if the epoch moved. A search encoded before
    the commit cannot silently retrieve another term's documents afterwards.
  - `scripts/migrate_pgvector_to_seahorsedb.py` stops if the vocabulary is
    renumbered under it, including between a run and its resume.
- **The invariant changes.** Migration 005 said term ids are never reassigned.
  Now they are dense, and only this command reassigns them.

**Upgrading**: every backend process must run this version before
`--apply`. An older process stores ids without checking the epoch. Then pause
ingestion, VACUUM the vector table, run the dry run and `--apply`; see
`docs/vector-store-bm25-statistics.md`. Size `--maintenance-work-mem` for the
dense index rebuild.

### The BM25 index extension is compiled with fixes for index builds and VACUUM (akb#679, akb#684)

`vchord_bm25` 0.3.0 has two defects on AKB's default sparse shape. No release
after 0.3.0 fixes them.

- **Index builds (akb#679).** An index built over existing rows (`CREATE INDEX`,
  `CREATE INDEX CONCURRENTLY`, `REINDEX`, and so every `pg_restore` and the
  backfill runbook's `--index`) flushed a full block before it recorded the
  block's best posting. A bounded search then skipped such blocks, and a page,
  full or short, could miss better matches. On a 2.1M-chunk index, 7 of 159
  sampled terms had a worse top-90.
- **Length statistics (akb#684).** VACUUM subtracted a deleted document's
  one-byte length code instead of its length from the sum the average document
  length comes from. The average grew with every update and delete until the
  index was rebuilt, and length normalisation skewed with it. Now the build,
  the insert and VACUUM all count the length the index stores for a document,
  so VACUUM takes back exactly what was added. The average is the mean of the
  lengths BM25 scores with, a little below the mean of exact lengths.

What changes:

- **`deploy/postgres/Dockerfile` compiles the extension** from the 0.3.0 source
  with both fixes, in `deploy/postgres/vchord_bm25/`, instead of copying the
  upstream binary.
  - What decides the extension is pinned:
    - the source tarball, by sha256;
    - Rust 1.91.1, by digest (the compiler of the upstream binary);
    - the crates, by a committed `Cargo.lock`;
    - the PostgreSQL headers, at exactly the base's server version.
  - The Debian toolchain follows bookworm's point releases.
  - The first build compiles the extension. That takes under a minute on a
    many-core host and several minutes on a laptop.
- **CI tests that image.** Its VChord test lane used to run the upstream image,
  which is an extension build no installation should have.
- **`deploy/k8s/deploy.sh` tags `akb-postgres` by all of its build inputs.** A
  changed patch or lockfile therefore produces a new tag.
- **The akb#679 defect's traces are gone.** The test that pinned it (`bounded == 44`) is
  now its regression test, beside `test_vchord_index_build_postgres.py`. The
  docs that described it as a limit now describe the fixes.

**Upgrading**: an index that the upstream binary built or vacuumed keeps its
summaries and its length sum until it is rebuilt. After moving to the new
image, run `REINDEX INDEX CONCURRENTLY <vector_store_schema>.idx_vi_chunks_bm25`.
A new database's index needs nothing.

### The install paths build PostgreSQL with the BM25 index extension

The default sparse shape needs `vchord_bm25` in the server. AKB publishes no
PostgreSQL image, so the install paths now build `deploy/postgres/Dockerfile`
where they run it: the same pinned pgvector image, plus the extension compiled
with the fixes above.

- **Compose** builds it as the `postgres` service, and so does the CI runtime
  e2e. The Native quickstart builds `postgres` along with the frontend before
  its `up --no-build`.
- **`deploy/k8s/deploy.sh`** builds and pushes `akb-postgres` next to the
  backend and frontend, and puts it in the rendered manifests.
  - The tag comes from the image's build inputs, so an AKB upgrade that leaves
    them unchanged does not restart PostgreSQL.
  - With `SKIP_BUILD=true`, `POSTGRES_IMAGE` names it.
- **Helm** and the **Native Kubernetes overlay** get it through their install
  commands: `postgres.image`, and an `images` entry.
- **The chart and the Kubernetes base manifest keep the stock pgvector image as
  their default.** Upgrading a release that never set it cannot point a running
  database at an image nobody has built.
- **The all-in-one image does not include it.** That image is the one AKB
  publishes (`dnseahorse/akb`), and publishing an image with the extension in it
  is distribution of that extension (AGPLv3 or ELv2), which this change does
  not decide. A new all-in-one database gets `posting`.

Existing installations keep the sparse shape they serve. Moving one to this
image restarts PostgreSQL once, on the same PostgreSQL and pgvector versions.

**Upgrading a Compose installation**: after updating the checkout, build
`postgres` (and `frontend`, for the complete stack) before `up --no-build`,
which never builds. Without that step, Compose stops the API (`backend`) and
then fails with `No such image: <project>-postgres:latest`, which leaves the API
down. `docker compose up -d --build` rebuilds every built service by itself.

### New databases use the `vchord` sparse shape where the server provides it

`vector_store_sparse_shape` and `bm25_external_stats_mode` now default to
`auto`. The `vchord` shape answers the searches that took `posting` longest: on
a 2.1M-chunk corpus, the same 160 search pairs measured sparse-leg p50/p90/max
of 0.13/1.31/8.88 s under `posting` and 0.09/0.76/2.50 s under `vchord`, with
the top result the same in 154 of 156. It also has no corpus-wide statistics
recompute to run.

- **Decided once per database, at startup, before the vector store is built**,
  by API and worker processes alike. The first successful schema setup records
  the shape in `<vector_store_schema>.install_state`. In order:
  1. the recorded shape;
  2. a `posting` table → `posting`;
  3. the BM25 index → `vchord`, the `arrays` columns → `arrays`;
  4. a new database → `vchord` where the server provides `vchord_bm25` to AKB's
     role, `posting` otherwise.

  A populated `chunks` table with none of those signatures, or an installed
  extension that AKB's role cannot use, stops startup with a message that names
  the fix. Guessing there would serve empty search while readiness stayed green.
- **Existing installations keep their shape.** A database that has served
  `posting` stays on it on any image. Moving it is still
  `scripts/backfill_bm25_vector.py` and then an explicit
  `vector_store_sparse_shape: vchord`; after that, `auto` follows the recorded
  shape. A configuration that names a shape behaves as before, and is recorded
  too.
- **The shipped configurations now say `auto`** (compose example, Helm, the
  Kubernetes manifests, all-in-one). On the stock `pgvector/pgvector` image,
  which does not provide the extension, a new database gets `posting`; the
  entry above lists the install paths that now build one that does.
- **The extension needs a superuser to create.** Where AKB's role is not one, a
  superuser runs `CREATE EXTENSION vchord_bm25` and
  `GRANT USAGE ON SCHEMA bm25_catalog TO <role>` before AKB first starts on the
  database; without the GRANT, a plain role cannot set the shape up.
- **External statistics under `auto`**: a `vchord` database with no `posting`
  table has nothing that reads them, so neither the startup nor the periodic
  recompute runs. Where a `posting` table exists they are kept, and the table is
  written, exactly as under `required`.
- `/health` reports `vector_store.sparse_shape`: `configured`, `effective`,
  `decided_by`, `posting_table_present` and a one-line note.

Upgrade note: under `auto`, startup reads the vector database before building
the store. With a separate `vector_store_dsn` that cannot be reached, startup
now fails instead of starting with sparse search unavailable. A configuration
that names a shape starts as before and keeps the external statistics.

### The `vchord` sparse shape completes a short page instead of calling it degraded (akb#673)

When the index-led page for a scope came back short, the driver widened its
candidate budget up to 65,535. It then refused exact work whenever the corpus
held more than 10,000 rows, because it measured the whole corpus rather than
the query. At production size that refused every time. Every search whose scope
held fewer matches than the page ended with `degraded: true` and
`sparse_search_budget_exceeded`, after 0.1–8 s of widening probes. Examples
were a rare term, or a term common elsewhere and absent from this scope. On a
2.1M-chunk corpus the flag followed that rule in 96 of 96 measured cases.

A short page is now completed with the exact scan (`bm25_limit = -1`), which is
the only scan that reads every posting of the query terms. Its cost is those
postings, the growing segment, and the executor's check of each candidate; the
corpus size does not enter into it. The short page had already read every
posting it could. Measured on the same corpus, completion took 60 ms to 2.5 s,
including queries of several common terms that are absent from the scope. The
widening probes are gone, and this shape no longer raises
`sparse_search_budget_exceeded`.

### A refused tool call sets `isError` in the MCP result

MCP reports a tool execution error inside the result with `isError: true`.
AKB's refusals travel as the `{"error", "code", ...}` envelope, and the result
never set the flag, so a client that branches on it read every refusal as a
success. Now it does whenever the body is that envelope, whether a handler
returned it or the dispatch built it from an exception. The body itself is
unchanged.

For client authors:

- If you read the envelope, nothing changes.
- If you raise on `isError`, you will now raise where you used to get the
  envelope back. Handle the envelope before you raise. The first-party
  collector and gardener clients already do.

### A database password with a URL delimiter no longer breaks the database URL

`Settings.asyncpg_dsn`, which every connection uses (the main pool, the Native
bootstrap and the BM25 scripts), put the credentials into the URL verbatim. In
a URL, `/`, `@`, `?` and `#` are delimiters, so a password containing one of
them was misread:

- With a `/`, part of the password became the host. The backend then looked up
  a host that does not exist ("Name or service not known") and never started.
- With a `?`, the connection failed with "bad query field".
- A literal `%2F` was decoded into `/`, so the wrong password was sent.

A base64-generated password contains `/` about half the time.

The user, password and database name are now percent-encoded. asyncpg decodes
each part, so PostgreSQL receives exactly the configured values. A password
made only of letters, digits, `-`, `.`, `_` and `~` yields the same URL as
before. `database_url` is now the same URL.

## 0.15.0 — 2026-09-23  *(breaking default — PostgreSQL Native for new installations)*

This is the announced default-change release the Native default was held for.
0.14.3 below was recorded but never tagged; its changes first ship here.

### Breaking: new installations default to PostgreSQL Native

Breaking configuration-default change: Settings and the
recommended Compose/Kubernetes fresh-install paths select PostgreSQL Native.
Before upgrading, run `preserve-revision-config` against the active app/secret
pair and install the reviewed output. It pins previously omitted selectors to
Bare Git without touching the database. Do not copy the fresh template over
existing configuration or attach the Native overlay to a used Git database.

Fresh installations must generate and persist identity with
`prepare-native-config`, then explicitly bootstrap a never-used database.
Keep the initialization image receipt while changing the workload image.
Authority/identity mismatches fail closed. Helm, all-in-one, standalone SSO
and Git-oriented CI remain explicit legacy Bare Git paths. Historical
migration/history/diff/activity compatibility is retained.

Two smaller breaks ride along. `deploy/k8s/deploy.sh` no longer defaults to
`AKB_PROFILE=standalone`: it exits 2 before any cluster access, so an
invocation that relied on the implicit profile must now name it. And
`config/app.yaml.example` is a new-install Native template whose identity
fields are deliberately empty, so copying it is no longer a runnable
configuration — `CONTRIBUTING.md` pins `bare_git` for a development stack, and
`prepare-native-config` generates the identity for a real one.

See [installation and upgrade order](../docs/operations/native-installation.md).

### A refused column name says why, all at once, and where the header goes

Column names stay SQL identifiers — `akb_sql` runs against the physical table
and uses them as written — so a header taken from a document often cannot be
one. What changed is everything around that rule (akb#433):

- A create or alter lists every refused column in one error, each with its
  reason (not ASCII, reserved, uppercase, not starting with a letter, other
  characters, longer than 63 bytes), and says where the header goes: the
  column's `description`. It used to stop at the first column and quote a
  regex, so a document's table taught the rule one call at a time.
- A name longer than 63 bytes is refused. PostgreSQL keeps 63 bytes of an
  identifier and silently drops the rest, which left the registry and the
  physical column naming different things.
- A name PostgreSQL will not take as a column is refused the same way, with
  the reason, instead of failing in DDL as a 500: the 101 keywords
  PostgreSQL 16 reserves for column positions (`user`, `order`, `group`,
  `select`, …; `CREATE TABLE … (user TEXT)` is a syntax error) and the system
  column names (`xmin`, `ctid`, `tableoid`, …; 42701, which the add path did
  not catch). Keywords it does accept (`name`, `type`, `value`, …) stay
  allowed. A live test compares the list with the server's
  `pg_get_keywords()`.
- `akb_create_table` and `akb_alter_table` advertise `description` and state
  the name rule, so an agent can get it right before a refusal.
- `akb_vault_info` returns each column's `description` from the registry. It
  is where an agent reads a schema before writing SQL, and it only listed
  `pg_attribute` names, so a header kept in `description` was searchable but
  invisible to the agent writing the query.

The logical/physical name proposal for the same issue is recorded as denied
(`docs/design/denied/2026-09-17-column-logical-physical-names/`).

### Changed

- Reserved vault-skill system-path policy denials now expose the stable
  `reserved_system_path` error code while retaining the existing HTTP 403
  envelope.

### Personal access token issuance options

Add versioned PAT capability discovery and strict issuance with permission
presets, relative or absolute expiration, and Vault write restrictions. Shared
connection setup exposes advanced options and a pre-submit authority summary;
token metadata includes Vault scope, and replacement preserves restrictions and
the original absolute expiration before separately revoking the old token.

Ordinary document reads retain the user's readable Vault access; Vault scope
limits writes and also confines raw SQL reads. This is not a new general-purpose
Vault read isolation model. Token secrets remain visible only in the current
creation session.

**Compatibility:** PAT credentials can no longer mint tokens through self or
administrator issuance routes. Machine provisioning requires an active service
key explicitly listed in `admin_token_issuer_ids`, an administrator owner,
unrestricted Vault scope and read/write authority. The allowlist defaults empty;
operators must migrate control-plane callers before rollout. Legacy omitted,
null or zero `expires_days` retains unlimited expiration, while negative,
noncanonical and overflowing durations are rejected. Stored tokens are unchanged.
Deploy all mint handlers before exposing v1 capabilities; advanced creation never
silently retries against the legacy endpoint after dropping restrictions.

### The graph and the collections catalog follow the active authority

- A document written by the native arm has no legacy `documents` row — that is
  the design. The graph layer resolved endpoints through that catalog alone, so
  on a `postgres_native` installation every document created after the vault's
  cutover was rejected as a missing `akb_link` endpoint while `akb_get` served
  it, and the `links_to` edges extracted from a body naming it were dropped.
  `_resource_exists` now asks the native ledger through the same selector and
  population the counters use, and keeps asking the catalog too: a cutover
  leaves pre-cutover documents there, and an endpoint that resolved yesterday
  must keep resolving (#637).
- Browse renders a folder from a `collections` row, which only the legacy write
  path maintained. A native document was served at its path and counted in its
  collection's totals while the folder itself was absent from the parent
  listing — and deleting that "collection" reported it missing. Native `put`
  and `move` now register the document's own collection exactly as the legacy
  arm does. Best-effort: the Revision is already committed and is the
  authority, so a row that could not be written is a browse defect, not a lost
  write (#638).
- A native `move` kept the edges pointing at the old URI. The rewrite the
  legacy move has always done is now one helper both arms call, so an agent's
  explicit links survive a move (#638).
- Frontmatter relations and body links become edges on the native arm again.
  They belong to the derived rewrite, beside chunking: the worker already
  re-reads the verified Head under a lock and replaces derived state in one
  transaction. It clears the previous path's implicit rows when the path
  changed, and drops every edge of a deleted document (#638).
- Known gap: `akb_relations` names a native endpoint by its path rather than
  its title. The name is present either way; resolving the human title means
  reading and verifying the Head payload the way search hydration does, and
  that join is not worth copying into the graph module (#638).

### A third sparse shape, `vchord`, stores BM25 terms in an index

- `vector_store_sparse_shape` gains `vchord`, which keeps each chunk's terms in
  a single `bm25vector` column on `chunks` and lets a block-max BM25 index own
  the scoring, instead of the `posting` side table's row per (term, document).
  Nothing selects it: the default stays `posting`, and the branch is
  unreachable until an operator chooses it on a database that has the
  extension (`deploy/postgres/Dockerfile` builds one).
- The weight convention is no longer a property of the driver alone. `pgvector`
  bakes k1/b into document weights for `posting` and `arrays`; for `vchord` the
  index applies them, so the encoder must emit raw term frequencies. Sending
  pre-baked weights there would saturate twice — the 0.7.7 bug, which fails as
  worse ranking and never as an error. `encode_document` now takes the shape
  from the store rather than from global settings, because the two can differ:
  the bench harness builds one store per shape while the setting never moves.
- Filtered searches choose their query shape by selectivity. Letting the index
  lead is 69x faster when the filter keeps 18% of the corpus; materialising the
  candidates first is 21x faster at 0.19%, and they converge below 0.05%.
  `plan_cache_mode` is pinned to a custom plan for the duration: asyncpg always
  prepares, and a generic plan built without the filter's values took the same
  statement from 0.8ms to 1501ms on the eleventh execution.
- The choice stays a latency decision. Materialising scores every row in scope,
  so it stays under the exact-work cap, and a selective scope over the cap is
  now searched index-led instead of refused. Refusing returned no sparse hits
  for every scope between 10,000 rows and 1% of the corpus — reproduced on a
  1.2M-row corpus, an 11,000-row scope came back empty, while the index-led
  shape answered it in 15ms (akb#626).
- While the way back is retained, the vchord shape keeps `posting` current.
  `bm25_external_stats_mode = "required"`, the default, already kept
  posting's statistics fresh for a rollback, but after the flip nothing wrote
  `posting` itself: new chunks never reached it and rewritten chunks kept
  their old weights, so switching back would have served a table that had
  been decaying since the day of the flip. An installation that came from
  `posting` now writes both on every chunk until the operator sets
  `vchord_only_verified`. The posting weights come from the raw frequencies
  already encoded, through the same formula the posting shape uses, so the
  text is not tokenized twice. A fresh vchord install has no table to keep,
  and none is created (akb#615).
- A query term past 2,147,483,647 no longer fails the search. Query vectors
  were bound as `int[]`, the extension's only array cast, and asyncpg refuses
  any id past `int4` before the query is sent, while term ids are minted as
  `bigint` and documents, written as `{id:tf}` text, already held ids up to
  4,294,967,295. Queries now go through the same text input. That u32 limit is
  stated once, in `_bm25vector_literal`: a document holding an id outside it
  is refused with the bound named rather than "Bad parsing at position N",
  and a query term outside it is dropped, since no document can hold it
  (akb#665).
- The first search on a new connection no longer fails. The extension defines
  `bm25_catalog.bm25_limit` when its library loads, and the image
  `deploy/postgres/Dockerfile` builds does not preload it, so reading the
  setting on a session that had not yet called into the extension raised —
  and that reached `hybrid_search` as a store failure, losing both legs. The
  backend now loads the library before reading the setting, once per
  connection. CI missed it because the upstream image preloads the library
  from its CMD; the pgvector job now starts that image with a plain
  `postgres` command, as operators run theirs (akb#615).
- The result is filtered on the sign of the score. `<&>` orders the whole table
  rather than filtering it — a document holding no query term scores exactly
  `-0` — so a plain `ORDER BY ... LIMIT k` tops the page up with irrelevant
  chunks whenever fewer than k match. `posting` never had this because it joins
  on the term.
- A document with no content-bearing terms is stored as an empty vector rather
  than left NULL. The two are not the same statement: `NULL` means nothing has
  encoded the row yet, which is what lets a backfill over an existing corpus
  say exactly how much work is left. It costs nothing at search time — `'{}'`
  scores `-0` and the sign filter above drops it, measured with five matches
  against ten thousand empty rows under `LIMIT 10`.

### `scripts/backfill_bm25_vector.py` fills the column on an existing corpus

- A corpus indexed under `posting` has `sparse_bm25` empty, and those rows are
  excluded from sparse search — so flipping the shape on a populated database
  would hide every existing chunk until something filled it in. The script
  fills it ahead of the flip, while `posting` is still serving, so there is no
  window in which search is worse.
- It needs no progress table and no dual write. `IS NULL` is the queue, so an
  interrupted run resumes by asking again; and because the `posting` write path
  stamps `indexed_at` on every write without touching `sparse_bm25`, a `--since`
  pass finds both what was inserted and what was rewritten while the previous
  pass ran. Convergence is the run that writes zero.
- The index is built `CONCURRENTLY`, outside `_do_ensure`. That method runs its
  DDL in one transaction, and a build over a corpus this size holds a
  `ShareLock` against every INSERT for its duration. `_do_ensure` now builds
  it only for an empty table (a fresh install) and refuses a populated one
  that lacks it. Before, selecting the shape ahead of `--index` built the
  index at startup, in that transaction, over whatever part of the column was
  filled — bypassing `--index`'s own refusal and serving a partial column
  with no sign of it (akb#615).
- Writes are conditioned on the row still holding the content that was encoded,
  so a chunk the indexer rewrites mid-batch keeps what the store gave it rather
  than being stamped with tokens from text it no longer has.
- The index is built last, and the writes are split. Running it against a real
  corpus showed the cost is not where it looked: a 500-row batch spent 4.1
  seconds tokenizing and 21.8 writing, because adding a column value to a table
  at the default fillfactor is a non-HOT update (2.5% were HOT) and every one
  of those inserts into all of the table's indexes — including a 15 GB HNSW
  that does not fit in shared_buffers, at 938 buffer accesses per row. With the
  BM25 index also present a batch took 103 seconds rather than 2.5, so
  `--prepare` now adds only the column and `--index` builds it at the end.
  `--writers` overlaps the disk waits: one writer measured 4-16 rows/s, two
  32.3 and 32.5 across two orderings, four 45-62.
- A deadlock is retried instead of ending the sweep, and each writer encodes
  four chunks at a time rather than sixteen. The concurrency the previous point
  added made this reachable: every encode upserts into `bm25_vocab`, which the
  stats recompute and the indexer also write, and at four writers with sixteen
  encodes each a four-process cycle formed and the sweep died 4% in. Retrying
  is the answer rather than avoiding the collision — Postgres aborts one side
  and the next attempt meets a committed transaction — but the retry is bounded,
  because retrying forever would turn a real problem into a silent stall.

### A sparse shape the code does not handle now fails loudly

- `vector_store_sparse_shape` was branched on as a two-way `if` in four places,
  and the two files that branch disagreed about which way the default went: the
  driver read "arrays, or else posting", the stats sampler read "posting, or
  else arrays". A third member would have been two different shapes at once, in
  the same process, from the same setting — rows in a side table the size
  reporter had been told not to look at.
- Every branch now names every member and ends in `assert_never`, so an
  unhandled shape is a type error at check time and a loud failure at runtime.
- The members are declared once, in `app/services/sparse_shapes.py`. They were
  two literals — one in `app/config.py`, one in the pgvector driver — with the
  same members, different order, and no link. The module is a leaf because
  `pgvector.py` deliberately does not import config and the vector-store
  package's `__init__` imports the factory, which does.
- No behaviour change for either existing shape.

### An optional PostgreSQL image with a BM25 index extension

- `deploy/postgres/Dockerfile` builds AKB's PostgreSQL with
  [`vchord_bm25`](https://github.com/tensorchord/VectorChord-bm25) added. It is
  optional and changes nothing by itself: the sparse retrieval leg still works
  against the `posting` table on the stock image, and the leg selects its
  implementation separately.
- The base is the digest already pinned in `deploy/k8s/postgres.yaml`, and the
  extension is copied from its publisher's image, also pinned by
  multi-architecture index digest. Two tests hold that: one compares the base
  against the deployment manifest rather than a literal, so moving the pin does
  not mean editing a test; the other refuses a bare tag in either stage.
  Without them, enabling the extension could move the PostgreSQL version at the
  same time and the two changes would be indistinguishable afterwards.
- The extension ships no tokenizer. Its vector type is built from an integer
  array of term ids, which is what `bm25_vocab` already mints, so the Korean
  tokenizer is unaffected.
- It installs into its own `bm25_catalog` schema and needs no
  `shared_preload_libraries` entry, so a database that never runs
  `CREATE EXTENSION vchord_bm25` behaves exactly like the base image.
- `vchord_bm25` is AGPLv3 or Elastic License v2 at the recipient's option. It
  runs inside the PostgreSQL server and is reached over the wire protocol, so
  it does not change AKB's licensing; `deploy/postgres/README.md` records what
  distributing a built image would entail.

### The PostgreSQL image is pinned by digest

- Every reference that actually pulls `pgvector/pgvector:pg16` now carries the
  multi-architecture index digest alongside the tag: the two Compose files, the
  Helm values, the Kubernetes StatefulSet, the all-in-one Dockerfile, the CI
  dependency Compose and the CI service container. The tag stays for
  readability; the digest is what gets fetched.
- The tag is mutable and had already moved — from PostgreSQL 16.13 / pgvector
  0.8.2 to 16.15 / 0.8.6 — while every manifest carried on saying `pg16`. With
  `imagePullPolicy: IfNotPresent` a running pod keeps its cached layers, so the
  upgrade would have arrived whenever a pod was rescheduled onto a node without
  them: real, unannounced, and at a moment nobody chose.
- The digest names 16.15 / 0.8.6 rather than freezing the older pair, because
  pgvector 0.8.3 and 0.8.4 fix HNSW index corruption and an unrepaired-graph
  error during vacuuming, both of which apply to any deployment running HNSW
  indexes with autovacuum enabled. 0.8.3 through 0.8.6 are bug fixes with no
  on-disk format change.
- The runtime-topology contract test now asserts that the Compose PostgreSQL
  reference *carries* a digest rather than matching one exact string, so the
  pin cannot be quietly removed and the digest does not have to be edited in
  two places on every bump.
- `deploy/k8s/README.md` gains the procedure for moving a pin, including how to
  resolve the multi-architecture index digest rather than a single-platform
  manifest — pinning the latter would strand nodes of every other architecture.

### An interrupted BM25 recompute resumes instead of starting over

- The corpus scan behind `recompute_stats()` kept its partial document
  frequencies in a session-scoped temporary table and its cursor and running
  totals in Python locals, so any interruption — a rolling deploy, an OOM, a
  dropped connection — discarded every document already tokenized. On a large
  corpus the scan is the expensive part by orders of magnitude and worker
  shutdown is an absolute deadline, which made routine deployments destroy it.
- Migration 111 adds `bm25_recompute_run` (one row: cursor, running totals,
  tokenizer identity, the run's `source_revision`, a resume count) and
  `bm25_recompute_terms` (the partial per-term frequencies). Each batch commits
  its term contributions and its advanced cursor in one transaction, so an
  interruption now costs one batch.
- The final publish is unchanged and still atomic: a partial scan publishes
  nothing. Clearing the run happens inside that same transaction, so
  "published" and "no longer resumable" are one event.
- A run is resumed only while the tokenizer identity still matches; a tokenizer
  change discards the partial counts and starts over. The `source_revision`
  captured when the run first started is carried across resumes, keeping the
  window in which mid-scan writes are revisited.
- `/health` gains `bm25.recompute_in_flight`: documents counted, chunks
  scanned, how many times the run has been resumed, when it started and when it
  last advanced — `null` when no scan is open.

### Search degradation is counted

- `/health` gains a `search` section: how many search responses were observed
  today, how many were degraded, how many of those still carried results, and
  the breakdown by cause.

  Nothing counted this before, and three surfaces looked like they should.
  `/health` reports a section per indexing queue and search is not a queue —
  the word `degraded` does appear there, but as the vector store's
  *reachability* verdict, a different namespace from the search response field.
  `tool_usage_daily` records `(day, tool, outcome, calls, duration)` and a
  degraded search is a successful call, so it lands under `ok` beside every
  healthy one. The only remaining trace was a log line, which lives as long as
  the pod does.

  So for any deployment, three questions had no answer: how often is a response
  degraded, which cause dominates, and does the caller still receive results.
  Those are the questions a consumer's behaviour should be chosen from, and it
  is being chosen without them — one surface renders the results with a
  warning, another withholds them entirely, and which is right depends on
  numbers nobody could look up. `degraded_with_results` is the one that decides
  it, and the one no existing surface could ever have produced.

  Counts, not a verdict, matching the sections around it; and deliberately
  outside the top-level `status` aggregate, because a search degraded by an
  ordinary write race is not queue work left undone.

- Backing it: `search_degradation_daily` and `search_degradation_cause_daily`,
  one row per day and one per (day, cause). In-process counters reset on every
  deploy and deploys are frequent, so a process counter could not compare two
  days; the tables can, and are small enough to keep indefinitely — they are
  written once per flush tick, not once per response.

  The hot path only touches memory: a dict lookup and a few integer adds behind
  the response, wrapped so that none of the four return sites can escape
  counting and so that a request which raised is not counted as a response. The
  database write is a per-day delta on a timer. What that trades away is stated
  rather than hidden: a pod killed without a graceful stop loses up to one flush
  interval, and `pending_flush` in the section is exactly how much is at risk at
  that moment. A graceful stop drains first, so an ordinary rolling deploy loses
  nothing, and a flush that fails hands its counts back to be retried rather
  than dropping them.

  The cause is read out of `degradation_reason` by a parser that lives beside
  the formatter and shares its prefix constant, so the string cannot be
  reshaped in one place and misread in another. A reason naming several
  hydration causes counts under each, so the breakdown sums to at least the
  degraded total — which is why the total is stored rather than derived.

### A complete page is no longer called degraded

- `degraded` now means the response is genuinely incomplete, which is what its
  own documentation has always said it meant. A hydration fault whose dropped
  candidate the refill loop replaced from the prefetch pool leaves the caller
  with every result they asked for, and no longer raises the flag; a fault that
  left the page short of the requested `limit` still does.

  The flag was set from the presence of a fault and never reconciled against
  what came back, so the dominant trigger had become an ordinary write race
  rather than a component failure. `hydration_miss` fires whenever a hit
  survives retrieval and its source row is gone by hydration — which is what an
  ordinary delete or replace looks like from the search side — and the refill
  loop exists precisely to absorb that. Consumers act on the flag: one renders
  a warning, another empties the result list, and the agent-facing description
  says the failure is transient and suggests retrying. On a complete page all
  of that was wrong, and retrying a race that has already resolved returns a
  response that is no longer degraded, which teaches callers the flag means
  nothing.

  The predicate is the conjunction, not the page length alone. The refill loop
  drains the entire spare pool before it will return a short page, so
  `returned == limit` is exactly the state in which every fault drop was
  replaced, and `returned < limit` is exactly the state in which the pool ran
  out with the page unfilled — where the page would have been longer without
  the fault. A short page with no fault behind it stays unflagged: a corpus
  with fewer matches than `limit`, or a page shortened by the archive filter,
  has nothing wrong with it.

- The fault does not disappear with the flag. A complete page reports it as
  `recovered`: internal cause name → how many candidates that fault removed
  before the refill replaced them, `{}` when the page needed no repair, and
  always present. A chunk that pointed at a row that is gone is a
  corpus-integrity signal worth keeping even when nothing was lost to the
  caller, and a count is the right shape for it because nothing about the
  response is wrong.

  A drop is now reported in exactly one of three places, by what it did.
  `excluded` — the request removed it, and retrying changes nothing.
  `recovered` — a fault removed it and the page recovered. `degraded` /
  `degradation_reason` — the response is genuinely short or empty. `recovered`
  is populated only on a complete page, so it never names a fault that
  `degradation_reason` is already naming.

  Its keys are the internal cause names rather than a translated vocabulary,
  unlike `excluded`. These five causes already reach the caller under exactly
  these names inside `degradation_reason`; a second public word for them would
  make one fault answer to two names depending on whether the page happened to
  fill, which is the drift this series exists to remove. Both fields are built
  from one classification table, so a cause cannot appear in both.

### Archive scope is a filter, not a failure

- A search that excludes an archived document — exactly as the default
  `unarchived` scope is supposed to — no longer reports the retrieval service
  as unavailable. The page can be complete when this happened: the refill loop
  pulls a replacement from the prefetch pool, so the caller received every
  result they asked for and was told the search had failed. Raising `limit` on
  one unchanged query was enough to flip it, because the flag depended only on
  whether an archived document happened to land in the pool.

  The hydration drop counter is unchanged and still names every cause,
  including this one, in the operational log. Only the conclusion drawn from it
  changed: the five causes that mean something is wrong or stale still set the
  flag, and a leg that raised still outranks them, but a filter honouring the
  request does not. This is where general-purpose engines draw the same line —
  Elasticsearch reserves `_shards.failed` and `timed_out` for components that
  failed and searches cut short, Solr does the same with `partialResults`, and
  in neither does a filter produce a degradation signal.

  A short page remains visible as the gap between `total_matches` and
  `returned`, and the next entry gives it a cause.

### A short page now says why it is short

- Search responses carry `excluded`: how many candidates a filter removed on
  the way to this page, keyed by cause — `{"archived": 1}`. It is `{}` when
  nothing was excluded, and always present, so a caller checks it for
  emptiness rather than for presence.

  Until now a caller who asked for `limit` results and received fewer had
  nothing in the response that explained the difference. `total_matches` could
  not: it is the size of the prefetch pool measured before hydration, and its
  own documentation says so in as many words. `truncated` answers a different
  question again — whether that pool hit its ceiling. The information existed,
  counted and logged at the point of the drop, and simply never reached the
  response; wiring it into the failure flag instead is what produced the
  defect fixed above.

  The two reasons a page comes back short are now one field each. `degraded`
  means a component failed or a hit was lost to a stale row; `excluded` means
  the request itself took documents out, which is not a fault and is not worth
  retrying. No cause appears in both. This follows the shape general-purpose
  engines use — Elasticsearch reports skipped and failed shards as structured
  counts under `_shards` rather than as a boolean, and reports how many
  documents matched separately — and the count, not another flag, is what a
  caller can act on.

  Its keys are public vocabulary translated from the internal counter names,
  so renaming a diagnostic string is not a breaking API change. It counts
  candidates considered for the page that was returned, including the refills
  that replaced a filtered hit, and deliberately carries no name from the
  `total_*` family, which describes the pool.

### BM25 statistics

- A recompute that cannot take the advisory lock retries briefly instead of
  waiting a full refresh interval. A rolling restart leaves the replaced pod
  holding the lock until it drains, so the replacement's first tick could find
  it held by a process already leaving and then sleep six hours — three
  restarts in a day left one deployment's statistics fifteen hours stale while
  the corpus moved on. The retry is bounded and short: a lock still held after
  it belongs to a recompute that is really running elsewhere, and skipping that
  one is correct, because it publishes the statistics the tick wanted.

### Indexing

- Encoding a chunk no longer locks the vocabulary rows of terms that already
  exist. Term ids were resolved with `INSERT ... ON CONFLICT DO UPDATE` whose
  update was a no-op, and a no-op update still locks each existing row until
  its transaction ends, writes a new row version, and draws a sequence value
  for every term. Every concurrent indexer and backfill writer shares the common
  terms, so they queued on the same rows: on a 2.1M-chunk backfill, waiting on
  each other's vocabulary rows was 42% of the writers' sampled wait, and a
  long-lived vocabulary had taken 161M updates for 953k rows. Known terms are
  now read without a lock, only unseen terms are inserted (`DO NOTHING`), and a
  term another writer committed first is read back. Term ids do not change; the
  sequence now advances only for new terms.
- A NUL byte in a body no longer costs the document its place in ranked search.
  Bodies live in the payload store, which accepts the byte; PostgreSQL `text`
  does not, so indexing raised `CharacterNotInRepertoireError` on every attempt
  until the retry ceiling abandoned the intent, leaving the document readable
  and greppable but absent from ranked search. The byte is now removed where
  every request model already normalizes user text, and again where chunks are
  built — the second boundary is what lets bodies stored before this be indexed
  without anyone finding and rewriting them. Nothing else about the text
  changes, and a write is never refused for carrying one.

### MCP transport

- The legacy MCP transport is stateless. Its session lived in a per-process
  dict in the SDK, so a client that initialized against one replica got
  `Session not found` from the next — roughly half its calls on a two-replica
  deployment. Nothing could make that dict shared: it holds live streams, not
  data. The state is gone instead, which costs nothing here (this server
  advertises `tools` with `listChanged: false`, answers with `json_response`,
  never opens the standalone GET stream and never sends a server-to-client
  request — the entire set stateless mode gives up). The modern era already
  worked this way.
- `initialize` no longer returns `Mcp-Session-Id`, and a legacy request no
  longer needs one. Clients should send `MCP-Protocol-Version` on each request,
  as the spec already asks: with no session to remember the handshake, that
  header is what tells the server — and its audit trail — which revision an
  exchange belongs to. The bundled proxy now sends it. `DELETE` keeps its
  `{"terminated": true}` contract and reports success with no session to
  release, rather than a 404 for one the client was never given.

### Native public links

- Native Document publications bind to vault-scoped Resource identity and read
  the verified current revision. Moves preserve the selected document; soft
  deletion revokes its links atomically. Existing verified cutover mappings
  transfer old links without publishing a new occupant of a reused path.
- Native section publications return no body or image grants when their section
  disappears. Public status, unpublish, and oEmbed follow the same identity.
  Migration 106 adds Native publication bindings and lifecycle enforcement.

### Section-scoped publications

- A section filter that no longer matches resolves to an empty body and an empty
  image manifest on **every** revision backend, not only the
  PostgreSQL-authoritative one. The two resolution paths previously disagreed,
  so the same link disclosed a different amount depending on which backend
  served it; they now share one rule. The viewer notice says the section is gone
  rather than announcing a fallback that no longer happens.
- A section-scoped publication derives its `summary` from the published section
  instead of carrying the document's stored one. A stored summary describes the
  whole document — written by the author, derived from its opening at create
  time, or filled in by the LLM metadata worker on an imported document — and a
  link cut for one section was never granted the rest of it. Publications
  without a section filter are unchanged.

### Native Document drill-down

- Native drill-down and section outlines read the verified current Document
  Head instead of the legacy document/chunk tables. Preserve pre-heading prose,
  user-authored metadata-shaped text, empty headings, and repeated content in
  bounded, non-overlapping sections.

### Native grep consistency

- Native grep supports explicit `include_text_files` reads across REST, MCP,
  SDK and Search UI. The previous measurement option remains an alias; explicit
  conflicting values fail validation. Resource aggregates accompany Document
  counts, and File synchronization gaps return a readiness error instead of a
  misleading empty or stale result.
- MCP accepts multiple Vaults and the same metadata/lifecycle filters as REST.
  REST/MCP output limits are aligned at 50. Document replacement rechecks write
  access per mutation and retains partial receipts on CAS conflicts.

- Native grep now uses the same Unicode case-insensitive matching rules for
  literal reads and replacements. Full casefold expansions such as `ß`/`ss`
  no longer match. Regex replacements operate on the same body lines as reads,
  so anchors and whitespace cannot rewrite unpreviewed cross-line matches.
- Case-insensitive literal scans and replacements use the existing bounded
  process worker, including its execution deadline and result-size limits.
- Native Document and File results retain body-relative line numbers and
  resource type, searched revision, and content hash through REST/MCP responses.
  Legacy execution and the prohibition on File grep replacement are unchanged.

### Safe account lifecycle

Add identity-bound account lifecycle preview, paginated deletion blockers,
local session revocation, and password-confirmed self-deletion endpoints.
Deletion blocks owned vaults (including archived vaults), protected recovery
accounts, and the last eligible local administrator. Account deletion is atomic;
shared publications survive and PostgreSQL role cleanup retries from an
independent durable outbox. Local JWT revocation uses a monotonic generation.
Migration 101 also fences legacy cutoff-only revocation with a database trigger,
so old processes cannot leave new-generation sessions valid after revocation.
Deletion password confirmation uses the same NFC normalization as login.

**Compatibility:** `DELETE /my/account` now returns 410; clients must use the
new preview and `POST /my/account/deletion` contract. Administrator deletion
rejects alternate UUID spellings of the acting account. Self-service mutations
are disabled by default: enable `account_self_service_enabled` only after all
JWT issuers and verifiers are upgraded and the cleanup worker heartbeat is
healthy. Install the migration before serving new JWTs; old issuers must be
drained because their claimless tokens are rejected after a generation bump.

SSO users can end all ordinary AKB browser sessions while keeping IdP sessions and
PATs. Migration 103 fences in-flight login callbacks. SSO accounts have a managed-
account notice instead of self-deletion. Optional `sso_account_sync_enabled` polling
suspends AKB accounts when the configured Keycloak broker disables/deletes them,
revoking PATs/browser handles while preserving Vaults and identity bindings. Polling
is eventual and suspend-only; failures do not mutate accounts. Failed pages advance
the scan and trigger individual retries, preventing one failed subject from blocking
other accounts. Health errors clear only after a fully successful sweep. See the
[implementation and rollout design](../docs/design/accepted/2026-09-15-account-self-service-lifecycle/README.md).

### Every document counter follows the active authority (akb#525)

`GET /vaults/{vault}/info` learned to read the native ledger on
`postgres_native`, but it was not the only counter answering from a table the
native write path never touches, and the other two do not read `documents` at
all — a grep for the query in the issue does not find them.

`akb_browse` reports each collection's `doc_count` and `last_updated` from the
denormalised `collections` columns, which only `DocumentRepository.increment_count`
/ `decrement_count` bump — legacy-write-path-only. On a native installation the
browse payload therefore carried a frozen count directly above the documents
contradicting it. Measured on one installation: 25 of 10,344 collections already
disagreed with the live ledger — 16 reporting documents they no longer hold, one
reporting zero while holding documents.

The operator corpus inventory (`app/stats`) counted `documents` across the whole
installation, so it reported the pre-cutover total permanently. Same
installation: 136,183 catalog rows against 136,188 live native documents, the
gap widening with every write.

Both now read the authority that holds the documents, alongside the vault-info
counters, through one `document_counters` module rather than three copies of the
same branch. The legacy arm is unchanged on all three, and pays no query at all
— the authority is resolved before the pool is touched. Browsing into a subtree
scopes the recount to that subtree, since only its collections are rendered
(unscoped on the 50,850-document vault: 118 ms).

Vault last activity also stops sorting `native_revisions.occurred_at`, which made
the planner scan the entire append-only revision ledger — every vault's history,
not the one being asked about. It orders the vault's own resources instead and
reads the actor off the head revision, which `set_head` keeps in step by writing
`updated_at` and `head_revision_id` in one statement (verified: 136,188 of
136,188 live document resources had a head whose `occurred_at` equalled
`updated_at` and was that resource's newest revision). For a 50,850-document
vault: 93.7 ms to 60.9 ms, and no longer growing with unrelated vaults' history.

Counting is unchanged in meaning on both arms: archived documents still count
(native `lifecycle` records deletion, not archival), and a collection's count is
still its direct children.

### Default archive scope no longer disqualifies the vault path (akb#530)

`archive_scope` defaults to `unarchived`, and the vault-path gate demanded
`scope == "all"` — so the fast path had no reachable caller. Every ordinary
search fell back to enumerating candidate source ids, which refuses with the
bounded-corpus error on any scope above the candidate ceiling. Measured on one
installation: `?q=…` returned 422 while the identical request with
`&archive_scope=all` returned 200, with archived documents 154 of 136,183
(0.11%).

The archived predicate moves from candidate enumeration to hydration, where
the authoritative status is already parsed: verified Head frontmatter on the
native arm, `documents.status` on the legacy one. `unarchived` and `all` now
take the vault path; `archived` deliberately keeps the id path, because it
selects FOR the rare tail and a vault-path top-K would filter down to nothing.

A hit excluded by scope no longer costs a result slot: the page is refilled
from the rest of the deduped prefetch pool, and the drop is counted as
`archive_scope_excluded`, so a genuinely short page (an exhausted pool) has a
named cause in the operational log. Applying the
predicate at hydration also closes the window where a document is archived
between candidate selection and hydration.

Note for the native arm: the retained legacy `documents` rows are a frozen
cutover projection and are NOT the archived authority. Measured on the same
installation, 3 of the 154 rows marked archived there carry `status: draft` in
their native frontmatter, so filtering on that column would wrongly hide live
documents.

### Vault info document counters follow the active authority (akb#525)

On `postgres_native` the native document path never writes the legacy
`documents` catalog, so `document_count` froze at its pre-cutover number
(and read 0/NULL on fresh vaults) while `last_activity`/`last_active_user`
went stale. `get_vault_info` now branches on the configured document
authority: native backends count live `native_resources` document surfaces
and take last activity from the newest touching `native_revisions` row
(`occurred_at`/`actor`, aliased to the legacy field names); `bare_git`
keeps the exact legacy queries. Tables/files/collections/edges are
authority-independent and unchanged.

### Vault-filter readiness visible to the serving tier (akb#526)

`vault_backfill.is_ready()` was a process-local latch flipped only by the
backfill runner, which lives in the worker tier — on a split api/worker
deployment the serving process never ran it, so its copy stayed False for
life and every native-arm query fell back to id enumeration (and the
bounded-corpus refusal on large scopes), even with zero NULL `vault_id`
rows. Search now calls `is_ready_async()`: the local latch on hit, else the
store's own NULL count — state both tiers can see — with a 30s cache on
negative outcomes so the hot path stays cheap. A True outcome latches
locally and is never re-checked; a counter failure stays gated (fail
closed). When the vault path is wanted but readiness is not established,
search logs one line (`vault path disabled: readiness not established`)
instead of surfacing only as an unrelated search refusal downstream.

### Write cap + source_uris hardening (bounded-corpus fix, part 3)

The reference placement (`m1-reference-payload-v1`) enforces the same 10MiB
write cap the pg-bodystore placement already had (`max_text_bytes`). Without
it, an unbounded body could enter the corpus and every read path had to assume
the unbounded case; with it, hydration memory is statically bounded by
`limit × 10MiB` and larger content has a directed home (File storage +
projection, with the 413 pointing there).

`source_uris` scope resolution collapses from one SQL OR-clause per URI to a
single `= ANY(...)` predicate per dimension (vaults, paths-or-ids): request
SQL text stays constant-size no matter how many URIs arrive. The caller-side
cap moves from the `NATIVE_SEARCH_MAX_SOURCE_URIS` module constant to the
`search_max_source_uris` setting (default 200, provisional — documented with
its derivation path: per-driver IN-list measurement). Over-cap rejections now
name the recovery (split the request or use a vault scope) instead of a bare
refusal. The old constant stays as an untouched legacy alias.

### Native candidate filtering reads frontmatter slices, paginated (bounded-corpus fix, part 2)

`_native_document_candidates` no longer selects full `canonical_bytes` rows to
decide `type`/`tags`/`status` filters. It fetches an 8KiB leading-body slice
per row (`substring(canonical_bytes ...)`, the same shape the native grep path
already uses) and parses only the frontmatter envelope — per-resource memory
is slice-sized regardless of body size. Rows are keyset-paginated by
`resource_id` (2,000/page, ids only accumulate), so peak memory is page-sized
rather than scope-sized.

A resource whose envelope opens but never closes inside the slice is excluded
from candidates AND counted (`unparseable_envelope`, logged as a warning) —
never filtered on defaults. The aggregate `COUNT(*)` / `SUM(byte_size)` guard
still runs first on manifest numbers (no body bytes touched), and hydration
still re-verifies the winners, so the per-row verify step is gone from this
path without losing integrity.

### Native search takes the vault path (bounded-corpus fix, part 1)

`hybrid_search` accepts an orthogonal `source_types` pre-filter on all five
vector drivers (pgvector, qdrant, seahorse×3): it ANDs with whichever ACL
filter (`vault_ids` / `source_ids`) is present and excludes stale points from
the non-active Document arm driver-side, before the top-K cut. The native arm
is therefore eligible for the vault-granularity path (`vault_path_eligible`),
so vault-scoped native search no longer enumerates candidate ids through the
10,000-resource / 128MiB bounded-corpus gate — the gate stays in place for the
id-enumeration path only. `_hydrate_hits` keeps its arm-mismatch skip as
defense in depth.

Hydration drops are now counted by cause (`stale_arm`,
`unknown_source_type`, `stale_native_file_path`, `hydration_miss`,
`unuriable_source_type`) and surfaced as a `hydration_dropped:...`
degradation reason, so `total_matches > 0, returned == 0` can never again
read as a silent zero-match.

### Added a personal notification inbox and document watches

Human browser sessions can view effective Vault-access changes and explicitly
watch documents for updates, moves, archive/restore transitions, and deletion.
The web inbox supports server-side category and unread filters, pagination,
version-aware read acknowledgement, and snapshot-based mark-all-read. Watches
survive document moves through stable resource identity. Current access is
checked during delivery and reads; inaccessible targets are redacted or omitted.

Migration 099 adds PostgreSQL-backed subscriptions, inbox entries, and durable
delivery work for both legacy and Native document mutations. Delivery runs in
the existing worker, without Redis or an external messaging service. Ordinary
updates coalesce into fixed five-minute buckets and retention defaults to 90
days. Operators can disable the feature with `notifications_enabled` or adjust
`notification_retention_days`. PATs and service credentials cannot read a
personal inbox. Email, push delivery, and historical-event replay are not included.

See the [personal notifications guide](../docs/guides/personal-notifications.md).

### drill_down and search payload hygiene

`akb_drill_down` returns section bodies, not the scaffolding the indexer wrote
into them. The `TITLE:/SUMMARY:/TAGS:/PATH:/TYPE:` block is now stripped even
when the document summary spans several lines — until now those chunks came
back as nothing but their own metadata. The `[# A > ## B]` context line, which
repeats the `section_path` field on the same row, is gone from the body, and so
is the 200-character overlap window a continuation chunk repeats from its
predecessor (exact matches only, so reading a section end to end still yields
every character). A chunk that is stored more than once at the same position is
returned once. `mode='outline'` lists each heading once instead of once per
chunk, so the 50-row cap now bounds headings rather than repeats.

Search hits gain two additive fields, `section_path` and `chunk_index`, naming
the chunk that matched so a caller can follow up with
`akb_drill_down(section=...)` instead of searching again; `matched_section`
drops the same redundant context line. No response loses a field.

Every `tools/call` now leaves one line on the `akb.mcp.response` logger with
the tool name, the serialised response size in bytes and the call duration, so
payload cost is measurable per tool without a schema change.

### Reduced pgvector posting lookup overhead

Fresh pgvector stores use covering indexes for sparse weights and resource
scope lookups. Existing indexes are left unchanged at startup; an optional
concurrent-index maintenance script supports posting-store upgrades. Search
logs now separate embedding, candidate selection, retrieval, reranking and
hydration, with pgvector leg and pool-wait timings that omit query/result data.
Explicitly empty pgvector scopes return no results instead of scanning the
whole index. Source-ID-filtered sparse retrieval materializes its authorized
chunk set before joining common posting lists, bounding the join without
changing BM25 terms or scores; wide vault filters retain the direct join. Local
synthetic benchmarks and real-pgvector tests check ranking and scope parity; see
`docs/designs/search-performance.md` for limitations.

### Applied search filters before result limits

REST search now supports repeated document types and explicit resource kinds.
Collection scope is boundary-aware for documents, files and tables, and document
metadata filters no longer admit unrelated resources. Grep accepts document types,
tags and explicit archived inclusion, preserves its legacy archive default, and
reports invalid regex patterns as validation errors. Native and standard search
paths share metadata semantics. The web Search workspace uses URL-backed server
filters, regex/case options and distinct incomplete, truncated and empty states.

### Made globally reserved Vault-name conflicts non-disclosing

Vault creation now returns the same `vault_name_unavailable` conflict for an
existing name and for concurrent database or Git creation races. The response
does not expose the conflicting Vault's name, owner, visibility, or state, and
the contract is shared by REST, MCP, standard, native-ledger, and external-git
creation paths. The create UI documents installation-wide uniqueness and only
offers to open an existing Vault when that Vault is already present in the
caller's access-filtered list.

### Added the strict App Release Manifest v2 contract

App release registration now requires a v2-only manifest with immutable app
identity, full source revision, immutable OCI `sha256:` image digest, product
schema version, complete desired table projection, and source-specific
transition plans. Canonical NFC/sorted-key/compact-JSON checksums cover the
release version, provenance, desired schema, and every plan. v1 payloads,
unknown fields, raw SQL, expressions, custom code, and destructive operations
are rejected without a compatibility fallback.

Fresh plans create complete table descriptors, including required columns,
unique keys, and indexes. Existing-installation rollout and resume select only
an exact source release/schema fingerprint plan and fail closed before schema
mutation when one is missing or ambiguous. Legacy adoption derives its
expected fingerprint from the v2 desired projection; operators no longer send
a second expected checksum. Migration 095 enforces the v2 registry shape, so
deployments with historical v1 release rows must resolve that registry state
before upgrade.

### Added a tenant stats snapshot on its own port

A new `/stats` surface reports coarse inventory — database and file bytes,
vault/collection/document/chunk counts, and the previous complete UTC day's
call volume — as plain JSON. It listens on a **separate port**, configured by
`stats.port` in `app.yaml` or the `AKB_STATS_PORT` environment variable, and is
not composed at all when neither is set. The separation exists so a control
plane can read inventory over a NetworkPolicy that cannot reach the API port;
the surface carries no authentication of its own, so do not bind it where no
such policy restricts who may connect.

Responses are served from a snapshot recomputed every
`stats.sampler_interval_secs` (default 300) and never from the request path, so
polling costs nothing; callers get 503 until the first sample and keep being
served the last good snapshot while sampling fails. Unmeasurable numbers are
omitted rather than defaulted to 0, and the previous day's call volume is
finalized once into `tenant_activity_daily` (migration 087) so a restart cannot
publish a different number for a window a consumer already recorded. The wire
contract is `backend/app/stats/schema_v1.json` with golden fixtures beside it.
This is deliberately not a metrics endpoint — there is no Prometheus
dependency.

### Reported the age of the indexing queue head on /health

`/health` now carries `oldest_pending_enqueued_at`: the enqueue time of the
oldest chunk still waiting to be indexed, also available per vault under
`vector_store.backfill.upsert`. The existing backlog counters said how much
work was outstanding but not whether it was moving, so a stuck queue and a busy
one looked alike. The field is omitted entirely when nothing is pending.

### Fixed upstream provider selection with an existing Keycloak session

Ordinary browser login now requires a fresh Keycloak authentication ceremony
in addition to its signed `kc_idp_hint`. A native Keycloak session left by the
separate product-admin surface can no longer satisfy an upstream-provider
request and cause the selected broker alias to be skipped. The request does
not send `prompt=login`, so the upstream provider can still use its own SSO
session.

### Added standards-based upstream OIDC provider control

Product administrators can now configure a generic `oidc` upstream from its
exact HTTPS issuer, client ID, and write-only client secret. AKB still asks its
Keycloak broker to import discovery, but validates the returned issuer and
HTTPS endpoints, renders only a bounded secure profile, and fingerprints that
endpoint set so out-of-band drift fails closed. The profile uses authorization
code flow with PKCE S256, JWKS signature validation, `client_secret_post`, and
starts disabled. Microsoft Entra ID and distinct upstream Keycloak realms are
covered as interoperability contracts; the existing Keycloak-specific provider
remains available for compatibility and its stricter path/claim policy.

### Made product-admin callback failures recoverable

Expired, malformed, or refused product-admin OIDC callbacks now return the
browser to `/admin` with a fixed, non-disclosing retry message instead of
rendering a serialized API error. The one-time browser-binding cookie is
cleared on failure, while successful callbacks retain the existing short,
opaque admin session behavior.

### Added dual-era MCP protocol support

The backend now uses the pinned MCP 2.1.0 SDK and serves the 2026-07-28
stateless request envelope alongside the supported legacy initialize/session
revisions (`2024-11-05`, `2025-03-26`, `2025-06-18`, and `2025-11-25`) on the
same authenticated `/mcp/` endpoint. Modern requests carry their own client
metadata and never create or reuse a session; legacy sessions remain bound to
the principal that initialized them. Header/body generation mismatches,
unsupported revisions, and cross-generation requests fail before tool
dispatch. Tool validation, authorization, RBAC, audit, and side effects stay
in the shared dispatcher.

### Added collection intent to browse and search responses

`akb_browse` now returns metadata for its current vault or collection root,
and keeps collection summaries in the default slim response. Search results
now include their parent collection summary and vault description. These
fields are hydrated from the catalog after retrieval, so they add context
without creating collection index records or affecting ranking.

### Aligned resource deletion with Vault permission boundaries

Recursive collection deletion can no longer be used by a Vault writer to
drop a table that requires administrator access on the dedicated table
endpoint. REST and MCP collection deletion now derive the table-drop
capability from the authenticated Vault role and reject the whole operation
before any mutation when the caller lacks it.

The web app now exposes permission-aware delete actions for documents, files,
and tables in both resource viewers and the Vault explorer. Table deletion
requires exact-name confirmation and identifies affected rows, while every
successful deletion refreshes the explorer and returns the user to the Vault.

### Fixed repeated production-scale BM25 rebuilds and bounded rebuild memory

The BM25 refresher no longer compares all non-null chunks with the smaller set
of chunks that produce at least one Kiwi token. That population mismatch made a
stable corpus look permanently stale and repeatedly retokenized roughly 960k
chunks. A PostgreSQL sequence now records only BM25-relevant chunk mutations;
the startup and periodic refresh paths share that revision gate, so a stable
worker restart performs no full scan while inserts, deletes, content changes,
tokenizer changes, and sequence restores remain detectable.

Full rebuilds now aggregate document frequency in a PostgreSQL temporary table
one input batch at a time and bypass the process-local token LRU. Backend Python
memory is therefore bounded by batch size instead of growing with the entire
corpus vocabulary. Kubernetes' existing API/worker split and explicit Kiwi
worker limits remain the cgroup isolation boundary.

### Made vault-guide write preflight concurrency-safe

MCP clients can negotiate vault-guide preflight version 2. The server now
returns an opaque, session-and-vault-bound acknowledgement and leaves every
parallel unacknowledged write non-mutating. The bundled proxy applies the
acknowledgement only to an unchanged retry; version 1 and non-negotiating
clients retain their existing compatibility paths.

### Added a non-human service authority for identity-provider-only workspaces

An installation whose accounts all come from an identity provider had no way to
give a control plane a first credential: every administrative call needs a
bearer, and obtaining one needs an account. `keycloak_service_admin_client_id`
now names one OIDC client whose client-credentials service account is admitted
as a non-human AKB administrator. Blank — the default, and every existing
installation — keeps the capability inert: no service-account token authorizes
anything.

It is verified by its own `keycloak-service-authority-v1` profile rather than
by relaxing the human one, because a client-credentials token genuinely is a
different object: it carries no audience, no session id, and no profile claim.
The profile pins the realm and the exact authorized party instead, requires
Keycloak's own machine markers to agree with it, and refuses any token carrying
a human profile claim or the MCP route audience. The named client can never
authorize a human route on either profile, and a client that is also an
ordinary, companion, or `/admin` client is refused at configuration load.

The resulting principal is a `service` account bound through the new
`service_identities` table, kept deliberately out of the human
`external_identities` population. The product administrator's prebound
identity, invite-only enrollment, and the human assertion are unchanged.

### Added crash-safe worker runtime isolation

Kubernetes now composes the serving API and durable background workers as
separate processes in one RWO-backed Pod, while the default local entrypoint
retains the all-in-one runtime. Worker shutdown broadcasts every stop signal
before a shared bounded join, tokenizer process counts are explicit, and the
worker sidecar has an event-loop heartbeat probe.

Durable queues now count attempts in their claim transaction, record explicit
claim/abandon state, credit back unattempted batch rows, and use a singleton
rescuer to close final claims left by process death. Shared Bare-Git worktrees
are guarded across processes with storage-backed locks and ref compare-and-
swap. Migration and role-reconciliation startup are serialized for the
two-process topology.

### Added metadata-only legacy app adoption

System administrators and target Vault administrators can now create immutable,
idempotent adoption plans that preflight an explicit table allowlist and
baseline schema fingerprint. Applying a plan registers only the active
installation, owned-resource metadata, observed baseline, and bounded audit
ledger; existing table schema, rows, Vault access, grants, and credentials are
untouched. Adopted or retained tables reject generic alter/drop and structured
migrations, while the owning rollout worker retains its exact installation
context.

## 0.14.3 — 2026-09-08  *(fix — managed workload identity)*

Managed `platform_hard` deployments now read rotating Gateway tokens for model
calls and use refreshable RGW WebIdentity sessions for file and audit storage.
Static model/S3/audit keys are rejected. Internal S3 operations and public
presigns share the workload credentials; URL lifetime is bounded by the exact
signing session, and API `expires_in` reports the actual lifetime. Managed
startup requires an accessible pre-provisioned bucket and never creates one.

Standalone static credentials and MinIO bucket creation remain available.
Explicit `s3_auth_mode: default_chain` supports native cloud credentials,
including AWS WebIdentity, with cleanup workers enabled even when no custom
S3 endpoint is configured. See [workload identity configuration](../docs/managed-workload-identity.md).

## 0.14.2 — 2026-08-13  *(feat — exact PAT authority self-verification)*

### Added PAT authority self-verification

Managed clients can verify that the authenticating PAT has an exact expected
Vault scope and effective writer authority without performing a synthetic
write. The endpoint returns only the current token id, canonical scope, and
verified Vault roles and write actions; it does not expose token material, ACLs, or write-policy
details.

## 0.14.1 — 2026-08-12  *(fix — name the exception class behind a degraded hybrid search)*

### Fixed an undiagnosable degraded-search log line

When `hybrid_search` fails for a reason the pgvector driver does not convert
into `VectorStoreUnavailable`, search degrades to an empty result and logs the
cause. That log rendered only `str(e)`, so the exception classes that actually
reach it in production — ones carrying an empty message — produced
`vector hybrid_search failed ()` and named nothing. A search that silently
returned zero rows was therefore not diagnosable from the logs. The line now
records the exception class and the raising frame.

## 0.14.0 — 2026-08-12  *(feat — inline document images; PostgreSQL Native revision mode; app release rollout)*

### Added generic app control-plane registry, typed SDK, and resume attempts

Added system-admin app definition and immutable release registry routes, explicit
control-plane OpenAPI request/response projections, and the
`@akb/client/control-plane` admin/app facade with exchange-only deployment
credentials. Blocked rollouts can now be resumed as new, idempotent attempts
from an immutable source after live grant, observation, ownership, and schema
preflight; converged targets are recorded as replayed without rerunning steps.
The repository-owned runtime now exposes a source-neutral `app-control-plane`
scenario descriptor and its contract checks.
### Added inline document images with bounded revision retention

The Markdown editor and MCP proxy can upload validated PNG, JPEG, GIF, and WebP
images as hidden object-storage attachments and insert stable
`/api/assets/{uuid}` references. Attachments do not appear in File browse,
search, or standalone publication surfaces. Private reads require either the
uploader's uncommitted upload, a current document reference, or an exact
document-path/Git-commit manifest that has not expired. Public reads continue
to inherit the exact published document commit and section slice.

Document writes now replace their live image-reference set transactionally and
record bounded revision manifests. Link, document, external-mirror, and
recursive collection deletion therefore revoke live access immediately while
preserving recent historical revisions. A background collector expires
uncommitted uploads (24 hours by default) and objects with no live or retained
revision reference (30 days by default), deleting metadata and enqueueing the
S3 object removal in one transaction. Vault deletion immediately revokes access
and transactionally queues associated object deletion. The retention windows
and GC cadence are configurable.

Image validation fully decodes bounded frames on a worker thread rather than
the API event loop. Per-worker admission bounds compressed request bodies and
decoder concurrency, including after request cancellation. Upload metadata and
cleanup state are recorded before object transfer, and cancellation completes
the transfer outcome before scheduling cleanup. Valid CommonMark image nodes,
including titled and reference-style forms, share one parser-backed
reachability path. Expired revision manifests
are removed in indexed batches, and verified image bodies stream through the
API after a bounded metadata check instead of being fully buffered per request.

Upload registration and finalization use short coordinated row-lock phases; the
remote S3 PUT runs between them without pinning a PostgreSQL connection. Vault
deletion records immutable object keys in the existing retrying S3 outbox in the
same transaction as the metadata cascade. Pending keys receive both an immediate
delete and a delayed reconciliation delete after the presigned-upload window.
Slow request bodies use a separately bounded admission pool and deadline instead
of occupying image decode and object-storage slots. Regular File upload readiness
now uses an explicit `upload_state`: pre-hash legacy Files remain confirmed and
visible, while newly initiated transfers are pending and stale pending rows are
collected after 24 hours by default. Re-adopting a content-addressed pending
File refreshes its upload lease before collection, and user-initiated image
discard is limited to finalized uploads so an active object transfer cannot
lose its metadata owner.

Document updates preserve pre-existing broken placeholders but reject newly
introduced unavailable, expired, or cross-vault asset URLs. Public image
requests require the page's configurable view grant (10 minutes by default) and
never increment publication views per image. Concurrent image expiry recovery
is coalesced into one newly counted fetch window, and every renewal re-applies
the publication's view cap. The grant never replaces publication access:
password-protected image requests must also carry the one-hour password token
and continue to revalidate the exact published section before storage is
touched. During rolling upgrades, fetch grants retain the legacy wire format
while a separate bounded proof authorizes renewal.

Text-only OKF imports preserve source-vault image references as fail-closed
placeholders rather than omitting the containing document. Interactive and MCP
creates remain strict. Integrity repair is restricted to already-confirmed
standalone Files and cannot perform an upload state transition.

Pinned public-document image manifests cache only their bounded attachment UUID
sets rather than retaining complete Markdown bodies. Existing imported
protocol-relative image sources remain renderable with a no-referrer policy;
clickable protocol-relative links remain blocked.

### Added an explicit PostgreSQL Native document revision mode

AKB now accepts the stable process-scoped revision selectors `bare_git` and
`postgres_native`, while keeping Bare Git as the default and retaining the old
measurement selectors as compatibility aliases. PostgreSQL Native can start
only after an explicit command claims a never-initialized AKB database and
mints tenant/database/image-bound pending authority; first startup atomically
turns that record into an immutable durable marker. Existing or merely empty
legacy databases are rejected, and no existing tenant is converted by config.
Readiness reports the canonical selected backend.

### Added immutable app release reconciliation and staged rollout

Added a database-backed rollout request ledger with UUID idempotency, sealed
snapshot membership, manifest v1 checksum validation, whole-snapshot preflight,
canary-first then sequential ten-target batches, bounded backfill checkpoints,
lease fencing, replay/resume, redacted status, and monotonic installation/
observed-state convergence. Added admin and self-app request/status routes,
worker lifecycle registration, migration 062, and the repository-owned
`app-release-rollout` E2E fixture scenario.
The fixture now gives each advertised app its own valid release transition and
owned installation coordinates for generic multi-app isolation checks.

### Fixed repository-owned E2E reset and restart lifecycle

Reset now serializes with generic backend restart requests and the runtime
supervisor ignores exits from processes replaced during reset, so the app and
fixture return to ready state without a stale lifecycle task stopping the new
backend.

### Added PostgreSQL Native logical-revision and bounded history safeguards

Public logical-revision reads now preserve the existing 7–40 character
selector contract in PostgreSQL Native mode: short selectors resolve only
when unique within the addressed Document, while unknown, cross-Document, and
ambiguous selectors fail explicitly. Bare Git historical get, history, and
diff also follow a Document across a move when addressed through its current
URI, without changing the default backend or external-mirror history path.
The manual-vault rename lookup streams only through the requested revision and
fails explicitly at bounded entry, output, or time limits instead of
materializing an unbounded Git history.

### Fixed scoped grep replacement completeness and recovery

`akb_grep(replace=...)` now treats `limit` only as a response-preview bound and
uses a separate `max_replacements` write budget. A scope larger than that budget
is rejected before any document changes, while an accepted scope is applied to
every matching document. Replacement receipts include both the new and previous
commit, and a failure after earlier commits returns those completed receipts plus
the failed document instead of discarding the partial result. The audit stream
records a bounded summary and one metadata-only receipt per committed document.
Literal-mode replacements now also preserve backslashes as ordinary text;
replacement-template backreferences remain exclusive to regex mode.

### Added conflict-safe file replacement

The File REST surface and stdio proxy now support replacing an existing file's
bytes without changing its canonical URI. Callers may pin the current sha256,
an opaque file version, or both; stale confirmation attempts return 409.
Replacement uploads are isolated from the live object until a row-locked final
precondition check succeeds, and identical content skips the byte transfer.

### Added app installation lifecycle commands

Added administrator install, restore, fresh, status, and uninstall commands
for app/Vault installations, plus the app-principal status projection. The
service uses the existing registry transaction and grant-generation
invariants for exact replay, concurrent conflict handling, immediate grant
revocation, retained-resource restore, and resource-free fresh installation.
Responses are bounded and redacted, administrator authority is checked before
resource lookup, and lifecycle responses are marked `no-store`. No schema
migration was required.

### Added app identity credential exchange and capability enforcement

System administrators can now issue, list, rotate, and revoke exchange-only app
credentials independently per app deployment. Credential plaintext is returned
only by issue and rotation responses; PostgreSQL stores a non-secret prefix,
generation, lifecycle timestamps, and a one-way proof hash. Exchange produces a
separately signed short-lived app identity token with no Vault, installation,
grant, capability, or resource claims. Rotation permits only the immediately
previous proof during the configured overlap while binding newly exchanged
tokens to the current generation, and rotation or revocation immediately makes
older app tokens unusable.

The app authorization seam rechecks the current credential generation, active
installation, active grant generation, exact capability, Vault, and owned
resource on every request. Only an explicit control-plane capability allowlist
can pass; user membership, impersonation, documents, arbitrary tables, and raw
SQL remain structurally unavailable to app tokens. App credentials and tokens
are rejected by existing JWT, PAT, service-key, REST, and MCP user-auth paths.
Credential lifecycle, exchange outcomes, and capability decisions emit bounded
correlation-aware audit metadata without credential, token, cookie, or request
body content. Existing user authentication and registry rows remain unchanged.

### Added app installation inventory and rollout target snapshots

System administrators and authorized app principals can read a bounded,
stable-cursor installation inventory. Each item combines desired registry state
with the latest sanitized worker observation, bounded checkpoint/error summary,
live grant status, and independent release/schema/grant drift classifications;
missing observations and absent expected schema fingerprints remain `unknown`.

Workers can replace an observation only when its generation and timestamp are
at least as new as the stored report. Rollout snapshot creation freezes every
installation with a desired release in one transaction, seals membership and
baseline release/grant values, and rechecks live installation, grant, and
observed-state eligibility before marking a target `running`. Sealed snapshot
membership and baselines are database-protected from mutation. The REST
surface reuses the existing system-admin and app-principal boundaries, applies
`no-store` to reads, and omits credentials, grant provenance, arbitrary Vault
metadata, and worker payloads from responses and audit metadata.

## 0.13.0 — 2026-08-03  *(removes the `todos` stack; fixes account deletion)*

### Removed the `todos` stack — fixes permanently-failing account deletion

`DELETE /api/v1/my/account` returned 500 and could never succeed for a user
holding a `todos` row outside their own vaults — the account became permanently
undeletable. `delete_user_account` wrote `UPDATE todos SET assignee_id = NULL` /
`created_by = NULL` against columns declared `NOT NULL`; the block has no
transaction wrapper, so the preceding `vault_access` / `publications` updates
committed, the `NotNullViolationError` propagated, and the closing
`DELETE FROM users` never ran. Retrying hit the same wall. The e2e suites call
the endpoint only as teardown with output discarded, so CI never saw it.

The root cause was an unfinished cleanup: PR #43 removed the `akb_todo` /
`akb_todos` / `akb_todo_update` MCP tools — the table's only entrypoint — and
deferred the table and `todo_service` to a "separate cleanup migration" that
never landed. No product surface has been able to reach the table since: no
MCP tool, no REST router, no frontend, no SDK, zero `todo_service` importers.
(Direct SQL remains a writer — an unscoped admin's `akb_sql` runs as the
connection default role — so migration 050 takes `ACCESS EXCLUSIVE` on the
table before snapshotting rather than relying on the absence of writers.)
Migration 050 archives every row to `todos_archive` (a constraint-free,
FK-free snapshot that no code reads and operators may drop at will) and drops
`todos`, both in one transaction. `todo_service`, the four remaining query
sites, and the now-orphaned `NO_OP` error constant are removed with it. The
agent runtime's default system prompt also stopped telling models they can
create todos.

The same cleanup also stopped the MCP server advertising the removed tools:
`INSTRUCTIONS` (sent to every client at `initialize`) named `akb_todo`, the
root `akb_help` table offered a `todos` topic that never existed as a key, and
both shipped `session-ingest` plugin skills declared and called all three
tools. New closure guards assert that every tool name and drill-down topic
appearing in agent-facing prose — instructions, help, and the distributed
plugin skills — resolves to a tool that actually exists.

Migration 050 is idempotent and safe to re-run, and fails closed if it finds
both `todos` and a `todos_archive` it did not create — a pre-existing archive
is not evidence that the live rows are already saved. `todos` is also gone
from `init.sql`: it runs before migrations on every boot, so leaving the
`CREATE` there would resurrect an empty table permanently.

**Not reversible.** Rolling back to an image whose `init.sql` still creates
`todos` recreates it empty on the next boot, and 050 will not re-run because
the ledger already records it. The resurrected table is inert — no code reads
or writes it — but removing it again takes manual DDL.

## 0.12.1 — 2026-08-03  *(test/CI hygiene — no runtime change)*

Marks the external_git mirror tests' fixture credentials with
`# pragma: allowlist secret` so the detect-secrets static-analysis check passes —
the fixtures carry fake in-URL credentials to exercise credential redaction and
are not real secrets. One redaction docstring example is reworded to avoid the
userinfo pattern. No production code or behavior change from 0.12.0; this is the
clean-CI release pin for the 0.12 line (0.12.0 shipped with a detect-secrets
false positive on those test fixtures).

## 0.12.0 — 2026-08-03  *(external_git mirror hardening; app desired-state registry)*

external_git mirror ingestion and reconcile were reworked for robustness and
operability. Mirror git operations now run through a single runner with an
explicit minimal environment and pinned resolution, and credentials are carried
in a request header only — never the URL, argv, or on-disk config. Remote config
is validated at create time and re-validated on every poll cycle (scheme, host,
branch), and the canonical URL is stored and returned. A new per-mirror
sync-state machine (pending_preflight / active / quarantined) with a
mixed-version-safe rollout fence (migration 049, additive and idempotent) and
optimistic-concurrency state transitions governs scheduling, and a feature switch
gates the poller, mirror reads, and the metadata worker. Mirror reads go through
the runner with size-bounded blob and diff reads. Credential redaction covers
logs and error paths, and a startup capability check plus a pinned minimum git
version fail fast on a runtime that cannot enforce the pin. No behavior change for
manual vaults or well-formed public https mirrors. Migration 049 is additive and
idempotent; the required rollout order is to drain or scale the old backend to
zero, apply migration 049, then re-enable — an in-flight operation cannot be
cancelled by the DB fence.

An additive app desired-state registry now stores stable app definitions,
immutable versioned release manifests, one installation per app/Vault pair,
monotonic capability grants, and explicit owned or retained resources. Database
constraints reject cross-app release pointers, incoherent lifecycle/version
states, duplicate installations, stale grant generations, and in-place release
or grant mutation. App keys, installation app/Vault identity, and owned-resource
identity are immutable, and one physical resource kind/key can belong to only
one installation in a Vault. Uninstall remains a retained lifecycle state;
direct registry deletion is rejected, while permanent Vault deletion removes
only that Vault's installation, grant, and resource registry rows and preserves
reusable app definitions and releases. A security-invoker installation view
returns the current registry state in one query, while ordinary Vault SQL roles
receive no access. Existing users, Vaults, tokens, Vault data, and standalone
behavior are unchanged.

## 0.11.0 — 2026-07-29  *(feat — MCP tool-usage analytics, argument-aware write scopes, hardened publication surface)*

AKB can now answer which MCP tool is actually used, by whom, in what order, and
how often it fails. Neither existing stream could: `events` records domain verbs
on successful writes only and deletes rows once Redis has them, and `audit_log`
writes a hash-chained JSONL ledger for a SIEM that cannot be grouped. A third
sink at the MCP dispatch chokepoint writes one row per call to `tool_calls` —
reads, writes and failures alike — folded into a `tool_usage_daily` aggregate
kept indefinitely at roughly 86 rows a day, with raw rows pruned after
`tool_usage.raw_retention_days`. Recording only appends to a bounded in-memory
deque, so no database I/O ever runs on the event loop, and overflow evicts the
oldest entry and counts the loss rather than blocking the caller. The fold
claims each row in the same statement that aggregates it rather than tracking a
sequence high-water mark, which makes it exactly-once for any number of
concurrent writers, and purge is predicated on that claim so raw rows are never
dropped before the aggregate that replaces them exists. Off by default
(`tool_usage.enabled`); while disabled the tables stay empty and the dispatch
path is unchanged. Authenticated `/health` reports queue depth, drops, and
flush failures.

MCP scope enforcement is now argument-aware. Scopes previously classified a
tool as a whole, which cannot express a read-grade tool that carries an
optional mutating argument: `akb_grep` accepts `replace`, which modifies
matching documents, while the tool itself was mapped to `akb:vault:read` — the
mapping that gates OAuth access token and personal access token scopes. The
scope check therefore did not reflect the effect of such a call. Vault
permissions were unaffected, since the handler independently requires writer
access. A call now resolves its required scope from the tool and its arguments
together, promoting a read-grade tool to write when it carries a declared
mutating argument; an empty `replace` is included, as it also modifies matches.
The same classification gap is closed in the audit trail, where `akb_grep` and
`akb_publication_snapshot` were treated as read-only and so were not recorded
when `log_reads` was disabled. Both classifications now derive from one source,
and a test asserts they cannot drift.

The public publication surface is hardened across twelve findings. `max_views`
is now a hard cap: opening a published page mints a signed view grant, and the
raw and download routes re-serve free while holding it but otherwise count and
enforce the cap — closing the bypass where those routes served unlimited copies.
A file belonging to another vault could previously be published from a vault
that did not own it; creation and every resolver are now vault-bound. Anonymous
table queries are bounded by a statement timeout and a row cap, with
serialization moved off the event loop. Publication snapshots write under a
versioned key and reclaim the old one. Audit records for these routes go through
a dedicated non-blocking writer, and publication responses no longer disclose
creator identity or internal state.

Five synchronous git subprocess reads no longer block the event loop: the REST
`/activity` vault log and `/diff` file diff, and the MCP `akb_activity` vault
log, `akb_diff` file diff, and versioned `akb_get` file read. Under concurrency
these were a direct cause of readiness-probe timeouts — a 24-way concurrent
`/activity` flood pushed the worst `/livez` response from 1.08s to 0.008s once
offloaded. Response envelopes are unchanged.

Table administration request bodies are typed models rather than free-form
dictionaries, so the generated OpenAPI schema documents the create, alter, and
migration payloads and malformed input is rejected by request validation with
field-level detail instead of surfacing later as a downstream error. A contract
test pins the resulting schema surface.

REST table schema alteration now requires the `admin` role, matching the MCP
`akb_alter_table` authorization boundary. This closes the route-dependent
permission gap that allowed a `writer` to perform destructive operations such
as dropping a column through REST while the equivalent MCP call was denied.
Operation-level writer/admin permission tiers remain a follow-up design change.

Vault names now accept only single hyphens between lowercase alphanumeric
segments (no leading, trailing, or consecutive hyphens). Hyphens map to
underscores inside physical vault-table names and `__` separates the vault
and table parts, so a hyphen run could fuse two different vault/table pairs
onto one physical table — vault `a--b` table `c` and vault `a` table `b__c`
both mapped to `vt_a__b__c` (#285). Existing vaults are unaffected;
`create_table` now preflights the generated physical name and reports a
cross-vault fusion as a clear 409 conflict naming the fusion rule, instead
of a misleading unique-key/index 422 that echoed the raw PostgreSQL error.
Genuine index/constraint-name clashes keep their existing 422 — including
the case where the supplied index name is the table's own physical name,
which PostgreSQL reports with the same error as a lost create race.

Standalone model routing remains unchanged under the default
`external_metering` profile. Managed deployments can opt into
`platform_hard`, which fails startup unless every active embedding, chat, and
rerank route exactly matches the declared platform gateway and has a workload
credential. Each model call supplies a caller-generated idempotency UUID, and
gateway authentication, policy, route, and budget denials no longer trigger
embedding batch fan-out. Daily-budget chat denials remain deferred rather than
permanently abandoning work that can succeed after the cap resets.

Allowlisted companion applications now receive stable AKB account-denial and
post-state SSO protocol codes on their original callback URL. The callback
origin is revalidated before every error redirect; unlisted or stale targets
still return only to AKB's own auth page.

An already allowlisted companion origin may now select a dedicated Keycloak
client through `keycloak_companion_client_ids_by_origin`. AKB stores that
server-selected client in its single-use OIDC state and uses it consistently
for authorization, code exchange, and ID-token audience verification. Empty
configuration and every unlisted or malformed destination retain the existing
global `keycloak_client_id` flow.

The compact MCP `akb_list_vaults` response now preserves each vault's effective
`role` alongside its name and description. This aligns the implementation with
the documented MCP contract and lets managed runtimes distinguish an explicit
writer grant from legacy role-less access without expanding to full REST vault
metadata.

Managed account migration can now resolve one existing human user by exact
normalized email through an explicit administrator read endpoint. The endpoint
does not create, bind, activate, or mutate an account, excludes service users,
and reports whether the human already has an external identity so the control
plane can reject unsafe legacy joins and offboard a local-only member without
inventing an IdP account.

Managed orchestrators can now call the read-only administrator
`/admin/managed-account-state` endpoint with their expected active AKB user IDs
and configured-issuer subjects. AKB compares that intent with all active human
accounts in one PostgreSQL snapshot and separately reports whether the running
server has the complete invite-only/local-auth-disabled profile. The response
contains only counts and stable issue codes; it never returns email, subject,
password, token, or credential material. Standalone defaults and ordinary
`/readyz` behavior are unchanged.

A personal access token's vault scope now bounds vault **creation** as well as
administration. Creating a vault whose name falls outside the token's scope is
refused with `permission_denied`, in the same wording the scope guard already
uses for administrative operations, on both the MCP `akb_create_vault` tool and
`POST /vaults`. Previously creation consulted no scope at all, so a scoped token
could place a vault anywhere in the namespace and was then denied every
administrative operation on the vault it had just created — including deleting
it — stranding a vault its creator could not remove. Unscoped tokens keep their
existing behavior, and reads remain unrestricted.

## 0.10.0 — 2026-07-10  *(feat — stable workspace identities and account governance)*

AKB now preserves its existing local user UUID while binding verified OIDC
identities by exact `(issuer, subject)`. The default remains standalone-safe:
local authentication is enabled and OIDC enrollment is `open`. Managed
deployments can opt into `invite_only` admission and disable registration,
login, password change, and password reset at one server-side service boundary;
the existing `keycloak_sso_only` flag remains a presentation hint only.

Migration 043 adds compatibility-defaulted account status/kind columns, stable
external identities, and a durable token-role cleanup ledger. New explicit
administrator operations ensure human/service users, project administrator
state, query bindings, suspend/reactivate accounts, and revoke exact owned
tokens. Suspension atomically denies the account, invalidates JWTs, deletes all
token classes, and then strictly cleans scoped PG roles with durable retry.

Existing user IDs, JWT/PAT formats, Vault ownership, grants, and PG role names
are unchanged. The pre-0.10 backend's register/login/PAT flow is verified
against the expanded schema, and standalone local/open behavior remains covered.

The managed operator can now adopt its exact local bootstrap administrator and
current PAT in place as a non-interactive service principal. The operation keeps
the raw credential stable across controller crashes, disables its password and
JWT lifecycle, converts the current token to a service key, and strictly revokes
all sibling tokens without granting first-user administration to ordinary
service-user creation.

Managed control planes may also use the distinct
`/admin/users/prepare-external-identity` endpoint. Keeping this separate from the
standalone ensure route makes mixed-version rollout fail closed: an older AKB
returns 404 instead of ignoring a new option and creating an active account. The
binding and denial are committed atomically, any existing sessions and tokens
are revoked through the same durable cleanup path, and the account stays
inaccessible until the control plane explicitly activates it after committing
its own membership authority.

Managed PAT issuance likewise has a distinct
`/admin/users/{user_ref}/managed-tokens` endpoint that requires a
caller-selected UUID. The UUID becomes the actual AKB token primary key, so a
control plane can durably record it before the remote call and revoke that exact
token after an ambiguous response. Older AKB images return 404 on this path
instead of silently minting a token under an unrelated server-generated ID.

A vault can now be marked **write-managed**: once marked, mutating calls
(writer/admin/owner — REST, MCP, and `akb_sql`) are refused for every caller,
including the vault owner and any JWT session, unless the request's PAT is on
that vault's grant allowlist. This targets automation vaults (collector
mirrors, gardener-compiled state) where an ordinary human edit is exactly the
class of write that should be impossible without an explicit, auditable
grant. An *unscoped* system administrator still gets through (a scoped admin
PAT does not) so operators are never locked out, but every such bypass emits a
loud `vault.write_policy_admin_bypass` audit event naming the vault, the
managing owner, and the actor.

New admin-only endpoints manage the policy: `PUT`/`DELETE
/admin/vaults/{vault}/write-policy` mark/unmark a vault, and `PUT`/`DELETE
/admin/vaults/{vault}/write-policy/grants/{token_id}` add/remove a token from
the allowlist. Every call — including a no-op re-mark or an idempotent
grant/unmark — emits `vault.write_policy_changed` (action, vault, managed_by,
actor, and the token id for grant calls), so an unmark-write-remark
break-glass sequence stays fully auditable. Marking requires the vault to
exist; granting requires the vault to already be marked (409) and the token
to exist (404); marking an external-git mirror vault is rejected (409) since
that vault is already unconditionally read-only via its own poller and a
grant there could never actually enable a write. Unmarking restores every
caller to full pre-marking behavior immediately — there is no lingering
restriction once a vault is unmarked.

`GET /vaults/{vault}/info`, `GET /my/vaults`, and MCP `akb_vault_info` now
report `managed_by: string | null` (the slim `akb_list_vaults` tool is
unchanged — it stays `{name, description}` by design). Migration 044 (already
shipped as pure substrate) adds the `vault_write_policy` /
`vault_write_grants` tables; marking a vault has zero effect until an admin
actually uses this new API.

## 0.9.6 — 2026-07-09  *(fix — release /health pool slots before nested delete-outbox stats)*

`GET /health` no longer holds the chunks stats pool connection while awaiting
`delete_worker.delete_outbox_stats()`. Under concurrent dashboard/probe bursts,
the old shape let every request hold one connection and then wait for a second
one, exhausting the asyncpg pool even though Postgres only showed idle sessions.
Once the pool was full, `/readyz` timed out on its DB ping, the backend was
removed from the Service, and the AKB MCP ingress returned nginx 503s to Naut.

`embed_worker.pending_stats()` now reads chunks stats, exits that acquire scope,
then reads delete-outbox stats. A unit regression asserts the delete stats call is
made only after the chunks connection has been released.

## 0.9.5 — 2026-07-03  *(feat — write-lane admission: coroutine queueing + 429 backpressure for git writes)*

Every git-committing document write now passes a two-stage admission gate
BEFORE acquiring any scarce resource: a per-vault gate (1 concurrent, FIFO)
then a global write-lane semaphore (`write_lane_concurrency`, default 8) —
only then does the request take a pool connection + advisory lock and run
its git commit on a **dedicated** commit executor. Waiting happens as
suspended coroutines; past the deadline (`write_lane_queue_timeout_secs`,
default 10s) the request is rejected with **429 + Retry-After** (REST) /
**`code=write_busy`** (MCP) having performed no work at all.

This closes BOTH service-wide contagion paths a single hot vault had:
pool poisoning (writers queueing for the vault git lock while holding a
connection inside an open transaction) and executor starvation (that
queueing previously happened inside the shared `asyncio.to_thread` pool
that git READS also depend on — ~12 blocked waiters on an 8-core node
froze document reads on every vault). Transaction boundaries are
unchanged; the per-vault `threading.Lock` stays as the last-line guard.

Hardening that came out of 10 adversarial review rounds (full trail in
`docs/design/proposal/command-lane-write-path/feedback/`): cancellation
is absorbed until the uninterruptible git thread finishes (lane
accounting stays truthful; compensation writes are `must_complete`);
the commit executor only ever runs global-slot holders (ContextVar
discipline); `create_vault` rollback is complete (per-name create lock,
DB purge + RBAC cleanup) and **never destroys foreign data** — a
vaults-row `FOR UPDATE` + full-schema foreign-write guard (docs, files,
tables, publications incl. cross-vault `query_vault_names` references,
todos, non-owned collections) aborts the purge if anything landed in the
vault meanwhile; every write-path git command gets
`kill_after_timeout` (`git_write_timeout_secs`, default 30s).

Measured live: ~17 commits/s per vault (≈170 writes per 10s window
before 429s start); during a 180-writer hot-vault burst, other vaults'
writes stayed at p50 69ms and `/livez` ≤ 7ms. Ops note: MCP client
timeouts should be ≥ 15s so agents see the 429 (and its retry hint)
instead of cancelling first.

## 0.9.4 — 2026-06-24  *(feat — search can be scoped to multiple vaults)*

`GET /search` and `GET /grep` now accept a **repeatable** `vault` query param
(`?vault=a&vault=b`), so a search can be scoped to a CHOSEN SUBSET of vaults —
not just one vault or all of them. The chosen names are intersected with the
caller's accessible set (a vault you can't read simply drops out — no leak), via
`v.name = ANY($)` in both the metadata pre-filter and the `_accessible_vault_ids`
vector-ACL path (and the `grep` SQL, which now always applies the access
predicate alongside the name filter). `vault` still accepts a single name for
MCP / legacy callers (normalized to a one-element list internally), so nothing
else changes.

On the web, the `/search` page gains a **multi-vault scope picker** — a checkbox
dropdown (search-filterable) plus removable chips for the current selection;
empty = "All vaults". The scope is deep-linkable via `?v=a,b,c`.

## 0.9.3 — 2026-06-24  *(fix — tokenize on a ProcessPool to stop event-loop starvation / 503)*

Kiwi (the BM25 sparse tokenizer) is a CPU-bound C++ extension that does **not**
release the GIL during native `tokenize()` — the long-standing claim that it did
was wrong. Running it via `asyncio.to_thread` therefore did not parallelize it:
concurrent tokenizations serialized on the GIL and the worker threads starved the
single event-loop thread, so even `/livez` (a no-dependency coroutine) couldn't
be scheduled → readiness/liveness probes timed out → the pod was pulled from the
Service → intermittent **503 flapping** under search + indexing load.

`sparse_encoder.tokenize()` now offloads `_tokenize_sync` to a dedicated `spawn`
**`ProcessPoolExecutor`** (each worker process has its own GIL; an `initializer`
warms Kiwi per worker), created/torn-down in the lifespan. It falls back to
`asyncio.to_thread` when the pool isn't started (tests). The one shared
`tokenize()` means query encoding (`encode_query`), the indexing worker
(`encode_document`) and the corpus BM25 stats refresher all benefit. Search
results are unchanged; single-replica / RWO git storage is unaffected.

Measured locally (32 concurrent tokenizations of a chunk-sized text): event-loop
max stall dropped from ~472 ms (`to_thread`, ≈ total tokenize wall-time → fully
serial) to ~13–34 ms (`ProcessPool`), with ~4× tokenization throughput. This is
the classic GIL rule — CPU-bound work that doesn't release the GIL must use
multiprocessing, not threading; the I/O-bound embed/rerank HTTP calls were
already async and were left as-is.

## 0.9.2 — 2026-06-23  *(feat — graph overview surfaces unlinked resources as isolated nodes)*

The graph overview was built purely from edge endpoints, so a resource in **no
relation** (an unlinked table, file, or doc) never appeared anywhere in the
graph — and a vault with **only unlinked resources** (e.g. a tables-only vault)
rendered a **blank canvas** with no way to discover them.

`get_overview` now appends unlinked resources as **degree-0 isolated nodes**
(`include_orphans=True`, capped at `orphan_limit=500`): non-archived docs,
tables, and files that appear in no edge. The early "no edges → empty" return is
gone — a zero-edge vault still renders. Response adds `orphans_returned` (and
`orphans_truncated`, the honest "the orphan set itself was capped" signal,
parallel to the connected `truncated`); `nodes_total` / `returned` / `truncated`
still describe the **connected** graph only, so `len(nodes) == returned +
orphans_returned`.

Orphan detection is a **SQL anti-join on each resource's own identity** — doc
`path` / table `name` / file `id`, not the full URI:
- the per-catalog `LIMIT` then caps the number of ORPHANS, not "recent rows", so
  a vault whose newest rows are all linked still surfaces its older orphans;
- identity (not URI) matching is robust to a non-canonical collection segment on
  a stored edge URI — a table linked via a mis-cased `/coll/…/` can't reappear as
  a phantom orphan duplicate of a node that's already connected;
- the three types are round-robin **interleaved** before the cap, so a flood of
  orphan docs never starves orphan tables/files (the motivating case).

Client-side needs no change: the existing **"Hide orphans"** toggle already
governs degree-0 nodes, so the overview defaults to showing everything and users
declutter on demand. Since `get_graph(no resource_uri)` delegates to
`get_overview`, MCP `akb_graph(vault)` and `GET /graph?vault=` inherit it; the
BFS (`uri`) path is unaffected (a focused neighborhood stays connected-only).

## 0.9.1 — 2026-06-23  *(security — gate the sensitive `/health` internals (RBAC + audit) behind auth)*

`GET /health` is unauthenticated (uptime monitors + many e2e callers poll it),
and it exposed **operational security internals** to anyone who could reach the
host: the **RBAC hook-failure counters** (`rbac` — reveals silent role-sync
drift, i.e. security-infrastructure health) and the **audit-log stats**
(`audit`). Those should not be world-readable.

`/health` now takes **optional auth** (`get_optional_user`) and includes `rbac`
+ `audit` **only for authenticated callers**. The operational stats
(`vector_store` reachability + indexing/backfill counts, BM25, `external_git` /
`metadata_backfill` / `events` backlogs) stay anonymous — they are monitoring
data the codebase already treats as world-readable (e2e suites and uptime checks
poll them without auth), and they carry no per-vault names/IDs.
`/health/vault/{name}` remains the per-vault, reader-gated surface.

Scoped deliberately to the two sensitive internals (not the whole body) so the
established unauthenticated `/health` monitoring contract — relied on across the
e2e suite and by uptime probes — keeps working unchanged.

## 0.9.0 — 2026-06-22  *(feat — graph viewer Phase 2: degree-ranked overview + health endpoints, single-call BFS, edge `kind`)*

Two new reader-gated graph read endpoints under `/api/v1`, replacing the
overview's old arbitrary recency cap with a deterministic, honest slice:

- **`GET /graph/overview?vault=&top_k=`** — the `top_k` (default 200)
  highest-**degree** nodes plus the edges *induced among them*, returned with
  `nodes_total` / `edges_total` / `returned` / `truncated`. The previous
  no-`uri` branch of `/graph` kept `LIMIT limit*3 ORDER BY created_at DESC` — an
  arbitrary recency subset whose composition drifted with `limit`. Degree
  ranking is deterministic (tie-broken by URI) and surfaces the structurally
  important hubs, and the totals let the UI render an explicit "showing N of M"
  instead of silently truncating. `get_graph` with no `resource_uri` now
  **delegates to this single path** — so MCP `akb_graph(vault)` and
  `GET /graph?vault=` also return the deterministic, totals-bearing result
  instead of the old recency slice, collapsing two divergent whole-vault
  builders into one.
- **`GET /graph/health?vault=&hub_threshold=&limit=`** — a KB-health audit: the
  over-connected **hubs** (degree ≥ `hub_threshold`) and the **orphan**
  documents (no relation at all — the undiscoverable corners). Reader-scoped.

Graph correctness fixes carried by the same change:

- **Edges now carry `kind`** (`implicit` | `explicit`) on every graph read
  (overview + BFS), exposing whether a link was parsed from a doc body or
  created via `akb_link` to any API/MCP consumer. (The web canvas styles edges
  by `relation`, not `kind`, today — the field is available for agents and for
  future implicit-vs-explicit styling, not yet rendered.)
- **`_bfs_collect` prunes dangling edges**: the node cap could truncate the final
  BFS wave *after* an edge to one of its targets was emitted, leaving a stub edge
  to a node the client never received. Those are now dropped before the response.
- **New composite indexes** `idx_edges_vault_source(vault_id, source_uri)` and
  `idx_edges_vault_target(vault_id, target_uri)` (migration 039 + `init.sql`):
  the "scope by vault AND look up by endpoint" access pattern shared by BFS, the
  overview's induced-edge query, and the degree rollups now hits one index
  instead of forcing a single-column pick + per-row re-check.

Frontend wiring (same PR): `useFullGraph` → `/graph/overview` with a persistent
"Showing the N most-connected of M nodes" banner; `useNeighborhood` collapsed
from N per-node `/relations` round trips to a **single server-side BFS call**;
the client-side `bfsExpand` walker and its helpers were removed.

## 0.8.17 — 2026-06-17  *(fix — MCP access-guard errors get stable codes, not code=internal, #221)*

`check_vault_access` raises `ForbiddenError` / `NotFoundError` *outside* the
per-handler try/except blocks, so the central `call_tool` dispatch's last-resort
`except Exception -> code=internal` mislabeled every permission denial /
missing-vault reference on admin/access-gated tools (`akb_alter_table`,
`akb_drop_table`, `akb_grant`, `akb_vault_info`, …) as a 500-shaped `internal`
instead of the 4xx it is. The gate always worked (the call is rejected before any
side effect) — only the surfaced code was wrong.

New pure helper `exception_envelope(e)` in `app/util/errors.py` maps known
`AKBError` subclasses to their canonical codes (`ForbiddenError ->
permission_denied`, `NotFoundError -> not_found`, `ConflictError -> conflict`,
`ValidationError -> invalid_argument`); anything else stays `internal`. Living in
the error-shape module (no import-time side effects) keeps it unit-testable
without importing the MCP server. New `test_mcp_error_envelope_unit.py` +
`test_forbidden_permission_code_e2e.sh` (registered in the CI shell-e2e gate).
## 0.8.16 — 2026-06-17  *(feat — declarative unique keys + indexes on the table DDL tools, #215)*

`akb_create_table` accepts optional declarative `unique_keys` and `indexes`;
`akb_alter_table` gains `add_unique_keys` / `drop_unique_keys` / `add_indexes` /
`drop_indexes`. Declarative JSON only — `akb_sql` stays DML-only.
`check_constraints` (the rest of #215) ship in a follow-up PR.

- DDL primitives + a deterministic, schema-global-namespaced, `sha1`-disambiguated
  name generator (distinct column lists can never alias, e.g. `["a","b"]` vs
  `["a_b"]`); every identifier flows through `safe_ident` and index order is a
  closed `asc`/`desc` enum, so no raw caller input reaches a DDL string.
- Adding a unique key preflights existing rows for duplicates BEFORE the
  `ADD CONSTRAINT`; preflight + DDL + registry write share one transaction, so a
  violation rolls back **both** physical schema and registry. The preflight mirrors
  PostgreSQL `NULLS DISTINCT` (a row with any NULL key value never conflicts) so it
  is not stricter than the constraint it guards. Post-preflight races and
  schema-global name clashes surface as `invalid_argument` (422), not 500s.
- A duplicate column within one key/index, or a mixed-case column reference, are
  clean `invalid_argument` rejects rather than DDL 500s; referenced columns are
  stored under their canonical declared name, and a column rename/drop keeps the
  unique_key/index registry metadata consistent with the physical schema.
- A duplicate `INSERT` via `akb_sql` now returns a stable `unique_violation` code
  plus `pg_sqlstate=23505` (was the generic `sql_error` catch-all).
- Declared metadata is persisted on `vault_tables` (migration `037`, idempotent)
  and exposed via `list_tables`, `akb_vault_info`, the create/alter return dicts,
  and the hybrid-search metadata chunk. REST `CreateTableRequest` threads
  `unique_keys`/`indexes` (previously silently dropped).
- Tests: a DB-free unit suite (`test_table_constraints_unit.py`) plus a live e2e
  suite (`test_table_constraints_e2e.sh`, now in the CI shell-e2e gate) covering
  AC #1–#6/#10/#11, the `akb_sql` DDL boundary, NULLS-DISTINCT, single-TX
  atomicity, and the admin permission gate.

## 0.8.15 — 2026-06-17  *(fix — qdrant driver converts client errors to VectorStoreUnavailable, #207)*

The qdrant driver now wraps its client calls so a transient failure (network
drop, 5xx, `UnexpectedResponse`, gRPC error) surfaces as `VectorStoreUnavailable`
— matching pgvector/seahorse, so `SearchService._run_vector_search` labels a
qdrant outage `vector_store_unavailable` rather than a generic
`vector_store_error`, and the write path no longer leaks raw client exceptions to
the indexing worker. Applied to `ensure_collection`, `upsert_one`, `delete_point`,
and all three `hybrid_search` legs via a shared `_qdrant_errors` async context
manager. A `TypeError`/`ValueError` (a programming bug — e.g. a bad `qm.*`
argument) is re-raised unmasked rather than mislabelled as an outage; the
previously over-broad `ensure_collection` catch is narrowed the same way.
qdrant-only and pre-existing. New driver unit tests +
a live connection-failure check confirm the conversion.

## 0.8.14 — 2026-06-17  *(feature — vault filter extended to qdrant + seahorse)*

**#189 Phase 2 vault filter, now driver-agnostic.** The per-vault ACL search
path (filter the vector search by the user's accessible vault ids instead of
enumerating every accessible source id) previously only ran on pgvector. It now
works on **qdrant** and the three **seahorse** drivers too.

- **Capability flag, not a driver-name check.** `VectorStore.vault_filter_supported`
  (default False; each capable driver sets it True on its own class) replaces the
  hardcoded `driver == "pgvector"` in `search_service.vault_path_eligible`, the
  `vault_backfill` worker, and `/health`. Read via `getattr(..., False)` so an
  unknown driver is fail-safe (source-id path, never a wrong vault path).
- **qdrant:** writes `vault_id` on each point's payload, indexes it (KEYWORD),
  filters on it in `hybrid_search` under the exactly-one(vault_ids, source_ids)
  contract, and counts un-backfilled points via `count(IsEmptyCondition, exact=True)`
  — IsEmpty matches missing-OR-null; IsNull would miss pre-upgrade points that
  never carried the key (under-count → gate flips ready early).
- **seahorse (Coral REST / gRPC / Cloud):** `vault_id` column on the table schema
  + written on every upsert; filtered via a shared `vault_filter_sql` helper
  (`vault_id IN (…)`). The REST driver gates readiness on a `/data/scan` null
  count (fail-closed); gRPC/Cloud store + filter but stay gated (no count
  primitive) until a count is wired.
- **Backfill-worker fix:** a capable non-pgvector driver now gates `is_ready()`
  on its `vault_backfill_pending()==0` instead of latching ready immediately (the
  prior latch would have activated the vault path before existing points carried
  `vault_id`, under-fetching). pgvector same-instance keeps its server-side
  auto-join backfill.
- **Upgrade path for existing non-pgvector deployments:** reindex
  (`UPDATE chunks SET vector_indexed_at = NULL`) so the worker re-upserts every
  point *with* `vault_id`; until the null count hits 0 search stays on the safe
  source-id path (correct, just not the O(vaults) speedup). Production runs
  pgvector and is unaffected.
- Tests: new qdrant + seahorse(REST/Cloud) vault-filter unit suites; gRPC unit
  test extended (CI-only). NOTE: the seahorse drivers are unit-tested but not
  live-verified against Coral here — the `/data/scan` count shape should be
  confirmed against a live server before relying on seahorse auto-activation.
  (qdrant's `IsEmptyCondition` absent-key count IS live-verified against 1.18.2.)

## 0.8.13 — 2026-06-16  *(patch — search: zero-touch Phase 2 + retrieval fixes)*

Follow-ups that make the 0.8.12 search work correct and operator-free at scale.

**Zero-touch vault filter (#189 Phase 2 follow-up, #214):** the
`vault_filter_enabled` optimization no longer needs a manual
`scripts/backfill_vault_id.py` run or a hand-flipped flag. A `vault_backfill`
worker started in `lifespan` backfills `vault_id` onto pre-upgrade pgvector
points on startup (idempotent batches; same-instance via a server-side join),
and search self-activates the vault path only once it reports ready — until then
it transparently uses the source-id path (no under-fetch). The flag now defaults
**on**; the readiness gate makes that safe, and an explicit `false` still opts
out. Separate-instance pgvector gates readiness on the driver's NULL count
(== the script's "0 before flip" contract) instead of auto-filling. `/health`
gains `vector_store.vault_backfill {ready, applicable, null_remaining}`.

**HNSW under-fetch fix (#212):** filtered dense search now sets
`hnsw.iterative_scan = relaxed_order` + a larger `ef_search` inside the query
transaction, so a selective vault/source filter no longer post-filters a fixed
global top-`ef_search` down to a handful of rows (a selective query that
returned 1 hit now returns the full set).

**Web search UX (#213):** the results page requests a higher limit (25) and
replaces the alarming "Truncated" warning with a calm informational note —
semantic search returns the top matches, not an exhaustive count.

## 0.8.12 — 2026-06-16  *(minor — search: scale + safety (issue #189))*

Make `akb_search` scale and fail honestly at corpus scale.

**Phase 1 (safe, no migration):** the JSON-schema `limit` ceiling (50) is now
enforced server-side at the `search`/`grep` entry points (`clamp_search_limit`),
so a direct REST call or non-validating client can no longer pass an arbitrary
limit into the vector-store prefetch. Vector-store failures are no longer
swallowed into a silent empty result — `_run_vector_search` classifies them and
`SearchResponse` gains `degraded` / `degradation_reason` (vector-store outage,
seahorse filter-size overflow, or a downed sparse-encoder leg), surfaced through
REST + MCP and rendered in the web search UI.

**Phase 2 (vault-granularity ACL, pgvector, gated):** the candidate prefilter no
longer materializes every accessible `source_id` (O(corpus)) on each query. Each
vector point now carries its owning `vault_id`, and when `vault_filter_enabled`
is on (pgvector, no doc-level filter) search filters by the user's accessible
*vault* ids (a small set) instead — O(vaults). ACL in AKB is purely per-vault, so
this is correctness-equivalent (verified: flag-on == flag-off result parity).
Off by default; safe rollout is deploy → `scripts/backfill_vault_id.py`
(metadata-only, not a re-embed) → `/health vault_id_null_count` reaches 0 → flip
the flag. The `vault_id` column is added idempotently; new points populate it
automatically.

## 0.8.11 — 2026-06-16  *(minor — document identity: conditional `{slug}-{shortid}` + move/rename)*

Redesign document identity so duplicate-title creates and renames stop being
hostile, without giving up readable git paths. The `path` stays the identity
(`UNIQUE(vault_id, path)`); the `title` is a free, non-unique label.

**Create (Phase 1):** distinct human titles that normalize to the same slug no
longer collide — the clean `{slug}.md` is used when free, and a `-{shortid}`
(the doc's own uuid prefix) is appended **only on collision**. Empty/symbol-only
titles fall back to `untitled` instead of producing a bare `.md` dotfile, and
slug truncation no longer collides. No migration; existing paths and akb:// URIs
are unchanged.

**Move/rename (Phase 2):** new `akb_move` MCP tool changes a document's
collection and/or slug while keeping its identity and git history (`git mv`, so
`git log --follow` traces it). A new `resource_aliases` table (migration 036,
auto-applied) maps `old_ref → resource_id` (UUID, never path→path, so renames
never chain), and `find_by_ref` consults it so old akb:// URIs keep resolving;
graph edges and publications referencing the old URI are rewritten, and the doc
is re-chunked at the new path. `delete` cleans up the doc's aliases.

Validated by external best-practice research + adversarial multi-agent review +
an exhaustive 181-case audit + a multi-agent PR review (correctness, silent
failures, comments, test coverage). Coverage: unit 12, scenario e2e 34, the
existing e2e suites (mcp 88 / edit 37 / graph 29 / defensive 33 / security 63 /
pg_rbac 50 / probes 13), plus a 600-concurrent-create + concurrent-move
(300 / same-doc 60 / collision-merge 120 / race) stress — all 0 failed.

## 0.8.10 — 2026-06-11  *(patch — table create: reserved/duplicate column → clean 422, never 500)*

`POST /api/v1/tables/{vault}` returned a bare **500** when a create payload included a reserved column name (`id`/`created_at`/`updated_at`/`created_by`) or two same-named columns — a client contract violation surfaced as an opaque internal error. Two paths produced it: `_validate_column_name` raised a bare `ValueError` (not an `AKBError`, so the global handler missed it → FastAPI 500), and a duplicate column reached the DDL as an uncaught `asyncpg.DuplicateColumnError`. The reserved-reject gap dates to 0.3.6; it only began firing when a caller (reef) started sending an `id` column.

Now every reserved / duplicate / malformed / missing-`name` column on create (and the symmetric `alter_table` paths) returns a clean **422** with an actionable message, on both REST and MCP. Keystone: `ValidationError` now **IS-A** `ValueError`, so the existing `except ValueError` MCP handlers and `pytest.raises(ValueError)` guards keep classifying validation rejects correctly (`AKBError` stays first in the MRO → status stays 422). Adds `tests/concurrency/test_invariants_unit.py::test_p2_create_table_bad_columns_are_validation_errors` covering every create-422 vector plus the corrected-create-succeeds path. reef must drop the reserved `id` (it already has `reef_id`); AKB does not alias reserved columns by design.

Companion **frontend** fix (separate image): the table viewer referenced a table with a double-quoted identifier (`SELECT * FROM "reef_issues"`), which the akb_sql rewriter intentionally skips, so it was never resolved to the physical `vt_<vault>__<table>` → "relation … does not exist" even though the table + rows existed. The viewer now sends the bare short name (table names are `^[a-z][a-z0-9_]*$`, so a bare reference is always well-formed and gets rewritten).

## 0.8.9 — 2026-06-10  *(patch — register migration 035 in the runtime applier + guard test)*

Migrations run from an **explicit hardcoded list** in `_apply_migrations` (`app/db/postgres.py`), not by globbing the directory — a deliberate design so a steady-state boot runs zero DDL. 0.8.8 added `035_fix_wikilink_alias_edges.py` but **not** its entry in that list, so the migration shipped as a **no-op**: the file was in the image but never invoked, and the already-corrupted edges stayed corrupted on deploy.

This registers `035_fix_wikilink_alias_edges.py` so it actually runs, and adds `tests/test_migrations_registered_unit.py` — a guard that fails if any `0NN_*.py` migration file on disk is missing from the applier list (with a tiny documented allowlist for the two applied via init.sql). That guard would have caught the 0.8.8 omission in CI.

## 0.8.8 — 2026-06-10  *(patch — knowledge graph: wikilink-alias edge corruption + implicit-edge existence validation)*

Body-link extraction had **no handling for Obsidian wikilinks** `[[target|alias]]`. The greedy bare-`akb://` scan (`_AKB_URI_RE`) then swallowed the alias's first word onto the target — a References line like `[[akb://v/coll/decisions/doc/x.md|PWC Query Performance Optimization]]` produced the edge target `akb://v/coll/decisions/doc/x.md|PWC` (matching stopped at the first space). One bug, two symptoms:

- **Relations panel / `akb_relations`** returned the malformed URI, so "related to" navigation built a broken `…/x.md%7CPWC` link to a non-existent doc.
- **Graph drew no edges** — the corrupted target matched no document node, so every body-derived edge was silently un-drawable. A vault whose only relations were wikilinks showed all nodes, zero edges.

Three-part fix:

1. **Parser** (`extract_markdown_links`): added a wikilink matcher `[[target|alias]]` that keeps only the target (alias is display text), and tightened `_AKB_URI_RE` to stop at `|`, `[`, `]` so the bare-URI fallback can no longer absorb an alias or a closing `]]`.
2. **Existence validation** (`_store_edge`): the implicit extraction path now validates the target **exists** before storing — via the *same* `_resource_exists` primitive the explicit `akb_link` path uses (the two paths differ only in policy: `akb_link` returns `NOT_FOUND`, extraction silently skips). An implicit edge to a non-existent resource can never be drawn and only pollutes the graph; previously the URI branch skipped this check, which is how the malformed targets persisted. *Note:* a frontmatter `depends_on` / `related_to` (or body link) whose target does not yet exist is now dropped rather than stored as a dangling edge — a deliberate forward-reference is re-materialized on the next index after the target is created.
3. **Migration 035** (`035_fix_wikilink_alias_edges.py`): repairs rows already persisted — for each edge whose `target_uri` contains `|`, strips to the real target and, if that target resolves, re-inserts the corrected edge (ON CONFLICT DO NOTHING) and drops the corrupted row; orphans whose cleaned target doesn't resolve are dropped. Idempotent.

### Tests
`tests/test_kg_extract_links_unit.py` gains wikilink coverage: akb:// + alias strips to the clean URI (and asserts no alias fragment leaks), path + alias, alias-less `[[…]]`, the exact historical "stopped at the space" failure shape, bare-scan dedup, and a wikilink inside a code span staying ignored.

## 0.8.7 — 2026-06-10  *(minor — Keycloak SSO: cross-origin companion-app post-login redirect allowlist)*

A single AKB backend can act as the identity owner for a small family of first-party apps on **different origins** (e.g. reef at `reef-<slug>.<domain>` alongside akb's own `akb-<slug>.<domain>`), each delegating to the *same* tenant Keycloak client instead of registering its own. The blocker was that the SSO post-login redirect was a **single per-instance** `keycloak_post_login_path`: the callback always bounced the one-time code to that one same-site path, and `_safe_redirect_path()` collapsed any cross-origin redirect (open-redirect guard). So akb's own SPA and a companion app could not both complete SSO — they fought over one global path, and pointing `keycloak_post_login_path` at the companion's absolute URL (the earlier workaround) just broke akb's own SPA instead.

New optional setting **`keycloak_post_login_allowed_origins`** (list, default empty) lifts this **per request** without weakening the open-redirect guard:

- A companion app starts SSO via `GET /auth/keycloak/login?redirect=<absolute-URL-on-an-allowlisted-origin>`; the callback delivers the one-time `code` straight to that URL (origin + path + its own query preserved). It then exchanges the code server-side via the existing `POST /auth/keycloak/exchange` — same single-use, ≤60s-TTL guarantees as the akb-SPA path, now delivered to a vetted origin.
- akb's own SPA (a same-site `redirect` path) is unchanged: code goes to `keycloak_post_login_path?code=&redirect=<safe path>`.
- **Empty list ⇒ identical to before.** No origin can ever receive the code; behaviour is 100% the pre-existing same-site flow.
- **Open-redirect protection preserved.** Any redirect whose origin is not explicitly listed — absolute URLs, scheme-relative `//host`, and `https://trusted@evil.com` userinfo spoofs — collapses to the safe same-site path. Origins match as `scheme://host[:port]`.
- **Re-validated at delivery.** The origin is checked at `begin_login` *and* again in the callback, so a config change during the ≤10-min flow window can only ever tighten where the code goes; flow-state values are never trusted blindly.
- No new trust in the companion: it still stores no Keycloak client/secret/realm — identity stays owned by AKB.

This supersedes the "point `keycloak_post_login_path` at the companion's absolute URL" workaround, which could satisfy only one origin per instance.

`backend/app/api/routes/auth.py` gains `_normalize_origin` / `_allowed_companion_origin` / `_with_query_param` / `_post_login_target`; `keycloak_login` and `keycloak_callback` route through them. `backend/app/config.py` adds the setting (default empty). `config/app.yaml.example` and `docs/designs/keycloak-oidc/00-overview.md` document it.

### Tests
`tests/test_keycloak_redirect_unit.py` (new, 21 cases, no DB) pins the allowlist gate and the open-redirect guard: origin normalization (host lowercasing, port retention, non-http rejection), the userinfo-spoof rejection even when the trusted origin is listed, empty-list ⇒ same-site for every input, listed-origin code delivery with existing query preserved, and unlisted/absolute/scheme-relative collapse to the safe path.

## 0.8.6 — 2026-06-08  *(patch — GET document: read body at the row's current_commit, not floating HEAD (E03 read-side race))*

`GET /documents/{vault}/{id}` (`akb_get`) assembled its response from **two unsynchronized reads**: the body via `git.read_file(vault, path)` — which reads the *floating vault HEAD* — and `current_commit` from the DB row. Under concurrent updates to the **same** document, a writer could advance git HEAD and the DB row between those two reads, so a single response carried a `content` and a `current_commit` belonging to **different writers** (the "E03" symptom: body ↔ current_commit disagree).

Reproduced against the live cluster: at quiescence the two always agree (writes are correctly serialized by the PG path-lock + git vault-lock, so there is no persistent divergence and no data loss), but **during** a 20-writer / 6-reader hammer ~44% of GET responses were internally inconsistent.

Fix: `document_service.get` now reads the body **at `row["current_commit"]`** instead of HEAD, so the `(content, current_commit)` pair is consistent by construction (and semantically correct — `current_commit` is the document's version pointer, whereas HEAD is vault-wide and can even point at another document's commit). A NULL `current_commit` on legacy rows falls back to HEAD inside `read_file`, so there is no behavior change for un-pinned documents.

This is a *read-path* fix; it does not touch the (correct) write serialization. The earlier read-path hypotheses (repo caching, bare-vs-worktree ref divergence) were ruled out — the real cause was the non-atomic two-source assembly in `get()`.

### Tests
`tests/test_document_hash_contract_unit.py` gains `test_document_get_reads_body_at_current_commit_not_head`, which asserts `read_file` is invoked with the row's `current_commit` (a revert to the HEAD read fails it). Verified end-to-end with a concurrent read/write harness against the deployed cluster: inconsistent GETs dropped from ~44% to 0.

## 0.8.5 — 2026-06-08  *(patch — table create: clean 422 for over-long PG identifiers instead of an opaque 500)*

Creating a table whose PostgreSQL identifier `vt_<vault>__<table>` would exceed PostgreSQL's 63-byte `NAMEDATALEN` limit failed with an **opaque HTTP 500**. The over-long name passed table creation but tripped `role_sync._is_safe_pg_table_name` during the in-transaction `GRANT`, which `raise`d `ValueError("unsafe pg_table_name … refusing grant")` deep in the stack. Found by a concurrency test (E08) whose long ephemeral vault name (`prod-conc-…`, 27 chars) + long table name (32 chars) produced a 64-char identifier — exactly one byte over.

The safety check is **correct and stays** — PG *silently truncates* identifiers past 63 bytes, so granting on a truncated `vt_*` name risks a truncation-collision where a privilege lands on the wrong table. We must refuse, not truncate.

What changed is *where* and *how* it's reported:

- `table_service.create_table` now pre-validates the identifier length immediately after deriving `pg_table_name(...)` and **before any DDL**, raising `ValidationError` (HTTP **422**) with a message that names the offending identifier, its length, the limit, and which name (vault or table) to shorten.
- The sibling name-shape check (the `_TABLE_NAME_RE` guard) was likewise raising a bare `ValueError` → 500; it now raises `ValidationError` (422) too, so every malformed-name rejection is a clean 4xx.
- The 63-byte bound is now a single named constant `table_data_repo.PG_IDENT_MAX_LEN`, consumed by both the new pre-check and `role_sync`'s defense-in-depth guard (no more magic `63` in two places).
- **MCP transport:** `ValidationError` is an `AKBError`, not a `ValueError`, so the `akb_create_table` handler's `except ValueError` would have let these rejections fall to the dispatch catch-all as `code="internal"` instead of `invalid_argument`. The handler now catches `ValidationError` (→ `invalid_argument`) and `ConflictError` (→ `conflict`, previously also mis-coded `internal`), keeping the error caller-actionable for agents.

### Tests
`tests/test_table_identifier_unit.py` pins the constant and the 63/64-byte boundary math. `tests/test_table_name_length_unit.py` exercises `create_table` with a fake pool: the exact E08 trigger returns 422 **and** never reaches `create_dynamic_table`, a 63-byte identifier passes the guard (off-by-one fence), and a malformed name returns 422 (not 500) — all CI (no DB). `tests/test_mcp_e2e.sh` §11 asserts the over-long name comes back as `invalid_argument` over the real JSON-RPC transport (post-deploy).

## 0.8.4 — 2026-06-07  *(patch — agent-memory: user_id-keyed vaults + Claude Code SessionEnd reasons)*

Two fixes to the agent-session lifecycle surface (`/api/v1/agent-sessions/*`) that together made the `akb-claude-code` lifecycle plugin unusable for a large class of users. Both were confirmed against a live deployment before the fix.

### 1. Non-ASCII usernames could not provision a memory vault
`sanitise_username()` NFKD-folds to ASCII and rejects an empty result, so an all-CJK username (e.g. `한병전`) raised `username cannot be safely slugified` and **every** `SessionStart` returned `422` — the user never got a memory vault at all.

The memory vault name is now keyed on the immutable `user_id` (a UUID, always a valid slug) via `memory_vault_name(user_id)` instead of the mutable, possibly-non-ASCII username. Consequences:

- Works for any username, including all-CJK.
- The name never drifts when a user later changes username / display_name / email. The human-readable identity moved to the vault **`description`** (`_memory_vault_description`), which is refreshed from the current profile on every `SessionStart`.
- **Back-compat:** `ensure_memory_vault` / `_resolve_memory_vault` probe the pre-migration `agent-memory-{slug(username)}` name and **adopt** an existing vault rather than orphaning it — so vaults provisioned under the old scheme keep working with no data migration. Adoption is **owner-scoped** (`owner_id = user_id`): distinct usernames can slugify to the same legacy name, so the name alone is not proof of ownership — a legacy vault owned by someone else is ignored and the user gets their own canonical vault.

### 2. Claude Code SessionEnd `reason` values were all rejected
`EndRequest.reason` only accepted the neutral cross-harness set (`completed`/`aborted`/`error`/`window_close`/`user_close`/`stop`), but Claude Code emits `clear`/`logout`/`prompt_input_exit`/`bypass_permissions_disabled`/`other`/`resume`. The plugin forwards the hook reason verbatim, so **every** `SessionEnd` returned `422` and no `recap.md` was ever written.

`reason` now accepts the Claude Code values verbatim too — mirroring how `source` already accepts Claude Code's raw `SessionStart` values — so a plugin needs no client-side mapping table. Unknown reasons are still rejected (`422`).

### Tests
`backend/tests/test_agent_sessions_e2e.sh` gains coverage for both: Claude Code reasons accepted (§12) and CJK-username provisioning + user_id-keyed vault + description label (§13). Full suite: 37 passed.

## 0.8.3 — 2026-06-06  *(patch — pgvector bootstrap: commit `CREATE EXTENSION` before codec registration on the shared-main-pool path)*

Semantic search silently returned empty on a **fresh shared-PG deployment** (`vector_store_driver: pgvector` with a blank `vector_url`, i.e. the pgvector index lives in the main application DB). Every search logged `vector hybrid_search failed (unknown type: public.vector); returning empty` and the indexing worker could never drain — chunks stayed `vector_indexed_at IS NULL` forever.

### Root cause

`PgvectorStore.ensure_collection()` ran `CREATE EXTENSION IF NOT EXISTS vector` and then registered the pgvector binary codec (`register_vector` → asyncpg `set_type_codec('vector', …)`) **inside the same uncommitted transaction**. asyncpg's codec introspection cannot resolve a type created by an as-yet-uncommitted `CREATE EXTENSION`, so it raised `ValueError: unknown type: public.vector`. That `ValueError` is not an `asyncpg.PostgresError`, so it escaped `ensure_collection`'s except clause and surfaced at every `hybrid_search`.

#117 (0.7.4) fixed this for the **separate-DSN** pool mode by bootstrapping the extension on its own committed connection in `_pool()` before building the codec-registering pool — but the **shared-main-pool** path (`dsn is None`) never gets that pre-commit, and #117 assumed the same-transaction create was visible to the codec. It is not. The bug only triggers on a DB where the extension has never been created, so existing installs (extension already present) never saw it; the first real exercise of the fresh-shared-pool path was a demo PVC-wipe reset.

### Fix

`ensure_collection()` now issues `CREATE EXTENSION IF NOT EXISTS vector` as a **committed (autocommit) statement before** opening the schema-build transaction, so the `vector` type is resolvable when the codec registers. Idempotent and a no-op once the extension exists; covers both pool modes.

### Verification (and a caveat on the test)

Validated against the actual failing environment — a full demo PVC-wipe **reset → seed → search** cycle on the deployed backend: after the fix the lifecycle logs `Vector store schema ensured (eager init)` (previously `eager init failed: unknown type: public.vector`), the `vector` extension is created with no manual step, and all chunks index (`vector_indexed_at` drains to 0) so search returns hits.

Note this manifestation **does not reproduce in isolation**: running `test_pgvector_ext_bootstrap_e2e.py` against a fresh `pgvector/pgvector:pg16` DB — and even a faithful replica of the backend's pool lifecycle (`min_size=2`, `init.sql` warm-up, real queries, identical asyncpg/pgvector pins) — passes on the *pre-fix* code too. The deployed trigger is almost certainly the lifespan eager-init racing the embed workers to be the first `ensure_collection` caller, which a single-threaded test can't recreate. The pgvector e2e tests are now wired into CI (`pgvector-e2e` job in `backend-pytest.yml`) as general bootstrap hardening for the #117-class scenarios, but they are **not** a gate for this concurrency-specific manifestation — that is covered by the deploy-time reset-cycle check above.

## 0.8.2 — 2026-06-06  *(patch — bulk migration: `VectorStore.upsert_batch`, REST seahorse-db multi-line JSONL, resume + per-row fallback)*

`scripts/migrate_pgvector_to_seahorsedb.py` was the bottleneck for any operator moving a real-sized vault from pgvector to a self-hosted Coral. 0.7.9's script issued one `upsert_one` per chunk — fine for the first 65 rows we tested with, painful at 350 k. This release routes the script through a new Protocol-level batch path and adds the operational surface every bulk migration actually needs: a checkpoint file so a connection drop doesn't restart from zero, and a per-row fallback so a single transient batch failure doesn't cost a few hundred chunks.

### What ships

**`VectorStore.upsert_batch(chunks, *, conn=None)`** — new Protocol method (`backend/app/services/vector_store/base.py`). Drivers with a native batch shape override; drivers without it delegate to `loop_upsert_batch(self, chunks)`, which is the obvious N-calls-of-`upsert_one` fallback factored into a helper so each driver doesn't paste the same six-line loop.

**`ChunkUpsert` dataclass** — frozen-shape input to `upsert_batch`, mirroring `upsert_one`'s kwargs one-for-one. Adding a column to `upsert_one` means adding it here too; the two methods don't get to drift on what a chunk *is*.

**REST seahorse-db driver (`seahorse_db.py`) — specialised `upsert_batch`**. Builds a single `\n`-joined JSONL body and ships it in one `POST /v2/tables/{name}/data`. Coral's `insert_jsonl_bytes` runs the body through `arrow_json::ReaderBuilder.with_batch_size(reader_batch_size)` (64 by default) and dispatches the resulting record batches segment-by-segment with the eight-way concurrency in `coral/src/ingest/application/insert/dispatch.rs`. Net result: ~`len(chunks)/64` Kafka WAL appends per call instead of one per chunk, and a single HTTP round trip instead of one per chunk. A shared `_record_dict` helper is the single source of truth for the JSON record shape, so `upsert_one` and `upsert_batch` can't drift on column names, sparse encoding, the signed-i64 PK label, or the `dense=None` refusal.

**Fallback `upsert_batch` on the other four drivers** — `pgvector`, `qdrant`, `seahorse-cloud`, `seahorse-db-grpc`. Each does the trivial `await loop_upsert_batch(self, chunks)`. No behaviour change versus 0.8.1; the point is that the Protocol now declares the method everywhere and callers can use it without an `isinstance` narrowing.

**Migration script — `scripts/migrate_pgvector_to_seahorsedb.py`**.
- Switches from per-row `upsert_one` to `upsert_batch` with `ChunkUpsert` payloads.
- New `--progress-file <path>` (default `/tmp/akb-migrate-progress.txt`). After every batch the script writes the last shipped `chunk_id` (UUID) via atomic tmp-rename. On startup it reads the file and resumes with a `chunk.id > <stored UUID>` filter on the same `ORDER BY c.id ASC` cursor. The cursor ordering changes from `c.created_at, c.id` to `c.id` only so the resume gate is unambiguous on chunks that share a timestamp. Pass `--progress-file ''` to disable.
- New `--checkpoint-every <N>` (default 2 048) to tune the checkpoint cadence.
- When `upsert_batch` raises (the Writer's `batch_insert_via_catalog` returns 503 under sustained load with non-trivial frequency — we measured ~0.15 % of batches on the dogfood stack), the script now falls back to per-row `upsert_one` for the failed batch instead of abandoning the entire 256 chunks. Each row gets its own attempt; failures are reported per `chunk_id`. Slow on the failure path, correct on every row.

### Where this matters

Pgvector users will not see a behaviour change in normal API traffic — `embed_worker` and the search path still use `upsert_one` / `hybrid_search`. The migration script is the only caller of `upsert_batch` in this release; other call sites (an internal reindex task, a future bulk-import endpoint) can adopt the same path without further driver changes.

### What's deliberately out of scope

Native `upsert_batch` for `pgvector`, `qdrant`, and `seahorse-cloud` (a single INSERT VALUES, a single `points_batch`, a single bulk POST respectively). The fallback is correct; native batch is a measurable throughput win on each backend and is queued as a follow-up, but landing five native batch shapes alongside the contract change would have made this release substantially riskier than the actual win it delivers.

The "SeahorseDB has no PK-aware upsert" caveat is real and now appears in the per-row fallback's docstring: if the failing batch had already landed partially on the Writer before raising, the per-row retry can produce duplicates (Coral's `drop_duplicate_primary_key_rows` only dedups *within* a single record batch). The operational pattern of "new target table per dogfood rerun" — which we used throughout the 35 k-chunk validation — sidesteps this; the alternative ("silently lose 256 chunks per transient 503") is worse than the duplicate risk.

### Verification

- `scripts/check.sh` — green.
- The existing 25-scenario `tests/test_hybrid_search_e2e.sh` covers the REST `seahorse-db` driver including `upsert_one`; the new batch path uses the same `_record_dict` and the same wire format, so the end-to-end behaviour is unchanged. A dedicated batch e2e is queued with the native-batch follow-up so they ship together.
- Existing unit tests stay green: `test_seahorse_db_grpc_unit.py` (31 tests), `test_sparse_weight_convention.py` (6 tests).

### Files

- `backend/app/services/vector_store/base.py` — `ChunkUpsert` dataclass, `loop_upsert_batch` helper, Protocol `upsert_batch` declaration.
- `backend/app/services/vector_store/seahorse_db.py` — specialised `upsert_batch`, shared `_record_dict`.
- `backend/app/services/vector_store/pgvector.py`, `qdrant.py`, `seahorse_cloud.py`, `seahorse_db_grpc.py` — fallback `upsert_batch` delegating to `loop_upsert_batch`.
- `backend/scripts/migrate_pgvector_to_seahorsedb.py` — batch path, checkpoint resume, per-row fallback, `--progress-file` / `--checkpoint-every` CLI.

### Deployment scope

This release does not migrate existing installations to another vector driver.
Select and validate the driver explicitly before changing deployment configuration.

---

## 0.8.1 — 2026-06-06  *(patch — compliance-grade audit log, producer-only, off by default)*

AKB now emits a structured, append-only, hash-chained **audit log** and
(optionally) hands the daily rolled file off to a WORM object-storage
bucket. AKB is a *producer*: it does not store, query, or retain audit
data. Off by default; enable with the new `audit:` config section.

### Why producer-only (the design, recorded here deliberately)

AKB is delivered to customer sites. In that setting the customer's
security org already runs a SIEM (Splunk / QRadar / ArcSight / Elastic /
Chronicle) and owns retention, WORM, query, and correlation under *its
own* compliance regime. The dominant and correct pattern for delivered
software is **"produce, don't own"**: the vendor emits a faithful,
complete, tamper-evident audit stream in a standard place/format and the
customer's audit system scrapes it. An AKB-side audit store/query/
retention tier would be redundant infrastructure the customer doesn't
want (it fragments their single pane of glass) and would wrongly impose
our retention policy over theirs.

What a producer still owns — because the customer cannot retrofit it:

- **Completeness** — no lost events, no events for actions that didn't
  happen. Captured at the source.
- **A durable handoff buffer** so a collector/bucket outage doesn't lose
  events.
- **A standard format** the SIEM can parse.
- **Tamper-evidence at the source** so the customer can *prove* to its
  auditor that what it scraped is complete and unaltered.

### Alternatives considered and rejected

- **Transactional outbox (in-tx with the domain write).** The existing
  `events` outbox binds an event to the PG transaction. But an AKB write
  already spans PG + git + vector store + S3 and is *not* globally
  atomic — PG is the authority and the rest reconcile around it. A strict
  in-tx audit outbox would hold the audit line to a *stronger* consistency
  standard than the domain operation itself has, for the sake of one rare
  edge (commit-then-crash-before-log). Not worth the machinery, so the
  model is uniform **best-effort post-operation append** for reads and
  writes alike.
- **Kafka backbone / Debezium → Kafka.** A good *transport* upgrade for
  multi-sink fanout, but it's a bus, not a system of record: it solves
  neither atomicity (front) nor immutability (back), and mandating a Kafka
  cluster raises the floor for self-host OSS users. Left as a possible
  future sink driver, not a dependency.
- **A separate audit PG instance.** Only meaningful if AKB owned the
  query/system-of-record tier — which the producer model gives to the
  customer's SIEM. A second PG that isn't in the domain transaction buys
  nothing over a file in terms of atomicity, so it's dropped.
- **A vendor-side 3-tier WORM/query stack.** Same reason — that's the
  customer's job.

The capture point is the **Kubernetes audit-backend pattern**: log at the
API layer (the MCP `_dispatch` chokepoint), not per-service, so one
instrumentation point covers every read and write uniformly. Per-action
verbosity follows K8s "levels" — reads are logged at *Metadata* level
(who/verb/target, no bodies) and can be turned off (`audit.log_reads`);
state-changing calls are always logged.

### What ships

- `backend/app/services/audit_log.py` — the producer. `record()` /
  `record_tool()` (best-effort, never raise into the caller),
  `verify_chain()` (operators/SIEM prove integrity), and a background
  uploader.
  - **Hash chain + per-file seq.** Each line carries a monotonic `seq` and
    `h = sha256(prev_h ‖ canonical(line))`; a dropped/altered/re-ordered
    line breaks the chain. The chain re-seeds from the on-disk file on
    restart so it survives a pod bounce.
  - **Manifest on handoff.** Each uploaded day object gets a sibling
    `*.manifest.json` (line count, first/last seq, file digest, chain
    head) so completeness and integrity are checkable from the bucket
    alone.
  - **Local file lifecycle.** Day 0 append → day ≥1 upload to bucket →
    day ≥`local_retention_days` (default 2) prune the local copy, **but
    only after a confirmed upload**. A bucket outage accumulates files
    locally and warns; it never deletes un-uploaded audit.
- `backend/app/config.py` — new nested `audit:` section (`AuditSettings`):
  `enabled`, `log_dir`, `log_reads`, `bucket`, dedicated S3 credentials
  (`endpoint_url` / `access_key` / `secret_key` / `region`),
  `upload_interval_secs`, `local_retention_days`. Nested (not flat
  `audit_*`) so the surface can grow — redaction, per-action levels,
  signing keys, syslog/webhook sinks — without littering the top level.
- **Credential isolation.** The handoff uses a *dedicated* audit-storage
  credential when set, falling back to the system S3 connection only for
  convenience. The recommended posture is a **write-only** key
  (PutObject, no Delete) on a separate Object-Lock account: AKB never
  deletes bucket objects (only the local buffer is pruned), so a
  compromise of the app's primary S3 key cannot rewrite or erase the
  trail. boto3 client construction is centralised in
  `s3_adapter.make_client()` so the file store and the audit store build
  clients identically.
- `backend/mcp_server/server.py` — `call_tool` resolves the actor once,
  passes it to `_dispatch`, and audits both the success and the
  last-resort error envelope. `_get_user` audits `auth.denied` when a
  presented credential is rejected (no token material recorded).
- `backend/app/services/lifecycle.py` — `audit_log.init()` seeds the
  chain at startup; the uploader starts only when `audit.bucket` is set
  (file-only mode still writes the stream for a co-located shipper to
  tail). Stopped in `stop_workers`.
- `backend/app/main.py` — `/health` gains an `audit` block (enabled, dir,
  today's file, seq, bucket, pending-upload count).
- `backend/tests/test_audit_log.py` — unit tests: append + schema, seq
  monotonicity, hash-chain verify + tamper detection, restart re-seed,
  read-skip when `log_reads=false`, write-always-logged, never-raises on
  an unwritable dir, and the upload/prune lifecycle (with a fake S3).
- `config/app.yaml.example` — documented (commented) `audit:` section.

### Not yet covered (follow-ups)

- REST `/auth/login` success/failure is not yet audited — auth events that
  flow through MCP tools are captured at dispatch, but the REST login
  route is a separate entry point. Tracked for a later pass.
- Sink drivers beyond `file` + S3 handoff (syslog/CEF, webhook, OTLP) are
  designed for but not implemented; the `audit:` section is shaped to
  grow into them.

## 0.8.0 — 2026-06-06  *(minor — `seahorse-db-grpc` driver, opt-in gRPC sibling of `seahorse-db`)*

A second SeahorseDB driver that talks gRPC to the same Coral coordinator (port and config are shared with `seahorse-db`; only the wire format differs). Opt-in via `vector_store_driver: seahorse-db-grpc`. The REST `seahorse-db` driver remains the documented production path; the gRPC variant is shipped as `experimental` until it clears its own QPS / recall benchmark.

### Why

0.7.7's release notes called out two real bugs we caught only because the wire happened to be JSON — i64 overflow on the PK column (`arrow_json::Decoder` rejects unsigned > 2^63 - 1 with a generic 500) and double-IDF/double-saturation on BM25 sparse weights. Both were client bugs, but the i64 surface is a JSON-parsing artifact. Typed gRPC (protobuf int64 for the PK, Arrow IPC for streamed search results, explicit message types for the dense and sparse legs) makes the type contract obvious at the wire boundary instead of letting "any uint64 value" reach Coral as untyped JSON. The intent is not to retire the REST driver — it works — but to give operators a transport with stricter typing on the same backend.

### What ships

- `backend/app/services/vector_store/seahorse_db_grpc.py` — new driver, ~470 lines.
- `backend/app/services/vector_store/_seahorse_common.py` — `chunk_id_to_label`, `encode_sparse_string`, `validate_uuid_for_sql`. Shared by both `seahorse_db.py` (REST) and `seahorse_db_grpc.py` (gRPC); the REST driver re-exports them under their old underscore names for backwards compatibility within this package.
- `backend/tests/test_seahorse_db_grpc_unit.py` — 31 mock-based unit tests covering protobuf wire shapes for every Protocol method, Arrow IPC decode round-trip, SQL-injection guards on `delete_point` and `hybrid_search`'s `source_id` filter, and CRUD parity with the REST driver.
- `backend/tests/test_sparse_weight_convention.py` — cross-driver regression. Parametrised over every value in `vector_store_driver`'s Literal; fails if the encoder's `_use_raw_weights()` flag doesn't match a deliberately-declared `_EXPECTED` table. Caught the gRPC driver's silent inheritance of 0.7.7's bug before merge.
  - Five Protocol methods:
    - `health` → `HealthService.Check`
    - `ensure_collection` → `TableService.GetTable` + `CreateTable` (typed `CreateTableSpec`; no Arrow IPC schema bytes needed)
    - `upsert_one` → `IngestService.InsertJsonl` (same JSONL bytes the REST driver ships — keeps the 0.7.7 signed-i64 label fix and the raw-mode BM25 fix shared at the encoder level)
    - `delete_point` → `IngestService.DeleteTableData`
    - `hybrid_search` → `QueryService.HybridSearch` (server streaming; chunks are Arrow IPC stream bytes decoded with pyarrow)
  - Sparse + label helpers (`_chunk_id_to_label`, `_encode_sparse_string`, `_validate_uuid_for_sql`) are imported from `seahorse_db.py` so encoder bugs fixed in one place don't drift between drivers.
- `backend/app/services/vector_store/_grpc/proto/coral/**` — vendored Coral `.proto` files and `grpc_tools.protoc`-generated stubs. Source pinned at SeahorseDB monorepo commit `e1364f27`. Regeneration procedure documented in `_grpc/README.md`.
- `backend/app/services/vector_store/factory.py` — new `elif driver == "seahorse-db-grpc":` branch that reuses the existing `seahorsedb_*` settings (same Coral, same port, same auto-create flag).
- `backend/app/config.py` — `vector_store_driver` Literal extended with `"seahorse-db-grpc"`.
- `backend/pyproject.toml` — three new runtime deps:
  - `grpcio==1.81.0` (the floor `grpc_tools.protoc` 1.81 emits in generated `_pb2_grpc` files)
  - `protobuf==6.33.6` (inside grpcio 1.81's `>=6.33.5,<7.0.0` range)
  - `pyarrow==22.0.0` (decode `ResultStreamChunk` Arrow IPC bytes)

### Wire details worth remembering

(All discovered during local validation; recorded here so the next reader doesn't have to rediscover them.)

- `CreateTableRequest.table` is `CreateTableSpec`, **not** `TableInfo` — so the schema can be described column-by-column in proto-native form and an Arrow IPC schema-bytes payload is not required.
- `DenseVectorSearchConfig.vectors` is `repeated FloatVector` (not wrapped in `DenseQueryVectors`); `SparseVectorSearchConfig.vectors` is `repeated string`. The wrapper messages exist in the proto but only inside `VectorQuery`, not inside the SearchConfig path.
- `FusionConfig.parameters` carries the RRF `k`. The REST driver pins `k=60`; the gRPC driver does the same via `FusionParameters(k=60)`. Leaving it as the server default silently shifts fused ordering vs the REST stream.
- BM25 `SparseSearchParameters` and `SparseMetadata` are sent together. Coral returns `INVALID_ARGUMENT "BM25 parameters (k/b) require N, avgdl, and df metadata"` if you send parameters without metadata. The driver mirrors the REST driver's "send metadata only when stats + query tokens exist" gate, which is an asymmetry that affects both drivers when the corpus stats haven't loaded — flagged as follow-up.

### Verification

- Local Coral (port 53286) — each Protocol method individually exercised; round-trip with create / health / upsert (one row, then five rows) / hybrid search returning Arrow-decoded hits / delete.
- `test_hybrid_search_e2e.sh` — full 25 scenarios against a backend whose `vector_store_driver` was flipped to `seahorse-db-grpc`. Pass: 25 / Fail: 0. Same result the REST driver gets on the same harness.
- `bash scripts/check.sh` — green. The generated stubs are excluded from ruff via `pyproject.toml`'s `extend-exclude` since they're vendored, not hand-written.

### Caveats

- **Experimental**: not yet a recommended production driver. Use `seahorse-db` (REST) unless you have a measurement that says otherwise. QPS / recall benchmark against the REST driver is queued as the next follow-up.
- **CI does not exercise the gRPC path** — no live Coral in CI. The driver's import-time correctness and the unit tests under `backend/tests/test_seahorse_db_grpc_unit.py` (also in this release) are what CI catches; end-to-end behaviour relies on the local 25-scenario run an operator does before flipping the production config.
- **BM25 metadata asymmetry** (pre-existing, also in REST): both drivers send `parameters` whenever a search runs, but `metadata` only when `bm25_stats` has populated values. On a fresh corpus where `total_docs == 0` Coral will reject the hybrid search until the stats catch up. Filed as a follow-up to fix in both drivers.
- **Three new runtime deps** raise the wheel size for everyone, not just gRPC users. We considered an optional dep group (`pip install akb[seahorse-grpc]`) and decided against it: AKB ships and is run as a container image, and ~50 MB inside Docker is not a meaningful constraint. The "extra failure mode if deps are missing" argument we initially gave for landing them as required is weaker — a `try: import grpc` in the factory branch would handle that in three lines. Revisit if a non-container distribution emerges; until then the call is "we don't gate wheel size for non-container users", said out loud.

### Mid-merge design review — what it caught

Before merging, an independent reviewer walked the week's changes (0.5.x → 0.8.0 working tree) and flagged two real issues that this section now reflects.

**Blocker — the gRPC driver inherited 0.7.7's bug.** `sparse_encoder._use_raw_weights()` was a literal equality check against the string `"seahorse-db"`; the new `"seahorse-db-grpc"` driver fell through to the pre-baked branch (saturated TF × IDF), which is exactly the double-IDF/double-saturation shape 0.7.7 fixed for the REST driver. The 25-scenario hybrid e2e still passed because RRF fusion with a healthy dense leg masks BM25 weight drift unless the test set is specifically engineered to surface it (ours isn't, yet). Fixed by switching the gate to a frozenset (`_RAW_WEIGHT_DRIVERS = {"seahorse-db", "seahorse-db-grpc"}`), and added `backend/tests/test_sparse_weight_convention.py` — a `typing.get_args`-driven regression that fails the moment the `vector_store_driver` Literal grows a value not declared in the test's `_EXPECTED` convention table. Next time a Coral-family transport lands, the contributor either declares its BM25 convention out loud or the test goes red on PR.

**Hygiene — load-bearing cross-file private import.** The gRPC driver was reaching into `seahorse_db.py` for `_chunk_id_to_label`, `_encode_sparse_string`, and `_validate_uuid_for_sql`. Pragmatic, but it made the REST driver both "a driver" and "the home of shared helpers", which is the separation-of-concerns violation 0.7.0's seahorse-cloud / seahorse-db split was supposed to enforce. Promoted the three helpers to `backend/app/services/vector_store/_seahorse_common.py`; both drivers now import them from the same first-class module. No behaviour change, but the contract is now public-to-this-package instead of "please don't break me".

**Acknowledged but deferred** (filed as follow-ups, not blockers for this release):

- The `_use_raw_weights()` frozenset is still the wrong shape architecturally; the cleaner fix is to put `sparse_weight_convention` on the driver class (or the Protocol) and have the encoder ask the driver, not the settings. Doing it now would change every driver implementation; doing it next release lets us measure the gRPC variant first.
- `seahorse-db-grpc` could have been a `seahorsedb_transport: rest|grpc` flag on a single `seahorse-db` enum value instead of a separate enum entry; that would have moved the choice off the driver-factory axis. Worth considering before a third Coral transport (Arrow IPC streaming ingest, eventually).
- 0.7.0's split was completed at the wrong altitude — sparse weight ownership ended up on the wrong side of the seam. 0.7.7 plumbed driver-awareness *backwards* into `sparse_encoder` to compensate, and 0.8.0 now leans on that workaround. The next time we touch this area, the goal should be to move BM25 convention ownership onto the driver and stop the encoder from reading config.

### Deployment scope

The gRPC driver is opt-in; existing installations are not migrated by this release.
The experimental status and validation limits above apply.

---

## 0.7.9 — 2026-06-05  *(patch — `scripts/migrate_pgvector_to_seahorsedb.py`: bulk migrate without re-embedding)*

The default driver-switch path (flip `vector_store_driver`, restart, let `embed_worker` rebuild) re-calls the embedding API for every chunk. On a production-sized vault that's real OpenRouter cost and real wall-clock time. The dense vectors are already sitting in pgvector's `vector_index.chunks` table, so we don't have to.

`backend/scripts/migrate_pgvector_to_seahorsedb.py` reads the existing dense vectors directly out of pgvector and ships them to a fresh seahorse-db table over the driver's normal `upsert_one` path:

- **Embedding API calls: 0.** Dense vectors are deterministic in `(content, model)` per `init.sql:135-138`; bulk-copy doesn't change them.
- **Sparse is re-encoded from `chunks.content`.** The pgvector path stores pre-saturated TF weights for its posting table; the seahorse-db path needs raw TF + query weight 1.0 (see 0.7.7 CHANGELOG and `sparse_encoder` module docstring). Re-running `encode_document` with `settings.vector_store_driver = "seahorse-db"` produces the correct convention.
- **Idempotent.** Re-running against a partially-migrated table is safe; `upsert_one` is idempotent on `(table_name, id)`.

### Local verification

65-chunk vault: 65/65 succeeded, 0 failed, 2.7s wall clock (~24 chunks/sec), **0 embed API calls**. Coral's `/indexes/indexed-row-count` reports 65 dense and 65 sparse after Kafka catches up (~10s). Default reindex on the same chunks would take ~30-60s of wall clock + the OpenRouter charge.

### Caveats documented inline

- Operator must flip `vector_store_driver` in `app.yaml` to `seahorse-db` BEFORE running the script — otherwise `sparse_encoder` emits pgvector-shape weights and the migration ships incorrect sparse data. The script refuses to run with a mismatched driver setting.
- Embedding-disabled rows (`dense IS NULL` in pgvector) are skipped with a warning — seahorse-db's schema rejects nullable vector columns (0.7.6 CHANGELOG).
- The script does NOT delete from pgvector. After a clean migration the operator can drop the `vector_index` schema manually; source rows are left untouched for rollback.

### Driver-side fix while we were here

`SeahorseDbStore.upsert_one` received a `numpy.float32`-typed dense array on the migration path (asyncpg's pgvector codec yields numpy arrays). `json.dumps` doesn't know how to serialise those. The migration script casts to Python `float` at the boundary; cleaner there than plumbing numpy awareness into the driver.

### Files

- `backend/scripts/migrate_pgvector_to_seahorsedb.py` — new

### Deployment scope

The migration script is an opt-in evaluation tool, not an automatic migration
or a recommended production operation in this release.

---

## 0.7.7 — 2026-06-05  *(patch — `seahorse-db` two real bugs in our own driver, not Coral: unsigned i64 PK label + double-BM25 sparse weights)*

The Coral `error_code 500233` reported during integration and the 4 retrieval-side failures from 0.7.3 (`dense`, `bm25-en`, `bm25-ko`, `isolation-B`) both turned out to be bugs in **this driver**, not in SeahorseDB. The driver investigation isolated both causes.

### Real cause #1 — unsigned i64 PK label

`_chunk_id_to_label` hashed the UUID's first 8 bytes as **unsigned**:

```python
return int.from_bytes(raw[:8], "big", signed=False)
```

Coral's JSONL ingest path parses INT64 columns through `arrow_json::Decoder`. Arrow's INT64 is signed; values > 2^63 - 1 fail the JSON-to-RecordBatch conversion with a generic `ComponentError::Arrow(_)` → HTTP 500 `error_code 500233 "Internal error"` (no row context, because the parser errors before the body is even traversed).

Random UUIDs have a high bit set in their first 8 bytes about 50% of the time. The "sustained insert load 4-7% reject rate" we observed in 0.7.3 was a sampling artifact — the **actual** rejection rate for in-flight batches was much higher; the worker just retries each chunk up to 8 times before abandoning, so most rows eventually landed once retried with the bit unset, and only the worst-luck ~5% remained unindexed past the e2e budget.

Direct check on the live PG vault that was reproducing the failure:

```
chunk_id                              label                  fits_in_i64
7471f432-c50f-47e5-9bff-7b169c24e3ec   8390756079659599845   OK
3e781cd3-49c4-4aa2-9973-f80492ba116c   4501379521358088866   OK
565c66b6-959c-4779-b09c-2205fa5c185c   6222961719499310969   OK
cf5c4205-7f7b-48ae-ab49-2fe10a5bd1f3   14941890255089518766  OVERFLOW
eb486b7b-c81c-4ebd-b74a-17998e6daa03   16953918976618679997  OVERFLOW
```

40% overflow on a sample of 5 — perfectly consistent with the ~50% prior.

**Fix**: `signed=True`. One character. The label space is still the full 64 bits; signedness has no effect on collision probability. The docstring now explains the constraint and points back to SeahorseDB#433 so the next reader doesn't reinvent the bug.

**Reported back upstream**: SeahorseDB#433's "no row context on 500233" surface complaint is mostly cosmetic now — the error type was always Arrow, but the response body's `"Internal error"` makes it hard to find. Upstream may want to enrich the error context, but the driver-side fix removes the user-facing symptom entirely.

### Real cause #2 — double-BM25 sparse weight encoding

`sparse_encoder` ships AKB's BM25 in a **pre-baked dot-product form** specifically tuned for pgvector's posting table: doc weight = saturated TF, query weight = IDF, dot = BM25 score. Dropping that into Coral's inverted index — which **also** applies BM25 saturation + computes IDF from the metadata we pass at search time — produces:

- Doc side: `BM25_saturate(saturated_TF)` → over-saturated TF, downstream relevance collapses for high-TF terms
- Query side: `IDF × IDF = IDF²` → over-weights rare terms, under-weights medium-rare ones

That's the 0.7.3 narrative's "4 retrieval failures unexplained by `vector_indexed_at` numbers" answered. The chunks were indexed; the rankings were just structurally wrong.

`seahorse-index/src/sparse/scoring.rs:13-37` shows Coral's exact BM25 component formula. `seahorse-index/src/sparse/parser.rs:158-176` confirms doc-side weight is the raw `term_frequency` parameter, expecting raw TF. No vocab management on the SeahorseDB side — caller (us) owns vocab + emits `(term_id, raw_tf)` per doc and `(term_id, 1.0)` per query term with per-term `df` in the query metadata.

**Fix**: `sparse_encoder` now branches on `settings.vector_store_driver`:

- `pgvector`, `qdrant`, `seahorse-cloud` → unchanged pre-baked encoding (saturated TF + IDF). Their stores either don't compute BM25 (pgvector/qdrant) or don't care (cloud).
- `seahorse-db` → new raw branch. Doc weight = raw TF, query weight = 1.0. Coral applies the BM25 math at search time from the (k, b, N, avgdl, df) we already ship.

Module docstring carries the convention table. `_use_raw_weights()` is the single source of truth — adding a future driver means picking which of the two columns it lives in.

### Reverses 0.7.6's "structurally unsupported" claim partially

0.7.6 closed BM25-only fallback as structurally impossible because of Coral's NOT NULL on vector columns. That part stays — `dense=None` ingest is still rejected. But the four hybrid-search failures it was lumped in with were unrelated to the NULL constraint; they were the two driver bugs above. 0.7.6 narrative now reads as overclaim — we attributed driver bugs to the catalog. Not retracting 0.7.6 in a follow-up version because 0.7.6's NOT NULL finding is still accurate; just noting here that the "4 e2e fails are recall-side" reasoning in 0.7.3 was wrong about *why* and the "BM25-only is the cause" reasoning in 0.7.6 was wrong about *which fails*.

### Verification

- `_chunk_id_to_label`: confirmed `signed=True` makes the same UUIDs that previously generated overflow labels fit in i64; backend log under `seahorse-db` mode now reads 0 × 500 across all POST /data calls (was previously 100% on a fresh table).
- `sparse_encoder._use_raw_weights()`: returns True only when `settings.vector_store_driver == "seahorse-db"`.
- Fresh local validation: 1 vault, 1 Kubernetes doc with mixed Korean/English content, raw-mode ingest:
  - `q=쿠버네티스` → Kubernetes Guide #1 (correct)
  - `q=Korean tokenization` → hello.md #1 (correct)
- 25-scenario `test_hybrid_search_e2e.sh` against the same Coral with both fixes active: **pending in background at release prep time; expected to clear the 4 prior failures.** Will append the result to this CHANGELOG entry on PR merge.

### Files

- `backend/app/services/vector_store/seahorse_db.py` — `_chunk_id_to_label` unsigned → signed, docstring expanded with the Arrow overflow explanation
- `backend/app/services/sparse_encoder.py` — new `_use_raw_weights()` selector; `encode_document` and `encode_query` each branch on it; module docstring carries the convention table

### prod / demo

Unchanged. Both still pgvector and unaffected by the seahorse-db driver work in this release.

---

## 0.7.6 — 2026-06-05  *(patch — `seahorse-db` BM25-only fallback documented as structurally unsupported)*

### What

0.7.3 left "BM25-only / dense-less path" in the gap list. After
trying to wire it in 0.7.6 we hit a structural blocker:

```bash
$ curl -X POST $CORAL/v2/tables -d '{
    "table_name": "...",
    "columns": [
        {"name": "embedding", "type": {"name": "DENSE_VECTOR", ...}, "nullable": true},
        ...
    ], ...
}'
HTTP 400
error_code 400101
"Invalid argument: Vector column 'embedding' must not be nullable"
```

`coral-models/src/api/schema.rs` says the field can carry
`nullable: true`, but the field's own docstring warns "even if this
is set to true for Vector type, the server may reject it at
validation time" — and the live Coral does exactly that on every
build we've tested. There's no honest way to insert a sparse-only
row, and therefore no honest way to retrieve one.

Three workarounds were considered and rejected:

1. **Zero-vector for dense=None**. The HNSW index treats every
   sparse-only row as equidistant from any dense query, so dense
   recall silently degrades to "random sparse subset" and fusion
   results become noise. Pretending the row had a vector when it
   doesn't is dishonest under the AKB sparse_encoder contract.
2. **`bm25_only` BOOL column + dense-leg filter**. Adds an always-on
   `WHERE bm25_only = false` to every hybrid_search and a separate
   sparse-only search path. Big driver change, but the catalog
   constraint above means we'd still have to write a synthetic
   embedding value — there's no "skip dense" Coral can express on
   insert. Same dishonest-on-disk problem as (1), with more
   moving parts.
3. **A second sparse-only table alongside the hybrid one**. Doubles
   the operational surface (two Coral tables, two segment streams,
   two indexing-state checkpoints) for a feature parity the other
   drivers expose for free. Not worth it.

### Changes

- `seahorse_db.py` module docstring now states BM25-only is
  structurally unsupported, with a citation to the catalog 400 and
  the schema.rs docstring.
- `upsert_one(dense=None)` and `hybrid_search(query_dense=None)` both
  raise `VectorStoreUnavailable` with the structural reason and the
  "use pgvector or qdrant" recommendation in the message. Same
  behavior as 0.7.3, just clearer about *why* it's permanent.
- `config.py`'s `vector_store_driver` docstring carries a new
  paragraph spelling out which drivers tolerate `embed_base_url`
  being unset/unreachable (pgvector / qdrant) and which don't
  (both seahorse drivers). Operators picking a driver now have
  the embed-API-availability dimension in front of them.

### What this means for operators

- If `embed_base_url` is reliable in your environment (OpenRouter,
  managed embed endpoint, OpenAI), `seahorse-db` is fine — every
  AKB chunk has a real embedding and the driver behaves like the
  others.
- If `embed_base_url` may be empty (self-hosted, no model yet) OR
  intermittent (degraded endpoint), `seahorse-db` will stall the
  indexing queue on `dense=None` chunks until the endpoint
  recovers. Use `pgvector` or `qdrant` if that's the failure mode
  you need to absorb.

### Historical validation limits

The four E2E failures reported in 0.7.3 remained open at this release.
The BM25-only limitation was not fixed in the driver. The Coral error,
visibility budget and retry behavior remained under investigation; see 0.7.6
for the later correction of the original upstream attribution.

### Verification

- `bash scripts/check.sh` — green.
- Coral live-rejection of `nullable: true` on the vector column
  confirmed by direct curl against `POST /v2/tables`. Documented
  inline.

---

## 0.7.5 — 2026-06-05  *(patch — `test_seahorse_db_e2e.sh` rewritten with content-type asserts + 0.7.3 wire formats; 13/13 against live Coral)*

### What

The 0.7.1-shipped smoke had been an early-exit skip since 0.7.2's
retraction (it had reported 6/6 PASS that were all Coral gRPC
fallbacks). 0.7.4 ships an actual smoke that exercises the wire
formats `seahorse_db.py` emits.

Every assertion now checks **HTTP status AND
`content-type: application/json`**. The same-port tonic gRPC
fallback that fooled 0.7.1 returns `HTTP 200 OK` +
`content-type: application/grpc` + `grpc-status: 12` on unmatched
REST paths; the content-type check makes that impossible to confuse
with a real PASS again.

### Scope

7 stages, 13 assertions, against the 0.7.3 corrected wire formats:

| # | Assertion | Why |
|---|---|---|
| 1 | `GET /health` 200 + json | reachability + no gRPC fallback |
| 2 | `POST /v2/tables` 200 + json | the exact `CreateTableRequest` shape `SeahorseDbStore._build_create_table_payload()` emits (flat `table_name`, SCREAMING_SNAKE column types, `segmentation` hash/single, `indexes` hnsw + inverted with `sparse_model=bm25`) |
| 3 | `GET /v2/tables/{name}` 200 + json, plus `sparse_model=bm25` and `segmentation`/`primary_key` round-trip in body | mirrors `ensure_collection`'s probe + verifies the create stuck |
| 3b | `GET /v2/tables/{missing}` 404 + json | negative — 0.7.1's bug was treating 200 + grpc-status as existence |
| 4 | `POST /v2/tables/{name}/data` with `application/x-ndjson` 200 + json | JSONL is the only accepted content-type |
| 4b | same `POST` with `application/json` 400 + `Unsupported Content-Type` | if a future Coral starts accepting JSON the driver's pinned content-type silently underspecifies — this assertion catches that |
| 5 | `POST /data/delete` with `{"delete_condition": "chunk_id = '...'"}` 200 + json, twice | SQL WHERE clause + idempotency |
| 6 | `POST /data/hybrid-search` with dense+sparse configs + BM25 `parameters`+`metadata` + `fusion` 200 + json; `body.data.data` parses as `list[list[hit]]` | the response envelope shape the driver actually reads |
| 7 | `DELETE /v2/tables/{name}` 200 + json | cleanup; `trap EXIT` guard against test aborts |

`SEAHORSEDB_CORAL_URL` unset → script exits 0 with a help blurb. CI
still skips cleanly; developers with a local Coral run it.

### Verified locally against a compatible Coral build

**13/13 PASS.** Every response checked for `application/json`;
zero gRPC fallbacks observed.

### Not covered (by design)

- AKB-side end-to-end search relevance — that's `test_hybrid_search_e2e.sh`
  pointed at a backend running `vector_store_driver: seahorse-db`,
  which 0.7.3 reports as 21/25 against the same Coral. Driver wire
  correctness vs retrieval recall are different gates.
- POST → search visibility lag — Kafka eventual consistency is upstream
  of this driver; AKB's own e2e budget owns the wait window.

### Files

- `backend/tests/test_seahorse_db_e2e.sh` — rewritten from scratch
  with two reusable helpers (`coral_call`, `ndjson_post`) that bake
  the content-type assertion into every call. `trap EXIT cleanup_table`
  guards against mid-script aborts leaving the smoke's ephemeral
  table behind.

---

## 0.7.4 — 2026-06-05  *(patch — pgvector driver creates the `vector` extension before registering the asyncpg codec; fixes "unknown type: public.vector" on fresh self-hosted DBs, #117)*

### Semantic search silently returned empty on a fresh self-hosted install

A self-hosted reporter (#117) got zero semantic-search hits on a
freshly stood-up stack. The backend log showed the embedding endpoint
answering `200 OK` but every search degrading to empty:

```
WARNING akb.search: vector hybrid_search failed (unknown type: public.vector); returning empty
```

**Root cause — codec registered before the extension exists.** The
`pgvector` driver registers pgvector's asyncpg binary codec
(`register_vector` → `set_type_codec('vector', schema='public', …)`)
*before* it runs `CREATE EXTENSION IF NOT EXISTS vector`. asyncpg can't
build a codec for a type that isn't in the catalog yet, so it raises
`ValueError: unknown type: public.vector`. That's a `ValueError`, not an
`asyncpg.PostgresError`, so it slipped past `ensure_collection`'s except
clause and resurfaced at every `hybrid_search`, where `search_service`
catches it and returns empty.

The trap is sharpest on the default `pgvector/pgvector` image: the
extension is *available* but not *created* in a fresh app DB, and the
one place that would create it (`_do_ensure`) ran *after* the codec
registration that needed it — a chicken-and-egg that made the first
`ensure_collection` fail on itself.

Both codec-registration sites are now ordered after extension creation:

- **Own pool** (separate `vector_store_dsn`): a new
  `_bootstrap_extension()` runs `CREATE EXTENSION IF NOT EXISTS vector`
  over a one-off connection *before* the pool — whose `init` callback
  registers the codec — is built.
- **Shared main pool** (blank DSN): inside `ensure_collection`, the
  codec is registered *after* `_do_ensure` (whose first statement is
  the `CREATE EXTENSION`), within the same transaction/connection that
  already sees its own uncommitted DDL.

Regression test `tests/test_pgvector_ext_bootstrap_e2e.py` exercises the
real `PgvectorStore` against a throwaway DB with no `vector` extension
in both pool modes: it failed with the exact `unknown type:
public.vector` before this change and passes (extension installed +
dense round-trip + `hybrid_search` returns the chunk) after. Like the
other DB-backed e2e suites it's excluded from the no-DB CI unit job and
runs locally / against a deployment.

No schema or data migration. Operators who already worked around this
by hand (`CREATE EXTENSION vector` + restart) are unaffected; the
extension creation is idempotent.

## 0.7.3 — 2026-06-05  *(patch — `seahorse-db` BM25 metadata + `sparse_model=bm25` index param; AKB hybrid_search e2e 21/25 against live SeahorseDB)*

### `sparse_model: "bm25"` is required on the INVERTED index

0.7.2 emitted `{"type": "inverted", "column": "sparse"}` with no
`params` on the sparse index. Coral accepts the table without
complaint at create time, but `POST /v2/tables/{name}/data/hybrid-search`
later fails with:

```
HTTP 503
error_code 503101
message: "BM25 sparse scoring requires sparse_model=bm25 index"
```

0.7.3 pins the param explicitly:

```python
{
    "type": "inverted",
    "column": "sparse",
    "params": {"sparse_model": "bm25"},
}
```

This means **every `seahorse-db` table created by 0.7.0/0.7.1/0.7.2 is
unusable for hybrid_search** — there is no online migration; the
table has to be dropped and recreated by the driver on next startup.
Affected installations must recreate the derived Coral table and reset
`vector_indexed_at` to re-emit chunks. This release does not migrate that
derived index automatically.

### BM25 metadata is now sent per query

0.7.2 omitted `parameters` and `metadata` on the sparse leg of
`hybrid-search`, expecting Coral to fall back to reasonable defaults.
That worked for the basic-shape e2e but produced empty or
wrong-doc results on the AKB hybrid-search e2e's English-keyword and
Korean-keyword scenarios. 0.7.3 ships our corpus stats every query:

- `parameters: {k, b}` — pulled from `bm25_stats` (the values AKB
  uses for ingest-side encoding, kept consistent with retrieval).
- `metadata.N` and `metadata.avgdl` — same source.
- `metadata.df` — per-term document frequencies from `bm25_vocab`,
  one PG batch fetch per search (~ms even at our scale). Coral
  takes them as a `Vec<String>` of `"term_id:df term_id:df ..."`,
  one entry per query vector.

One extra `await sparse_encoder.load_df_for_terms(...)` per search
call. Cheap; the alternative is shipping the full df table to Coral
once and hoping it doesn't drift.

### AKB `test_hybrid_search_e2e.sh` against live `seahorse-db`

First real run of AKB's 25-scenario hybrid retrieval e2e with the
driver pointed at a live Coral. **21/25 PASS** vs **25/25 PASS** for the
same backend running pgvector against the same chunks.

Failures (all four are recall-side, not driver-side):

- `dense: expected PostgreSQL doc, got: <empty>`
- `bm25-en: expected GraphQL doc, got: <empty>`
- `bm25-ko: expected Kubernetes doc, got: hybrid-a-… Guide`
- `isolation-B: expected vault B doc, got: <empty>`

Two interacting causes:

1. **Coral 500 `error_code 500233` under sustained single-row
   JSONL load** — ~4–7% of `POST /v2/tables/{name}/data` requests
   come back 500 with no row-level reason, only `tower_http`
   "response failed" in Coral's log. Reproduces from AKB's
   `embed_worker` pacing (~10/sec, serial-per-process); does NOT
   reproduce from direct curl loops (single, dup PK, 30-concurrent
   all 100% OK). The chunks that hit retry_count >= 8 stay
   `vector_indexed_at IS NULL` past the e2e's 180s
   `wait_for_indexing` budget, so the docs they belong to never
   become searchable.
   Investigated with a standalone Python reproduction; the subsequent 0.7.6
   entry corrects the original upstream attribution.

2. **Kafka eventual consistency** — `POST /data` returns on
   Kafka-accept, not on segment-visible. Even chunks that DO get
   through can be invisible to search for ~10-30s. AKB's
   `embed_worker` marks `vector_indexed_at` at the same point, so a
   doc you just put may not show up immediately. Same shape any
   async-indexing driver has, and not strictly a regression — but
   the 180s e2e budget assumed pgvector's "indexed = visible"
   semantics.

### Where this leaves the driver

`seahorse-db` driver now passes the bulk of AKB's retrieval workload
end-to-end, but is **not** at pgvector-parity yet. Honest gaps still
in:

- The four e2e scenarios above
- BM25-only / dense-less path raises `VectorStoreUnavailable`
- Cross-process race-safety on `ensure_collection` ⚠
- `test_seahorse_db_e2e.sh` is still an early-exit skip (will be
  rewritten with content-type asserts + 0.7.3 wire formats next)
- `embed_worker` retry semantics need a Coral 500 backoff /
  abandon policy distinct from "vector store unavailable"

### Verification

- `bash scripts/check.sh` — green.
- `vector_store_driver: seahorse-db` startup, `ensure_collection`
  with new sparse_model:bm25 schema.
- One doc put → embed_worker → Coral; one search → driver
  hybrid-search → 2 real hits with BM25 metadata in the payload.
- `bash backend/tests/test_hybrid_search_e2e.sh` — 21/25 (vs
  pgvector 25/25).

---

## 0.7.2 — 2026-06-05  *(patch — `seahorse-db` driver wire format actually verified end-to-end; retracts 0.7.0/0.7.1 false-positive claims)*

### Retraction of 0.7.0 + 0.7.1 status claims

0.7.0 shipped the `seahorse-db` driver with wire formats reverse-
engineered from `routes.rs` path strings alone. 0.7.1 added an opt-in
smoke E2E that claimed 6/6 PASS. Both releases overstated what was
verified. Running the driver against a live Coral coordinator in
this release uncovered that:

- The route prefix is `/v2/tables/...`, NOT `/v2/catalog/tables/...`
  (we had `catalog/` in there) and NOT `/catalog/tables/...` (0.7.0
  shape). Wrong prefixes fell through to the same-port gRPC
  fallback and returned `HTTP/1.1 200 OK` + `content-type:
  application/grpc` + `grpc-status: 12`. The 0.7.1 smoke checked
  status code only and counted every call as a pass.
- `POST /v2/tables` expects flat `table_name` + top-level `columns`
  (SCREAMING_SNAKE types: `INT64`, `STRING`, `{name: DENSE_VECTOR,
  element: FLOAT32, dim}`, `{name: SPARSE_VECTOR}`) + `segmentation`
  (`{strategy: hash, columns: [id], buckets: 1, composition:
  single}`) + `indexes` (lowercase `hnsw` / `inverted`). 0.7.0
  emitted nested `schema.columns` with `column_type` keys, no
  segmentation, PascalCase index types, and `distance_space: Cosine`
  — every field name and shape was off.
- HNSW only accepts `space: "ip" | "l2"`. `cosine` is rejected at
  segment build time (`Hnsw index does not support cosinespace`).
  AKB callers using cosine-equivalent retrieval must normalise to
  unit norm and use `ip`. The `seahorsedb_distance` Literal is now
  `"l2" | "ip"`.
- `POST /v2/tables/{name}/data` requires
  `Content-Type: application/x-ndjson` (JSONL). `application/json`
  fails with HTTP 400 `400102 Unsupported Content-Type for /data
  insert`. 0.7.0 sent `application/json` + a `{"records": [...]}`
  wrapper, both wrong.
- Sparse vectors are a **single string** per row
  (`"term_id:weight term_id:weight"`, space-separated), not a list
  of pairs.
- `POST /v2/tables/{name}/data/delete` payload is
  `{"delete_condition": "<SQL WHERE clause>"}`, not
  `{"labels": [u64, ...]}`.
- `POST /v2/tables/{name}/data/hybrid-search` payload uses separate
  `dense` and `sparse` config objects (each with `column`,
  `vectors`, optional `parameters`), a `fusion` block, an SQL
  `projection` string, and an SQL `filter` string. Response is
  enveloped: `body["data"]["data"][0]` is the hit list (one
  resultset per query vector).

### End-to-end verification in this release

- Backend started with `vector_store_driver: seahorse-db` pointed
  at a live Coral. Lifespan `ensure_collection` made the table:
  `GET /v2/tables/akb_validation → 404` then
  `POST /v2/tables → 200 application/json`.
- Document put via AKB REST API → `embed_worker` claimed the
  chunks → driver POSTed each row as JSONL to
  `/v2/tables/akb_validation/data` → Coral returned `200 OK` with
  `inserted_row_count: 1` per chunk.
- AKB search REST endpoint with `vault=sdb-test&q=Korean tokenization`
  → driver POSTed hybrid-search → Coral returned 2 hits with the
  expected `content`/`source_id`/`chunk_id`/`score` fields →
  AKB rendered the hits at `/api/v1/search`. **Every response
  checked for `content-type: application/json` to rule out gRPC
  fallback.**

### Driver gaps still present (honestly)

- **Dense-less (BM25-only) upsert + search not supported.** The
  embedding column is currently `nullable: false`; ingest raises
  `VectorStoreUnavailable` when `dense=None`. To match pgvector's
  BM25 fallback we'd need a NULL embedding column AND a
  sparse-only search path on Coral (single-leg vector search
  endpoint exists; not wired through this driver yet).
- **BM25 per-query metadata not sent.** Hybrid search omits
  `parameters` and `metadata` on the sparse leg; Coral falls back
  to defaults. AKB has `bm25_stats` (N, avgdl, df), so the
  retrieval quality could improve by shipping them per query.
- **Race-safety still ⚠.** No PG-advisory-lock-grade primitive
  on Coral; concurrent `ensure_collection` peers rely on Coral's
  server-side serialisation.
- **No `test_hybrid_search_e2e.sh` against seahorse-db yet.** AKB's
  25-scenario hybrid suite still runs only against pgvector. The
  driver-level smoke (`test_seahorse_db_e2e.sh`) needs its own
  rewrite to match the corrected wire formats — that's the next
  PR. Until then, "driver works on a single happy-path doc" is
  what we claim, not "production ready".
- **Kafka eventual consistency UX.** Coral's `POST /data` returns
  on Kafka-accept, not on visibility (~10-30s lag). `embed_worker`
  marks `vector_indexed_at` on insert-accept, so a doc you just
  put may not appear in search for that window. Same shape any
  async-indexing driver has, but worth knowing.

### Files changed

- `backend/app/services/vector_store/seahorse_db.py` — every wire
  format and the helpers (`_encode_sparse_string`,
  `_validate_uuid_for_sql`, `_is_grpc_fallback`). The
  `_is_grpc_fallback` content-type check is the safety net that
  prevented this miss from happening again.
- `backend/app/config.py` — `seahorsedb_distance` Literal
  `"cosine" | "l2" | "ip"` → `"l2" | "ip"` (cosine was never
  valid).

### What this PR does NOT do

- Does NOT publish a corrected `test_seahorse_db_e2e.sh` (that
  ships in the next PR with content-type assertions baked in).
- Does NOT change prod / demo — both still pgvector.
- Does NOT cover the BM25-only / sparse-only path.

---

## 0.7.1 — 2026-06-05  *(patch — `seahorse-db` driver wire-shape smoke E2E + `.gitignore` overlay slot)*

⚠ **RETRACTED by 0.7.2**: the "6/6 PASS" claim in this release is
a false positive. Every request fell through Coral's gRPC fallback
on the unmatched HTTP REST path, so the smoke validated nothing.
See 0.7.2's retraction section.

### `backend/tests/test_seahorse_db_e2e.sh`

Opt-in smoke E2E that confirms the `seahorse-db` driver's emitted wire
shapes (table create schema, dense+sparse insert payload, delete by
label) are accepted by a live Coral coordinator. Skips cleanly when
`SEAHORSEDB_CORAL_URL` is unset — CI passes without a Coral available;
developers with a local SeahorseDB stack pass the URL.

Covers:
- Coral `/health` reachability
- `POST /catalog/tables` with the exact schema `SeahorseDbStore._build_create_table_payload()` emits
- `GET /catalog/tables/{name}` (mirrors `ensure_collection`'s existence check)
- `POST /data` with one record carrying both `embedding` (dense) and `sparse` ([[term_id, weight], ...])
- `POST /data/delete` by `u64` label (matches `_chunk_id_to_label` output)
- Cleanup

Does NOT cover (intentionally):
- Hybrid-search retrieval. SeahorseDB ingest goes through Kafka before
  the row is searchable; wait windows are ~10-30s and harder to budget
  for a smoke. Retrieval flow lives in `test_hybrid_search_e2e.sh`
  against pgvector; this script asserts only "the bytes reach Coral
  in the shape the driver promised".
- Cross-process race-safety (no Coral primitive equivalent to PG
  advisory lock; ⚠ in `base.py` audit table).

Verified locally against a Coral built from the SeahorseDB monorepo's
`cloud-functional-test` scenario: **6/6 PASS**.

### `.gitignore` — `docker-compose.override.yml` slot

Added `docker-compose.override.yml` + `docker-compose.*.override.yml`
to `.gitignore`. `docker compose` auto-merges any `*.override.yml` in
CWD on top of the base — this lets developers wire AKB backend to a
local SeahorseDB stack (or any other private-image stack) without that
overlay leaking into the tracked compose, which has to stay OSS-friendly.
SeahorseDB images are dn-inc commercial and aren't pullable by external
users, so the overlay path is local-only by design.

### Verification

- `bash scripts/check.sh` — green.
- `SEAHORSEDB_CORAL_URL=http://localhost:NNNN bash backend/tests/test_seahorse_db_e2e.sh` — 6/6 against live Coral.
- Without env var — skips cleanly (exit 0).

---

## 0.7.0 — 2026-06-05  *(minor — split `seahorse` driver into `seahorse-cloud` + new self-hosted `seahorse-db`)*

### What

Two vector-store drivers under the Seahorse brand, separated:

- **`seahorse-cloud`** (renamed from `seahorse`) — talks to the
  managed Seahorse Cloud BFF + per-table data-plane host. Zero
  infrastructure to run; you supply tenant + token + table.
- **`seahorse-db`** (new) — talks to a self-hosted SeahorseDB cluster
  via its Coral coordinator HTTP API. You run Coral + Writer +
  Reader(s) + Redis + Kafka + sparse-embedding-server yourself
  (SeahorseDB monorepo's `deploy/docker-compose.yml` brings up a
  minimal stack on one box).

The pre-0.7.0 single `seahorse` driver value implicitly meant
cloud. Keeping the name ambiguous would have been a footgun the
moment a self-hosted user filled in `seahorsedb_coordinator_url`
expecting the same enum value to "just work".

### Driver matrix now

| `vector_store_driver` | required settings                                       |
| --------------------- | ------------------------------------------------------- |
| `qdrant`              | `vector_url` (+ optional `vector_api_key`)              |
| `pgvector`            | `vector_store_dsn` blank reuses main PG                 |
| `seahorse-cloud`      | `seahorse_cloud_token` + `seahorse_cloud_tenant_uuid` + |
|                       | one of `..._table_name` / `..._table_uuid`              |
| `seahorse-db`         | `seahorsedb_coordinator_url` (Coral HTTP API)           |

### Config migration (BREAKING)

If you were using the `seahorse` driver pre-0.7.0:

```diff
-vector_store_driver: seahorse
-seahorse_management_url: "https://console.seahorse.dnotitia.ai/bff"
-seahorse_token: "shsk_..."
-seahorse_tenant_uuid: "..."
-seahorse_table_name: "..."
-seahorse_auto_create: true
+vector_store_driver: seahorse-cloud
+seahorse_cloud_management_url: "https://console.seahorse.dnotitia.ai/bff"
+seahorse_cloud_token: "shsk_..."
+seahorse_cloud_tenant_uuid: "..."
+seahorse_cloud_table_name: "..."
+seahorse_cloud_auto_create: true
```

`pydantic` config has `extra="forbid"`, so an un-migrated `seahorse_*`
key fails the app launch loudly with the bad key name — no silent
fallback. That's intentional; a half-migrated config silently
sending writes to the wrong driver is the worst possible outcome.

The default driver in this release remains `qdrant`. Installations configured
for `pgvector` are unaffected by this rename.

### New driver implementation notes

- Surface area: 5 methods (`ensure_collection`, `health`, `upsert_one`,
  `delete_point`, `hybrid_search`) — same Protocol as the other drivers,
  no service-layer changes needed.
- Coral endpoint mapping is documented at the top of
  `backend/app/services/vector_store/seahorse_db.py`.
- Sparse encoding: AKB's parallel `sparse_indices` + `sparse_values`
  arrays are zipped into Coral's `[[term_id, weight], ...]` shape at
  the driver boundary. The rest of AKB stays Coral-shape-free.
- Label mapping: SeahorseDB identifies records by `u64` labels; AKB
  uses UUID `chunk_id`. We take the first 8 bytes of the UUID
  (big-endian). Birthday-paradox safe to ~2^32 chunks per table.
- Eventual consistency: Coral's `POST /data` returns on Kafka-accept,
  not on visibility. `embed_worker` marks `vector_indexed_at` at the
  same point — the search-visibility gap (~10-30s) is the same
  asymmetry any async-indexing pipeline has.
- Race-safety: documented as ⚠ in `base.py`'s audit table; Coral
  serializes concurrent `POST /catalog/tables` server-side so peer
  startups mostly converge, but no advisory-lock-grade guarantee
  like pgvector.

### What this PR does NOT do

- No automatic driver migration. A future
  PR may add an opt-in seahorse-db validation tier; that's a separate
  decision based on operational ergonomics of running the 7-container
  SeahorseDB stack.
- No integration test against a live Coral. The driver is type-checked
  and unit-friendly; an e2e is the next PR once we decide where the
  SeahorseDB stack lives (host machine vs CI runner vs neither).
- No proxy/frontend change.

### Verification

- `bash scripts/check.sh` — green (ruff + mypy + tsc + vitest + secrets).
- `mypy --python-version 3.14 app/services/vector_store/` —
  `Success: no issues found in 7 source files`.

---

## 0.6.6 — 2026-06-05  *(patch — clear the 18 mypy errors 0.6.5 exposed + exact-pin runtime deps)*

The 0.6.5 Python 3.11 → 3.14 bump closed the "CI runs a different
analyzer than dev" gap but left 18 mypy errors actually surfaced —
the older runtime had been hiding them via wider stub inference.
This release works through every one of them and pins runtime deps
so the image's behavior is also reproducible.

### Cleared 18 mypy errors (no behavior change)

- `app/services/git_service.py` (14): `commit.tree.traverse()` yields
  `Tree | Blob | Submodule | tuple` and we were narrowing with
  `item.type == "blob"`. Replaced with `isinstance(item, Blob)`, which
  both narrows for the type checker AND skips submodule pointers /
  nested trees explicitly. `repo.iter_commits(**kwargs)` — gitpython's
  stub forbids `**kwargs` splatting (each named param is individually
  typed); spelled out the argument shapes. `c.message` is typed as
  `str | bytes`; normalised via `str(...)`. `d.b_path`/`d.a_path` and
  `item.path` come back as `str | PathLike[str] | None`; made the str
  narrowing explicit with `str(...)` + None-skip.
- `app/services/events_publisher.py` (1): `redis-py`'s `xadd` stub
  takes the wider `dict[bytes|bytearray|memoryview|str|int|float, …]`;
  dict invariance means our narrower `dict[bytes, bytes]` was
  rejected. Widened the helper's return type and added a
  `cast(dict, fields)` at the call site.
- `app/services/vector_store/qdrant.py` (1): qdrant-client 1.13+
  narrowed `timeout` to `int | None` even though the runtime still
  accepts floats. Changed `30.0` → `30`.
- `mcp_server/server.py` (2): `_handle_get` reused the identifier
  `doc` for two different shapes — a `dict` in the version branch, a
  `DocumentResponse` on the un-versioned path. Renamed the latter to
  `response`.

`mypy --python-version 3.14` now reports `Success: no issues found
in 119 source files`.

### Runtime deps exact-pinned

The main `dependencies` block in `backend/pyproject.toml` was
floor-only (`>=`); a silent resolver upgrade could swap backend image
behavior on a re-deploy. Bumps are now an explicit code change. Pins
captured from the resolved set in the 0.6.5 image (post Python 3.14
base rebuild) and verified end-to-end:
- `fastapi==0.136.3`, `uvicorn[standard]==0.49.0`, `pydantic==2.13.4`
- `asyncpg==0.31.0`, `pgvector==0.4.2`, `gitpython==3.1.50`
- `python-frontmatter==1.3.0`, `httpx==0.28.1`, `mcp[cli]==1.27.2`
- `pyyaml==6.0.3`, `python-multipart==0.0.32`, `pyjwt==2.13.0`
- `bcrypt==5.0.0`, `boto3==1.43.23`, `qdrant-client==1.18.0`
- `kiwipiepy==0.23.1`, `redis==8.0.0`

### Verification

- `bash scripts/check.sh` — green.
- `bash backend/tests/test_publications_e2e.sh` — 97/97.
- `bash backend/tests/test_mcp_e2e.sh` — 76/76.
- `bash backend/tests/test_hybrid_search_e2e.sh` — 25/25.

---

## 0.6.5 — 2026-06-05  *(patch — pin static-analysis tooling + Python 3.11 → 3.14)*

### Python 3.11 → 3.14

`backend/Dockerfile`'s `FROM python:3.11-slim` was four years stale
(3.11 released 2022-10) and starting to gate us out of newer typing
features and faster MCP / pgvector library cuts. Bumped to
`python:3.14-slim` end-to-end:

- `backend/Dockerfile`: `python:3.11-slim` → `python:3.14-slim`.
- `backend/pyproject.toml`: `requires-python = ">=3.11"` → `>=3.14`,
  `[tool.mypy] python_version = "3.11"` → `"3.14"`,
  `[tool.ruff] target-version = "py311"` → `"py314"`.
- `.github/workflows/check.yml` + `backend-pytest.yml`:
  `python-version: '3.11'` → `'3.14'`.
- `scripts/check.sh` mypy `--python-version 3.11` → `3.14`.

Dependency-wheel check before pulling the trigger:
- `kiwipiepy 0.23.1` — Cython native binding; ships cp314 wheels for
  Linux x86_64/aarch64, macOS, Windows. ✓
- `asyncpg 0.31.0`, `bcrypt 5.0.0` — native; ship cp314. ✓
- `pgvector 0.4.2`, `pyjwt 2.13.0`, `mcp 1.27.2` — pure-python sdist,
  Python-version-agnostic. ✓

Local docker-compose build of `python:3.14-slim`-based backend image
succeeded; all three regression suites passed against the rebuilt
backend:
- `test_publications_e2e.sh` — 97/97
- `test_mcp_e2e.sh` — 76/76
- `test_hybrid_search_e2e.sh` — 25/25

### Static-analysis tooling pin

`backend/pyproject.toml`'s `dev` deps and `.github/workflows/check.yml`'s
tool install line both used floor-only version specifiers (`>=`) for
`mypy`, `ruff`, `bandit`, and `detect-secrets`. A silent upgrade of one
of those tools (or their transitive type-stub deps) could flip the same
commit's CI from pass→fail or fail→pass on a re-run, without anyone
noticing the gate had changed under them.

This is exactly the shape of the 0.6.4 surprise: local `mypy 2.1.0`
showed 18 errors on the exact ref CI marked green. Both ends ran
`mypy 2.1.0`, but the runtime Python (CI 3.11 vs local 3.13) and the
lack of any explicit stub pin made the analyzer reach different
conclusions. We caught it by accident because of an unrelated production
incident — the gate that's supposed to catch type regressions wasn't
itself reproducible.

### How

- `backend/pyproject.toml`'s `dev` deps are exact-pinned: `pytest==9.0.3`,
  `pytest-asyncio==1.3.0`, `ruff==0.15.16`, `mypy==2.1.0`,
  `bandit[toml]==1.9.4`.
- `.github/workflows/check.yml` mirrors the same exact pins on its
  direct install line (it pre-dates the pyproject `dev` group and
  installs the four tools directly, not via `pip install -e '.[dev]'`,
  so it has to keep its own list in sync — comment added).
- `backend-pytest.yml` already uses `pip install -e '.[dev]'`, so it
  picks up the pyproject pins automatically.

Bumps to any of these tools are now an explicit code change, not a
`pip install` side-effect.

### Honest scope note

This release does **not** fix the 18 local mypy errors in
`git_service.py` / `mcp_server/server.py` / `qdrant.py` /
`events_publisher.py` that the Python 3.11-vs-3.13 mismatch surfaced.
Those need a separate look — most appear to be real type ambiguities in
code we didn't touch in the 0.6.x line. Tracked as a follow-up.

Only the four lint/type/sec tools are pinned. Runtime deps in the main
`dependencies` block are still floor-only. The risk profile is asymmetric
— a runtime-dep silent upgrade tends to fail loud (import errors, API
mismatch), while an analyzer silent upgrade fails quiet (gate changes
meaning). Starting where the silent-failure risk is highest; runtime
pinning is a separate follow-up worth doing once we have a lock-file
workflow.

### Verification

- `pip install -e '.[dev]'` resolves to the exact versions above.
- CI install step uses the same pins.
- 0.6.4 prod incident's reproducibility gap is closed for this category
  of failure.

---

## 0.6.4 — 2026-06-05  *(patch — `ensure_collection` race-safety, post-mortem of a real prod incident)*

### What happened

The 0.6.2 BM25-fallback feature changed `vector_index.chunks.dense`
from `NOT NULL` to nullable and the HNSW index from full to partial
(`WHERE dense IS NOT NULL`). On the prod rollout the migration step
in `PgvectorStore.ensure_collection` ran on a 350k-chunks table and
needed ~533 MB of shared memory for the HNSW graph build — more
than the 512 Mi `/dev/shm` the postgres pod had been given. The
`CREATE INDEX` aborted mid-build, leaving the schema with **no
dense index at all**. Every search after that hit a seq scan and
timed out (504 nginx); the timeout cancelled the in-flight
`ensure_collection`, the next request found
`_ensured_collection=False` and started another build, and so on
ad infinitum.

Even at a single uvicorn worker the cancel-driven retry looked
exactly like multi-process contention: four concurrent CREATE
INDEX statements visible in `pg_stat_activity`, none ever
committing.

Manual recovery: scale backend to 0, terminate the in-flight
builds, build the index once from a psql session with
`maintenance_work_mem='2GB'`, scale backend back to 1. None of
this was the user's job.

### The fixes

1. **`PgvectorStore.ensure_collection` is now race-safe across
   processes.** Three layers:
   - instance flag (hot-path bool read, unchanged)
   - `asyncio.Lock` (same-process callers serialize, unchanged)
   - **new:** `pg_advisory_xact_lock(hash(schema))` (cross-process
     callers serialize on a transaction-scoped PG lock that
     auto-releases on commit/rollback/conn-close — a cancelled
     CREATE INDEX cannot strand it).
2. **Index swap is now atomic.** Pre-0.6.4 did `DROP legacy
   idx_vi_chunks_dense` then `CREATE partial idx_vi_chunks_dense`;
   a failure between the two left the schema dense-index-less.
   Now: `CREATE partial idx_vi_chunks_dense_new` → `DROP legacy
   idx_vi_chunks_dense` → `RENAME idx_vi_chunks_dense_new →
   idx_vi_chunks_dense`, all inside the advisory-lock tx. If the
   `CREATE` fails the legacy index stays in place and search
   keeps working with the full-form behavior.
3. **`maintenance_work_mem` is now set per build.** The new
   `_build_partial_hnsw` does `SET LOCAL maintenance_work_mem =
   '2GB'` before issuing the `CREATE INDEX`. At our scale
   (a few hundred K rows × 1024-dim vectors) HNSW peaks well
   above the PG default 64 MB.
4. **`deploy/k8s/postgres.yaml` `/dev/shm` default is now 4Gi**
   (was 512Mi). Doc-comment records the trade-off for operators
   on much larger corpora.
5. **`backend/tests/concurrency/test_ensure_collection_race_unit.py`**
   — three pytest regressions against a live Postgres
   (`AKB_TEST_DSN`): N concurrent callers serialize, legacy →
   partial swap is atomic, idempotent on already-partial schemas.
   Skips when no PG is reachable; docker-compose locally passes
   3/3.

### Process gaps that let this ship

The 0.6.2 PR's verification was `test_publications_e2e.sh` 97/97 +
`test_mcp_e2e.sh` 76/76. Both pass through small ephemeral vaults
with under a hundred chunks — the HNSW rebuild was sub-second on
that data, so neither the OOM nor the cancel race ever surfaced.
`test_hybrid_search_e2e.sh` exists but is not part of the default
PR gate; we didn't run it. And the prod smoke after each deploy
exercised publications only, not search.

This release's verification section explicitly lists
`test_hybrid_search_e2e.sh` and prod search-smoke alongside the
publications regressions; vector_store / embed_worker /
sparse_encoder changes should run all three. The new pytest
regressions catch the specific ensure_collection bug shape but
they are necessarily a narrow guard — a future indexing-side
change will only be caught by exercising search end-to-end.

### Honest scope note

This release does not introduce any new feature and does not
change any external contract. It changes the schema migration
inside `ensure_collection` to be forward-progress-safe under
adversarial conditions (cancel storms, undersized `/dev/shm`),
ships the corresponding `/dev/shm` deploy default, and adds a
regression that would have caught the original failure. The
0.6.2/0.6.3 BM25 fallback behavior is unchanged.

### Verification

- `bash scripts/check.sh` — green.
- `pytest tests/concurrency/test_ensure_collection_race_unit.py` —
  3/3 (AKB_TEST_DSN set to docker-compose PG).
- `bash backend/tests/test_publications_e2e.sh` — 97/97.
- `bash backend/tests/test_mcp_e2e.sh` — 76/76.
- `bash backend/tests/test_hybrid_search_e2e.sh` against
  docker-compose local — **operator should run this for any
  pgvector / embed_worker / sparse_encoder change**; counts as
  release gate from 0.6.4 on.

---

## 0.6.3 — 2026-06-05  *(patch — 0.6.2 review findings)*

Independent review of the 0.6.2 BM25 fallback surface turned up one
real correctness gap and a handful of hygiene items. Two larger
suggestions (per-row reject signalling, `CONCURRENTLY` HNSW rebuild)
were considered but kept out as over-engineering at the current scale.
See the *Considered and rejected* section below.

### Bug fix

**`embed_worker` could now create useless points** when the embed API
was disabled / failed AND the row's sparse vector was also empty
(whitespace-only or OOV-only content). Before this PR the per-row loop
would call `vector_store.upsert_one(dense=None, sparse_indices=[])`,
producing a pgvector row with `dense IS NULL AND sparse_terms = '{}'`
(invisible to both legs) or a Qdrant `vectors={}` upsert (rejected by
the driver with a less specific error than the actual cause). Now the
worker fails such rows up-front with `"no indexable signal (no dense
embedding + empty sparse)"`; they go through normal retry semantics
and stop accumulating in the index. The pre-0.6.2 atomic-pair check
covered this implicitly — 0.6.2's relaxation re-opened the gap.

### Hygiene

- **`vector_store.base.has_dense(dense)`** — single source of truth
  TypeGuard for "this point has a usable dense vector". All three
  drivers (`pgvector`, `qdrant`, `seahorse`) and `embed_worker` now
  branch on this helper instead of inlining three different falsy
  checks. mypy narrows `dense` to `list[float]` inside the guarded
  block, so call sites no longer need redundant asserts.
- **`embeddings_padded` is now `list[list[float] | None]`**, padded
  with explicit `None` instead of `[]` and a falsy-game comment. The
  three-branch comment block at the top of stage 2 was shortened — the
  "per-row reject" sub-case the 0.6.2 PR drafted around turned out
  not to be distinguishable from a batch outage without a richer
  upstream contract; if that ever becomes a signal we want, surface it
  from `generate_embeddings` directly.
- **Mismatched batch length is now an explicit error log + outage
  promotion** rather than a silent zip-shorter footgun
  (`if embeddings and len(embeddings) != len(batch): logger.error(…)`).
- **`pgvector.ensure_collection` legacy-HNSW check** now inspects
  `pg_index.indpred IS NOT NULL` instead of `"WHERE" in indexdef`. The
  textual probe was correct on PG 16 but brittle across PG version
  upgrades that could re-format `indexdef`; `indpred` is the
  catalog's stable boolean for "this index has a WHERE clause".
- **`config.py` `embed_base_url` comment** said "required" — stale
  since 0.6.2. Now reads "Optional; unset disables the dense leg →
  BM25-only retrieval".
- **`vector_store.base.upsert_one` docstring** was claiming atomicity
  across all drivers ("stores dense + sparse + payload atomically").
  pgvector joins the caller's PG transaction; Qdrant and Seahorse
  ignore `conn` and rely on `chunk_id` idempotence for recovery. Now
  spelled out explicitly.

### Considered and rejected

- **Per-row reject signalling.** The review flagged that a single-row
  `[]` from the embed API would look identical to a batch outage at
  the worker. Investigated and kept out: `generate_embeddings`
  currently has no upstream contract for partial responses (a missing
  row is treated as a batch-level failure inside `index_service`), so
  distinguishing the case at the worker would just be a guard for a
  scenario we can't actually produce. If the upstream ever surfaces
  per-row rejects, the worker should grow a `dense=[]` branch then;
  pre-emptive guards for impossible states age into liabilities.
- **HNSW `CREATE CONCURRENTLY`.** At the current single-digit-K chunks
  scale the rebuild is sub-second; CONCURRENTLY's own failure mode
  (an `INVALID` leftover index that `IF NOT EXISTS` then refuses to
  recreate) is genuinely worse than the brief lock. The doc-comment
  records this trade-off so a future maintainer at a much larger
  chunks count can re-evaluate.

### Verification

- `bash scripts/check.sh` — ruff + mypy + tsc + vitest + secrets pass.
- `bash backend/tests/test_publications_e2e.sh` — 97/97.
- `bash backend/tests/test_mcp_e2e.sh` — 76/76.

---

## 0.6.2 — 2026-06-05  *(patch — BM25 fallback when the embed API is unavailable)*

### Bug fix

Before 0.6.2, `embed_worker` treated dense+sparse as an atomic pair:
if the embedding API was unreachable (or `embed_base_url` empty),
the whole batch was `_mark_failure`'d and nothing landed in
`vector_index`. Result: self-hosted instances that didn't configure
an embedding endpoint, and any temporary upstream outage, dropped to
**0 search hits across the affected vault** — not "embedding leg
degraded, BM25 still works", which is what the search-pipeline
docstrings and the `embed_base_url` doc-comment implied.

The fix removes the all-or-nothing coupling end-to-end so dense is
genuinely optional:

- **`vector_store.upsert_one`**: signature now
  `dense: list[float] | None` across all three drivers. `None` means
  "store this point with sparse only". pgvector writes a NULL column;
  qdrant omits the dense entry from its named-vectors dict; seahorse
  omits the column from the upsert row.
- **`vector_index.chunks.dense`** column is now nullable, and the
  HNSW index is *partial* (`WHERE dense IS NOT NULL`) so sparse-only
  rows don't get indexed for dense KNN and don't appear as
  zero-vector neighbours in the dense leg. The dense leg's
  `ORDER BY dense <=> $1` SQL gains the matching `WHERE dense IS NOT
  NULL` filter. Existing deployments idempotently lose the `NOT NULL`
  constraint and have the legacy full HNSW dropped+rebuilt as partial
  at the next `ensure_collection` (startup).
- **`embed_worker`** distinguishes three cases that used to all
  bucket as failure:
  1. `embed_base_url == ""` → intentional, no embed call attempted,
     log at DEBUG, every row → sparse-only indexed, `succeeded`
     counter increments normally.
  2. embed configured + transient outage → log WARNING once per
     batch, fall through to sparse-only for this batch (do not
     retry-storm). The `_mark_failure` / `vector_retry_count` flow is
     reserved for problems the worker can actually fix on its own
     next pass (sparse encoder failure, vector_store unavailable).
  3. sparse encoder or vector_store failure → real `_mark_failure`,
     normal retry semantics unchanged.

The search side already had the symmetric `query_dense=None` path
in `search_service` and the driver `hybrid_search` implementations,
so the sparse-only fallback became end-to-end correct as soon as
the indexing side stopped withholding rows.

### Manual verification

Reproduces the embed-disabled scenario directly: set `embed_base_url:
""` in `config/app.yaml`, rebuild + restart the backend, create a doc,
wait for `/health` `pending=0`, then search. The doc lands in
`vector_index.chunks` with `dense IS NULL` + posting rows populated,
and the BM25 leg returns it. Confirmed in the docker-compose dev
stack:

```
score=0.0164 title="Symantec DLP issue"
total=1
```

Regression: `bash backend/tests/test_publications_e2e.sh` 97/97,
`bash backend/tests/test_mcp_e2e.sh` 76/76.

### Out of scope (follow-ups)

- **Automatic dense backfill** when an embed endpoint is configured
  *after* sparse-only rows already exist. The current worker keeps
  picking up `vector_indexed_at IS NULL` rows; sparse-only rows have
  it set, so they're considered done. A separate explicit reindex
  tool (or a `dense_pending` flag column) is the cleanest next step.
- pgvector `posting`-shape: this release only validated the `arrays`
  shape (the dev / prod default) end-to-end. The `posting`-shape code
  paths went through the same diff and compile, but were not
  e2e-exercised. Operators on the posting shape should re-run the
  regression suite before pinning `:0.6.2`.

---

## 0.6.1 — 2026-06-04  *(patch — three latent bugs around the 0.6.0 surface, plus envelope close-out)*

Three honest bug fixes that surfaced during the post-0.6.0 review, plus
the leftover piece of the 0.5.6 error-envelope unification. No contract
changes beyond a single new stable error code; no migration needed.

### Bug fixes

1. **`_handle_publication_snapshot` mis-classified non-input failures as
   `INVALID_ARGUMENT`.** The handler caught every `PublicationError` and
   flattened it to `INVALID_ARGUMENT`, even when `create_snapshot` raised
   502 (S3 upload failure — not the caller's fault) or 404 (the row
   vanished between the lookup and the locked re-read). Now maps by
   `e.status_code`: 404 → `NOT_FOUND`, 4xx → `INVALID_ARGUMENT`, 5xx →
   `INTERNAL` (new code, see below). Callers that branched on `code` to
   decide whether to retry vs. fix their input were getting the wrong
   answer for the storage-failure path.

2. **`akb_unpublish(uri=…)` URI branch wasn't vault-bound at the SQL
   layer.** The slug branch already passed `expected_vault_id` to the
   service for belt-and-suspenders IDOR protection; the URI branch
   relied solely on the URI encoding the vault. The URI grammar
   guarantees that holds in practice, but having one model on the slug
   branch and a different model on the URI branch was itself a smell.
   `delete_publications_for_document` / `_for_file` now accept optional
   `expected_vault_id`, and the URI branch threads `access["vault_id"]`
   through. Same explicit binding on both sides.

3. **MCP `call_tool` last-resort `except Exception` broke the 0.5.6
   error envelope.** 0.5.6 (`c00791e`) collapsed every error response
   to `{error, code, hint?, details?}`, but the dispatch-level catch
   was missed and kept returning bare `{error: str(e)}` — no `code`.
   Any handler that `raise`d instead of returning `err(...)` therefore
   shipped a response that broke the canonical envelope contract.
   Catch-all now returns `err(str(e), code=INTERNAL)`, so every
   response path — success, expected failure, and unhandled exception —
   carries the same shape.

### New error code

- `INTERNAL = "internal"` in `app/util/errors.py`. Used by the
  dispatch's last-resort catch and by any handler that needs to surface
  a 5xx-class failure without falsifying caller-side blame.

### Hygiene (no behavior change)

- `Mode.ALL` constant removed — was dead after 0.6.0 dropped the
  publish-time `mode` option.
- `delete_publication()` collapsed to slug-only — no caller passes
  `publication_id` after 0.6.0 (routes use slug, MCP was always
  slug-only); the dual-shape signature was just `# old.` framing.
- `resolve_table_query_publication` no longer says
  `publication.get("mode", Mode.LIVE)` — `mode` is a NOT NULL column
  with `'live'` default, so the `.get` default was a fallback that
  could never fire. Replaced with direct subscript so the code reads
  honestly.
- `publication_meta` had a `elif rt == DOCUMENT: meta["title"] = ...`
  branch that re-assigned the same value `meta` already carried from
  three lines above. Dead elif removed, intent commented.
- `_PUBLIC_FIELDS` renamed to `_PUBLIC_PASSTHROUGH_FIELDS` with a
  docstring naming the two derived keys (`share_url`,
  `password_protected`) that `to_public_dict` adds — single place to
  extend.
- `_row_to_internal_dict` previously accepted an already-parsed dict
  as a silent third branch between the JSON string and None cases.
  Added an explicit `isinstance(qp, dict)` check + clear error for any
  other type.
- `_handle_unpublish` URI branch replaced a `not parsed.identifier`
  defensive guard (unreachable after the kind narrowing above it) with
  `assert parsed.identifier is not None`. Same mypy narrowing, honest
  intent.
- Stale comment on the table_query default title removed.

### Tests

- `backend/tests/test_publications_e2e.sh` — 97/97 (unchanged from 0.6.0;
  the response-shape assertions added in 0.6.0 still pass).
- `backend/tests/test_mcp_e2e.sh` — 76/76.

### Verification

Six agent-driven prod scenarios after each deploy step (doc publish,
file publish, snapshot-rejection-for-doc, `unpublish(uri=<file_uri>)`,
table_query publish→snapshot, list-item-shape-matches-publish) — all
clean. Existing 24 active prod publications keep resolving normally;
no schema migration, contract changes only.

### Migration

None. 0.6.0 callers see the same external shape; only the dispatch
catch-all now returns `code: "internal"` in places that previously
returned `{error: "..."}` with no `code` field. If anything, this is a
contract *strengthening* (envelope is now total).

---

## 0.6.0 — 2026-06-04  *(BREAKING — publication tool surface rewritten)*

The `akb_publish` / `akb_unpublish` / `akb_publications` /
`akb_publication_snapshot` quartet had accumulated several
inconsistencies that confused agent callers: response shapes differed
between the four tools, `publication_id` and `slug` competed for the
"identifier" role, `public_url` / `public_url_full` / `public_base`
all came back together with a null-fallback contract, the `mode`
option overlapped with the dedicated snapshot tool, and
`akb_unpublish(uri=...)` silently rejected file URIs (a bug, not a
design choice). This release replaces the whole surface with a single,
consistent shape.

### One canonical publication dict

Every endpoint (`akb_publish`, `akb_publications`,
`akb_publication_snapshot`, `POST /publications/{vault}/create`,
`GET /publications/{vault}`) now returns the exact same dict shape:

```jsonc
{
  "slug": "...",                  // sole external identifier
  "share_url": "https://...",     // always absolute (see below)
  "resource_type": "document|file|table_query",
  "resource_uri": "akb://...|null",
  "vault": "...",                 // human-readable vault name
  "title": "...|null",
  "mode": "live|snapshot",
  "expires_at": "...|null",
  "max_views": null|N,
  "view_count": 0,
  "allow_embed": true,
  "section_filter": "...|null",
  "password_protected": false,
  "created_at": "...",
  "snapshot_at": "...|null",
  // table_query only:
  "query_sql": "...|null",
  "query_vault_names": [...]|null,
  "query_params": {...}
}
```

**Removed fields** (no longer surfaced to any client):
`publication_id`, `public_url`, `public_url_full`, `public_base`,
`snapshot_s3_key`.

**Internal-vs-public dict boundary**: `publication_service` now has
exactly two helpers — `_row_to_internal_dict(row)` for code that needs
`id` / `password_hash` / `snapshot_s3_key` (route password check,
S3 fetch), and `to_public_dict(internal)` for every response. There
is no `_enrich_publication` post-processing step anymore.

### `AKB_PUBLIC_BASE_URL` is now startup-required

`share_url` is always an absolute URL. The lifespan refuses to start
if `AKB_PUBLIC_BASE_URL` is unset (alongside `AKB_JWT_SECRET` and
`AKB_DB_PASSWORD`). No nullable URL field, no fallback chain, no
client-side string concatenation.

### `akb_unpublish(uri=...)` now accepts file URIs

The old code path called `split_uri(uri, expected_type="doc")`,
silently rejecting file URIs even though `akb_publish(uri=file_uri)`
worked. Now the URI's `kind` drives the cascade:
`doc` → `delete_publications_for_document`,
`file` → `delete_publications_for_file` (previously defined but never
called). table_query publications have no resource URI, so they
remain slug-only.

Response is now `{"deleted": N}` (was a mix of
`{"published": false, "deleted": bool}` and `{"published": false,
"deleted_publications": N}`).

### `mode` is no longer a publish-time option

`akb_publish` and `POST /publications/{vault}/create` no longer accept
a `mode` parameter. Every publication is created with `mode='live'`.
Snapshot is a state transition reached through
`akb_publication_snapshot(slug=...)` — the only path that ever made
sense, since `mode='snapshot'` at create time meant nothing for
document/file publications.

### REST `publication_id` URL params replaced with `slug`

`DELETE /publications/{vault}/{publication_id}` →
`DELETE /publications/{vault}/{slug}`.
`POST /publications/{vault}/{publication_id}/snapshot` →
`POST /publications/{vault}/{slug}/snapshot`.

The internal-only `publication_id` UUID is no longer accepted as a URL
path identifier, no longer returned in responses, and no longer
expected as an unpublish input — `slug` is the single external handle.

### `akb_publication_snapshot` input simplified

Accepts only `{slug}`. The owning vault is resolved from the
publication row and writer access is verified against it (no need
for the caller to pass `vault` — and the prior surface let a writer
on vault A trigger a snapshot of vault B's publication when they
guessed the slug, which is now structurally impossible).

### `section` → `section_filter`

The `akb_publish` / REST publish input now uses `section_filter`,
matching the response field name and the DB column. Document-only.

### Frontend response keys migrated

`frontend/src/lib/api.ts` exports a typed `Publication` interface
matching the new dict. `frontend/src/pages/publications.tsx` uses
`p.slug` for all keying and `p.share_url` for the "Copy link"
button. `frontend/src/components/publish-options-dialog.tsx` already
read `result.slug`, so it was unchanged.

### Migration

Callers using the MCP tools:

| 0.5.x | 0.6.0 |
|---|---|
| `akb_publish(..., mode="snapshot")` | `akb_publish(...)` then `akb_publication_snapshot(slug=...)` |
| `akb_publish(..., section="...")` | `akb_publish(..., section_filter="...")` |
| `akb_publication_snapshot(vault=..., slug=...)` | `akb_publication_snapshot(slug=...)` |
| reading `result.public_url_full` | `result.share_url` |
| reading `result.publication_id` | `result.slug` (it was always the right identifier) |

REST callers:

| 0.5.x | 0.6.0 |
|---|---|
| `DELETE /publications/{vault}/{publication_id}` | `DELETE /publications/{vault}/{slug}` |
| `POST /publications/{vault}/{publication_id}/snapshot` | `POST /publications/{vault}/{slug}/snapshot` |
| `POST /publications/{vault}/create` body `{section: ...}` | `{section_filter: ...}` |
| `POST /publications/{vault}/create` body `{mode: ...}` | (removed — call snapshot endpoint) |

### Tests

`backend/tests/test_publications_e2e.sh` reshaped end-to-end (slug-only
routes, response-shape assertions for the removed fields, new
`akb_unpublish(uri=file_uri)` regression test that exercises the bug
the prior surface couldn't fix). `backend/tests/concurrency/repro_pub_security.sh`
moved off `publication_id` onto `slug`.

---

## 0.5.8 — 2026-06-04  *(minor breaking — `query` alias removed)*

Whole-repo "half-done migration" sweep. The 0.5.4–0.5.7 stream
closed several files cleanly but left a few dead seams behind. This
release retires them.

### `query` alias on `akb_list_vaults` + `akb_browse` removed

The `query` arg was kept "for one minor release" when `filter` became
the canonical name (0.3.x era — `akb_search.query` started to collide
with `query` as filter). That release window expired five versions
ago. Both `tools.py` inputSchemas dropped the `query` property and
`_filter_arg` (`mcp_server/server.py`) no longer reads it.

**Breaking note**: a caller still passing `query="..."` now hits the
0.5.4 unknown-arg gate and gets a fuzzy-hint response pointing at
`filter`. Frontend uses neither; akb-mcp proxy is pass-through. No
known external caller needs migration, but flagged here so anyone who
finds a 4xx in logs can self-diagnose.

### `build_table_name_map` backward-compat keys deleted

`table_data_repo.build_table_name_map` was carrying two extra keys per
table — the raw display name and `replace("-", "_")` — "for pre-fix
callers". After 0.5.5's `pg_short_name` keying landed and the prod
legacy hyphen / non-ASCII tables were renamed (out-of-band rename in
this session), neither key is reachable: the SQL tokenizer accepts
only `[A-Za-z_][A-Za-z0-9_]*`, and no table with a hyphen in its
display name exists any more. Two lines + comment removed.

### Frontend delete-vault dialog text

`delete-vault-dialog.tsx` still promised the dialog would wipe
"sessions, memories" alongside other vault content. Those PG tables
were dropped by migration 031 (0.5.0). Wording updated to match
what's actually deleted.

### Docstring drift

- `ParsedUri` docstring no longer claims "3-tuple unpack backward
  compatibility" — every call site in the codebase reads parsed
  attributes (`parsed.vault`, `parsed.kind`, …), never unpacks.
  Field-order rationale rewritten as plain surface description.
- `frontend/src/lib/api.ts` 7-line "Memory client surface removed in
  v0.5.0" tombstone compressed to a one-liner that describes the
  current state instead of the deleted past.

### Out of scope / deferred

- `_TABLE_NAME_RE` continues to reject hyphen / non-ASCII at create
  time. Existing legacy tables were renamed in this session; making
  create permissive is a separate design (URI escaping, column rules,
  frontend display).
- Boot-time migration list in `db/postgres.py` — 11 entries, all
  idempotent and cheap. Trimming them needs a "schema-state snapshot"
  policy decision (when does an applied migration get folded into
  `init.sql` and dropped from the runner?). Tracked separately.
- `app/main.py:196` `/health` field still emits a raw `{"error": str(e)}`
  — intentional exception per 0.5.7.

### Verified

Unit 16/16; e2e green against 0.5.8 locally on the suites this PR
touches (mcp, security, edit, collection, pg_rbac). Frontend type
check + lint pass.

## 0.5.7 — 2026-06-03

Post-0.5.6 cleanup pass — five findings from a code-quality audit
of the last four releases (0.5.4–0.5.6).

### REST `sql_name` symmetry (issue #110 follow-up)

`GET /api/v1/tables/{vault}` now includes `sql_name` on each table
item, matching what MCP `akb_browse` started returning in 0.5.5. REST
clients were unintentionally excluded from the contract — they had to
guess the sanitisation rule the same way the original seahorse-mcp
table viewer did before #110. Additive field; no breaking change.

### Catalogue-enforcement test (drift gate)

`tests/test_errors_unit.py` gains two AST-level sync tests:

- `test_every_err_call_uses_catalogue_constant` — every `err(code=X)`
  call in `app/` + `mcp_server/` must use a constant from
  `app/util/errors.py`, not an ad-hoc string. Catches the next
  contributor who writes `code="some_new_thing"` inline.
- `test_catalogue_has_no_orphan_constants` — every constant in the
  catalogue must be imported somewhere. Catches forward-declared
  codes that get carried release-to-release without ever shipping a
  call site (`CROSS_VAULT_LINK`, `INTERNAL_ERROR` were exactly this
  in 0.5.6 — see "Dropped" below).

Together these make the 0.5.6 "one shape" promise self-enforcing
rather than depending on review vigilance.

### Dropped

- `CROSS_VAULT_LINK`, `INTERNAL_ERROR` — declared in 0.5.6's
  catalogue but never imported. YAGNI; re-add when the first call
  site lands.

### Internal cleanup (no behaviour change)

- `app/services/table_service.py`: dropped the late `import re as _re`
  alias — the file already has `import re` at the top, and `_re.compile`
  was only used in two patterns that now just say `re.compile`.
- `_enrich_undefined_error` docstring rewritten to spell out the
  canonical envelope it now returns (was accurate but vague — easy to
  mis-read by a future maintainer).

### Tests

Unit: 16/16 (5 envelope shape + 2 catalogue sync + 3 fuzzy_hint
+ 1 TOOLS↔_HANDLERS sync + 5 table identifier).

E2E: re-ran the suites touched by 0.5.4–0.5.6 (mcp, security, edit,
collection_lifecycle, pg_rbac, stdio_files, put_file_param) against
0.5.7 locally — all green.

## 0.5.6 — 2026-06-03  *(breaking error-response shape)*

Error responses across the backend now share one envelope. Until
0.5.5 there were ~6 distinct shapes — bare `{error}`, `{error,
code}`, `{error, code, pg_sqlstate}`, `{error, hint, available_*}`,
`{error, message, hint}` — and every new handler that wanted to
surface a hint or metadata reinvented a slightly different one.
Agents that wanted to auto-recover had to learn each case's field
names; new error paths kept proliferating new shapes.

### Canonical shape

Every error return from `akb_*` MCP tools and the REST surface now
matches:

```json
{
  "error":   "<human-readable message>",
  "code":    "<stable enum>",
  "hint":    "<optional self-correction guidance>",
  "details": { "<optional case-specific metadata>": "..." }
}
```

`error` + `code` are always present. `hint` and `details` are
opt-in. **Top-level meta fields that used to live alongside `error`
have moved into `details`** — `available_columns`,
`available_tables`, `available_arguments`, `pg_sqlstate`,
`doc_count` / `file_count` / etc. on a non-empty-collection error.

### Code catalogue (initial)

Stable strings, defined in `app/util/errors.py`:

| code                | When                                                                     |
|---------------------|--------------------------------------------------------------------------|
| `not_found`         | Resource doesn't exist (vault, doc, table, version, publication, user)    |
| `permission_denied` | PG ACL denied (cross-vault probe); `details.pg_sqlstate` carries SQLSTATE |
| `vault_archived`    | Write attempted against an archived vault                                 |
| `invalid_argument`  | Generic argument-shape problem (missing required, wrong format, …)        |
| `invalid_uri`       | `akb://…` URI couldn't be parsed                                          |
| `invalid_path`      | Collection / file path failed normalisation                               |
| `unknown_argument`  | Tool called with an arg key not in its schema (0.5.4)                     |
| `unknown_tool`      | `_dispatch` got a tool name not in `_HANDLERS`                            |
| `conflict`          | OCC mismatch / non-empty collection delete without `recursive`            |
| `no_op`             | Update request had nothing to update                                      |
| `edit_failed`       | `akb_edit` couldn't apply (no match / non-unique / empty old_string)      |
| `multi_statement`   | `akb_sql` got `;`-separated statements                                    |
| `method_not_allowed`| `akb_sql` got DDL or other non-DML                                        |
| `sql_error`         | Generic PG error after enrichment                                         |
| `undefined_column`  | SQL column doesn't exist; `details.available_columns` + `hint`            |
| `undefined_table`   | SQL relation doesn't exist; `details.available_tables` + `hint`           |
| `cross_vault_link`  | (reserved for future link cross-vault rejection)                          |
| `self_link`         | `akb_link` source == target                                               |
| `internal_error`    | Uncategorised exception fall-through (prefer a specific code over this)   |

### Breaking changes

If you parse error responses programmatically:

1. **`error` is now always a human message**, not sometimes a code.
   The old `{"error": "edit_failed", "message": "..."}` shape is
   gone — use `code == "edit_failed"` and read `error` for the
   message.
2. **Aux fields moved under `details`**. `response.available_columns`
   → `response.details.available_columns`. Same for
   `available_tables`, `available_arguments`, `pg_sqlstate`,
   `doc_count` / `file_count` / `sub_collection_count` / `table_count`
   on `akb_delete_collection`.
3. **`hint` stays top-level** (it's the dominant self-correction
   signal — burying it under `details` would hurt agent UX).

The frontend uses only `error` (verified — `frontend/src/lib/api.ts`
throws `new Error(body.error || body.detail)`) and the akb-mcp
stdio proxy is pass-through, so neither needs changes. Direct REST
clients and agents that inspected the aux fields by their old
top-level names need to look one level deeper.

### Tests

- `test_errors_unit.py` (new, 5 cases): envelope shape — minimal,
  with hint, with details kwargs, `code` always present.
- E2E migrated: `test_mcp_e2e.sh` (`available_columns` →
  `details.available_columns`), `test_edit_e2e.sh` and
  `test_security_edge_e2e.sh` (`error == "edit_failed"` →
  `code == "edit_failed"`, `message` → `error`).
- Full regression: unit 30 passed; main / security / pg_rbac e2e
  green against the 0.5.6 backend.

## 0.5.5 — 2026-06-03

Vault tables with hyphenated or non-ASCII display names are now
reachable via `akb_sql`, and `akb_browse` advertises the SQL identifier
each table actually responds to. Fixes paired issues #110 + #111
surfaced by the seahorse-mcp-agent-server table-viewer modal.

### What went wrong

Three call sites — `pg_table_name` (DDL), `build_table_name_map`
(rewriter map), and the browse table-item builder — each ran their
own slightly-different sanitisation of the display name. The
mismatches:

- `pg_table_name` collapsed every non-`[a-z0-9]` character to `_`, so a
  Korean name like `공공사업기획` became the PG table
  `vt_<vault>__________`.
- `build_table_name_map` only stripped hyphens, keeping the original
  Korean characters as map keys. The rewriter's tokenizer accepts only
  `[A-Za-z_][A-Za-z0-9_]*`, so those Korean keys never matched and the
  table was unreachable.
- `akb_browse` surfaced the display name as `name` with no field that
  exposed the SQL-side identifier, leaving clients to guess
  AKB's sanitisation rule. The seahorse-mcp PR #193 was shipping a
  hyphen-to-underscore client-side guess as a workaround.

### Fix

Single sanitisation function `_sanitize_pg_part` in
`table_data_repo`; both `pg_table_name` and the new
`pg_short_name` (the right half of `vt_<v>__<t>`) call it. The
rewriter map now keys off the fully-sanitised short form, and
`akb_browse` table items expose it as `sql_name`. Backward-compat
keys for the previous display-name lookup are preserved.

After the fix:

- `akb_browse(vault="demo")` returns `{name: "pipeline-snapshots",
  sql_name: "pipeline_snapshots", ...}` and `{name: "공공사업기획",
  sql_name: "______", ...}`.
- Both `SELECT * FROM pipeline_snapshots` and `SELECT * FROM ______`
  resolve through the rewriter to the real PG table.

### Tests

- Unit (`test_table_identifier_unit.py`, 5 cases): pg_short_name ↔
  pg_table_name agree on every input shape; sanitiser idempotent;
  Korean → all-underscore; rewriter resolves all-underscore; quoted
  identifiers untouched.
- E2E (`test_mcp_e2e.sh` §11b, 4 cases): create hyphen + Korean
  tables, browse exposes correct `sql_name`, round-trip the value
  through `akb_sql` and confirm both queries return rows.

## 0.5.4 — 2026-06-03

MCP `_dispatch` now rejects unknown tool arguments with a fuzzy hint
instead of silently letting them through.

Before: a typo like `akb_activity(user="someone")` (real arg name:
`author`) fell through `args.get("author")` with no signal, the filter
quietly disabled, and the unfiltered commit list came back looking
correct. An agent that trusts its own argument spelling has no way to
notice. This was the exact failure mode that motivated the gate — a
session ran a vault-permission audit, two `user=...` calls returned
identical author-unfiltered output, and the agent reported the result
as if the filter had applied.

Fix: build `_TOOL_ARG_NAMES` from the `TOOLS` schema list at import
time, and in `_dispatch` reject any argument key that isn't in the
allowed set. The response uses the same `{error, hint,
available_arguments}` shape that `table_service._enrich_undefined_error`
already returns for SQL column / table not-exist errors, so the
fuzzy-hint tone is uniform across the API surface.

The `fuzzy_hint` helper (Top-3 close matches via `difflib`, capped
fallback list) moves from `table_service` to `app.util.text` so both
callers share a single implementation.

New tests:
- Unit: `fuzzy_hint` shapes (close match / fallback / truncation) and
  AST-based `TOOLS ↔ _HANDLERS` sync assertion (no heavy imports).
- E2E: `test_security_edge_e2e.sh` §10 covers the activity
  `user`→`author` typo path plus a regression guard that a valid call
  still passes through the gate.

Follow-up not in this release: error-response shape standardization
across handlers (currently ~6 distinct shapes — `{error}`,
`{error, code}`, `{error, code, hint, available_*}`, …). Tracked
separately; this PR deliberately reuses the existing
`_enrich_undefined_error` shape rather than introducing a seventh.

## 0.5.3 — 2026-06-02

Document `status` coherence: leaned the lifecycle to 3 states and gave
`archived` a real effect, after an audit found status was 100%
descriptive (it gated nothing) and the 4th state was vestigial.

### `superseded` state + `supersedes` column removed (3-state lifecycle)

The 4-state model (`draft`/`active`/`archived`/`superseded`) was never
operationalized: no code transitioned states, the `superseded` value and
its paired `documents.supersedes` UUID FK were never read or written.
Leaned down to **`draft` → `active` → `archived`**. `superseded` is no
longer accepted (`akb_put`/`akb_update` return 422; both now validate the
status enum — previously only `put` did). Migration 032 drops the unused
`documents.supersedes` column (idempotent `DROP COLUMN IF EXISTS`).

### `archived` is now hidden from default search + browse

Previously `status` did not affect any read path. Now `archived` means
something: `akb_search` and `akb_browse` (REST + MCP) **exclude archived
documents by default**, with an opt-in `include_archived: true`. The
default `draft` on create is unchanged — the intended flow stays
draft → promote.

Concretely: a SQL `status != 'archived'` predicate on the search
document-candidate prefilter and the browse depth query; `include_archived`
threaded through `SearchService.search`, `DocumentService.browse` /
`_browse_docs`, and `DocumentRepository.list_docs_by_depth`, plus the
`akb_search`/`akb_browse` tool schemas and REST routes. The `akb-mcp`
proxy forwards the new param transparently (no proxy release).

Verified: `superseded` rejected on put + update (422); migration 032
drops the column on boot; browse + (embedding-backed) search hide
archived by default and include it with `include_archived=true`;
`test_mcp_e2e` 76/76, browse/search e2e green, status unit tests.

## 0.5.2 — 2026-06-02

Continuation of the v0.5.0/v0.5.1 cleanup. One more leftover surfaced
during a post-deploy MCP probe: the `akb_help` tool schema description
still listed `memory` and `sessions` as valid categories, and named
`link-documents` (the pre-rename workflow) instead of `link-resources`.

Tool descriptions are part of the `tools/list` MCP response that every
agent client receives at handshake — they show up verbatim in the agent's
own prompt. Listing dead categories there was the exact "leftover trace
that confuses people" failure mode the v0.5.1 audit set out to avoid; it
slipped because the audit grepped for service names + endpoints, not for
literal references inside tool schema descriptions.

Fix: rewrite the `topic` description against the actual `_HELP` keys —
`(quickstart, documents, search, tables, files, access, history,
publishing, relations)` for categories, `(link-resources, research,
onboarding, data-tracking, vault-skill)` for workflows. Also dropped
the stray `todos` entry (which was never an `_HELP` key in the first
place; the original description had it for navigation only).

No behavioural change. Verified by MCP probe against the deployed
instance after 0.5.1: `akb_help(topic="memory")` already returned
`No help found`; only the discovery hint was misleading.

## 0.5.1 — 2026-06-02

Cleanup of v0.5.0 leftovers. The agent-memory feature removal in 0.5.0
landed cleanly on the backend but left a handful of stale references
that would confuse anyone reading the code or the UI:

- **Frontend Settings page**: the "Memory" tab still rendered and
  called `/api/v1/memory` (404 after 0.5.0). The tab + its component
  (`memory-tab.tsx`) + its test (`memory-tab-chips.test.tsx`) + the
  `Memory` / `recallMemories` / `forgetMemory` / `forgetCategory`
  exports in `lib/api.ts` are all removed; settings.tsx no longer
  declares a `memory` `TabId`.
- **README**: the MCP tool table still listed
  `akb_remember/akb_recall/akb_forget` and `akb_session_start/end`. The
  row is replaced with a short paragraph pointing at the
  `/api/v1/agent-sessions` REST surface and the auto-provisioned memory
  vault, so a reader sees the correct mental model on first scan.
- **tools.py docstring** referenced `memory_id` as one of the
  non-URI-addressable opaque handles; removed.
- **Deprecation-note version labels** in the e2e shells + concurrency
  unit test said "retired in v0.4.0" — these were actually retired in
  v0.5.0 (the 0.4.x stream was license + concurrency fixes). Fixed
  inline so anyone tracing the retirement back to a release lands on
  the right one.
- **`settings-tokens-setup.test.tsx`** still mocked `recallMemories` —
  removed so the test stays accurate against the trimmed client API
  surface.

No backend runtime contract change. No new MCP tools, no schema
change. Just trace cleanup.

## 0.5.0 — 2026-06-02

### Agent memory — vault-shaped, REST-only (breaking)

The `akb_remember` / `akb_recall` / `akb_forget` MCP tools and the
`memories` / `sessions` PG tables are **removed**. Agent dedicated
memory is now expressed as a per-user vault (`agent-memory-{username}`)
with per-session collections at `sessions/{date}/{agent_id}/{session_id}`
and a `recap.md` document at end of session.

The new surface lives at `/api/v1/agent-sessions` (Bearer auth, REST,
**not MCP**) and is intended to be driven by lifecycle plugins
(`akb-claude-code`, `akb-cursor`, `akb-codex`) hooked into agent
SessionStart / PreCompact / SessionEnd / UserPromptSubmit events. The
agent itself never calls these endpoints — they sit outside the
tool-use loop, so the agent's tool list is unpolluted by lifecycle
plumbing.

#### Removed

- MCP tools: `akb_remember`, `akb_recall`, `akb_forget`
- Services: `app.services.memory_service`, `app.services.session_service`
- REST routes: `/api/v1/memory*`, `/api/v1/sessions/start`, `/api/v1/sessions/{id}/end`
- PG tables: `memories`, `sessions` (dropped by migration 031 —
  unconditional, no FK references existed)
- Concurrency test `INV-3` (covered the removed SessionService)
- Help topic: `memory`, `sessions`
- Activity / recent / diff endpoints relocated from
  `app.api.routes.sessions` to `app.api.routes.activity` (the original
  file was 60% session-management, 40% activity-history; once the
  session bits left, the rename made the remaining contents honest)

#### Added

- `app.services.agent_memory_service.AgentMemoryService` — vault
  auto-provisioning + session lifecycle + recall.
- REST endpoints under `/api/v1/agent-sessions`:
  - `POST /agent-sessions/{session_id}` — start (idempotent on
    `session_id`; SessionStart with `source=resume|clear|compact`
    returns the existing collection rather than 409).
  - `POST /agent-sessions/{session_id}/end` — write `recap.md` with
    `type: session` frontmatter; accepts the Cursor-style `reason`
    enum (`completed | aborted | error | window_close | user_close |
    stop`) and an independent `outcome` enum
    (`success | partial | abandoned`).
  - `POST /agent-sessions/{session_id}/snapshot` — durable partial
    summary for PreCompact-class events. Each call writes a sequential
    `snapshot-NNN.md` rather than mutating collection metadata, so
    every snapshot is git-versioned.
  - `GET /agent-sessions/{session_id}/context` — preferences /
    learnings / parent-recap injection for UserPromptSubmit-class
    hooks (synchronous by contract).
  - `GET /agent-sessions/{session_id}` — status (`ended` flag,
    `recap` pointer).
  - `GET /agent-sessions` — list the caller's sessions, optional
    `agent_id` filter.
- Migration `031_drop_memories_sessions.py`.
- E2E suite `backend/tests/test_agent_sessions_e2e.sh` (28 cases,
  covers auto-provision, idempotency on resume/compact, snapshot
  sequence, parent-recap injection across agents, ungraceful end with
  `reason=window_close`, list/filter, validation rejects, auth).

#### Convergent design — sourcing

The REST contract was synthesised from a cross-harness audit of agent
lifecycle hooks (run 2026-06-02 — see
`product/akb/design-proposals/akb-agent-memory-rest-final-design-2026-06-02-v050.md`).
Headline findings the API honours:

- Claude Code (1.0.85+), Cursor (1.7), and OpenAI Codex CLI (April
  2026) all expose a SessionStart hook that fires on
  resume / clear / compact / startup with the source as a discriminator
  field — the API is idempotent on `session_id`-in-path so the plugin
  does not need to dedupe client-side.
- All three agents pass at least `session_id`, `transcript_path`,
  `cwd`, and `hook_event_name` on stdin; the start body accepts the
  superset of these so a single plugin contract drives all three.
- Cursor's `sessionEnd` carries an explicit `reason` enum — the API
  adopts it verbatim plus `stop` to cover Claude Code's `Stop` hook.
- Claude Code natively supports `{type: "http", url, headers:
  {"Authorization": "Bearer $AKB_PAT"}, allowedEnvVars: ["AKB_PAT"]}`,
  so the plugin can call AKB directly from the hook script with no
  wrapper — Bearer auth on the REST endpoints is sufficient.

#### Migration

`memories` and `sessions` are dropped without backfill. The data was
never user-visible outside of the `akb_remember` tool; operators who
need to retain it must snapshot before upgrade. The recommended
replacement workflow is to write any persistent agent state into the
auto-provisioned memory vault through the lifecycle plugin (or
directly via `akb_put` to the vault — it is an ordinary vault).

The plugin (`packages/akb-claude-code/`) is a separate work-item; this
release is the backend it will call.

## 0.4.3 — 2026-06-02

`akb_put` can now set the document `status` on create.

### Optional `status` on document create

`akb_put` previously hard-coded `status: draft` into both the git
frontmatter and the `documents` row — the only way to land an `active`
document was to follow up with `akb_update`. `DocumentPutRequest` now
takes an optional `status` (default `"draft"`, so existing behaviour is
unchanged) that is stamped through to the frontmatter + DB row. Pass
`status: "active"` (or `archived`/`superseded`) to publish on create.

The value is validated against the known set
(`draft`/`active`/`archived`/`superseded`) in `DocumentService.put`
before any git/DB work — an unknown status returns a clean 422 instead
of silently landing a typo. Status remains **descriptive metadata** — it
does not gate search, browse, or access; this just removes the
put-then-update dance.

The MCP `akb_put` tool schema exposes the new `status` enum; the
`akb-mcp` proxy forwards it transparently (no proxy release needed). No
schema change.

Verified: REST + MCP round-trip (`status:"active"` → frontmatter + DB
`active`; default → `draft`; bad value → 422); `test_mcp_e2e` 76/76,
`test_edit_e2e` 37/37; unit tests
`test_put_request_status_defaults_to_draft_and_accepts_active`,
`test_put_rejects_unknown_status`.

## 0.4.2 — 2026-06-02

Collection-retirement vs document-PUT race: an unhandled foreign-key
violation surfaced as HTTP 500 instead of a clean conflict.

### `akb_put` into a collection being deleted returned 500

When a recursive collection delete commits in the exact window between a
concurrent PUT's `get_or_create` (which observed the collection) and that
PUT's `INSERT INTO documents` (which still references the now-gone
`collection_id`), the insert trips `documents_collection_id_fkey`. The
delete side is fine — `collection_id` is `ON DELETE SET NULL`, so existing
docs are re-homed — but a *new* insert against the vanished id is an FK
violation that `document_repo.create` did not catch, so it bubbled up as
an unhandled `asyncpg.ForeignKeyViolationError` → HTTP 500.

`create` already maps a `UniqueViolationError` (duplicate path) to a 409;
it now maps a `ForeignKeyViolationError` the same way, with a clear
"Target collection or vault was concurrently deleted" message. The racing
writer gets a clean, retryable 409 instead of a 500. No schema change.

Found via an external "E06 collection retirement race" report (40 PUTs
racing a recursive collection delete). Note: the report's primary symptom
— all 40 PUTs as transport-level "status 0" — was the 0.4.1 pool-deadlock
(the deployment under test had regressed to 0.4.0); with the pool fix in
place the deadlock is gone and only this residual FK 500 remained.

Verified: E06 repro (40 PUTs, seeded to widen the race window) returned
`{200, 500}` before and `{200, 409}` after (5xx → 0); `test_mcp_e2e`
76/76, `test_collection_lifecycle_e2e` 36/36; deterministic unit test
(`test_create_with_deleted_collection_raises_conflict`). Repro harness:
`backend/tests/concurrency/repro_e05_e06_delete_race.py`.

## 0.4.1 — 2026-06-02

Connection-pool deadlock on the document write paths under a concurrent
write burst. Reproduced from an external "E01 multi-vault knowledge
burst" report (100 PUT + 300 GET returned transport-level "status 0").

### Document writes deadlocked the pool at ≥ `pool_size` concurrent writers

`put`/`update`/`edit`/`delete` each acquired **two** pool connections at
once: `_path_lock()` held one connection (`lock_conn`, inside a
transaction holding the `pg_advisory_xact_lock`) for the whole critical
section, and the body then did a **second** `pool.acquire()` for the
chunks/relations/events transaction. With `max_size=20`, once 20
concurrent writers each held a lock connection and then all waited for a
second connection, none could free one — a textbook hold-and-wait
deadlock. It only broke when PG's `idle_in_transaction_session_timeout`
(60s) killed the idle lock transactions, so clients saw 60s hangs →
`ReadTimeout`. `/livez` stayed green the whole time (it touches neither
the pool nor the event loop), which is why the failure hid from health
checks. Reads were collateral: every DB-touching request starved while
the 20 connections sat frozen.

The trigger is just **20 simultaneous writes to one pod** — a realistic
bar (a bulk import, or ~20 agents), not only a synthetic stress test.

Fix: each writer now holds **exactly one** pool connection. `_path_lock`
yields its connection and every DB statement of the critical section
(conflict pre-check, `get_or_create`, `create`/`update`, chunks,
relations, events, publication cascade, doc-row delete, collection
count) runs on that one connection's transaction. `document_repo`'s
`create`/`update`/`update_hash` gained a `conn=` parameter
(backward-compatible) so they reuse the caller's connection instead of
acquiring their own. The pool is now a clean backpressure queue: the
21st concurrent writer waits for a free connection instead of
deadlocking. As a bonus, each write is now fully atomic in one
transaction (doc row + chunks + edges + events commit or roll back
together). No schema change, no migration.

Verified: a 100-PUT + 300-GET multi-vault burst that returned 0/100 PUT
and 2/300 GET before now returns 100/100 and 300/300; `test_mcp_e2e`
76/76, `test_edit_e2e` 37/37, `test_concurrency_repro_e2e` 22/22. Repro
harness lives at `backend/tests/concurrency/repro_e01_multivault.py`.

## 0.4.0 — 2026-06-02

License change: **PolyForm Noncommercial 1.0 → Business Source License
1.1**. No runtime contract change; this release exists to mark the
license transition cleanly.

The BSL 1.1 ships with a 100 Named Seats Additional Use Grant — small
commercial deployments that were previously forbidden are now
explicitly permitted, while large-scale or third-party-hosting use
still requires a commercial license. Each release converts
automatically to Apache License 2.0 four years after its first public
distribution.

See [LICENSE](../LICENSE) for the load-bearing text and
[LICENSE-CHANGE.md](../LICENSE-CHANGE.md) for the rationale and FAQ.

Releases ≤ 0.3.6 remain under PolyForm NC 1.0 as originally distributed.

## 0.3.6 — 2026-05-28

The "P2" cut of the functional/logic review — four data-integrity /
contract bugs plus one latent publication-cascade bug. Each was
designed from a current-code blueprint (adversarially checked) and
verified with a unit test. No schema change, no migration.

### Archived vaults are now genuinely read-only (both directions fixed)

The archive contract was broken in two opposing ways:
- **Writes weren't blocked.** `check_vault_access` only enforced the
  archived guard for `required_role == "writer"`, and the akb_sql write
  surface gated at `reader` then relied on PG ACL — which has no archive
  concept. A writer/admin/owner could still `INSERT/UPDATE/DELETE` (and
  `drop_table`/`alter_table`) on an archived vault.
- **Reads broke after reconcile.** `_reconcile_vault_roles` fetched only
  non-archived vaults and then *dropped* every group role not in that
  set, so on the next reconcile (startup + periodic) an archived vault's
  reader role + table GRANTs were dropped and `akb_sql` SELECT returned
  42501 for everyone incl. the owner. `_diff_vaults` used a different
  vault set, so diff/reconcile never converged (`is_clean()` never True).

One coherent model now: archived = READ-ONLY. The write block lives in
the app layer — `execute_sql` rejects any non-SELECT against an archived
referenced vault, and `check_vault_access`'s guard fires for `writer`
AND `admin` (so create/alter/drop table are refused), positioned before
the admin/owner short-circuits so even a system admin is blocked. PG
write grants are intentionally preserved (so unarchive is instant), and
the reconciler now keeps archived vaults' roles by fetching ALL vaults —
matching `_diff_vaults`. `delete_vault` passes a new `allow_archived=True`
so you can still delete an archived vault.

### `alter_table` reserved-column guard

`create_table` rejected `id`/`created_at`/`updated_at`/`created_by`, but
`alter_table` didn't — so `drop_columns=["id"]` dropped the table's
primary key, and `add_columns=[{name:"created_at",type:"text"}]` made
the registry lie about a bookkeeping column's type. A shared
`_validate_column_name` now guards add/drop/rename in both paths
(reserved names + `^[a-z][a-z0-9_]*$` shape so the registry name can't
diverge from its `safe_ident` PG identity), with the MCP handler
surfacing the `ValueError` as a friendly error.

### Collection delete handles tables

`CollectionService.delete` enumerated only documents and files, never
`vault_tables` — so a collection containing only a table passed the
empty-mode check and was silently destroyed, and even recursive delete
left the table (re-homed to vault root via `collection_id`
ON DELETE SET NULL). It now lists tables under the prefix (`FOR UPDATE`),
counts them in the empty-mode 409, and in recursive mode tears each one
down (dynamic PG table + chunk outbox + registry row + edges) inside the
same transaction, returning a `deleted_tables` count.

### Embedding response paired by `index`, not array order

`_embed_call` zipped the embeddings response to its inputs by position.
The OpenAI embeddings contract pairs each output to its input via the
item's `index` field; an OpenAI-compatible gateway that reassembles a
batched response out of order would silently attach vectors to the wrong
chunks. The response is now reordered by `index` with a completeness
assertion (`{0..n-1}`); a malformed/gapped index set is treated as a
transient error so the worker retries.

### Fix: `delete_publications_for_document` UUID branch built a legacy URI

When called with a doc UUID (vs a canonical URI), it materialized
`akb://V/doc/{path}` (pre-0.3.0 legacy shape) which never matched the
canonical `akb://V/coll/{coll}/doc/{name}` stored in
`publications.resource_uri` — so the cascade silently left orphan
publications. Now built via `doc_uri`. (Dormant — the only live caller
passes a canonical URI and the real doc-delete path already uses
`doc_uri` — but a latent landmine, now closed.)

### Tests

- `test_invariants_unit.py`: archived read-only (write blocked / read
  works), alter reserved-column guard (PK survives), collection delete
  table teardown + empty-mode reject, embed index reorder, and the
  publication-cascade canonical match.
- Modernized two stale `test_collection_*` cases that still inserted into
  the `vault_files.collection` column dropped in migration 020.

Regression: `test_mcp_e2e` 76/76, `test_pg_rbac_e2e` 50/50,
`repro_pub_security` 4/4 SAFE, unit suite green. Archived-vault model
verified end-to-end (read 200, write/DDL refused).

## 0.3.5 — 2026-05-28

Permanently fixes the recurring migration-026 boot crash and stops new
legacy-shape edges from being created. The 0.3.3 guard only skipped 026
when no legacy doc URIs remained; it did not make the rewrite itself
safe. Legacy edges kept being (re)created by an external caller, so
every cold restart re-tripped the
`edges_source_uri_target_uri_relation_type_key` UNIQUE violation and the
backend crash-looped (twice now in production, each needing a manual DB
cleanup).

### Fix — migration 026 is now conflict-safe (F2)

Before each rewrite of an `edges` URI column, 026 now DELETEs legacy
rows whose canonical-rewritten form would collide with an existing row,
preferring to keep the canonical row (or the smaller id among legacy
twins). Applied to the doc-shape regex rewrite and the table/file
temp-table rewrites, for both `source_uri` and `target_uri`. The
migration is now idempotent AND conflict-safe regardless of the data
state — verified by seeding a legacy↔canonical twin and running 026
twice with no error. (This is the exact cleanup that previously had to
be done by hand on every crash.)

### Fix — `akb_link` stores canonical URIs (F1, root cause)

`kg_service.link_resources` inserted the caller-supplied `source_uri` /
`target_uri` verbatim. An external tool calling `akb_link` with a
legacy-shaped but parseable URI (`akb://V/doc/{coll}/{name}`) therefore
persisted a legacy edge, which 026 then collided on. Both endpoints are
now canonicalized from their parsed parts (new
`kg_service.canonicalize_resource_uri` helper) before insert, so the
explicit-link path can no longer introduce legacy edges. (Edge
extraction via `_store_edge` already canonicalized; this closes the
remaining writer.)

### Operator notes

- No schema change.
- After this release, a cold restart no longer crashes even if legacy
  edges exist — 026 self-heals. Existing prod legacy edges are
  rewritten/deduped on the next boot.
- The external tool that was emitting legacy `akb://V/doc/{coll}/{name}`
  link URIs (observed in the `pdf-parser-test` vault) should still be
  updated to send canonical URIs; AKB now tolerates either.

## 0.3.4 — 2026-05-28

Security + data-integrity patch. Findings came out of a full
functional/logic review of the backend (20-subsystem multi-agent pass,
55 confirmed findings); this release lands the highest-priority cut.
Each fix was reproduced in the audit stack BEFORE the change and
re-verified SAFE after. No schema change, no migration.

### Security — publication public surface (unauthenticated)

Publications are served at `/api/v1/public/{slug}` with no auth, so
these were directly exploitable by anyone with the URL.

- **Public `table_query` ran as the privileged pool role.**
  `resolve_table_query_publication` executed the canned SQL on the
  default service-role connection with only `SET TRANSACTION READ ONLY`
  — no `SET LOCAL ROLE`, no table ACL. A publication such as
  `SELECT password_hash FROM users` / `SELECT token_hash FROM tokens` /
  `SELECT * FROM vt_othervault__secret` returned rows to unauthenticated
  visitors (verified: `SELECT count(*) FROM users` → 59 rows;
  `SELECT current_user` → `akb`). Now the query runs under the
  publication CREATOR's PG role (`SET LOCAL ROLE akb_user_<created_by>`),
  so PG returns 42501 for anything the creator could not read via
  `akb_sql`. Publications without a recorded creator fail closed (403).
  Adds `s.created_by` to the resolve SELECT.
- **`akb_publish` / `create_publication_route` now authorize every vault
  in `query_vault_names`,** not just the route vault — a writer on one
  vault could otherwise publish a query reading another vault's tables.
- **`delete_publication` IDOR fixed.** The REST delete route bound the
  delete only to the publication id, ignoring the route vault, so a
  writer on any vault could delete any publication by id. Now scoped to
  `WHERE id=$1 AND vault_id=$2`; returns 404 otherwise.
- **`create_snapshot` cross-vault fixed.** Loaded the publication by id
  with no vault filter (REST and MCP), letting a writer on vault A
  force-execute and snapshot vault B's publication. Now binds to the
  authorized vault and rejects with 404 before running the query / S3
  write.

### Data integrity / correctness

- **`delete_vault` orphaned file-chunk vectors when S3 is configured.**
  The 0.3.2 file-chunk outbox enqueue ran AFTER the early
  `DELETE FROM vault_files` (which only fires when S3 is configured), so
  it read zero rows and every file chunk CASCADE-dropped from PG without
  a `vector_delete_outbox` entry — permanent orphan points. The 0.3.2
  unit test missed it because the audit stack has no S3. File ids are now
  captured (`SELECT id, s3_key`) and enqueued BEFORE the delete.
- **`FileService.delete` swallowed chunk-delete failures.** The
  `delete_file_chunks` call was wrapped in a `try/except` that logged and
  continued, defeating the 03-F1 contract (the enqueue is meant to RAISE
  so a failure rolls back the file delete). Removed; failures now roll
  back the whole delete like the document/table/vault paths.
- **Collection-scoped search 500'd.** The search ACL prefilter's
  file-candidate branch filtered on `vault_files.collection`, a column
  dropped in migration 020 (replaced by `collection_id`). Any
  `search?...&collection=X` with the default `doc_type` raised
  UndefinedColumn and 500'd the whole request. Now joins `collections`
  on `collection_id` and prefix-matches `c.path`, same as the documents
  branch.

### Tests

- `backend/tests/concurrency/repro_pub_security.sh` — before/after
  VULNERABLE↔SAFE probes for the publication authz holes + the search
  crash.
- `test_invariants_unit.py`: `test_inv7b` (delete_vault file outbox with
  S3 configured) and `test_p1_2` (FileService.delete rollback).

Regression: `test_mcp_e2e` 76/76, `test_invariants.sh` 9/9, unit 6/6.
Legit flows reverified (own-table publication view, authorized
multi-vault publish, owner delete/snapshot).

## 0.3.3 — 2026-05-28

Hotfix on top of 0.3.2. The 0.3.2 image failed to start on existing
prod-shaped state: migration 026 (`uri_collection_prefix`, original
0.3.0 work) re-ran on every backend boot and tripped a
`UniqueViolationError` on the second pass.

### Cause

`026_uri_collection_prefix._run` rewrites legacy `akb://V/doc/{coll}/{name}`
URIs to the canonical `akb://V/coll/{coll}/doc/{name}` shape across
`edges`, `publications`, `events`. After the first deploy on a vault
the rewrite is complete, but the migration is still in the registry
that runs on every startup. New edges written between 0.3.0 and 0.3.2
ended up with the canonical shape directly; the second pass of the
rewrite would map those onto each other, colliding on
`UNIQUE (source_uri, target_uri, relation_type)`.

This is an idempotency bug in the original 0.3.0 migration, not in
the 0.3.2 fix. It surfaced now because nothing had been forcing a
backend rolling restart on these databases since 0.3.0 went out.

### Fix

`026._run` now starts with a cheap probe: a single SQL that checks
whether any URI column still matches the legacy shape. If none does,
the migration logs "no legacy URI shapes remain; skipping" and
returns. The probe is `LIMIT 1` so it's O(1) once the indexes
warm up.

### Notes for operators

- 0.3.2 was tagged + released but the image never made it past
  startup on any cluster that had previously processed migration
  026. Use 0.3.3.
- No schema change. The probe is read-only.
- 0.3.2 changelog body is preserved below for reference.

## 0.3.2 — 2026-05-28

Follow-up patch to 0.3.1. One new finding surfaced while writing the
invariant test suite added in 0.3.1, plus the suite itself.

### Fix: `delete_vault` enqueues file chunks for vector-store deletion

`access_service.delete_vault` already iterated `vault_tables` and ran
`_drop_source_chunks_with_outbox(conn, "table", id)` so the
vector-store points for table-metadata chunks got enqueued into
`vector_delete_outbox` before the cascade fired. The matching loop
over `vault_files` was missing.

Effect of the gap: `chunks.vault_id ON DELETE CASCADE` still removed
the file chunks from PG when the vaults row went, but
`vector_delete_outbox` doesn't ride the cascade, so the vector store
kept the points. Production vector stores accumulated one orphan
point per chunk per file in every deleted vault.

Why the audit-v2 pass missed it: the `delete_vault_chunks` docstring
claimed "tables/files CASCADE through their own vault_tables /
vault_files FKs at vault-drop time — their chunk cleanup is handled
in the service delete hooks." Half-true: vault_tables/vault_files
rows do cascade, but `chunks.source_id` has no FK (polymorphic
source), and the "service delete hooks" only existed for tables.

Fix mirrors the table loop inside the same outer transaction so the
outbox INSERT commits atomically with the chunks DELETE.

Surfaced by a multi-assertion invariant test (`post == 0 AND outbox
== 3`) — the single-condition "no orphan chunks" assertion would have
passed because the cascade does its job in PG; only the second
assertion noticed the missing outbox row.

### Tests: concurrency invariant suite

New `backend/tests/concurrency/` with two complementary tracks:

- `test_invariants.sh` — bombardment + PG ground-truth shell suite.
  Hits the audit Docker stack with N concurrent curl clients per
  invariant, then asserts the post-condition by querying PG via
  `docker exec`. Covers INV-1, INV-2, INV-4, INV-8, INV-9, INV-10
  (cross- + same-vault), INV-11, INV-12. 9/9 pass.
- `test_invariants_unit.py` — pytest for the four invariants that
  don't fit a curl-bombardment shape (INV-3 `end_session` dedup,
  INV-5 BM25 `try_advisory_lock`, INV-6 metadata stale guard, INV-7
  `delete_vault` orphan chunks). 4/4 pass.

Together the suite verifies every Tier 0 / Tier 1 fix from 0.3.1
plus the new 0.3.2 fix above (13/13 invariants).

### Notes for operators

- No schema change. No migration.
- Existing vaults with file-heavy history have already lost
  outbox rows for any file chunks deleted before this patch — those
  orphan vector-store points are not recoverable from PG state and
  would need a separate sweep job to reconcile (out of scope here).
- Running the new invariant suite locally:
  ```
  AKB_URL=http://localhost:8001 bash backend/tests/concurrency/test_invariants.sh
  AKB_TEST_DSN=postgresql://akb:akb@localhost:5433/akb \
    uv run pytest backend/tests/concurrency/test_invariants_unit.py -v
  ```

## 0.3.1 — 2026-05-27

Second-round concurrency/atomicity audit. 54 findings across six
domains were narrowed by a meta-review pass to a Tier 0 (HIGH,
deterministic data loss / surface bypass) and a Tier 1 (TX + advisory
lock + canonical URI hardening) cut, then reproduced in a Docker
desktop isolation environment before fix. The shape of every fix is
"narrow the surface or hold the right lock", not new feature.

### Tier 0 — HIGH severity

- **`edges.kind` discriminator (migration 028).** Before, every
  `akb_update` ran `DELETE FROM edges WHERE source_uri = X` and
  re-extracted from frontmatter + body. That wiped explicit edges
  created via `akb_link` — deterministic, not a race. New
  `kind ∈ {implicit, explicit}` column; rewrite DELETE is scoped to
  `kind = 'implicit'`, `akb_link` writes `kind = 'explicit'`. Existing
  rows default to implicit so current behaviour is preserved.
- **Token-aware SQL rewriter for `table_query`.** Pre-fix
  `table_data_repo.rewrite_table_names` used a regex substring
  substitution, so a publication that mapped table name `name` would
  silently corrupt a `WHERE label = 'foo_name_bar'` literal. New scan
  tokenises (single/double quoted strings, line + block comments,
  dollar-quoted strings, identifiers) and rewrites only `ident` tokens.
- **`file_uri` collection prefix.** `document_service.delete` was
  emitting the root-form URI for collection-resident files, so the
  same file appeared under two URIs across event payloads / responses.
- **MCP `version` parameter hex validation.** REST already rejected
  non-hex refs (`HEAD~1`, `refs/...`, `@~5`) for `?version=`, but the
  MCP `akb_get` / `akb_diff` handlers passed the string straight to
  GitPython — letting a caller bypass the lifecycle to read historical
  content the REST trust boundary refused. Now both handlers validate
  with the same `^[0-9a-f]{7,64}$` regex (shared via
  `app/util/git_refs.py`).

### Tier 1 — TX / advisory-lock / canonical URI hardening

- **`link_resources` runs in one TX with `acquire_path_lock`.**
  Doc-endpoint locks are taken in `(vault_id, identifier)`-sorted
  order so two `akb_link` calls touching overlapping endpoints never
  deadlock. Both vault and endpoint reads are inside the snapshot.
- **`unlink_resources(*, vault_id=...)`.** Without a vault scope the
  delete matched purely on `(source_uri, target_uri)`, so a caller
  could erase another vault's edge by spelling its URIs. MCP now
  threads `access["vault_id"]` through.
- **BFS edge dedup in `_bfs_collect`.** An `emitted: set[tuple[str,
  str, str]]` removes duplicate edges that surfaced when both
  endpoints sat in the same wave.
- **`create_table` / `drop_table` / `alter_table` fully transactional.**
  Includes new `RoleSync.grant_table_in_conn(...)` that propagates
  errors (vs `on_table_create` which swallows) — the grant commits
  atomically with the CREATE TABLE, eliminating the "exists but 42501"
  window callers used to see. `alter_table` holds `FOR UPDATE` on the
  registry row so two concurrent alters can't last-write-wins the
  column list. Table-name validator is now `[a-z][a-z0-9_]*` —
  rejecting hyphens because `pg_table_name`'s `[^a-z0-9] → _`
  sanitiser is otherwise non-injective.
- **`delete_vault` per-table chunk cleanup.** `chunks.source_id` has
  no FK to `vault_tables` (polymorphic source), so the prior
  vault-scoped chunk DELETE missed `source_type = 'table'` rows and
  orphaned their vector-store entries. Now iterates `vault_tables`,
  routes each through `_drop_source_chunks_with_outbox`, then drops
  the dynamic PG table — all inside the outer TX.
- **`external_git` reconciler hardening.**
  - `last_commit_for_path` takes the synced tip sha so attribution
    can't drift past the tree we're writing.
  - `mark_llm_metadata_filled(..., expected_blob=...)` gates the
    UPDATE on `external_blob = expected_blob` — a reconciler that
    superseded the row mid-LLM-call no longer overwrites with stale
    output. The worker clears `llm_next_attempt_at` on the dropped
    result so the next tick reprocesses immediately.
  - Emits `document.put` / `document.update` / `document.delete`
    events so mirror writes have the same subscriber surface as
    user PUTs. `_delete_external_path` also calls
    `delete_document_relations` to drop implicit edges with the doc.
- **Session / publication concurrency.**
  - `SessionService.end_session` wraps the row read in a transaction
    with `SELECT ... FOR UPDATE`; concurrent ends no longer both run
    the `auto_summarize_session` side effect.
  - `publication_service.create_snapshot` holds a session-scoped
    advisory lock keyed on `publication_id` so two concurrent
    snapshot calls don't both execute the SQL, both upload to S3,
    and race on the final UPDATE.
  - `resolve_publication` folds `expires_at` into the atomic view
    UPDATE — pre-fix a publication that expired between the SELECT
    and the UPDATE would still record a view.
- **BM25 `recompute_stats` holds `pg_try_advisory_lock` for the full
  scan + write.** A second replica that arrives mid-rebuild bails
  out cheaply with a log line instead of redoing the whole tokenise
  pass on top of the leader.
- **Abandoned-chunk reaper outbox dedup.** Reaper INSERT into
  `vector_delete_outbox` now guards with `NOT EXISTS (... WHERE
  chunk_id = a.id AND processed_at IS NULL)` so concurrent
  `_drop_source_chunks_with_outbox` calls don't enqueue the same
  chunk twice. New `idx_vector_outbox_chunk_pending` partial index
  (migration 029) so the guard is O(1) instead of a filtered seq scan.
- **Edge URI canonicalisation in `_store_edge`.** Parsed URIs are
  rebuilt through `doc_uri` / `table_uri` / `file_uri` before INSERT
  so two surface variants (trailing slash, coll-prefix shape) of the
  same target collapse onto one row — the `ON CONFLICT DO NOTHING`
  dedup is no longer defeated by string variance.
- **`external_git` paths run through `normalize_collection_path`.**
  Mirror docs whose upstream directory contained reserved segments
  (`coll`/`doc`/`table`/`file`) now fail at reindex time instead of
  smuggling unparseable URIs into the edges table.

### Schema

- Migration **028**: `edges.kind TEXT NOT NULL DEFAULT 'implicit'
  CHECK(kind IN ('implicit', 'explicit'))` + partial index
  `idx_edges_source_kind ON edges(source_uri, kind)`.
- Migration **029**: partial index
  `idx_vector_outbox_chunk_pending ON vector_delete_outbox(chunk_id)
  WHERE processed_at IS NULL`.

Both migrations are idempotent ADD COLUMN / CREATE INDEX IF NOT
EXISTS; PG 11+ runs the column add as a metadata-only ALTER (no
table rewrite).

### Notes for operators

- Existing edges are preserved as `kind = 'implicit'`. Explicit
  edges that were destroyed by prior `akb_update` rewrites are
  recovered by re-running `akb_link` — the new row lands as
  `kind = 'explicit'` and now survives.
- MCP clients that previously passed `version="HEAD~1"` (or any
  symbolic ref) to `akb_get` / `akb_diff` will start receiving a
  clear error. Switch to a hex commit hash from `akb_history`.
- `external_git` mirror vaults now emit `document.*` events on each
  reindex pass. Existing subscribers will see throughput proportional
  to the upstream change rate.

## 0.3.0 — 2026-05-27

### Follow-up patch: delete/read concurrency handling (2026-05-27)

Fixed a document lifecycle race where a concurrent `GET` could resolve
the `documents` row just before `DELETE` removed the Git blob, then
return `200` with an empty `content` field. `akb_get` / REST document
reads now treat a missing backing Git blob as `404`, so racing readers
observe either the pre-delete body or an explicit not-found response.

`test_concurrency_repro_e2e.sh` now includes a delete/read race check
that fails any `200` response missing the seeded body marker.

### Follow-up patch: edge-extraction safety (PR #85, 2026-05-26)

Found during the on-prem verification of 0.3.0. Two paired contract
gaps the URI scheme refactor exposed, both surfacing as a
`edges_target_type_check` violation when something `parse_uri`
considers valid makes it past `kg_service` into the INSERT:

- **Markdown body containing URI template placeholders** — a doc
  whose body documents the URI scheme as
  `akb://{vault}/coll/{coll_path}/{type}/{id}` (curly braces literal
  in the text) tripped `extract_markdown_links` into treating the
  template string as a real edge target. `parse_uri` happily
  matched `{vault}` as the vault segment, `{coll_path}` as the coll
  path, etc.
- **Doc with `depends_on: [coll-URI]` or `akb_link(target=coll-URI)`** —
  collections are URI-citizens as of 0.3.0, but they are *navigation
  aids*, not link endpoints. The `edges.target_type` CHECK constraint
  enforces this at the DB layer (`doc | table | file` only); without
  a surface filter the constraint was reachable as a Postgres failure.

Fix is three lines in three files:

- `uri_service.parse_uri`: reject any URI containing `{` or `}`.
  Real AKB URIs never carry braces; this stops the placeholder
  hijack before regex runs.
- `kg_service._store_edge`: explicit
  `parsed.kind in ('doc','table','file')` gate. coll/vault URIs
  silent-skip with a DEBUG log.
- `kg_service.link_resources`: same gate, but with a friendly
  user-facing error so explicit `akb_link` callers get a clear
  4xx-style message instead of a Postgres failure.

E2E `§28` of `test_unified_browse_edges_e2e.sh` locks down all
three failure modes (placeholder body, coll-URI depends_on,
akb_link rejection). 401/401 across the full sweep.

### 0.3.0 main release

**BREAKING** — a coordinated contract pass that takes the AKB API
from "mostly consistent with quiet gaps" to "every surface tells the
same story":

1. `akb_browse.depth` redesigned as true tree-depth (from misnomer).
2. **URI scheme made location-aware** — every URI carries an
   optional `/coll/<path>` segment that names its containing
   collection, so siblings/parents are discoverable by walking up
   the URI without an extra lookup.
3. `akb_graph.depth` renamed to `hops` so it does not collide with
   the new browse `depth`.
4. List-style tools (`akb_recall`, `akb_activity`) report what they
   returned, the corpus total, and whether more exists, instead of
   leaving callers to guess.
5. `akb_search` / `akb_grep` hits now carry an explicit
   `collection` field so clients group/filter without URI parsing.
6. `akb_drill_down` surfaces sub-section hints on a successful
   match so a drilling agent has its next step in hand.

### Location-aware URI scheme — every resource self-describes its place

Pre-0.3.0 the URI scheme placed the collection inside the doc path
(`akb://V/doc/specs/api.md`) but emitted table and file URIs with
no collection prefix at all (`akb://V/table/expenses`,
`akb://V/file/<uuid>`). 0.3.0 unifies the scheme:

    akb://{vault}                                       vault root
    akb://{vault}/coll/{coll_path}                      collection
    akb://{vault}/doc/{filename}                        root doc
    akb://{vault}/coll/{coll_path}/doc/{filename}       doc in coll
    akb://{vault}/table/{name}                          root table
    akb://{vault}/coll/{coll_path}/table/{name}         table in coll
    akb://{vault}/file/{uuid}                           root file
    akb://{vault}/coll/{coll_path}/file/{uuid}          file in coll

Two new helpers exist alongside the typed ones:

  * `vault_uri(vault)` — addresses the vault root, useful as the
    starting point of a drill-down chain.
  * `coll_uri(vault, path)` — collections are first-class URI
    citizens now (previously they were the only navigation type
    without a canonical handle).

`table_uri(vault, name, collection=None)` and
`file_uri(vault, file_id, collection=None)` gained an optional
`collection` parameter — pass it when building from a row that has
the collection FK already JOINed. The `doc_uri(vault, path)`
helper splits the doc's full path at the LAST slash and emits the
new canonical form automatically — call sites that already pass
`documents.path` need no change.

`akb_browse` accepts a `uri` argument that takes precedence over
the legacy `vault` + `collection` pair. Drill-down chains are now
a paste-back loop: every browse item carries `uri`, paste it back
into `akb_browse(uri=...)` to drill in. Doc / table / file URIs
passed to browse are rejected with a hint pointing at the
appropriate leaf tool.

**Migration 026** rewrites every persisted URI in `edges`,
`publications`, and `events` to the new canonical form. Doc
rewrites run as a pure SQL `regexp_replace`; table/file rewrites
JOIN through `vault_tables` / `vault_files` to recover the
collection. Frontmatter URIs inside markdown bodies are **not**
rewritten — old URIs there will not parse against the new scheme
and edge extraction logs a warning. An optional batch-rewrite
tool can be run later if needed.

`make_uri(vault, type, identifier)` (the bottom-level builder that
produced the legacy shape) is gone. Every emit site goes through
the type-specific helpers so the location prefix is built the
same way everywhere — a hand-built `f"akb://..."` string outside
`uri_service.py` is now an audit finding, not a routine pattern.

### `akb_browse` — true tree-depth

### `akb_browse` — true tree-depth

`depth` was historically a misnomer: `1 = collections only`,
`2 = + documents` (always-all tables and files regardless). Issues
#81 / #82 fixed in 0.2.5 patched the document asymmetry, but the
underlying mental model stayed broken — depth wasn't depth, just
an "include docs" toggle, and tables/files leaked from sub-collections
into every top-level browse.

0.3.0 redefines `depth` as **tree-depth from the browse root** —
the `tree -L N` convention:

- `depth=0` — direct children of the browse root only, no descent
  into any collection
- `depth=N` (N ≥ 1) — descend N collection levels
- `depth=-1` — unbounded; the entire subtree of the browse root

Collection rows are always emitted as navigation aids regardless of
depth (the response would be useless without them). `doc` / `table` /
`file` rows are the ones gated. When `collection` is supplied, the
browse root is that collection, and depth is counted from inside it.

Schema bounds: `minimum: -1`, no maximum. Existing default
`depth=1` is preserved but its meaning shifts (root + 1 level
of collection contents, rather than the old misnomer).

Migration for the AKB frontend: `use-vault-tree.ts` now calls
`browseVault(vault, undefined, -1)` (unbounded) because the
client-side tree builder always wants the entire vault. External
MCP clients passing `depth=2` and expecting "everything" must
switch to `depth=-1`.

No data migration is required — depth is computed at query time
via PostgreSQL slash-counting (`length - length(replace(path, '/', ''))`),
the existing `collection_id` FK + path conventions cover every
case.

### `akb_recall` — corpus total + truncated flag

Pre-0.3.0 returned `list[dict]` straight out, with the MCP handler
synthesising `{memories, total}` where `total = len(memories)` —
i.e. it lied when `LIMIT` cut anything off. Callers had no way to
know more memories existed.

0.3.0 returns `{memories, returned, total, truncated}`:

- `total` is the **corpus count** matching the filter (one extra
  `COUNT(*)` query, cheap)
- `returned` is `len(memories)`
- `truncated` is `True` when `total > returned`

Callers that previously consumed the bare list now read `.memories`.
The REST `/api/v1/memory` mirror was updated symmetrically.

### `akb_activity` — truncated flag, drop the misleading `total`

Pre-0.3.0 returned `{vault, total: len(entries), activity: entries}`
where `entries` was already capped by `git log --max-count=limit` —
so `total` was the post-limit slice, never the corpus.

0.3.0 returns `{vault, activity, returned, truncated}`:

- `total` removed (it was wrong)
- `truncated` computed via peek-ahead (`git log --max-count=limit+1`)
- `returned` is `len(activity)` after any author post-filter

The `total` removal is the visible BREAKING change. `test_mcp_e2e.sh`
already reads the new `returned` field.

### `akb_graph` — `depth` → `hops`

Graph traversal radius is now spelled `hops` instead of `depth` to
disambiguate from `akb_browse.depth` (collection-tree depth). The
two parameters meant different things — one counts edges
followed, the other counts folder levels — and sharing a name
forced callers to memorize the difference. REST `?depth=` is
renamed to `?hops=` on `/graph` as well. No alias; explicit
rename so half-migrated callers fail loudly instead of using the
wrong radius.

### `akb_search` / `akb_grep` — `collection` field on hits

Hit envelopes now include `collection` (the containing-collection
path, null at vault root). Sourced from a `LEFT JOIN collections`
in the hydrate query — same row already gives us the URI, so the
cost is one extra column per type. Clients that grouped or
filtered hits by collection used to parse the URI themselves;
now they read the field directly.

### `akb_drill_down` — sub-section navigation hints

A successful match returns `sub_sections` — the immediate
children of the matched heading that actually appear in the
document. A `hint` field points at the next concrete drill step
(`section='Setup/Install'` or `mode='outline'`), so an agent that
just matched "Setup" gets one-step suggestions instead of having
to re-fetch the outline.

### Defense-in-depth — vault-template seed

`document_service.create_vault` (template seed path) now skips
`coll_repo.get_or_create` when the template's `collections[i].path`
is empty, with a warning log. Every shipped template already has
non-empty paths; the guard exists so a future template typo cannot
quietly resurrect the `path=''` phantom row that issues #81/#82
were about.

### Migration notes

- AKB frontend: included in this PR (`depth=-1`, memory type widened).
- `seahorse-mcp-agent-server` and any external MCP consumer: needs a
  coordinated update before deployment to environments where it runs
  (e.g. KISA prod). Hold off on AWS-prod rollout until the demo-agent
  team has aligned. On-prem rollout is safe in isolation.

## 0.2.5 — 2026-05-24

`akb_search` response now carries a `truncated` boolean and an
optional `hint`, mirroring the contract that `akb_grep` got in 0.2.4.
The motivation: `total_matches` in hybrid search was always the
size of the source-deduped *prefetch pool*, not a corpus-wide hit
count — vector ANN is fundamentally top-K. When the pool fills to
the `rerank_prefetch` ceiling (default 30), the corpus may hold
many more hits than ever reach the response, but the existing
contract (`total_matches >= returned`) made it look like the
caller had seen the truth.

Now:

- `truncated=true` iff `total_matches >= target_unique` (the
  prefetch ceiling computed from `rerank_prefetch` /
  `search_prefetch` / `limit`). Treats "pool filled" as "there may
  be more in the corpus."
- `hint` set when `truncated=true`, recommending `akb_grep` with
  `count_only=true` for an exact literal-substring count and noting
  that semantic queries can't be exhaustively enumerated.
- Model docstring on `SearchResponse` rewritten to call out the
  pool-depth semantics explicitly.

The `total_matches` value itself is unchanged — same number,
honest framing. `total` (deprecated alias of `returned`) stays.

## 0.2.4 — 2026-05-24

`akb_grep` default response now reports the true corpus-wide totals
even when the line snippets get truncated under `limit`. The old
shape aggregated `total_docs` / `total_matches` over the post-limit
slice — agents that read those as "how many hits exist in the corpus"
got false-low counts and made early-termination mistakes. Symptom:
"the pattern only appears in N docs" when the actual count was much
higher.

New default-mode fields:

- `returned_docs` / `returned_matches` — what fit under `limit`
- `total_docs` / `total_matches` — full ILIKE scan (no cap)
- `truncated` (bool) + `hint` — set when there's more than `limit`
  could hold, recommending `count_only=true` or
  `files_with_matches=true` instead of bumping `limit`

This aligns `akb_grep` with the `returned` vs `total_matches`
contract that `akb_search` already follows (issue #35). The
`count_only=true` and `files_with_matches=true` response shapes are
unchanged — they always reported full-scan counts and are now also
the official escape hatch when the default shape reports
`truncated=true`.

One small correctness side-effect: chunk hits that produced no
line-level matches after `strip_chunk_metadata_header` (header /
summary metadata artifacts riding along with every chunk) no longer
appear as zero-match docs in the response. They were never real
grep hits.

## 0.2.3 — 2026-05-23

Agent-facing polish on the search tools introduced in 0.2.1 / 0.2.2.
Three small changes driven by the agentic-bench v7 review of the tool
surface; all backward-compatible.

`akb_drill_down` gets a `mode` argument. Previously the only way to
get a document's outline was to trigger the empty-match fallback —
agents that just wanted the structure had to ask for sections,
discard the bodies, and parse heading paths out. `mode='outline'`
makes that a first-class call (no body fetch, cheap), with the same
`truncated` / `hint` metadata as the empty-match path. `mode='sections'`
is the default and preserves the old behaviour.

`akb_list_vaults` and `akb_browse` rename their substring-filter
argument from `query` to `filter`. The old `query` name collided with
`akb_search.query` (a natural-language retrieval string), and an
agent picking between the tools shouldn't have to remember that the
same parameter name means two different things. The old `query`
parameter remains accepted as an alias and is marked DEPRECATED in
the schema; it will be removed in 0.3.0.

Response shape standardisation. List-style responses now share four
common fields where applicable: `total` (matches before pagination),
`returned` (items in this response), optional `truncated` (true when
output was capped beyond the agent's control), optional `hint` (a
one-line guidance string for retry / pagination). Existing fields
remain in place for backward compatibility.

## 0.2.2 — 2026-05-23

Two more MCP tool overhauls along the same axis as 0.2.1's
`akb_list_vaults` slim-down. After fixing vault discovery in v7 of
the agentic-bench, the next failure modes the bench surfaced were
the *next* steps in the routing chain — `akb_browse` payloads
truncating before the agent could see the target collection, and
`akb_drill_down` returning nothing when the heading guess was off
by a word.

`akb_browse` — slim by default. The per-item `summary` field is
multi-paragraph English text and was 80-90 % of the response bytes
in vaults with 70+ collections (`legalize-kr-external-ro` at the
6 KB cap). Now dropped unless `include_summary=true`. Adds the
same `query` / `limit` / `offset` filters as list_vaults so an
agent searching for a specific collection (e.g. `query='민법'`)
gets one row, not a truncated list. Response gains `total` /
`returned`.

`akb_drill_down` — substring grep inside sections + outline
fallback. The old behaviour matched `section` against heading
paths only, so queries like `section='부칙'` either fetched the
entire 부칙 (often > 6 KB and truncated) or returned nothing when
the agent guessed the wrong heading. Two additions:

- `pattern` arg: case-insensitive substring filter on section
  bodies. Lets the agent grep *inside* a large section without
  refetching the whole document — useful for `'부칙'` + a
  specific 호수, or for finding a cross-reference like
  `'「개인정보 보호법」 제23조'` without scanning every section.
- When the (section, pattern) query returns no sections, the
  response now carries an `outline` field listing the document's
  available headings (capped at 200) plus a `hint` to retry or
  call `akb_get`. Replaces the silent empty-result trial-and-
  error loop observed in agentic-bench v7.

Schemas extended additively; existing callers keep working.

## 0.2.1 — 2026-05-23

`akb_list_vaults` MCP tool overhaul. The previous handler returned
every accessible vault with full metadata (id, role, created_at,
status, public_access), which inflated to ~80 bytes per vault. In
tenants with 70+ vaults the payload hit ~6 KB — exactly the size at
which the stdio proxy / agent client truncated. Vaults whose name
sorted late in the alphabet were silently invisible to the agent,
which then either hallucinated answers or claimed the data wasn't
in AKB at all. (Observed under
[agentic-bench v5–v6](../eval/agentic-bench/): the `A3_tree` arm
hovered around 2-4% PASS purely because `legalize-kr-external-ro`
was being trimmed off the end of the list.)

The new handler returns `{name, description}` only by default, plus
optional `query` / `limit` / `offset` / `include_archived` filters
and a `total` / `returned` count. Same MCP tool name, additive
schema, so existing callers continue to work; the new args are
opt-in. REST callers that need the full rows still use
`GET /api/v1/vaults`.

## 0.2.0 — 2026-05-21

First public minor release. The headline is the **security model
switch**: vault isolation in `akb_sql` is now enforced by
PostgreSQL ACL, not by application-side identifier filters. The
boundary lives in the platform's trusted base, not in a regex the
maintainer has to keep cat-and-mouse with new PG catalog names.

This is an additive change. Existing deployments upgrade in place;
no data migration, no breaking contract changes.

### Highlights

- **PG-native vault isolation for `akb_sql`.** Each user gets an
  `akb_user_<uid>` PG role, each vault gets three group roles
  (`akb_vault_<vid>_{reader,writer,admin}`), and `vault_access` rows
  map 1:1 to role memberships. The akb_sql executor opens a tx,
  `SET LOCAL ROLE` to the caller's role, and runs the query. PG
  returns `42501` directly for any cross-vault reference — the
  application no longer inspects user SQL for forbidden identifiers.
  Public vaults reach all authenticated users via a wildcard
  `akb_authenticated` role. Design in
  `docs/designs/pg-native-rbac/`.

- **ACL hardening at the MCP boundary.** `akb_search` now forwards
  the caller's `user_id` into the service layer so the ACL prefilter
  actually fires, and falls closed with `check_vault_access` when a
  vault arg is supplied (#66, #67). `SearchService.search` itself
  now raises `ValidationError` if both `vault` and `user_id` are
  None — mirroring the existing guard in `grep` (#70, #71).

- **Concurrency & atomicity audit follow-through.** Eight weeks of
  audit (`docs/reviews/2026-05-20-concurrency-audit/`) landed as
  hardening across the write path: deterministic lock order in
  `bm25_vocab` UPSERT, race-safe `pgvector.ensure_collection`,
  serialized GitPython IndexFile ops, vault-level advisory locking
  on put/update/edit/delete.

- **Server-side JWT revocation.** `users.tokens_revoked_before` is
  checked on every request so admin / user / self-initiated session
  invalidation reflects immediately, without rotating the global
  `jwt_secret`.

### Operational endpoints (admin-only)

- `GET  /api/v1/admin/role-state` — read-only diff of PG role state
  vs catalog (drift inspection). Returns missing/orphan user roles,
  missing memberships, missing or stale public-access grants, and
  per-table GRANT drift in one call.
- `POST /api/v1/admin/reconcile-roles` — on-demand reconciler if
  diff reveals drift. Same idempotent pass that runs at startup.
- `GET  /api/v1/admin/users` — list every user with stats.
- `DELETE /api/v1/admin/users/{user_id}` — admin-driven user
  deletion (owned vaults cascade).
- `POST /api/v1/admin/users/{user_id}/revoke-sessions` — invalidate
  every JWT for a user (incident response / offboarding).
- `POST /api/v1/admin/users/{user_id}/reset-password` — generate a
  one-time temporary password.

### Observability

- `/health.rbac` — `RoleSync` hook-failure counters + last reconcile
  outcome + timestamp. Surfaces silent drift to dashboards without
  log grep.
- `lifecycle.start_workers` now joins a periodic `RoleSync`
  reconcile loop (configurable via
  `role_sync_reconcile_interval_secs`, default 3600 s, 0 to
  disable).

### Versioned reads

- `akb_get` / REST `GET /documents/{id}?version=<commit>` —
  retrieve any historical commit of a document. Frontmatter is
  parsed against the version's metadata when possible, with a
  `metadata_is_current` flag when the version predates a
  frontmatter shape change. Git is canonical for body; PG metadata
  is best-effort for older commits.

### Search & indexing

- Parallel `embed_worker` via `indexing_concurrency` config — N
  workers drain the chunks queue in parallel, with per-row
  transactions so a crash doesn't double-index.
- BM25 corpus stats (`avgdl`, per-term `df`) refreshed on a cadence
  (`bm25_recompute_interval_secs`, default 6 h) so the sparse leg
  doesn't stay degenerate after fresh installs.
- Rerank fusion scoring (Reciprocal Rank Fusion) improved to
  preserve first-stage signal when rerank reorders.
- LongMemEval hybrid retrieval tuning — see
  `eval/longmemeval/results/2026-05-20-longmemeval-s.md`.
- Embed worker always sends the configured `embed_dimensions`
  param so MRL models match the schema dim.

### Skill-flow polish

- `akb_help(topic="vault-skill", vault=<name>)` returns the vault's
  skill doc + a default fallback when the vault hasn't customised
  it. `text/markdown` content-type for direct rendering.
- New `GET /api/v1/help/skill-template` exposes the default
  vault-skill body for previewing in the UI before vault creation.
- Vault create seeds `overview/vault-skill.md` with a "Guide" title
  + 6-relation enum + Document Template section.

### Internal / removed

- The application-side `akb_sql` sandbox (`_validate_sql_surface`
  identifier blocklist, `_FORBIDDEN_TOKEN` regex, `_VT_IDENTIFIER`
  match, `allowed_pg_tables` enumeration, read-only-tx forcing) is
  removed. The boundary moved to PG; these become redundant.
- `POST /api/v1/auth/tokens` no longer accepts a `scopes` array.
  The DB column stays, but the input was a user-visible lie — no
  request handler ever enforced it. Re-introduce with the matching
  check when scope enforcement is wired in.

### MCP tool surface

No tool was removed. Tools whose internal flow changed:

- `akb_sql` — runs via PG-RBAC executor; cross-vault references
  return PG `42501`; admin users bypass the per-user role and run
  as the backend service role (matching existing trust model).
- `akb_search` — forwards `user_id`; fails closed on
  unauthorized-vault arg.
- `akb_set_public` — moved out of the MCP handler into
  `access_service.set_public_access`; the handler is now a thin
  adapter. Same semantics, cleaner separation.

### Test plan

- 50 cases in the new `test_pg_rbac_e2e.sh` covering positive
  paths, 15 cross-vault SQL surface variations, app pre-flight
  reject, reader scope, public-vault access, and lifecycle drift
  recovery.
- 14 unit cases in `test_role_sync.py` covering helpers, lifecycle
  hook idempotency, public-access transitions, drift detection
  including per-table GRANT drift, hook metrics.
- New `scripts/bench_pg_rbac.py` microbenchmark. Measured locally:
  `SET LOCAL ROLE` adds ~63 µs per `akb_sql` tx; reconcile of
  50 users × 25 vaults + 251 grants finishes in 108 ms.
- All 8 existing e2e suites pass unchanged (`test_mcp_e2e` 75/75,
  `test_security_edge` 65/65 after #69, etc.).

### Acknowledgments

- **@MackDing** for #65 (proxy keep-alive perf) and #66/#67 (MCP
  search ACL enforcement) — first external contributor; the
  security PR pushed maintainer audit into the surrounding handlers
  and surfaced #70 / #71 follow-ups.

## 0.1.0

Initial OSS release. See git history for the pre-OSS development
series.
