# Resource change events

AKB records committed resource changes in the PostgreSQL `events` outbox.
With `redis_url` configured, the existing publisher delivers them to
`redis_event_stream` (default `akb:events`). No additional daemon or Redis
materialized graph is required. Events invalidate a consumer's cached reads;
they are not document bodies, row deltas, exact counts, or execution lineage.
Read current content, tables, collection membership and counts through AKB.

## Supported production write boundaries

| Resource / action | Public kind | Publication boundary |
| --- | --- | --- |
| Native document create, including import and Vault skill seed | `document.put` | Native authority transaction |
| Native body edit or metadata/status update, including archive/unarchive | `document.update` | Native authority transaction |
| Native document move / rename | `document.move` | Native authority transaction, both paths retained |
| Native document delete | `document.delete` | Native authority transaction, deleted identity retained |
| Native authority restore (internal) | `document.restore` | Native authority transaction |
| Ordinary File upload confirmation | `file.put` | File catalog transaction after byte verification |
| Ordinary File replacement confirmation | `file.update` | File catalog transaction after replacement verification |
| Ordinary File delete | `file.delete` | File catalog deletion transaction |
| Collection recursive deletion | `collection.delete` | Aggregate event; invalidate the collection / Vault |
| Tables and rows | Existing `table.*` kinds | Registry transaction / statement-level row trigger |

A failed mutation or rolled-back transaction emits no committed change event.
Native mutation-key replay returns the committed revision without adding an
outbox row. This is distinct from Redis delivery, which can retry the same
outbox event. Ordinary File upload reservations and object-store byte PUTs are
not confirmed resource changes. File upload reconfirmation does not have the
Native mutation-key contract; do not interpret event cardinality as a count.

Ordinary Files have no public move or restore API. Native searchable File
projection create/replace/move/delete/restore is derived work: it must not emit
another public File lifecycle event. In particular, replacing text with binary
can remove its searchable projection while the original File still exists.
The Native authority restore hook currently has no public document restore
endpoint. Experimental M1 File measurement drivers are outside this production event
contract. Arbitrary external filesystem edits are not detected by this contract.

## Native document payload

The existing envelope contains `id`, `occurred_at`, `kind`, `vault_id`,
`resource_uri`, `actor_id` and JSON `payload`. The native document payload is:

```json
{
  "vault": "example",
  "path": "notes/final.md",
  "collection": "notes",
  "resource_id": "11111111-1111-4111-8111-111111111111",
  "revision_id": "opaque-native-revision",
  "commit_hash": "opaque-native-revision",
  "previous_commit": "previous-opaque-native-revision"
}
```

`resource_uri` is built with the canonical URI helper, for example
`akb://example/coll/notes/doc/final.md`. The stable `resource_id` survives move,
delete and restore. `commit_hash` is the existing compatibility name for the
same opaque revision; it is not a Git hash. `previous_commit` is null on create.
Root documents use `collection: ""`. No body, frontmatter, custom mutation
message, or storage locator is copied into the native event.

Moves additionally include `old_path`, `old_uri`, and `old_collection`; invalidate
both locations. Updates include `previous_status` and `status` when the document
facade supplies them. A consumer needing exact status/content must read AKB.
Delete retains the last path and URI even though the current document cannot
be read. A restore invalidates the collection and document again. An update
may alter visibility without changing an archive-inclusive count.

## Consumption and delivery

Use the Redis stream-entry ID to resume transport and the envelope `id` to
recognize a repeated domain event. Delivery is at least once: XADD may succeed
before the publisher records its acknowledgement. The approximate configured
MAXLEN bounds retained entries; it is not a time retention guarantee. After a
trim gap, stream reset or database restore, reconcile current state through AKB.
Do not increment counts from event numbers or assume the stream is a permanent
history. Capture a starting cursor before initial reads and replay changes that
arrive during those reads.

