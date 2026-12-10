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

A transaction that waits for the Vault's lock keeps its pooled database
connection while it waits. A holder keeps the lock from its event insert to its
commit, and a Bare Git document write through its Git work as well, so when one
Vault received more event-writing transactions than it could commit one at a
time, they took every connection that other Vaults' requests also needed.
Every transaction that may write a Vault's events (document, collection, File,
table, table row and `akb_sql` writes, access and Vault settings changes, app
rollouts, external Git synchronization, and a check that records an admin
override) is therefore admitted for that Vault before it takes a connection.
Each API process admits at most `vault_write_concurrency` (default 4) such
transactions of one Vault at a time; the others wait without a connection. A
transaction that writes several Vaults' events is admitted for all of them at
once or waits for all of them, holding none. Waiters are admitted first come,
first served, by capacity: whenever a slot is given back or a waiter leaves
the queue, at its deadline or cancelled, the waiters are taken in arrival
order, and each is admitted if every one of its Vaults has a free slot beyond
the one a waiter before it may have reserved there; otherwise it reserves one
slot of each of its Vaults that no waiter before it has reserved, and the next
is taken. A later transaction therefore never takes the last slot of a Vault
that an earlier waiter needs, so single-Vault transactions arriving one after
another cannot keep a transaction of several Vaults waiting until its
deadline. Waiters blocked on a full Vault reserve at most one slot of each
other Vault they name, however many they are, so a full Vault holds back
another Vault's writes by at most that one slot, and a Vault no waiter needs
keeps admitting. At most `vault_write_max_waiters` (default 1000) transactions
wait at once in a process, over all Vaults; one more that cannot be admitted
at once fails at once with a retryable `write_busy`, which keeps the queue,
and each pass over it, bounded. An admitted transaction gives its connection
back to the pool before its admission, also when its request is cancelled:
the release, the pool's reset included, is asyncpg's own, given half a
second as its bound, past which asyncpg closes the connection rather than
reset it, also when a cancelled statement's cancellation does not complete,
such as one the server never answers; the pool gets the connection's place
back when that release ends, and a cancellation of the request meanwhile
waits for it. The connection is never closed while its release runs:
asyncpg's release closes, at its bound, whatever connection the pool's
place then holds, which would be another request's once a close had given
the place back. A release that has not ended a little after the half
second, which only asyncpg's own paths can cause, is left to the pool, to
finish in the background, with a warning: the one case where an admission
comes back before the pool has the connection's place. A cancellation of the
request takes precedence over an error of the release, whether it arrives
while the release runs or the block delivered it before the connection went
back: the cancellation is raised once the release ends, and the release's
error, which it keeps from the caller, is logged, as is the error of a
release left to the pool. A `TimeoutError` without an errno is not such an
error: the reset was slow, whether the release's bound or a timeout of the
reset's own statement ended it, and asyncpg closed the connection, while
the work done on it was already final. It is logged as a warning that the
release timed out and the connection was closed, and never raised,
cancellation or not; raising it would report a committed write as failed.
A timeout from the operating system, which carries an errno (such as a
socket's `ETIMEDOUT`), and every other error of the release are raised, or
logged when a cancellation takes precedence. A request cancelled
while a statement of its transaction runs keeps its connection and
admission, and Vault creation its lane gate, until the transaction's
rollback ends; the rollback waits for that statement, which the server's
`statement_timeout` on the application's pool (30 seconds) ends even when
the cancellation is lost. The connection is still in use then, so keeping
its admission is the accounting meant. Code that runs inside
an admission entered without a connection gives each connection it takes back
the same way before the code after it runs: a Native mutation, admitted before
it prepares its payload, and Vault creation, which holds the new Vault's
admission through its seed, take theirs, and so do the repository and role
functions they call, through `acquire_given_back`, which outside an admission
is the pool's own acquisition. A Vault therefore never has more of the pool's
connections in use, being reset or not, than admitted transactions. A
transaction that waits longer than
`vault_write_queue_timeout_secs` (default 10 seconds) fails with a retryable
`write_busy`: over REST, HTTP 429
with `Retry-After: 1` and a body whose `code` is `write_busy` and whose
`details` carry `retry_after_secs`; over MCP, the same envelope. A Bare Git
document write enters the Bare Git write lane first and then this admission.
The limit is per process: with several processes a Vault can have that many
admitted transactions in each, and the event lock still orders them, so an
admitted transaction can still wait up to 5 seconds for it. An event written
for a Vault outside its admission is logged once per event kind. The readiness
check pings the database on a connection of its own and takes a pool
connection only in the cases [database recovery](database-recovery.md)
describes.

These guarantees cover what the application writes. An unscoped system
administrator's raw SQL runs under the backend's own database role, so it can
also write AKB's system tables, such as `events`, or call
`akb_lock_vault_events`. Such a statement is admitted for the Vaults it
declares, not for a Vault whose events or event lock it reaches that way.

A write refused this way has written none of its own events, and no Git
commit, document, Revision, prepared Native payload, collection, table, row or
access change: those paths are admitted before their first database write, and
a Native document write before it stores its payload. The access check that
precedes a write is a separate step: when it records an admin override (an
unscoped system administrator writing a write-managed Vault), it commits that
`vault.write_policy_admin_bypass` event in a transaction of its own, admitted
for the Vault, before the write is admitted, and the event stays when the write
is then refused. What a refused write may have done before its admission is
read, such as resolving a Vault's name to its id, and the following, which
leave the Vault's content unchanged:

- A File upload confirmation is admitted twice: to renew the upload's lease,
  and, after it read the upload from object storage, to publish the File. A
  refusal of the publication leaves the renewed lease committed and the File
  pending; the same confirmation sent again publishes it. A cancel of a
  pending upload is admitted too, before it takes a connection: it waits for
  the File's row, which a confirmation holds while it waits for the Vault's
  event lock.
- A File replacement copies the uploaded bytes and schedules the copy's
  removal before its publication is admitted. A refusal removes the copy,
  leaves its scheduled removal, and keeps the upload, so the same confirmation
  can be sent again once the Vault has room.
- An app rollout leases its target before the target is admitted, and waits
  at most `app_rollout_admission_wait_secs` (default 1 second) for the
  target's Vault. A refusal makes the target pending again and defers it,
  with every other pending target of its Vault, for 5 seconds, in one
  statement, and the worker claims again at once rather than sleep its idle
  interval, so it takes other Vaults' targets meanwhile. Batches keep their
  order. The eligible targets are claimed first in, first out, in the order
  they became ready. A target is ready when its batch became claimable, the
  rollout's request for the first batch or the moment the batch before it
  finished, recorded when the work really finished rather than when its
  transaction began; a deferral, which is how a refused target rejoins the
  queue, makes it ready at the deferral's end instead when that is later,
  and never earlier, so a target deferred with the rest of its Vault before
  its batch was claimable waits for both. A target a backfill made pending
  again after a batch is ready from that moment. Several busy Vaults therefore do not take
  turns ahead of another Vault's rollout, a target whose deferral ended does
  not wait for every batch of another Vault's backfill, and a later batch
  does not go before a target that became ready while the batch before it
  ran. The consequence of first in, first out: a refused target waits behind
  every target that became ready before its deferral ended, including a
  backlog of other rollouts of one Vault, and goes before those that became
  ready after. A target whose claim expired, its worker gone, is made pending
  again with its batch's readiness, not the time it was reclaimed, so it
  goes ahead of the targets that became ready after its batch did. The
  order is a fairness rule, not a correctness one, and its times are taken
  when the statement that completes a batch, or yields a backfill's target,
  runs, not when its transaction commits: a commit that waits for the
  Vault's event lock, at most its 5-second deadline, can order a later
  batch up to that long early.
- External Git synchronization fetches the remote into its mirror before it
  records each changed file, admitted per file.
- A raw SQL write reads its plan on a pool connection before its admission,
  described below.

Two requests are made of several writes, each admitted on its own, so a
refusal part-way leaves their earlier writes committed; their error says so
with `partially_applied` in its details:

- A Native recursive collection delete is admitted for each document's
  transaction and then for the collections'. A refusal part-way, or the
  Vault's event lock timing out part-way, leaves the documents deleted so far
  deleted, each with its event, and fails with a retryable `write_busy`; the
  same request sent again continues the delete. As for any error that ends
  that delete after documents went (see below), its details count the
  documents this request deleted (`deleted_docs`) and, for a caller who may
  read the Vault, list them (`deleted_uris`), over MCP as over REST, and its
  hint opens with them. A refusal by the admission, whose hint otherwise says
  that nothing was written, says instead that part of the request may have
  completed.
- A grep replacement (`akb_grep` with `replace`) writes each document as a
  write of its own and stops at the first failure. A refusal, or any other
  failure, after some replacements committed leaves those documents replaced
  and listed in `replacements`. The hint names them with their new revisions
  and asks to apply the replacement only to the documents not replaced yet:
  the same request sent again would replace the text again in a replaced
  document that still matches the pattern.

A write whose transaction finds its Vault by name, such as an access or Vault
settings change or raw SQL, resolves the name to the Vault's id for its
admission before the transaction. When the transaction finds another Vault
under that name, because the Vault was deleted and another created with the
name meanwhile, it releases its connection and admission and starts again for
the Vault it found; a second change fails with a conflict (HTTP 409). Its
statement has not run when that happens.

Creating a Bare Git Vault takes the new Vault's write-lane gate and then its
admission before its first Git commit and before its row is visible, and holds
both through the seed document, so a request that reaches the Vault as soon as
its row commits waits behind the creation. It holds no global write-lane slot
meanwhile: each of its Git operations, and the seed's own write, takes one for
itself, so creations waiting for something else, such as the role authority
lock, leave the slots to other Vaults' writes. The seed's write, and the
compensation that removes the Vault's row and repository when the creation
fails, come after the first Git commit, and wait for their slot as other Vault
lifecycle work does, without the lane's deadline: giving up there would leave
a half-created Vault. A Native Vault's creation is admitted before its
transaction, which commits the Vault with its seed.

The table API's row reads (`GET /api/v1/tables/{vault}/{table}/rows` and
`POST /api/v1/tables/{vault}/{table}/query`), which the server compiles to a
`SELECT`, run in a READ ONLY transaction and are not admitted. Raw SQL
(`akb_sql` and `POST /api/v1/tables/{vault}/sql`) takes a `read_only` option,
false by default. With it, the statement runs in a READ ONLY transaction, which
PostgreSQL enforces, without admission; use it for queries, so a busy Vault
does not hold them back. Without it, any statement, a `SELECT` included, is a
write for admission: it waits for its Vaults' admission and fails with
`write_busy` when they stay busy. Over MCP, an `akb_sql` call whose token or
OAuth scopes grant read but not write always runs read-only; the REST SQL
endpoint is a POST and needs a write-scoped credential. A write runs exactly
once: nothing tries it first to find out whether it writes. It is admitted for
the Vaults the request declares, and it may write only those: its plan, read
with `EXPLAIN`, which does not run the statement, must modify dynamic tables of
declared Vaults only. A statement whose plan modifies another Vault's table is
refused before its admission with an `invalid_argument` error naming that
Vault in `undeclared_vaults`, and does not run; administrators' statements
included. The plan is read on a pool connection taken before the admission:
at most
`akb_sql_plan_concurrency` (default 2) plans are read at once per process,
and at most one for each Vault: a plan holds a token for every Vault its
statement declares, taken all at once or not at all, as the admission takes
its slots. The others wait without a connection or a token, and are served
first come, first served, by capacity, as in the admission: a waiter whose
Vaults are not all free reserves their tokens against the statements behind
it. The plans of a Vault whose table is locked therefore wait one behind
another, whatever other Vaults they declare with it, and a statement of a
Vault no earlier waiter declares takes the free slot. A wait that ends without
a slot, at its deadline or cancelled, leaves the queue at once, and the
statements its reservation held back go on; at most `akb_sql_plan_max_waiters`
(default 1000) statements wait at once, and one more fails at once with a
retryable `write_busy`. Once a plan has its slot, everything it does may take
`akb_sql_plan_timeout_ms` (default 2000) in all, under one deadline: the wait
for a connection, the transaction's start, its settings and role, the
administrator check, `EXPLAIN` and the catalog lookups; and each wait for a
table's lock may take `akb_sql_plan_lock_timeout_ms` (default 500). Past
either, the write fails with a retryable `write_busy` and gives its slot back,
rather than hold its connection. Only the plan's own deadline, told by its
source, and the lock and statement timeouts its statements raise while it is
read, marked where the plan runs, are `write_busy`: a plan read whose
connection's release then fails reports that error as such, whatever its
class, as an error giving back a connection is reported elsewhere (a
timeout or a statement cancellation as `operation_timeout`, a connection
error as `service_unavailable`). An exception the caller is handling around
the read is not taken for the read's own. At the
deadline, or when the request is
cancelled, the plan closes its connection before anything waits on it (the
plan is read in a task of its own, cancelled only after), so that neither a
rollback nor the pool's reset waits for the cancelled statement. The connection then goes
back to the pool outside the deadline, and the plan keeps its slot until the
pool has it: a reset still running half a second later is ended by closing
the connection, which the pool then takes back without one. A connection
already back in the pool is never closed. A plan whose statements each
finish within their own limits, or that waits for one lock after another,
each wait shorter than the lock timeout, therefore keeps its slot for at
most the plan's timeout and that half second, and so does a statement that
declares one Vault but writes another, holding the first one's token, not
the second's, before it is refused.
Before the write commits, its transaction checks the dynamic-table row changes
it queued for `table.rows_changed` events; a change of a Vault it was not
admitted for rolls it back with an `invalid_argument` error that names that
Vault in `undeclared_vaults`. `akb_sql` accepts one SELECT, WITH, INSERT,
UPDATE or DELETE statement, so a caller cannot create a function that writes
out of the plan's sight, run a `DO` block, or have the deferred event trigger
fire early with `SET CONSTRAINTS`; and no function a SQL role may call writes
a table. The check before commit is for functions an administrator installs.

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
- In a database cut over from Bare Git, the `documents` rows stay as immutable
  history, and a trigger refuses to change them, including the `SET NULL` that
  deleting a collection they reference would perform. A recursive collection
  delete therefore leaves those rows and the collection rows they reference in
  place, while it deletes the Native documents, the other collections, files
  and tables. Its response counts the collections left in place
  (`retained_collection_count`), with a `hint` that says why, and lists their
  paths (`retained_collections`) to a caller who may read the Vault, as the
  `collection.delete` payload does; the same delete sent again answers the
  same way, and browsing shows those collections, empty. Removing such a
  collection row needs a schema change.