Within one Vault, the authenticated SSE tail described below delivers every
committed event in commit order, and its cursor never skips an event. Event ids
follow commit order inside a Vault: an insert trigger (migration 132) locks the
event's Vault, holds the lock until the transaction commits or rolls back, and
only then draws the id. A transaction that commits later therefore always
carries a larger id than every event of that Vault already visible, and reading
`id > cursor` cannot pass over one that commits late. The trigger assigns every
event id; `events.id` has no column default. The migration also sets the id
sequence's cache to 1 if it was larger: with a cache, each session draws from
its own block of ids and could draw a smaller id after another session's larger
one. PostgreSQL gives the sequence new storage when the cache changes, and a
session that cached a block before the migration drops it at its next draw, so
no id cached earlier is used afterwards. A dynamic table's
`table.rows_changed` event is inserted when its transaction commits. The
ordering does not change the cursor format, `Last-Event-ID` resume or
`410 event_gap` (below), and cursors issued before the migration stay valid.
Ids are not contiguous; a gap does not mean a missing event. Events without a
Vault (account and sign-in events) are not ordered this way. The Redis stream
has no order guarantee: the publisher claims rows in batches and retries
failures, so entries can arrive out of id order. Recognize a repeat by the
envelope `id`.

This ordering has a cost. Transactions that write events for the same Vault
run one at a time, each from the moment it takes the Vault's lock to its
commit. AKB inserts a transaction's events after its other locking statements
(its row writes, DDL and role changes), so that span is short. Bare Git
document writes are the exception. A Git commit does not roll back with the
transaction, so put, update, edit, move and delete first lock their collection
and then their document, the order in which a recursive collection delete
takes them, then the edges a move or delete changes after the commit (an update
or edit rewrites its document's implicit edges at this point instead of after
the commit), then take the Vault's lock, and only then commit to Git; a busy
Vault fails them before Git changes. Every transaction that locks several
collections, a move or a recursive collection delete, locks them in id order.
A transaction that creates a collection also locks the collection's existing
ancestors (`FOR KEY SHARE`), in id order and in one pass with any other
collection it locks, such as a move's source; a recursive collection delete
locks the collection at its prefix and those under it `FOR UPDATE`, so either
the creation waits for the delete or the delete waits for the creation and
then deletes the new collection too. Every insert into `collections` goes
through `CollectionRepository`, which takes these locks; a measurement File
upload removes expired transfer intents in a transaction of its own before it
creates the collection, since a delete removes a collection's intents with it.
After it has read the documents, files and tables under its prefix, the delete
reads the collections under it once more and starts over if one appeared; this
covers a prefix that has no row of its own, where a creation finds no ancestor
to lock. These rules apply to what the delete selected: the documents, files,
tables and collections it read go together, and a collection whose contents it
removed is removed with them. A write that commits after the delete's reads is
not part of it; see the known limits below for the Native authority.
A write that finds its document moved after locking it, or a move that finds
its destination collection gone, rolls back to a savepoint, releasing every
collection and the document, before it tries again. They hold the Vault's lock through
the Git work and their remaining database writes up to their commit, and a Git
command may run for up to 30 seconds (`git_write_timeout_secs`). In a Bare Git
installation the other writes of a Vault therefore also wait for a document
write in progress. The Vault's lock is a row lock in `vault_event_order`, a
table no SQL role is granted, so a statement run through `akb_sql` cannot hold
it; `akb_sql` also refuses PostgreSQL's advisory lock functions. Every Vault
has its row from the start: a trigger on `vaults` inserts it with the Vault and
deletes it with the Vault, and the migration inserts the rows of existing
Vaults. An event of a Vault without a row, such as one deleted meanwhile,
inserts the row.

A transaction waits at most 5 seconds in total for its Vault's lock, however
many others wait with it: it polls the lock against one deadline instead of
queueing for it, and when the row is missing it creates the row within the
same deadline. A lock taken after the deadline counts as not taken. Waiters are
not served in arrival order, and a lock cycle through the Vault's lock (the
holder waits for a row that a waiter holds) ends at the waiter's deadline, not
through PostgreSQL's deadlock detection. Past the deadline the waiting
transaction fails with SQLSTATE `55P03` and the constraint name
`akb_event_lock_timeout`, and rolls back. That error alone is answered with a
retryable `write_busy`: HTTP 429 with `Retry-After: 1`, or `retry_after_secs`
in the MCP envelope. Any other lock wait past its limit, such as one under a
`lock_timeout` set on the database role, and a deadlock (`40P01`) remain
internal errors, because either can end a Bare Git write after its Git commit.

A waiting transaction keeps its pooled database connection while it waits.
Because a holder keeps the Vault's lock from its event insert to its commit,
and a Bare Git document write keeps it through its Git work as well, other
writers of the same Vault can each wait the full 5 seconds with a connection
held, and then fail with `write_busy`. They accumulate when a holder is slow or
when one Vault receives more event-writing transactions than it can commit one
at a time, and they take connections that other Vaults' requests also need.
The readiness check pings the database on a connection of its own and takes a
pool connection only in the cases [database recovery](database-recovery.md)
describes. AKB does not bound the number of waiters: admission control in
front of the connection pool for writers of the same Vault is deferred to a
separate change. Until then the 5-second deadline and `write_busy` bound each
wait.

During a rolling deployment the first upgraded process applies migration 132.
Processes still on the previous release then take the Vault lock too, but some
of their writes insert the event before other locking statements, and their
Bare Git document writes reach the lock only after their Git commit. Until they
are replaced, a writer that waits for a row such a write holds fails with
`write_busy` at its deadline, and a previous-release document write that waits
for a busy Vault past the deadline fails after its Git commit, leaving that
commit in Git but not in the database. The migration asks for its table lock
for at most half a second at a time and holds nothing between attempts, so
event inserts keep flowing while a previous-release transaction is still open;
after 40 attempts it stops the server's start with an error. Rolling back to an
earlier image leaves the trigger in place and working, with the earlier
release's statement order and the same exposure for its Bare Git document
writes, so upgrade again rather than run an earlier release for long. Do not
drop the trigger: without it an INSERT that names no id fails, because the
column has no default.

A full `pg_dump` / `pg_restore` creates the triggers after it loads the data,
so restored events keep their ids. A data-only restore into a database that
already has the schema needs three precautions. Stop writes first: stop the API
and worker processes, because with triggers disabled an event written during
the load would get no Vault lock, and with no column default its insert fails.
Run as a superuser with triggers disabled and in one transaction, so that a
failed restore rolls back completely, the trigger switch included:

```bash
pg_restore --data-only --disable-triggers --single-transaction --dbname <database> <dump>
```

With the triggers active, every restored Vault event would receive a new id and
the restore would lock every Vault until it commits. After the restore, whether
it succeeded or failed, and before starting AKB, check the three triggers on
`events`; the query must return all three rows with `enabled = true`:

```sql
SELECT tgname, tgenabled = 'O' AS enabled
  FROM pg_trigger
 WHERE tgrelid = 'public.events'::regclass
   AND tgname IN (
       'akb_events_commit_order_trigger',
       'akb_events_notify_trigger',
       'akb_events_record_deletions'
   );
```

No other trigger may stay disabled either; this query must return no rows:

```sql
SELECT tgrelid::regclass AS table_name, tgname
  FROM pg_trigger
 WHERE tgenabled = 'D';
```

Re-enable a table it lists with `ALTER TABLE <table_name> ENABLE TRIGGER ALL;`.

For collection events `resource_uri` may be null. Use the Vault identity and
payload path, or conservatively invalidate the Vault. Relation declarations and
actual policy execution causation are separate from resource mutation events.
Redis is an operator channel, not a per-user ACL boundary: browser consumers
need a backend that applies Vault access and projects safe fields. The existing
authenticated `GET /api/v1/events/{vault}` SSE tail reads the same PG outbox with
reader access checks; its opaque cursor is different from a Redis cursor.

Each server process wakes its open SSE tails from one dedicated PostgreSQL
`LISTEN` connection outside the request pool. The `events` insert trigger's
notification names the event's Vault (`<vault id>:<event id>`, migration 131),
and only that Vault's tails wake; an event without a Vault wakes none. A
database that has not yet applied migration 131 sends the event id alone, and
then every tail wakes. A notification only wakes a tail, which then reads the
outbox by cursor. If the listener connection drops, open tails keep re-reading
on their 15-second heartbeat until it reconnects, so a missed wake-up delays
delivery rather than dropping it.