- `akb_link` and the REST link endpoint resolve a document endpoint without
  the lock a Native delete takes, and an edge's key accepts a deleted
  Resource. A link that resolved a document before that document's delete
  committed therefore inserts its edge after the delete removed the
  document's edges, and a document restored before the derived worker runs
  keeps that edge. A single-document delete behaves the same way.
- A link from or to a document cut over from Bare Git resolves to the
  document's preserved `documents` row and stores no Resource identity.
  Neither a single-document nor a recursive delete removes it while that row
  exists, and the document restored keeps it.
- The derived worker keeps one pending intent per Resource, the one with the
  latest `occurred_at`, which comes from the clock of the process that wrote
  it. When processes' clocks disagree, an earlier Revision's intent can carry
  the later time; the worker then closes the current Head's intent as
  superseded, and the Head's derived state is not updated: a deleted
  document's chunks stay. This holds for every Native write.

On the Native authority a recursive collection delete removes the documents
first, one at a time. Each document's delete and its `document.delete` commit
together in a short transaction that locks the Vault's row (`FOR KEY SHARE`,
as every write to a Vault's contents does) and then only that document's
Resource, so the delete never waits for a second Resource while it holds one
and takes its locks in the order a Vault delete takes them. It does not lock
every document under the prefix before it deletes the first, which would hold
all of them for the whole delete; a delete stopped part-way is completed by
running it again instead. A document that
another request deleted, or moved out of the prefix, meanwhile is left as that
request left it and is not counted. The collections, files and tables under the
prefix, with the `collection.delete`, follow in a last transaction, once no live
document is left under the prefix; a document written there meanwhile is
deleted in another round, up to three, before the delete gives up with a
retryable conflict (HTTP 409, `conflict`). A failure part-way returns the
error and leaves the documents deleted so far deleted, each with its event;
running the same delete again continues with the documents that remain.
Whatever error ends a delete that had deleted documents says so. The error
keeps its own code, status and retry information, so a `write_busy` from the
Vault's event lock is still a retryable `write_busy`, and its details add
`partially_applied`, `deleted_docs` and, for a caller who may read the Vault,
`deleted_uris`, with a hint that opens with them. This holds for the
conflict above, for the refusals below, for a table drop that a dependent
object refuses, and for collections that change after the documents went. An
internal error, such as a deadlock or a lock timeout that is not the Vault's
event lock, is reported as an internal error (HTTP 500, code `internal`) whose
message is exactly the generic one, and says the same in its details and
hint; the original error is logged. Over MCP an error keeps these details and
hint whatever its code, and over REST a not-found error does too. A document's
deletion is counted as soon as its transaction commits, before its connection
goes back to the pool, so a connection the pool then fails to reset does not
drop it from the count. When the COMMIT of a document's transaction fails
without the database's answer, the deletion may or may not have committed.
Only an error response from the server is an answer, after which the
transaction rolled back; a connection error, SQLSTATE class 08 such as the
`ConnectionDoesNotExistError` asyncpg raises when the connection closes
mid-operation, or any other failure leaves the outcome unknown. The error
then counts that attempt apart in `uncertain_docs`, with its URI in
`uncertain_uris` for a caller who may read the Vault, even when an earlier
deletion of the same document committed (it may have been restored and moved
since), sets `partially_applied`, and its hint says that the outcome of those
deletions is unknown; reading the documents tells. A COMMIT the database
refused rolled back, and is not counted. When the COMMIT of the last
transaction goes unanswered the same way, the error adds
`final_step_uncertain: true` beside the documents' progress, and its hint
says that the outcome of that step, which deletes the collections, Files and
tables under the prefix and records `collection.delete`, is unknown; on the
Bare Git authority that step deletes the documents too, which the error
counts in `final_step_docs` and lists in `final_step_uris` for a reader.
What the prefix holds afterwards does not settle that outcome, since later
writes may have changed it; and when an earlier delete had already emptied
the prefix, that step only records `collection.delete`, so the prefix looks
the same either way and only the event differs. The hint says so. The same
request sent again is checked as the first was, so it can be refused (by a
table under the prefix that the caller may not delete, or, for a
non-recursive delete, by a collection that is no longer empty); only if it
succeeds does it finish the delete. A recursive retry that succeeds also
deletes whatever was written under the prefix since, and the request and
the retry together may record `collection.delete` twice. If the step went
and nothing is under the prefix any more, a recursive retry answers not
found (404) on a Bare Git Vault, and on a Native one when no recursive
delete of the prefix ever deleted a document, and otherwise records
`collection.delete` again; a non-recursive retry answers not found. Once
the last transaction has committed, the
delete is complete: a failure after it, such as one while the pool takes its
connection back, is logged and the delete answers with its result. This
holds for a delete that finds the prefix emptied by an earlier one, too.
When nothing is left under the prefix because an earlier
recursive delete of it deleted its documents, the delete succeeds with zero
counts rather than reporting the prefix as not found, and records
`collection.delete`; it tells this from a prefix nothing was deleted under by
the Revisions that delete gave its documents, whose subject is
`[delete-collection] <prefix>`, and which are kept. `deleted_docs` counts the
documents that call deleted, each once: a document that another request
restored and the same call deleted again counts once, and its URI is listed
once.