Opening a tail first decides admission, which reads nothing. It then checks
the caller's access and reads the Vault's retained range on one connection,
before any event is read. The tail's first frame is a checkpoint at its
starting position, built on that access check, so a client that brought no
cursor holds one from the start; store it like any other cursor. The
checkpoint is part of the response to the authorized open request: it carries
no event, only the position the server computed while that check held, so,
like any response computed under authorization and delivered afterwards, it
is sent first however long the server takes to start the response, and it is
not checked again. If the preflight outlasts the second the check covers,
access is checked again before the response starts; if the checks stay slow,
the open fails with a retryable 503 `event_tail_unavailable`. A started tail
therefore never ends without its checkpoint.

Revocation is enforced from the first event on. A waiting tail holds no pooled
connection. To read, it borrows one for the batch and, when the batch has
rows, checks the reader's access on that same connection before sending any
of them, so a reader revoked while the response started gets the checkpoint
and no event. A pass that finds nothing checks nothing, unless a heartbeat
went out since the last check: then it checks. Each heartbeat that goes out
while a pass runs, after its check, calls for one more check before the tail
waits. Before each frame, a check that started more than a second earlier is
repeated, and so is a check that itself took longer than that to finish. A
check that a transient database fault, such as a lost connection, keeps from
being made shows nothing about access and counts the same way. A tail whose
checks keep taking that long or failing, the first check of a batch included,
ends after three in a row with no further frame, and its client resumes from
the last cursor it received, its start checkpoint at least. An idle tail whose
check fails tries again after the next heartbeat. Heartbeats keep their
15-second interval while a batch is read or access is checked. A revoked
reader stops receiving events within about a second and gets no further
frame, and an idle tail closes within one heartbeat.

The outbox keeps an event for `event_retention_days` (default 7), and a
sweeper that every worker process runs, with or without Redis, then deletes
it. With `redis_url` set, the period starts when the publisher records the
event as published (`redis_published_at`): when it writes the event to the
stream, or marks it published without writing it, as it does the gardener's
own bookkeeping events. An event not recorded as published is kept. Without
`redis_url` nothing publishes, and the period starts when the event occurred.
Either way the sweeper reads events from the oldest id, a batch of 1,000 per
statement and transaction, deletes those of the batch's ids that are past
retention, and stops at the first event that neither occurred nor was
recorded as published more than the period ago. Without Redis an expired
event behind that one, even one whose transaction began earlier, is kept
longer than the period, never less: until the event ahead of it is old too.
Ids drawn while the id sequence's cache could be above 1, before migration
132 or 133 set it to 1, may be out of order, and an expired event behind a
newer one then waits for it, with or without Redis.
Each statement checks every event's own time, so this can only delay a
deletion, never make one early. Workers that disagree about `redis_url`, as
during a change of it, each apply their own rule: one without it deletes an
event that occurred more than the period ago, recorded as published or not,
so an event no publisher has written yet can be deleted before one does.
Neither rule deletes an event before the period has passed since it
occurred; give every worker the same setting. Each batch locks its events
with SKIP LOCKED before it deletes them, so a sweep never waits for an event
row another statement holds: it leaves the row to a later pass, unless that
statement deletes it. A sweep therefore cannot deadlock with another sweep or
with a single statement that deletes events, an operator's included. A
transaction that deletes events in more than one statement still can, as
with any other delete of events. On an installation that ran without Redis,
the first pass deletes the backlog it can reach; an event another statement
holds, or one behind an event that is not yet old, waits for a later pass. Earlier releases swept only with Redis, in
one statement over every published event past the period: an installation
without Redis kept every event, and one with it deleted a backlog in a single
transaction that could wait for, and deadlock with, another delete of the
same events. A tail client away for longer than the period may get 410
`event_gap`, below, and should then reconcile current state through AKB.
`GET /health` reports the publisher's counters under `events`. Without
`redis_url` its `publishing` is `off` and the counters are 0: the events the
outbox keeps for the tail will never be published, so they do not hold the
top-level `status` at `reconciling`.

A cursor is refused with 410 `event_gap` only when an event it never received
was deleted. A trigger on `events` records, per Vault, the highest event id
deleted, in every statement that deletes, whichever code issues it: this
release's sweeper, an earlier release's during a rolling deployment or after a
rollback, or an operator (migration 133). The marks have no foreign key to
Vaults, and nothing that writes one reads or locks a Vault, so a delete of
events never waits for a Vault and cannot deadlock with a Vault cleanup that
locks the Vault before it deletes the same events. A Vault's delete removes
the mark it has through a trigger on `vaults`, which locks marks in Vault id
order, as every writer of marks takes them, and deletes only the marks it
locked, so two of them cannot deadlock over marks either; a mark created
while it runs is left behind, inert. A mark written for a Vault
after its delete, as when its leftover events are swept later, is inert as
well: Vault ids are never reused. Once a pass has nothing left to delete, the
sweeper removes the marks of Vaults that no longer exist when the cleanup
statement's snapshot holds no event of theirs; a mark whose Vault id still
has an event in that snapshot stays. An event of such a Vault id inserted
after that snapshot can outlive the mark the cleanup removed; the delete that
later removes it writes the mark again, and a later pass removes that one.
That cleanup locks the marks in Vault id order and skips one another
statement holds (SKIP LOCKED), leaving it to a later pass, so it waits for no
row lock. A
cursor below a mark is refused, and the refusal's `earliest_cursor` resumes
at it. An open tail reads the Vault's mark with each batch, in the statement
that reads the batch: when it is above the tail's position, an event the tail
never sent was deleted, by retention or otherwise, after the tail opened. The
tail then ends with no further frame instead of sending the events after it,
and the client's reconnect from the last cursor it received is refused with
410.
Event ids are shared by every Vault, so a cursor taken before a Vault's first
event, on an empty Vault, is usually far below that event and is still valid.
`start=earliest` replays from the first position after which nothing was
deleted. For a Vault that already had events when migration 133 ran, the mark
starts just below its earliest retained event, where the boundary was before.
Deletions before the migration were not recorded and cannot be reconstructed:
if a Vault had events 10 and 20 and only 20 had been deleted, its mark starts
at 9, and a cursor at 10 resumes without a 410 although it never received 20,
as it did with the earlier boundary. A Vault whose events had all been deleted
starts with no mark.

Migration 133 installs the trigger, and records the last id the events id
sequence had handed out at that moment, while inserts and deletes on
`events` wait. If the sequence's cache is above 1 it sets it to 1 first, so
that no session can later hand out an id it drew ahead before the install;
the cache stays 1. It reads no events, so that wait does not depend on how many
rows the table holds, live or deleted and not yet cleaned up, however large an
installation without Redis, which earlier releases never swept, let it grow.
Migration 134 then
sets the starting marks from the events up to that id, in its own
transaction and without that lock, so writes go on while it scans. A Vault
that already has a mark keeps it: only the trigger can have written one
since the install, and it is exact, while a starting mark taken from the
events left would claim the ids between them, which other Vaults' events use,
as deleted. A delete that races the backfill is still recorded. A Vault whose
events all came after the trigger gets no starting mark. Migration 134 reads
and locks no Vault, so no transaction on a Vault holds it up. When the
trigger is already in place, migration 133 asks for no lock at all. A request for the lock that has to wait
would make every later event insert wait behind it, so the migration asks
with a 500 ms lock timeout and holds nothing while it backs off between
attempts (0.25 s, doubling to 2 s). A transaction that keeps an event it wrote
open therefore holds up other event writes for at most about half a second at
a time. The trigger it adds on `vaults` needs a lock there as well; once the
migration holds the events lock it takes that one at once or backs off, so an
open change of a Vault never makes event writes wait for the migration. After
40 attempts the migration stops the server's start with an error naming the
table it could not lock; end the long transaction and start the server again.

All tail database work in a process, opening included, shares at most
`event_tail_db_concurrency` connections. Work beyond that waits for a free
slot without holding a connection, and a slot is free again only once its
connection is back in the pool, even when the stream that used it was
cancelled. A connection that takes more than five seconds to go back, as a
half-open one can, is closed instead, which frees its slot and its place in
the pool. Tail load, a burst of reconnects included, therefore cannot take
the pool that other requests and the readiness probe need. At startup a server
process logs a warning when its pool size (`pg_pool_max_size`, or
`AKB_PG_POOL_MAX_SIZE`) less `event_tail_db_concurrency` and
`write_lane_concurrency` leaves fewer than four connections for everything
else.

Limits per server process; each environment variable overrides its key:

| Limit | Key (environment variable) | Default | Past the limit |
| --- | --- | --- | --- |
| Open tails | `event_tail_max_streams` (`AKB_EVENT_TAIL_MAX_STREAMS`) | 256 | 503 `event_tail_capacity` with `Retry-After`; retry later and resume from the last cursor |
| Open tails of one account | `event_tail_max_streams_per_user` (`AKB_EVENT_TAIL_MAX_STREAMS_PER_USER`) | 48 | 429 `event_tail_user_quota` with `Retry-After`; close tails the account no longer reads |
| Pool connections for tail database work | `event_tail_db_concurrency` (`AKB_EVENT_TAIL_DB_CONCURRENCY`) | 6 | the work waits for a free slot |

A new tail's errors come in this order: 403, or 404 for an unknown Vault; then
429 for an account at its quota and 503 for a full process; then 400 for an
invalid kind or cursor, and 410 for a cursor that missed a deleted event; and
503 `event_tail_unavailable`, with `Retry-After`, when access could not be
confirmed in time to start. A
caller without access is told so even when it would also be refused for
capacity, and an account at its quota gets 429 even when the process is also
full: retrying cannot help either, and the SDK's change channel retries a 5xx
but stops on a 4xx. `GET /health` reports the process's `event_tail` counters:
open tails, accounts holding them, the limits above, database slots in use and
waiting, and whether the listener is connected. It names no account or Vault.

Known limits that predate the ordering change:

- A Native document write commits the document first and registers its
  collection row afterwards, on its own and on a best-effort basis. When a
  recursive delete removes the document and its collection in between, the late
  registration creates the collection row again, empty.
- Native document writes do not lock collection rows. A document that a Native
  write commits into an existing sub-collection after a recursive delete read
  the prefix's documents is not deleted, while its collection row is: the
  document stays without a collection row.
- On the Native authority a recursive collection delete commits each
  document's delete in its own transaction. If it fails partway, for any
  reason including a `write_busy` from the Vault's event lock, the documents
  deleted before the failure stay deleted; run the delete again.

## Regression verification

`backend/tests/test_native_document_events_postgres.py` exercises the five
native mutations, old/new move scopes, deletion identity, transactional rollback,
mutation-key retry, obsolete-head rejection and caller-owned transactions.
With `AKB_TEST_REDIS_URL`, it also delivers them through the real publisher to
an isolated Redis stream. `test_notification_native_postgres.py` preserves inbox
behavior without duplicate notifications. `test_native_file_projection_pg.py`
verifies ordinary File events are not duplicated by projection retries or
text/binary transitions. `test_events_commit_order_postgres.py` keeps one
event-writing transaction open while a second writer of the same Vault tries
to commit first, through `emit_event` and through the dynamic-table row
trigger, and checks that a reader following the cursor receives both events in
commit order, and that the wait for a busy Vault ends at one deadline, also
when the Vault's lock row has to be created first. The
`test_*_event_lock_postgres.py` suites check that SQL admin overrides, Vault
settings changes, table migrations (enum value renames included) and app
rollouts insert their events last, so a writer of the same Vault does not wait
behind them while they still take other locks; that a Bare Git document write
on a busy Vault fails before its Git commit, waits for a concurrent collection
create, collection delete or table drop before it takes the Vault's lock, takes
collections in the same order as a recursive collection delete, and leaves Git
and the database in agreement when a role's `lock_timeout` ends it; and that
only the lock's own deadline is reported as `write_busy`, over REST and MCP,
also when it fails a dynamic-table write at commit.
`test_collection_delete_child_create_postgres.py` commits a sub-collection
created under a recursive delete's prefix between the delete's lock and its
document reads, with and without a row at the prefix, and checks that nothing
remains under the prefix; it also checks that a creation locks its ancestors in
id order, together with a move's source, and that a measurement File upload
into a new sub-collection removes expired intents first, so none of them
deadlocks with the delete.

Use a disposable PostgreSQL instance capable of creating test databases; these
suites create and remove their own databases. `REQUIRE_REAL_PG=1` makes the native
document suite fail if PostgreSQL is unavailable, and `REQUIRE_REAL_REDIS=1`
requires the Redis integration input. Never point these suites at a shared
application database as a general fixture target.

For an explicitly authorized deployed endpoint, use the [live acceptance
driver](../../scripts/e2e/README.md). It checks REST writes and actual Redis
delivery with a disposable Vault.