A caller that may not delete tables (a writer, not an admin or owner) is
refused before any document goes when the prefix holds a table. A table that
another request creates under the prefix after that check is found by the last
transaction, which checks again under its locks, once the documents are
deleted, or by the table check of a later round. The refusal (HTTP 403,
`permission_denied`) says so: `partially_applied` and `deleted_docs` in its
details, the deleted documents' `deleted_uris` for a caller who may read the
Vault, and a hint. The URIs are those this request committed deletions for;
later writes or restores may have changed them since. The same request from
that caller is refused before anything else goes; only a caller who may delete
the table can finish the delete.

A caller who may write the Vault but not read it, such as a credential scoped
to write only, is told how many documents and collections a delete deleted or
left, never their paths: `deleted_uris` and `retained_collections` are given
only to a caller with read authority on the Vault, over MCP as over REST.

`collection.delete` is at least once. Every delete that finds the prefix
empty records it, so one prefix can have it more than once: when a delete
stopped after its documents and is run again, or when two deletes of the same
prefix finish together. Consumers treat it as "this prefix is gone", which a
repeat does not change. Within akb-oss only the event tail and the Redis
publisher read it, and they pass every event on; the gardener schedulers
ignore the kind or de-duplicate events without a resource by Vault and kind,
and Reef reads only `table.rows_changed`.

Each document's graph edges, keyed on its Resource, are removed in the
document's own delete transaction, while its Resource is locked and before
its event. A document restored afterwards therefore starts without the links
it had when its delete committed and keeps the ones made after its restore,
apart from the link races and the cut-over documents listed among the known
limits above. Edges are
rows that other writers, such as a move re-linking its document, lock in their
own order, so that transaction can end in a deadlock (`40P01`); the request
then fails, the document stays, and sending the same delete again continues.

A deleted document's chunks are removed by the derived worker, from the
invalidation intent the delete records; the worker also removes the
document's edges once more. The worker locks the Resource and closes the
intent as superseded once the Resource has a later Revision. Its transaction
can also end in a deadlock, or fail otherwise; the worker then retries the
intent with backoff: 1, 5, 15 and 30 minutes, then 1, 2 and 4 hours between
its attempts. A claimed intent that is not finished, as when its process
stopped, is claimed again once its 10-minute lease expires, except after the
final attempt. When the eighth attempt (`MAX_RETRIES` in
`app/services/_backfill.py`) fails too, the intent is abandoned: it is
completed with `delivery_outcome = 'abandoned'`, and the derived state of that
Revision, such as the deleted document's chunks, stays as it was. An intent
whose eighth claim ends without an outcome is not claimed again; the queue
rescuer, which runs every minute, marks it abandoned once that claim's lease
expired. An abandoned intent's `last_error` is the exception class that ended
its last failed attempt, or `claim lease expired after final attempt` when no
attempt recorded one. Abandoned intents are counted as
`native_derived.abandoned` by `GET /health`, and per Vault by
`GET /health/vault/{name}`; the rows are those of `native_invalidation_intents`
with `delivery_outcome = 'abandoned'`. Once the cause is fixed, an operator
re-opens them with `app.services.native_derived_worker.requeue_abandoned(
namespace_id=..., resource_id=...)` (the Resource is optional), which returns
how many it re-opened. It re-opens an intent only while its Revision is still
the Resource's Head, and closes the others as superseded: the work of an
earlier Revision, re-opened, could close the Head's own pending intent (see the
clock limit above). The worker then attempts the re-opened intents again from
the first step.

Each outcome a claim writes, applied, deleted, superseded, a retry or
abandoned, is written only to the intent as that claim left it, and a claim
applies derived state only while it holds the intent so, locked in its apply
transaction. A claim that outlived its lease, after which the intent was
abandoned and re-opened, or claimed again, therefore changes nothing: its
failure does not abandon the re-opened intent, and its work does not replace
the current claim's.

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
`test_vault_write_admission_postgres.py` sends 24 collection creates, and in
another case 24 confirmations of one pending File, to one Vault through a pool
of 8 connections while another transaction holds that Vault's event lock, and
checks that a reader of another Vault keeps getting a connection within a
second and that every request succeeds once the lock is free. It also checks
that a refused File replacement is confirmed again without a new upload, and
that a confirmation refused at its publication keeps its lease renewal; that a
new Bare Git Vault is seeded while another request holds its admission slot or
writes a document as soon as its row commits, and that creations waiting for
the role authority lock leave the Git lane to another Vault's write; that a new
Vault's seed, and its compensation when the seed fails, wait for a Git lane
that other Vaults' writes keep busy past its deadline; that a write whose Vault
was replaced under its name is admitted for the Vault it changes, over the
access API and raw SQL; that an app rollout target refused by admission is
released and applied by a later run, and does not hold back another rollout,
also under the worker's own runner, which sleeps after an iteration without
work, with two busy targets of one Vault, and with six busy Vaults ahead of
a quiet one, under the default deadlines; that a deferred target is claimed
between the batches of another Vault's backfill once its deferral ended, and
before another rollout's later batch that became claimable after it, also
when the batch before ran a long transaction; that a deferred target waits
behind the targets that became ready before its deferral ended and goes
before those that became ready after; that a rollout target is admitted
beside transactions waiting on another, full Vault; that upload cancels
behind a waiting confirmation leave connections for another Vault; that
cancelled writes hold their admission until their connection is back, so a
slow reset does not fill the pool, a collection create's transaction and a
Native create's payload connection taken inside its admission alike; that a
Vault creation cancelled while its seed's statement waits, through a proxy
that swallows the cancellation, reaches its compensation within the grace
and then gives back its admission, lane gate and connections; that a
committed write whose reset runs past the grace still answers with its
result, and so does one whose reset's statement times out on its own, also
with the event loop held up before the release starts, with a warning; that
a release waiting for a cancellation that is never answered,
its request cancelled once more meanwhile, leaves the pool's one connection
to the next request only when it ends, and that request's transaction then
commits on a connection nothing closes; that a target deferred before its
batch
was claimable waits for its batch;
that raw SQL runs read-only without admission only when asked to, and
otherwise as a write that waits; that raw SQL writes waiting for a table lock
while they read their plans leave connections for another Vault, and, sixty
of them declaring the locked Vault with sixty different companions, do not
keep another Vault's statement from reading its plan; that a statement declared
for one Vault whose plan writes another Vault's table is refused before its
admission and does not run, an administrator's included, and runs once,
admitted for both, when it declares both, while one that writes an undeclared
Vault through an installed function is rolled back and not run again; that
two plans waiting for one table lock after another give their slots back at
the plan's timeout, so a third Vault's write commits soon after; that `akb_sql` refuses `CREATE FUNCTION`, `DO`
and `SET CONSTRAINTS` and that no function a SQL role may call writes a table;
that a Native recursive delete refused after its first document says it partly
completed and, to a reader only, which document it deleted; that a grep replacement refused after its first document, on Native
and Bare Git, names the document it replaced and asks to replace only the
rest; and that an admin override's audit event recorded before a refused write
stays. `test_sql_plan_slots_unit.py` and `test_vault_write_admission_unit.py`
check that alternating single-Vault requests do not starve a request of both
Vaults while an unrelated Vault keeps flowing; that a waiter that leaves the
queue, at its deadline or cancelled, lets the requests its reservation held
back go on at once; that a waiter reserves only the slots it needs, and
waiters blocked on a full Vault one slot of another between them, so other
requests use the rest; that waiters are served in arrival order; and that a
request finding the queue full is refused at once.
`test_sql_plan_slots_unit.py` also checks the plan-slot limit, one plan per
Vault with every declared Vault's token taken at once, and that waits that
time out or are cancelled leave the queue at once and take no slot; that a
plan's deadline bounds statements that each finish within their own limits,
and a slow start of its transaction; that a plan that cannot roll back in
time closes its connection; that a plan keeps its slot until its connection
is back in the pool, closing it once its reset runs past the grace; that a
connection already back in the pool is never closed; that a cancelled
plan closes its connection before any rollback; and that a plan read whose
connection's release then fails, with a socket's timeout or the server's
statement cancellation, is not `write_busy`, also when it is read inside a
caller's handler of a cancellation;
`test_vault_write_admission_unit.py` also checks that a write cancelled
during a slow reset keeps its admission until its connection is back, taken
with `admitted_connection` or inside an admission with `acquire_given_back`,
that a release that does not end within its bound is left to the pool a
little after the grace, without its connection being closed under it, that
a cancelled request's release has its timeout retrieved and its connection
error logged, as has a release left to the pool, that a socket's timeout
before the bound is logged for a cancelled request, also one cancelled in
its block before the connection went back, and raised to one that is not,
that a release ending in a timeout without an errno leaves the write its
result and logs that the release timed out, and that outside an admission
`acquire_given_back` is the pool's own acquisition;
`test_vault_write_admission_paths_postgres.py` fails when a connection is
taken inside an admission other than through these helpers: in the same
`with` as the admission, in code that runs inside an admission entered
without a connection, or in an admitted transaction, besides its own
connection, followed through the application functions it calls as far as
annotations, assignments and arguments tell what each call reaches, and
leaving out the branch of a helper that a passed connection rules out (the
`with` target of a context manager known to give a value is known not to be
None, and true only when it is a connection, inside its block and until the
name is bound anew; each item of a `with` is read with what the items before
it made known, a name an item's own expression binds (`tx := None`) having
lost it; in a `try`, a name the body binds has lost what was known of it in
the handlers, `else` and `finally`, a handler's `as` name in that handler,
and a name a handler's body binds from where it does; any other target is
checked both ways); it also checks that a plain `pool.acquire()`, or a
helper called without the connection, inside an admitted transaction fails
it, also behind a test on an empty event buffer, on a transaction's `with`
target, or on a name bound anew by another `with`, an assignment, a loop, a
`with` item's expression or a handler, also in a `try`'s `finally` or
`else`, and that a helper a later item of the admission's own `with` calls
before that item's target is bound fails it, while a handler that uses a
connection before binding its name anew passes;
`test_write_busy_rest_unit.py` checks the REST response to a refused write and
to one refused part-way.
`test_vault_write_admission_paths_postgres.py` fills a Vault's admission and
drives each event-writing path, including raw SQL declared for one Vault whose
plan writes another Vault's table. Each must fail with `write_busy` without
changing anything listed above and without holding a pool connection while it
waits; it also scans the application for every place that writes a Vault's
events and fails when one has no such case.
`test_collection_delete_native_atomic_postgres.py` holds the Vault's event lock
after a Native recursive delete removed its first document and checks that the
delete fails with a retryable `write_busy` whose details say what it deleted,
over REST and MCP, that the first document stays deleted with its
event committed in its own transaction, and that running the delete again
completes it; that the delete holds one document at a time; that a document
deleted or moved out by another request while the delete waits is left alone
and not counted; on a database cut over from Bare Git, that the delete
leaves the preserved `documents` rows and the collection they reference, says
so in its response, and answers the same when run again, with browsing showing
that collection; that a document restored while the delete is held right after
that document's commit has lost its earlier link and keeps one made after the
restore; that a delete stopped after its documents completes when run again,
recording `collection.delete` at least once, while a prefix nothing was deleted
under is not found; that a table created under the prefix after a writer's
delete checked for one refuses the rest, listing the documents already
deleted, and that an admin's delete finishes it; that the derived worker
retries a cleanup that ended in a deadlock; that a cleanup failing on every
attempt keeps the document's chunks, is abandoned after `MAX_RETRIES`
attempts, and once re-opened removes the chunks and queues their vector
deletes; that a final claim whose lease expired is abandoned by the queue
rescuer with the `last_error` described above, and that once re-opened, the
stalled claim's failure and work change nothing while a new claim applies it;
that re-opening an abandoned intent of an earlier Revision, stamped later than
the Head's, closes it as superseded and leaves the Head to be indexed; that a
delete whose rounds run out as documents keep arriving says what it deleted;
that a document restored after this request deleted it stays listed among the
deletions it committed; that a caller who may not read the Vault is told
counts, not paths; that collections changing after the documents went, and a
table drop refused by a dependent table, say what the delete deleted; that a
document restored and deleted again by one call counts once; that a
recursive delete running alongside a Vault delete does not deadlock; that a
plain lock timeout on the collection row and a deadlock after documents went
are internal errors, over REST and MCP, with exactly the generic message, that
say what went; that a deletion whose connection then fails to reset is still
counted; that a File delete refused with a 503 after the documents went keeps
its details over MCP; that a deletion whose COMMIT answer is lost is reported
as uncertain, also with asyncpg's own connection error, and one the database
refused is not; that a second deletion of a document restored and moved
meanwhile, whose answer is lost, is reported as uncertain; that a last step
whose COMMIT answer is lost is reported as `final_step_uncertain`, on the
Bare Git authority with the documents it deletes; that a delete of an
emptied prefix answers with its result when its reset fails and reports an
uncertain last step when its answer is lost, with a hint that does not send
the caller to browse the prefix; that the same request sent again after a
last step whose answer was lost records `collection.delete` a second time
where a recursive delete deleted Native documents under the prefix, and
answers not found for an empty Native collection, on Bare Git and for a
non-recursive delete, whose hint says a retry is refused if the collection
is no longer empty; that a delete
whose last transaction committed answers with its result, Files included,
when the reset of its connection fails; and that a File whose Resource is gone, after the
documents went, keeps the delete's progress in the REST 404.

Use a disposable PostgreSQL instance capable of creating test databases; these
suites create and remove their own databases. `REQUIRE_REAL_PG=1` makes the native
document suite fail if PostgreSQL is unavailable, and `REQUIRE_REAL_REDIS=1`
requires the Redis integration input. Never point these suites at a shared
application database as a general fixture target.

For an explicitly authorized deployed endpoint, use the [live acceptance
driver](../../scripts/e2e/README.md). It checks REST writes and actual Redis
delivery with a disposable Vault.
