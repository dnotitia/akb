import assert from "node:assert/strict";
import { test, vi } from "vitest";

import { AkbError, akbFetch, createClient, createTypedFetch, unwrapAkbResponse } from "../src/index.js";
import { createClient as createLiteClient } from "../src/lite.js";

// Computed at runtime so the fake key never appears as a string literal, which
// would trip the detect-secrets keyword scan (mirrors `fixtureValue` below).
const fixtureApiKey = ["service", "key"].join("-");

test("unwrapAkbResponse keeps successful kind envelope as data", () => {
  const body = {
    kind: "table_query",
    columns: ["id"],
    items: [{ id: "row-1" }],
    total: 1,
  };

  const result = unwrapAkbResponse({ ok: true, status: 200, statusText: "OK" }, body);

  assert.equal(result.data, body);
  assert.equal(result.error, null);
  assert.equal(result.throwOnError().data, body);
});

test("unwrapAkbResponse maps HTTP errors to AkbError", () => {
  const result = unwrapAkbResponse(
    { ok: false, status: 403, statusText: "Forbidden" },
    {
      message: "permission denied for table incidents",
      code: "permission_denied",
      details: { pg_sqlstate: "42501" },
      hint: "Check vault membership.",
    },
  );

  assert.equal(result.data, null);
  assert.ok(result.error instanceof AkbError);
  assert.equal(result.error.message, "permission denied for table incidents");
  assert.equal(result.error.code, "permission_denied");
  assert.equal(result.error.status, 403);
  assert.deepEqual(result.error.details, { pg_sqlstate: "42501" });
  assert.equal(result.error.hint, "Check vault membership.");
  assert.equal(result.error.retryAfterMs, null);
  assert.throws(() => result.throwOnError(), AkbError);
});

test("AkbError reports the Retry-After of the response it was built from", async () => {
  const sentAt = "Sun, 06 Nov 1994 08:49:37 GMT";
  const retryAfterMs = (headers) => unwrapAkbResponse(
    new Response(null, { status: 503, statusText: "Service Unavailable", headers }),
    { message: "busy", code: "event_tail_capacity" },
  ).error?.retryAfterMs;

  assert.equal(retryAfterMs({ "retry-after": "5" }), 5_000);
  assert.equal(retryAfterMs({ "retry-after": "007" }), 7_000);
  // An HTTP-date is measured from the response's Date header, in any of the three HTTP-date forms.
  assert.equal(retryAfterMs({ date: sentAt, "retry-after": "Sun, 06 Nov 1994 08:49:45 GMT" }), 8_000);
  assert.equal(retryAfterMs({ date: sentAt, "retry-after": "Sunday, 06-Nov-94 08:49:45 GMT" }), 8_000);
  assert.equal(retryAfterMs({ date: sentAt, "retry-after": "Sun Nov  6 08:49:45 1994" }), 8_000);
  assert.equal(retryAfterMs({ date: sentAt, "retry-after": "Sun, 06 Nov 1994 08:49:30 GMT" }), 0);
  // Without a usable Date header, the local clock is the reference.
  const local = retryAfterMs({ date: "yesterday", "retry-after": new Date(Date.now() + 60_000).toUTCString() });
  assert.ok(local > 55_000 && local <= 60_000, `local-clock delay ${local}`);

  for (const invalid of [
    "",
    "-1",
    "1.5",
    "5, 10",
    "soon",
    "12 soon",
    "Sun, 06 Nov 1994 08:49:37 PST",
    "sun, 06 nov 1994 08:49:37 gmt",
    "Sun, 31 Feb 1994 08:49:37 GMT",
    "Sun, 06 Nov 1994 24:00:00 GMT",
  ]) {
    assert.equal(retryAfterMs({ "retry-after": invalid }), null, JSON.stringify(invalid));
  }
  assert.equal(retryAfterMs({}), null);

  const busy = await akbFetch("https://akb.test/api/v1/documents", undefined, async () => new Response(
    JSON.stringify({ message: "Vault is busy", code: "write_busy" }),
    { status: 429, headers: { "content-type": "application/json", "retry-after": "2" } },
  ));
  assert.equal(busy.error?.code, "write_busy");
  assert.equal(busy.error?.retryAfterMs, 2_000);
});

// The Retry-After an HTTP error built from a response with these headers reports.
function retryAfterOf(headers) {
  return unwrapAkbResponse(
    new Response(null, { status: 503, statusText: "Service Unavailable", headers }),
    { message: "busy", code: "event_tail_capacity" },
  ).error?.retryAfterMs;
}

test("a local error keeps the Retry-After of the response it could not read, and nothing else of it", async () => {
  const refusal = (body) => async () => new Response(body, {
    status: 503,
    statusText: "Service Unavailable",
    headers: { "content-type": "application/json", "retry-after": "5" },
  });
  const unreadable = new ReadableStream({
    start(controller) {
      controller.error(new TypeError("terminated"));
    },
  });

  for (const [code, fetchImpl] of [
    ["invalid_json", refusal("{")],
    ["response_read_error", refusal(unreadable)],
  ]) {
    const result = await akbFetch("https://akb.test/api/v1/events/eng", undefined, fetchImpl);
    assert.equal(result.error?.code, code);
    assert.equal(result.error?.status, 503, code);
    assert.equal(result.error?.retryAfterMs, 5_000, code);
    // The error keeps the wait and the plain status fields, not the body or headers.
    assert.deepEqual(result.error?.payload, { message: result.error?.message, code }, code);
    assert.deepEqual(Object.keys(result.error?.response ?? {}).sort(), ["ok", "status", "statusText"], code);
  }
});

test("an RFC 850 year more than 50 years after the reference is the one a century earlier", () => {
  const sentAt = "Fri, 13 Nov 2026 00:00:00 GMT";
  // Exactly 50 years ahead is not more than 50 years ahead.
  assert.equal(
    retryAfterOf({ date: sentAt, "retry-after": "Friday, 13-Nov-76 00:00:00 GMT" }),
    Date.UTC(2076, 10, 13) - Date.UTC(2026, 10, 13),
  );
  // A day later is, in the same year: the date is in 1976, which has passed.
  assert.equal(retryAfterOf({ date: sentAt, "retry-after": "Sunday, 14-Nov-76 00:00:00 GMT" }), 0);
});

test("an RFC 850 century comes from the response's Date, else from the local clock", () => {
  // Ten seconds before 2100 on the server's clock, "00" is 2100, not 2000.
  assert.equal(
    retryAfterOf({ date: "Thu, 31 Dec 2099 23:59:55 GMT", "retry-after": "Friday, 01-Jan-00 00:00:05 GMT" }),
    10_000,
  );
  vi.useFakeTimers({ toFake: ["Date"] });
  try {
    vi.setSystemTime(Date.UTC(2026, 10, 13));
    // Without a usable Date, the local year 2026 makes "00" the year 2000, long past.
    for (const date of [undefined, "soon"]) {
      const headers = { "retry-after": "Saturday, 01-Jan-00 00:00:05 GMT", ...(date ? { date } : {}) };
      assert.equal(retryAfterOf(headers), 0, String(date));
    }
  } finally {
    vi.useRealTimers();
  }
});

test("a leap second in an HTTP-date is the second after :59", () => {
  assert.equal(
    retryAfterOf({ date: "Tue, 30 Jun 2015 23:59:59 GMT", "retry-after": "Tue, 30 Jun 2015 23:59:60 GMT" }),
    1_000,
  );
});

test("an HTTP-date whose weekday is not its date's is not a Retry-After", () => {
  const sentAt = "Fri, 13 Nov 2026 00:00:00 GMT";
  assert.equal(retryAfterOf({ date: sentAt, "retry-after": "Fri, 13 Nov 2026 00:00:05 GMT" }), 5_000);
  for (const wrong of [
    "Mon, 13 Nov 2026 00:00:05 GMT",
    "Monday, 13-Nov-26 00:00:05 GMT",
    "Mon Nov 13 00:00:05 2026",
  ]) {
    assert.equal(retryAfterOf({ date: sentAt, "retry-after": wrong }), null, wrong);
  }
});

test("akbFetch returns sanitized results for transport, cancel, read, and JSON failures", async () => {
  const transport = await akbFetch("https://akb.test/private?token=secret", undefined, async () => {
    throw new Error("network details must stay private");
  });
  assert.equal(transport.data, null);
  assert.equal(transport.error?.code, "transport_error");
  assert.equal(transport.error?.status, null);
  assert.equal(transport.response, null);
  assert.throws(() => transport.throwOnError(), AkbError);
  assert.doesNotMatch(transport.error?.message ?? "", /network details|secret/);

  const preAbortedController = new AbortController();
  preAbortedController.abort(new Error("signal reason must stay private"));
  let preAbortedFetchCalls = 0;
  const preAborted = await akbFetch(
    "https://akb.test",
    { signal: preAbortedController.signal },
    async () => {
      preAbortedFetchCalls += 1;
      return new Response(null, { status: 200 });
    },
  );
  assert.equal(preAbortedFetchCalls, 0);
  assert.equal(preAborted.error?.code, "request_aborted");
  assert.equal(preAborted.error?.status, null);

  const inFlightController = new AbortController();
  const inFlight = await akbFetch(
    "https://akb.test",
    { signal: inFlightController.signal },
    async () => {
      throw new DOMException("abort reason must stay private", "AbortError");
    },
  );
  assert.equal(inFlight.error?.code, "request_aborted");
  assert.doesNotMatch(inFlight.error?.message ?? "", /abort reason|private/);

  const responseRead = await akbFetch("https://akb.test", undefined, async () => ({
    ok: true,
    status: 200,
    statusText: "OK",
    headers: new Headers({ "content-type": "application/json" }),
    text: async () => {
      throw new Error("response read details must stay private");
    },
  }));
  assert.equal(responseRead.error?.code, "response_read_error");
  assert.equal(responseRead.error?.status, 200);
  assert.doesNotMatch(responseRead.error?.message ?? "", /response read details|private/);

  const responseAbortController = new AbortController();
  const responseAbort = await akbFetch(
    "https://akb.test",
    { signal: responseAbortController.signal },
    async () => ({
      ok: true,
      status: 200,
      statusText: "OK",
      headers: new Headers({ "content-type": "application/json" }),
      text: async () => {
        throw new DOMException("response abort reason must stay private", "AbortError");
      },
    }),
  );
  assert.equal(responseAbort.error?.code, "request_aborted");
  assert.equal(responseAbort.error?.status, 200);
  assert.doesNotMatch(responseAbort.error?.message ?? "", /response abort reason|private/);

  const malformedJson = await akbFetch(
    "https://akb.test",
    undefined,
    async () => new Response("{not-json", {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  );
  assert.equal(malformedJson.error?.code, "invalid_json");
  assert.equal(malformedJson.error?.status, 200);

  const text = await akbFetch(
    "https://akb.test",
    undefined,
    async () => new Response('{"text":"not json"}', {
      status: 200,
      headers: { "content-type": "text/plain" },
    }),
  );
  assert.equal(text.data, '{"text":"not json"}');
  assert.equal(text.error, null);

  const empty = await akbFetch("https://akb.test", undefined, async () => new Response(null, { status: 204 }));
  assert.equal(empty.data, null);
  assert.equal(empty.error, null);
});

test("client token supplier errors keep their native rejection boundary", async () => {
  const client = createClient({
    baseUrl: "https://akb.test/api/v1",
    token: () => {
      throw new Error("token supplier failure");
    },
    fetch: async () => new Response(null, { status: 204 }),
  });

  await assert.rejects(() => client.request("/health"), /token supplier failure/);
});

test("createClient sends bearer auth and JSON body through the boundary", async () => {
  const fixtureValue = ["fixture", "value"].join("-");
  let seenUrl = "";
  let seenHeaders = {};

  const client = createClient({
    baseUrl: "https://akb.test/api/v1/",
    token: () => fixtureValue,
    fetch: async (input, init) => {
      seenUrl = String(input);
      seenHeaders = Object.fromEntries(new Headers(init?.headers));
      return new Response(
        JSON.stringify({ kind: "table_sql", vaults: ["reef"], result: "INSERT 0 1" }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    },
  });

  const result = await client.request("/tables/reef/sql", {
    method: "POST",
    body: JSON.stringify({ sql: "INSERT INTO incidents (id) VALUES ('i1')" }),
  });

  assert.equal(seenUrl, "https://akb.test/api/v1/tables/reef/sql");
  assert.equal(seenHeaders.authorization, `Bearer ${fixtureValue}`);
  assert.equal(seenHeaders["content-type"], "application/json");
  assert.equal(result.error, null);
  assert.equal(result.data.kind, "table_sql");
});

test("createClient supports vault scoping, actingAs claims, and namespace stubs", async () => {
  let seenUrl = "";
  let seenHeaders = {};

  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      seenUrl = String(input);
      seenHeaders = Object.fromEntries(new Headers(init?.headers));
      return new Response(JSON.stringify({ kind: "table_sql", result: "SELECT 1" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  const scoped = client
    .vault("reef")
    .actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1", role: "member" } });

  const result = await scoped.docs.request("/reef/doc/readme.md");

  assert.equal(seenUrl, "https://akb.test/api/v1/documents/reef/doc/readme.md");
  assert.equal(seenHeaders.authorization, "Bearer service-key");
  assert.deepEqual(JSON.parse(seenHeaders["x-akb-claims"]), {
    sub: "end-user-1",
    app_metadata: { org_id: "org-1", role: "member" },
  });
  assert.equal(scoped.from("incidents").vault, "reef");
  assert.equal(result.error, null);
});

test("search facade scopes search, drill-down, grep, and forwards actingAs claims", async () => {
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      seen.push({
        url: String(input),
        headers: Object.fromEntries(new Headers(init?.headers)),
      });
      const url = new URL(String(input));
      if (url.pathname.endsWith("/drill-down")) {
        return new Response(
          JSON.stringify({ kind: "drill_down", uri: url.searchParams.get("uri"), sections: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.pathname.endsWith("/grep")) {
        return new Response(
          JSON.stringify({ kind: "grep", pattern: url.searchParams.get("q"), regex: true, files: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({ kind: "search", query: url.searchParams.get("q"), total: 0, returned: 0, total_matches: 0, results: [] }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    },
  }).vault("reef").actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1", role: "member" } });

  const searchResult = await client.search("typed search", {
    rerank: false,
    tags: ["sdk", "search"],
    limit: 5,
    sourceUris: ["akb://reef/doc/readme.md"],
  });
  const drillResult = await client.search.drillDown("akb://reef/doc/readme.md", { section: "Intro" });
  const grepResult = await client.search.grep("needle", { regex: true, filesWithMatches: true, includeTextFiles: true, docTypes: ["report"], tags: ["ops", "한글"], archiveScope: "all" });

  const searchUrl = new URL(seen[0].url);
  assert.equal(searchUrl.pathname, "/api/v1/search");
  assert.equal(searchUrl.searchParams.get("q"), "typed search");
  assert.deepEqual(searchUrl.searchParams.getAll("vault"), ["reef"]);
  assert.equal(searchUrl.searchParams.get("rerank"), "false");
  assert.deepEqual(searchUrl.searchParams.getAll("tags"), ["sdk", "search"]);
  assert.equal(searchUrl.searchParams.get("limit"), "5");
  assert.deepEqual(searchUrl.searchParams.getAll("source_uris"), ["akb://reef/doc/readme.md"]);
  assert.deepEqual(JSON.parse(seen[0].headers["x-akb-claims"]), {
    sub: "end-user-1",
    app_metadata: { org_id: "org-1", role: "member" },
  });
  assert.equal(searchResult.throwOnError().data.kind, "search");

  const drillUrl = new URL(seen[1].url);
  assert.equal(drillUrl.pathname, "/api/v1/drill-down");
  assert.equal(drillUrl.searchParams.get("uri"), "akb://reef/doc/readme.md");
  assert.equal(drillUrl.searchParams.get("section"), "Intro");
  assert.equal(drillResult.throwOnError().data.kind, "drill_down");

  const grepUrl = new URL(seen[2].url);
  assert.equal(grepUrl.pathname, "/api/v1/grep");
  assert.equal(grepUrl.searchParams.get("include_text_files"), "true");
  assert.equal(grepUrl.searchParams.get("archive_scope"), "all");
  assert.deepEqual(grepUrl.searchParams.getAll("doc_types"), ["report"]);
  assert.deepEqual(grepUrl.searchParams.getAll("tags"), ["ops", "한글"]);
  assert.deepEqual(grepUrl.searchParams.getAll("vault"), ["reef"]);
  assert.equal(grepUrl.searchParams.get("q"), "needle");
  assert.equal(grepUrl.searchParams.get("regex"), "true");
  assert.equal(grepUrl.searchParams.get("files_with_matches"), "true");
  assert.equal(grepResult.throwOnError().data.kind, "grep");
});

test("docs forwards caller retry keys with the unchanged body and original-read token", async () => {
  const requests = [];
  const docs = createClient("https://akb.test/api/v1/", {
    fetch: async (_url, init) => {
      requests.push(JSON.parse(init.body));
      return new Response(JSON.stringify({ kind: "document_write", current_commit: "b".repeat(40) }), {
        status: 200, headers: { "content-type": "application/json" },
      });
    },
  }).vault("example").docs;
  const input = { collection: "notes", title: "Draft", content: "body", idempotencyKey: "11111111-2222-4333-8444-555555555555" };
  await docs.put(input);
  await docs.put(input);
  assert.equal(requests[0].idempotency_key, input.idempotencyKey);
  assert.deepEqual(requests[1], requests[0]);
  const update = { content: "replacement", expectedCommit: "a".repeat(40), idempotencyKey: "11111111-2222-4333-8444-555555555556" };
  await docs.update("notes/draft.md", update);
  assert.deepEqual(requests[2], {
    content: update.content, expected_commit: update.expectedCommit, idempotency_key: update.idempotencyKey,
  });
  assert.equal(requests.length, 3);
});

test("docs facade scopes document operations and maps typed payloads", async () => {
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      const url = new URL(String(input));
      const method = init?.method ?? "GET";
      seen.push({
        url: String(input),
        method,
        headers: Object.fromEntries(new Headers(init?.headers)),
        body: init?.body ? JSON.parse(String(init.body)) : null,
      });

      if (method === "POST" || method === "PATCH") {
        return new Response(
          JSON.stringify({
            kind: "document_write",
            uri: "akb://reef/doc/guides/readme.md",
            vault: "reef",
            path: "guides/readme.md",
            commit_hash: "abc1234",
            chunks_indexed: 1,
            entities_found: 0,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (method === "DELETE") {
        return new Response(JSON.stringify({ kind: "document", deleted: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (url.pathname.endsWith("/browse/reef")) {
        return new Response(
          JSON.stringify({ kind: "document", vault: "reef", path: "guides", items: [] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({
          kind: "document",
          uri: "akb://reef/doc/guides/read me.md",
          vault: "reef",
          path: "guides/read me.md",
          title: "Readme",
          type: "note",
          status: "active",
          tags: [],
          content: "# Readme",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    },
  }).vault("reef").actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1", role: "member" } });

  const getResult = await client.docs.get("guides/read me.md", { version: "abc1234" });
  const browseResult = await client.docs.browse({
    collection: "guides",
    depth: 0,
    includeHashes: true,
    includeArchived: true,
    archiveScope: "all",
    contentType: "documents",
    pageSize: 100,
    cursor: "opaque+/position=",
  });
  const putResult = await client.docs.put({
    collection: "guides",
    title: "Readme",
    content: "# Readme",
    type: "note",
    status: "active",
    tags: ["sdk"],
    dependsOn: ["AKB-090"],
    relatedTo: ["AKB-095"],
    slug: "readme",
  });
  const updateResult = await client.docs.update("guides/readme.md", {
    content: "# Updated",
    expectedCommit: "abc1234",
    expectedContentHash: "hash1234",
    tags: ["sdk", "docs"],
  });
  const deleteResult = await client.docs.delete("guides/readme.md");

  const getUrl = new URL(seen[0].url);
  assert.equal(seen[0].method, "GET");
  assert.equal(getUrl.pathname, "/api/v1/documents/reef/guides/read%20me.md");
  assert.equal(getUrl.searchParams.get("version"), "abc1234");
  assert.deepEqual(JSON.parse(seen[0].headers["x-akb-claims"]), {
    sub: "end-user-1",
    app_metadata: { org_id: "org-1", role: "member" },
  });
  assert.equal(getResult.throwOnError().data.kind, "document");

  const browseUrl = new URL(seen[1].url);
  assert.equal(browseUrl.pathname, "/api/v1/browse/reef");
  assert.equal(browseUrl.searchParams.get("collection"), "guides");
  assert.equal(browseUrl.searchParams.get("depth"), "0");
  assert.equal(browseUrl.searchParams.get("include_hashes"), "true");
  assert.equal(browseUrl.searchParams.get("include_archived"), "true");
  assert.equal(browseUrl.searchParams.get("archive_scope"), "all");
  assert.equal(browseUrl.searchParams.get("content_type"), "documents");
  assert.equal(browseUrl.searchParams.get("page_size"), "100");
  assert.equal(browseUrl.searchParams.get("cursor"), "opaque+/position=");
  assert.equal(browseResult.throwOnError().data.kind, "document");

  assert.equal(seen[2].method, "POST");
  assert.equal(new URL(seen[2].url).pathname, "/api/v1/documents");
  assert.deepEqual(seen[2].body, {
    vault: "reef",
    collection: "guides",
    title: "Readme",
    content: "# Readme",
    type: "note",
    status: "active",
    tags: ["sdk"],
    depends_on: ["AKB-090"],
    related_to: ["AKB-095"],
    slug: "readme",
  });
  assert.equal(putResult.throwOnError().data.kind, "document_write");

  assert.equal(seen[3].method, "PATCH");
  assert.equal(new URL(seen[3].url).pathname, "/api/v1/documents/reef/guides/readme.md");
  assert.deepEqual(seen[3].body, {
    content: "# Updated",
    tags: ["sdk", "docs"],
    expected_commit: "abc1234",
    expected_content_hash: "hash1234",
  });
  assert.equal(updateResult.throwOnError().data.kind, "document_write");

  assert.equal(seen[4].method, "DELETE");
  assert.equal(new URL(seen[4].url).pathname, "/api/v1/documents/reef/guides/readme.md");
  assert.equal(deleteResult.throwOnError().data.deleted, true);
});

test("history and activity facades preserve paths, optional queries, claims, results, and raw requests", async () => {
  const seen = [];
  const claims = { sub: "end-user-1", app_metadata: { org_id: "org-1", role: "member" } };
  const fetchImpl = async (input, init) => {
    const url = new URL(String(input));
    seen.push({
      url: String(input),
      method: init?.method ?? "GET",
      headers: Object.fromEntries(new Headers(init?.headers)),
    });
    if (url.searchParams.get("author") === "error") {
      return new Response(JSON.stringify({ message: "activity failed", code: "activity_failed" }), {
        status: 503,
        statusText: "Unavailable",
        headers: { "content-type": "application/json" },
      });
    }
    if (url.pathname.includes("/history/")) {
      return new Response(JSON.stringify({
        kind: "document_history",
        uri: "akb://vault one/doc/guides/read me.md",
        history: [{ hash: "abc1234", message: "Update", author: "u1", date: "2026-07-22T00:00:00Z" }],
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    if (url.pathname.includes("/diff/")) {
      return new Response(JSON.stringify({
        kind: "document_diff",
        file: "guides/read me.md",
        commit: url.searchParams.get("commit"),
        type: "modified",
        diff: "@@ changed @@",
        error: null,
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    if (url.pathname.endsWith("/recent")) {
      return new Response(JSON.stringify({
        kind: "recent_changes",
        changes: [{
          doc_id: "d-12345678",
          vault: "vault one",
          path: "guides/read me.md",
          title: "Read me",
          type: "note",
          commit: null,
          changed_at: null,
        }],
      }), { status: 200, headers: { "content-type": "application/json" } });
    }
    return new Response(JSON.stringify({
      kind: "activity",
      vault: "vault one",
      total: 1,
      activity: [{
        hash: "abc1234",
        subject: "Update",
        author: "u1",
        date: "2026-07-22T00:00:00Z",
        action: "updated",
        summary: "guides/read me.md",
        agent: "api",
        files: [{ path: "guides/read me.md", change: "modified" }],
      }],
    }), { status: 200, headers: { "content-type": "application/json" } });
  };
  const scoped = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: fetchImpl,
  }).vault("vault one").actingAs(claims);

  const history = await scoped.docs.history("guides/read me.md", { limit: 0 });
  const diff = await scoped.docs.diff("guides/read me.md", { vault: "override/vault", commit: "abc?123#" });
  const activity = await scoped.activity.list({ collection: null, author: undefined, since: "2026-07-01T00:00:00Z", limit: 5 });
  const recent = await scoped.activity.recent({ limit: 7 });
  const raw = await scoped.activity.request("vault%20one?limit=1");
  const failed = await scoped.activity.list({ author: "error" });

  assert.equal(seen[0].url, "https://akb.test/api/v1/history/vault%20one/guides/read%20me.md?limit=0");
  assert.equal(seen[1].url, "https://akb.test/api/v1/diff/override%2Fvault/guides/read%20me.md?commit=abc%3F123%23");
  assert.equal(seen[2].url, "https://akb.test/api/v1/activity/vault%20one?since=2026-07-01T00%3A00%3A00Z&limit=5");
  assert.equal(new URL(seen[2].url).searchParams.has("collection"), false);
  assert.equal(new URL(seen[2].url).searchParams.has("author"), false);
  assert.equal(seen[3].url, "https://akb.test/api/v1/recent?vault=vault+one&limit=7");
  assert.equal(seen[4].url, "https://akb.test/api/v1/activity/vault%20one?limit=1");
  assert.ok(seen.every((call) => call.method === "GET"));
  assert.ok(seen.every((call) => call.headers.authorization === "Bearer service-key"));
  assert.deepEqual(JSON.parse(seen[0].headers["x-akb-claims"]), claims);
  assert.equal(history.throwOnError().data.kind, "document_history");
  assert.equal(diff.throwOnError().data.error, null);
  assert.equal(activity.throwOnError().data.activity[0].files[0].change, "modified");
  assert.equal(recent.throwOnError().data.changes[0].commit, null);
  assert.equal(raw.throwOnError().data.kind, "activity");
  assert.equal(failed.error?.code, "activity_failed");
  assert.throws(() => failed.throwOnError(), AkbError);
});

test("history and activity vault precedence fails before fetch while recent keeps cross-vault semantics", async () => {
  const seen = [];
  const fetchImpl = async (input) => {
    seen.push(String(input));
    return new Response(JSON.stringify({ kind: "recent_changes", changes: [] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const root = createClient("https://akb.test/api/v1", { fetch: fetchImpl });
  assert.throws(() => root.docs.history("readme.md"), /Select a vault/);
  assert.throws(() => root.docs.diff("readme.md", { commit: "abc1234" }), /Select a vault/);
  assert.throws(() => root.activity.list(), /Select a vault/);
  assert.equal(seen.length, 0);

  const crossVault = await root.activity.recent({ vault: undefined, limit: undefined });
  const explicit = await root.activity.recent({ vault: "explicit", limit: 2 });
  const configured = await createClient({
    baseUrl: "https://akb.test/api/v1",
    defaultVault: "configured",
    fetch: fetchImpl,
  }).activity.recent();

  assert.equal(seen[0], "https://akb.test/api/v1/recent");
  assert.equal(seen[1], "https://akb.test/api/v1/recent?vault=explicit&limit=2");
  assert.equal(seen[2], "https://akb.test/api/v1/recent?vault=configured");
  assert.equal(crossVault.throwOnError().data.kind, "recent_changes");
  assert.equal(explicit.throwOnError().data.kind, "recent_changes");
  assert.equal(configured.throwOnError().data.kind, "recent_changes");
});

test("docs facade creates and deletes collections with exact REST semantics", async () => {
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      const url = new URL(String(input));
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      seen.push({
        url: String(input),
        method,
        headers: Object.fromEntries(new Headers(init?.headers)),
        body,
      });

      if (method === "POST") {
        return new Response(JSON.stringify({
          kind: "collection_create",
          ok: true,
          created: body.path !== "already/there",
          collection: {
            path: body.path,
            name: body.path.split("/").at(-1),
            summary: Object.hasOwn(body, "summary") ? body.summary : "stored summary",
            doc_count: body.path === "already/there" ? 3 : 0,
          },
        }), { status: 200, headers: { "content-type": "application/json" } });
      }
      if (url.pathname.endsWith("/blocked")) {
        return new Response(JSON.stringify({
          message: "Collection is not empty",
          code: "conflict",
          detail: { message: "Collection is not empty", doc_count: 2, file_count: 0, sub_collection_count: 1, table_count: 0 },
          details: { doc_count: 2, file_count: 0, sub_collection_count: 1, table_count: 0 },
        }), { status: 409, statusText: "Conflict", headers: { "content-type": "application/json" } });
      }
      if (url.pathname.endsWith("/missing")) {
        return new Response(JSON.stringify({ message: "Collection not found", code: "not_found" }), {
          status: 404,
          statusText: "Not Found",
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({
        kind: "collection_delete",
        ok: true,
        collection: decodeURIComponent(url.pathname.split("/").slice(6).join("/")),
        deleted_docs: url.searchParams.get("recursive") === "true" ? 2 : 0,
        deleted_files: 0,
        deleted_sub_collections: 1,
        deleted_tables: 0,
      }), { status: 200, headers: { "content-type": "application/json" } });
    },
  }).vault("vault one").actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1", role: "writer" } });

  const omitted = await client.docs.createCollection({ path: "already/there" });
  const explicitNull = await client.docs.createCollection({ path: "새 공간/api", summary: null });
  const recursive = await client.docs.deleteCollection("새 공간/예약%?#", { recursive: true });
  const explicitFalse = await client.docs.deleteCollection("plain/path", { recursive: false });
  const defaultDelete = await client.docs.deleteCollection("plain/other");
  const blocked = await client.docs.deleteCollection("blocked");
  const missing = await client.docs.deleteCollection("missing");

  assert.equal(seen[0].url, "https://akb.test/api/v1/collections/vault%20one");
  assert.equal(seen[0].method, "POST");
  assert.deepEqual(seen[0].body, { path: "already/there" });
  assert.equal(Object.hasOwn(seen[0].body, "summary"), false);
  assert.deepEqual(seen[1].body, { path: "새 공간/api", summary: null });
  assert.equal(seen[2].url, "https://akb.test/api/v1/collections/vault%20one/%EC%83%88%20%EA%B3%B5%EA%B0%84/%EC%98%88%EC%95%BD%25%3F%23?recursive=true");
  assert.equal(seen[2].method, "DELETE");
  assert.equal(seen[3].url, "https://akb.test/api/v1/collections/vault%20one/plain/path");
  assert.equal(seen[4].url, "https://akb.test/api/v1/collections/vault%20one/plain/other");
  assert.ok(seen.every((call) => call.headers.authorization === "Bearer service-key"));
  assert.ok(seen.every((call) => call.headers["x-akb-claims"]));
  assert.equal(seen[0].headers["content-type"], "application/json");

  assert.deepEqual(
    [omitted.throwOnError().data.kind, omitted.data.created, omitted.data.collection.doc_count],
    ["collection_create", false, 3],
  );
  assert.deepEqual(
    [explicitNull.throwOnError().data.kind, explicitNull.data.collection.summary],
    ["collection_create", null],
  );
  assert.deepEqual(
    [recursive.throwOnError().data.kind, recursive.data.deleted_docs, recursive.data.deleted_files],
    ["collection_delete", 2, 0],
  );
  assert.deepEqual(blocked.error?.details, { doc_count: 2, file_count: 0, sub_collection_count: 1, table_count: 0 });
  assert.equal(blocked.error?.payload.detail?.file_count, 0);
  assert.equal(missing.error?.status, 404);
  assert.throws(() => blocked.throwOnError(), AkbError);
  assert.throws(() => missing.throwOnError(), AkbError);
});

test("docs facade refuses collection delete paths with URL dot segments", () => {
  let fetchCalls = 0;
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async () => {
      fetchCalls += 1;
      return new Response(null, { status: 204 });
    },
  }).vault("reef");

  for (const path of [".", "..", "draft/../published", "draft/./published"]) {
    assert.throws(
      () => client.docs.deleteCollection(path, { recursive: true }),
      /must not contain URL dot segments/,
    );
  }
  assert.equal(fetchCalls, 0);
});

test("storage facade performs presigned upload, download, list, and delete flows", async () => {
  const fileId = "11111111-1111-4111-8111-111111111111";
  const fileUri = `akb://reef/coll/media/file/${fileId}`;
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      const url = new URL(String(input));
      const method = init?.method ?? "GET";
      seen.push({
        url: String(input),
        method,
        headers: Object.fromEntries(new Headers(init?.headers)),
      });

      if (url.origin === "https://storage.example.com" && url.pathname === "/upload") {
        return new Response(null, { status: 200 });
      }
      if (url.origin === "https://storage.example.com" && url.pathname === "/download") {
        return new Response("hello", { status: 200 });
      }
      if (url.pathname.endsWith("/files/reef/upload")) {
        return new Response(
          JSON.stringify({
            kind: "file",
            uri: fileUri,
            vault: "reef",
            collection: "media",
            upload_url: "https://storage.example.com/upload",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.pathname.endsWith(`/${fileId}/confirm`)) {
        return new Response(
          JSON.stringify({ kind: "file", uri: fileUri, vault: "reef", name: "logo.txt", size_bytes: 5 }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.pathname === "/api/v1/files/reef" && method === "GET") {
        return new Response(
          JSON.stringify({
            kind: "file",
            vault: "reef",
            items: [{ kind: "file", uri: fileUri, collection: "media", name: "logo.txt" }],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.pathname.endsWith(`/${fileId}/download`)) {
        return new Response(
          JSON.stringify({
            kind: "file",
            uri: fileUri,
            name: "logo.txt",
            download_url: "https://storage.example.com/download",
            size_bytes: 5,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.pathname.endsWith(`/${fileId}`) && method === "DELETE") {
        return new Response(JSON.stringify({ kind: "file", uri: fileUri, deleted: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      throw new Error(`Unexpected request: ${method} ${url.href}`);
    },
  }).vault("reef");

  const uploadResult = await client.storage.upload("media/logo.txt", new Blob(["hello"], { type: "text/plain" }), {
    description: "Logo",
    contentHash: "hash1234",
    hashAlgorithm: "sha256",
  });
  const downloadUrlResult = await client.storage.download("media/logo.txt");
  const downloadBytesResult = await client.storage.download("media/logo.txt", { bytes: true });
  const listResult = await client.storage.list({ collection: "media", limit: 10 });
  const deleteResult = await client.storage.delete("media/logo.txt");

  const presignCall = seen.find((call) => new URL(call.url).pathname.endsWith("/files/reef/upload"));
  const presignUrl = new URL(presignCall.url);
  assert.equal(presignCall.method, "POST");
  assert.equal(presignUrl.searchParams.get("filename"), "logo.txt");
  assert.equal(presignUrl.searchParams.get("collection"), "media");
  assert.equal(presignUrl.searchParams.get("description"), "Logo");
  assert.equal(presignUrl.searchParams.get("mime_type"), "text/plain");

  const uploadCall = seen.find((call) => call.url === "https://storage.example.com/upload");
  assert.equal(uploadCall.method, "PUT");
  assert.equal(uploadCall.headers["content-type"], "text/plain");
  assert.equal(uploadCall.headers.authorization, undefined);

  const confirmUrl = new URL(seen.find((call) => new URL(call.url).pathname.endsWith(`/${fileId}/confirm`)).url);
  assert.equal(confirmUrl.searchParams.get("content_hash"), "hash1234");
  assert.equal(confirmUrl.searchParams.get("hash_algorithm"), "sha256");
  assert.equal(uploadResult.throwOnError().data.kind, "file");

  const listCalls = seen.filter((call) => new URL(call.url).pathname === "/api/v1/files/reef");
  assert.ok(listCalls.length >= 3);
  assert.equal(new URL(listCalls[0].url).searchParams.get("collection"), "media");
  assert.equal(new URL(listCalls[0].url).searchParams.get("limit"), "200");

  assert.equal(downloadUrlResult.throwOnError().data.download_url, "https://storage.example.com/download");
  assert.equal(downloadBytesResult.throwOnError().data.bytes.byteLength, 5);
  assert.equal(new URL(listCalls.at(-1).url).searchParams.get("limit"), "200");
  assert.equal(listResult.throwOnError().data.total, 1);
  assert.equal(deleteResult.throwOnError().data.deleted, true);
});

test("storage direct transport and response-read failures return result errors with caller signals", async () => {
  const fileId = "55555555-5555-4555-8555-555555555555";
  const signal = new AbortController().signal;
  const calls = [];
  const uploadClient = createClient("https://akb.test/api/v1", {
    fetch: async (input, init = {}) => {
      const url = String(input);
      calls.push({ url, signal: init.signal });
      if (url === "https://storage.example/upload") {
        throw new Error("direct upload details must stay private");
      }
      return responseJson({
        kind: "file",
        uri: `akb://eng/file/${fileId}`,
        upload_url: "https://storage.example/upload",
      });
    },
  });

  const upload = await uploadClient.vault("eng").storage.upload("hello.txt", "hello", { signal });
  assert.equal(upload.data, null);
  assert.equal(upload.error?.code, "transport_error");
  assert.equal(upload.error?.status, null);
  assert.doesNotMatch(upload.error?.message ?? "", /direct upload details|private/);
  assert.equal(calls[0].signal, signal);
  assert.equal(calls[1].signal, signal);

  let directDownloadMode = "transport";
  const downloadClient = createClient("https://akb.test/api/v1", {
    fetch: async (input, init = {}) => {
      const url = String(input);
      calls.push({ url, signal: init.signal });
      if (url === "https://storage.example/download") {
        if (directDownloadMode === "transport") {
          throw new Error("direct download details must stay private");
        }
        return {
          ok: true,
          status: 200,
          statusText: "OK",
          headers: new Headers(),
          arrayBuffer: async () => {
            throw new Error("direct read details must stay private");
          },
        };
      }
      return responseJson({
        kind: "file",
        uri: `akb://eng/file/${fileId}`,
        download_url: "https://storage.example/download",
      });
    },
  });

  const downloadTransport = await downloadClient.vault("eng").storage.download(fileId, { bytes: true, signal });
  assert.equal(downloadTransport.data, null);
  assert.equal(downloadTransport.error?.code, "transport_error");
  assert.equal(downloadTransport.error?.status, null);
  assert.doesNotMatch(downloadTransport.error?.message ?? "", /direct download details|private/);

  directDownloadMode = "read";
  const download = await downloadClient.vault("eng").storage.download(fileId, { bytes: true, signal });
  assert.equal(download.data, null);
  assert.equal(download.error?.code, "response_read_error");
  assert.equal(download.error?.status, 200);
  assert.doesNotMatch(download.error?.message ?? "", /direct read details|private/);
  const directDownloadCalls = calls.filter((call) => call.url === "https://storage.example/download");
  assert.ok(directDownloadCalls.every((call) => call.signal === signal));
});

test("storage facade resolves paths with a file collection segment through list lookup", async () => {
  const fileId = "22222222-2222-4222-8222-222222222222";
  const fileUri = `akb://reef/coll/media/file/file/${fileId}`;
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      const url = new URL(String(input));
      seen.push({ url: String(input), method: init?.method ?? "GET" });
      if (url.pathname === "/api/v1/files/reef") {
        return new Response(
          JSON.stringify({
            kind: "file",
            vault: "reef",
            items: [{ kind: "file", uri: fileUri, collection: "media/file", name: "logo.txt" }],
            total: 1,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.pathname.endsWith(`/${fileId}/download`)) {
        return new Response(
          JSON.stringify({ kind: "file", uri: fileUri, download_url: "https://storage.example.com/download" }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      throw new Error(`Unexpected request: ${url.href}`);
    },
  }).vault("reef");

  const result = await client.storage.download("media/file/logo.txt");

  const listUrl = new URL(seen[0].url);
  assert.equal(listUrl.pathname, "/api/v1/files/reef");
  assert.equal(listUrl.searchParams.get("collection"), "media/file");
  assert.equal(new URL(seen[1].url).pathname, `/api/v1/files/reef/${fileId}/download`);
  assert.equal(result.throwOnError().data.download_url, "https://storage.example.com/download");
});

test("storage facade rejects ambiguous path lookups instead of picking the first file", async () => {
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      const url = new URL(String(input));
      seen.push({ url: String(input), method: init?.method ?? "GET" });
      if (url.pathname === "/api/v1/files/reef") {
        return new Response(
          JSON.stringify({
            kind: "file",
            vault: "reef",
            items: [
              { kind: "file", uri: "akb://reef/coll/media/file/33333333-3333-4333-8333-333333333333", collection: "media", name: "logo.txt" },
              { kind: "file", uri: "akb://reef/coll/media/file/44444444-4444-4444-8444-444444444444", collection: "media", name: "logo.txt" },
            ],
            total: 2,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      throw new Error(`Unexpected request: ${url.href}`);
    },
  }).vault("reef");

  const result = await client.storage.delete("media/logo.txt");

  assert.equal(result.data, null);
  assert.equal(result.error?.code, "ambiguous_file_ref");
  assert.equal(seen.length, 1);
  assert.equal(new URL(seen[0].url).searchParams.get("collection"), "media");
});

test("actingAs rejects claims that cannot satisfy the BFF parser", () => {
  const client = createClient("https://akb.test/api/v1", { apiKey: fixtureApiKey });

  assert.throws(
    () => client.actingAs({ sub: "end-user-1", app_metadata: {} }),
    /app_metadata\.org_id/,
  );
  assert.throws(
    () => client.actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1" } }),
    /app_metadata\.role/,
  );
});

test("vault sql tag parameterizes interpolations and forwards actingAs claims", async () => {
  const severity = "high' OR TRUE --";
  const minScore = 3;
  let seenUrl = "";
  let seenHeaders = {};
  let seenBody = {};

  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      seenUrl = String(input);
      seenHeaders = Object.fromEntries(new Headers(init?.headers));
      seenBody = JSON.parse(String(init?.body));
      return new Response(
        JSON.stringify({ kind: "table_query", columns: ["title"], items: [{ title: "Ship" }], total: 1 }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    },
  }).vault("eng").actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1", role: "member" } });

  const result = await client.sql`SELECT title FROM incidents WHERE severity = ${severity} AND score >= ${minScore}`;

  assert.equal(seenUrl, "https://akb.test/api/v1/tables/eng/sql");
  assert.equal(seenHeaders.authorization, "Bearer service-key");
  assert.equal(seenHeaders["content-type"], "application/json");
  assert.deepEqual(JSON.parse(seenHeaders["x-akb-claims"]), {
    sub: "end-user-1",
    app_metadata: { org_id: "org-1", role: "member" },
  });
  assert.deepEqual(seenBody, {
    sql: "SELECT title FROM incidents WHERE severity = $1 AND score >= $2",
    params: [severity, minScore],
  });
  assert.equal(seenBody.sql.includes(severity), false);
  assert.equal(result.throwOnError().data.items[0].title, "Ship");
});

test("vault sql tag requires a selected vault and tagged template", () => {
  const client = createClient("https://akb.test/api/v1", { apiKey: fixtureApiKey });

  assert.throws(() => client.sql`SELECT 1`, /Select a vault/);
  assert.throws(
    () => client.vault("eng").sql("SELECT 1"),
    /tagged template/,
  );
});

test("vault sql tag preserves permission-denied errors from cross-vault SQL", async () => {
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async () => new Response(
      JSON.stringify({
        message: "permission denied for schema external",
        code: "permission_denied",
        details: { pg_sqlstate: "42501" },
      }),
      { status: 403, statusText: "Forbidden", headers: { "content-type": "application/json" } },
    ),
  }).vault("eng");

  const result = await client.sql`SELECT * FROM external__tasks`;

  assert.equal(result.data, null);
  assert.equal(result.error instanceof AkbError, true);
  assert.equal(result.error?.code, "permission_denied");
  assert.deepEqual(result.error?.details, { pg_sqlstate: "42501" });
});

test("createTypedFetch substitutes OpenAPI path params and keeps auth boundary", async () => {
  let seenUrl = "";
  let seenInit = {};
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      seenUrl = String(input);
      seenInit = init ?? {};
      return new Response(
        JSON.stringify({ kind: "vault_table_schema", vault: "eng", tables: [], total: 0 }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    },
  }).actingAs({ sub: "end-user-1", app_metadata: { org_id: "org-1", role: "member" } });

  const typedFetch = createTypedFetch(client);
  const result = await typedFetch("get", "/api/v1/tables/{vault}/schema", {
    path: { vault: "eng" },
    query: { fresh: true },
  });
  const headers = Object.fromEntries(new Headers(seenInit.headers));

  assert.equal(seenUrl, "https://akb.test/api/v1/tables/eng/schema?fresh=true");
  assert.equal(seenInit.method, "GET");
  assert.equal(headers.authorization, "Bearer service-key");
  assert.deepEqual(JSON.parse(headers["x-akb-claims"]), {
    sub: "end-user-1",
    app_metadata: { org_id: "org-1", role: "member" },
  });
  assert.equal(result.throwOnError().data.kind, "vault_table_schema");
});

test("createTypedFetch forwards typed table admin bodies and migration header", async () => {
  const calls = [];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method,
        headers: Object.fromEntries(new Headers(init?.headers)),
        body: JSON.parse(String(init?.body)),
      });
      const kind = String(input).endsWith("/migrations") ? "table_migration" : "table";
      return new Response(JSON.stringify({ kind }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  const typedFetch = createTypedFetch(client);
  await typedFetch("post", "/api/v1/tables/{vault}", {
    path: { vault: "eng" },
    json: { name: "incidents", columns: [{ name: "state", type: "text" }] },
  });
  await typedFetch("patch", "/api/v1/tables/{vault}/{table_name}", {
    path: { vault: "eng", table_name: "incidents" },
    json: { alter_columns: [{ name: "state", set_default: "todo" }] },
  });
  await typedFetch("post", "/api/v1/tables/{vault}/migrations", {
    path: { vault: "eng" },
    headers: { "Idempotency-Key": "11111111-1111-4111-8111-111111111111" },
    json: [{ op: "add_index", table: "incidents", columns: ["state"] }],
  });

  assert.deepEqual(
    calls.map(({ url, method }) => ({ url, method })),
    [
      { url: "https://akb.test/api/v1/tables/eng", method: "POST" },
      { url: "https://akb.test/api/v1/tables/eng/incidents", method: "PATCH" },
      { url: "https://akb.test/api/v1/tables/eng/migrations", method: "POST" },
    ],
  );
  assert.deepEqual(calls[0].body.columns, [{ name: "state", type: "text" }]);
  assert.deepEqual(calls[1].body.alter_columns, [{ name: "state", set_default: "todo" }]);
  assert.equal(calls[2].headers["idempotency-key"], "11111111-1111-4111-8111-111111111111");
  assert.deepEqual(calls[2].body, [{ op: "add_index", table: "incidents", columns: ["state"] }]);
});

test("createTypedFetch validates required headers in generic HeadersInit containers", async () => {
  let calls = 0;
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async () => {
      calls += 1;
      return new Response(JSON.stringify({ kind: "table_migration" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });
  const typedFetch = createTypedFetch(client);
  const json = [{ op: "drop_index", table: "incidents", name: "old_idx" }];

  await typedFetch("post", "/api/v1/tables/{vault}/migrations", {
    path: { vault: "eng" },
    headers: new Headers({ "Idempotency-Key": "11111111-1111-4111-8111-111111111111" }),
    json,
  });
  await typedFetch("post", "/api/v1/tables/{vault}/migrations", {
    path: { vault: "eng" },
    headers: [["Idempotency-Key", "22222222-2222-4222-8222-222222222222"]],
    json,
  });
  await assert.rejects(
    typedFetch("post", "/api/v1/tables/{vault}/migrations", {
      path: { vault: "eng" },
      headers: new Headers(),
      json,
    }),
    /Missing required header: Idempotency-Key/,
  );
  await assert.rejects(
    typedFetch("post", "/api/v1/tables/{vault}/migrations", {
      path: { vault: "eng" },
      headers: [],
      json,
    }),
    /Missing required header: Idempotency-Key/,
  );
  assert.equal(calls, 2);
});

test("from query builder is lazy thenable and fires once", async () => {
  let calls = 0;
  let seenUrl = "";
  let seenInit = {};
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls += 1;
      seenUrl = String(input);
      seenInit = init ?? {};
      return new Response(
        JSON.stringify({ kind: "table_query", columns: ["title"], items: [{ title: "Ship" }], total: 1 }),
        { status: 200, headers: { "content-type": "application/json", "content-range": "0-0/1" } },
      );
    },
  });

  const builder = client
    .vault("eng")
    .from("tasks")
    .select("title,status")
    .eq("status", "todo")
    .order("title", { ascending: false })
    .range(0, 9)
    .count();

  assert.equal(calls, 0);
  const first = await builder;
  const second = await builder;

  assert.equal(calls, 1);
  assert.equal(first, second);
  assert.equal(
    seenUrl,
    "https://akb.test/api/v1/tables/eng/tasks/rows?select=title%2Cstatus&status=eq.todo&order=title.desc",
  );
  assert.equal(seenInit.method, "GET");
  assert.equal(new Headers(seenInit.headers).get("prefer"), "count=exact");
  assert.equal(new Headers(seenInit.headers).get("range"), "0-9");
  assert.equal(first.throwOnError().data.items[0].title, "Ship");
});

test("from query builder serializes read operators to the URL contract", async () => {
  let seenUrl = "";
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input) => {
      seenUrl = String(input);
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client
    .vault("eng")
    .from("incidents")
    .select("id,metadata->>tier")
    .eq("title", "ship")
    .neq("severity", "low")
    .gt("score", 1)
    .gte("score", 2)
    .lt("score", 10)
    .lte("score", 11)
    .like("title", "*ship*")
    .ilike("metadata->>tier", "gold*")
    .is("archived", null)
    .in("severity", ["high", "low"])
    .cs("metadata", ["a", "b"])
    .not("status", "eq", "closed")
    .and("owner_id.eq.u1,score.gte.3")
    .filter("metadata#>>{audit,actor}::text", "eq", "kim");

  assert.deepEqual([...new URL(seenUrl).searchParams.entries()], [
    ["select", "id,metadata->>tier"],
    ["title", "eq.ship"],
    ["severity", "neq.low"],
    ["score", "gt.1"],
    ["score", "gte.2"],
    ["score", "lt.10"],
    ["score", "lte.11"],
    ["title", "like.*ship*"],
    ["metadata->>tier", "ilike.gold*"],
    ["archived", "is.null"],
    ["severity", "in.(high,low)"],
    ["metadata", "cs.{a,b}"],
    ["status", "not.eq.closed"],
    ["and", "(owner_id.eq.u1,score.gte.3)"],
    ["metadata#>>{audit,actor}::text", "eq.kim"],
  ]);
});

test("from query builder falls back to AST on URL budget and nested groups", async () => {
  const calls = [];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    maxUrlBytes: 8,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.vault("eng").from("tasks").select("*").eq("status", "todo");
  assert.equal(calls[0].input, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.equal(calls[0].init.method, "POST");
  assert.deepEqual(JSON.parse(calls[0].init.body), {
    select: "*",
    filter: { col: "status", op: "eq", val: "todo" },
  });

  const nestedClient = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });
  await nestedClient
    .vault("eng")
    .from("tasks")
    .or((group) => group.eq("status", "todo").and((inner) => inner.eq("owner_id", "u1")));

  assert.equal(calls[1].input, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.deepEqual(JSON.parse(calls[1].init.body), {
    filter: {
      or: [
        { col: "status", op: "eq", val: "todo" },
        { and: [{ col: "owner_id", op: "eq", val: "u1" }] },
      ],
    },
  });
});

test("from query builder maps jsonb and boolean string groups to AST fallback", async () => {
  let seenInit = {};
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    maxUrlBytes: 4,
    fetch: async (_input, init) => {
      seenInit = init ?? {};
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client
    .vault("eng")
    .from("incidents")
    .select("id")
    .eq("metadata->>tier", "gold")
    .or("title.eq.ship,and(severity.eq.high,score.gte.3)")
    .order("metadata->>rank::int", { ascending: false })
    .limit(5)
    .count();

  assert.deepEqual(JSON.parse(seenInit.body), {
    select: "id",
    filter: {
      and: [
        { jsonb: { col: "metadata", path: ["tier"] }, op: "eq", val: "gold" },
        {
          or: [
            { col: "title", op: "eq", val: "ship" },
            {
              and: [
                { col: "severity", op: "eq", val: "high" },
                { col: "score", op: "gte", val: "3" },
              ],
            },
          ],
        },
      ],
    },
    order: [{ jsonb: { col: "metadata", path: ["rank"], cast: "int" }, dir: "desc" }],
    limit: 5,
    count: "exact",
  });
  assert.equal(new Headers(seenInit.headers).get("prefer"), "count=exact");
});

test("from query builder uses AST when URL arrays cannot round-trip losslessly", async () => {
  const calls = [];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.vault("eng").from("tasks").in("title", ["ACME, Inc."]);

  assert.equal(calls[0].input, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.deepEqual(JSON.parse(calls[0].init.body), {
    filter: { col: "title", op: "in", val: ["ACME, Inc."] },
  });

  await client.vault("eng").from("tasks").cs("metadata", [{ tier: "gold" }]);

  assert.equal(calls[1].input, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.deepEqual(JSON.parse(calls[1].init.body), {
    filter: { col: "metadata", op: "cs", val: [{ tier: "gold" }] },
  });
});

test("from query builder uses AST when boolean scalar values cannot round-trip in URL groups", async () => {
  const calls = [];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.vault("eng").from("tasks").or((group) => group.eq("title", "ACME, Inc."));

  assert.equal(calls[0].input, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.deepEqual(JSON.parse(calls[0].init.body), {
    filter: { or: [{ col: "title", op: "eq", val: "ACME, Inc." }] },
  });
});

test("from query builder applies maxUrlBytes to the full rows URL", async () => {
  const calls = [];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    maxUrlBytes: 15,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return new Response(JSON.stringify({ kind: "table_query", columns: [], items: [], total: 0 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.vault("eng").from("tasks").select("id");

  assert.equal(calls[0].input, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.deepEqual(JSON.parse(calls[0].init.body), { select: "id" });
});

test("from write builder maps insert/update/upsert/delete to rows verbs", async () => {
  const calls = [];
  const responses = [
    new Response(null, { status: 204, headers: { "content-range": "*/1" } }),
    new Response(JSON.stringify({ kind: "table_query", columns: ["id", "title"], items: [{ id: "1", title: "Ship" }], total: 1 }), {
      status: 201,
      headers: { "content-type": "application/json", "content-range": "0-0/1" },
    }),
    new Response(JSON.stringify({ kind: "table_query", columns: ["id", "status"], items: [{ id: "1", status: "done" }], total: 1 }), {
      status: 200,
      headers: { "content-type": "application/json", "content-range": "0-0/1" },
    }),
    new Response(JSON.stringify({ kind: "table_query", columns: ["id"], items: [{ id: "1" }], total: 1 }), {
      status: 201,
      headers: { "content-type": "application/json", "content-range": "0-0/1" },
    }),
    new Response(null, { status: 204, headers: { "content-range": "*/3" } }),
  ];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return responses.shift();
    },
  });

  const insertedMinimal = await client.vault("eng").from("tasks").insert({ title: "Draft" });
  const inserted = await client.vault("eng").from("tasks").insert({ title: "Ship" }).select("id,title").single();
  const updated = await client.vault("eng").from("tasks").update({ status: "done" }).eq("id", "1").select("id,status");
  await client
    .vault("eng")
    .from("tasks")
    .upsert({ external_id: "TASK-1", title: "Ship" }, { onConflict: "external_id", ignoreDuplicates: true })
    .select("*");
  await client.vault("eng").from("tasks").delete().all();

  assert.equal(insertedMinimal.data, null);
  assert.deepEqual(inserted.throwOnError().data, { id: "1", title: "Ship" });
  assert.equal(updated.throwOnError().data.items[0].status, "done");

  assert.equal(calls[0].input, "https://akb.test/api/v1/tables/eng/tasks/rows");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(new Headers(calls[0].init.headers).get("prefer"), "return=minimal");
  assert.deepEqual(JSON.parse(calls[0].init.body), { title: "Draft" });

  assert.equal(calls[1].input, "https://akb.test/api/v1/tables/eng/tasks/rows?select=id%2Ctitle");
  assert.equal(new Headers(calls[1].init.headers).get("prefer"), "return=representation");

  assert.equal(calls[2].input, "https://akb.test/api/v1/tables/eng/tasks/rows?select=id%2Cstatus&id=eq.1");
  assert.equal(calls[2].init.method, "PATCH");
  assert.equal(new Headers(calls[2].init.headers).get("prefer"), "return=representation");
  assert.deepEqual(JSON.parse(calls[2].init.body), { status: "done" });

  assert.equal(calls[3].input, "https://akb.test/api/v1/tables/eng/tasks/rows?select=*&on_conflict=external_id");
  assert.equal(calls[3].init.method, "POST");
  assert.equal(new Headers(calls[3].init.headers).get("prefer"), "resolution=ignore-duplicates, return=representation");

  assert.equal(calls[4].input, "https://akb.test/api/v1/tables/eng/tasks/rows?all=true");
  assert.equal(calls[4].init.method, "DELETE");
  assert.equal(new Headers(calls[4].init.headers).get("prefer"), "return=minimal");
  assert.equal(calls[4].init.body, undefined);
});

test("from write builder covers bulk insert, filtered delete, and default upsert conflict", async () => {
  const calls = [];
  const responses = [
    new Response(null, { status: 204 }),
    new Response(null, { status: 204 }),
    new Response(JSON.stringify({ kind: "table_query", columns: ["id"], items: [{ id: "1" }], total: 1 }), {
      status: 201,
      headers: { "content-type": "application/json", "content-range": "0-0/1" },
    }),
  ];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      calls.push({ input: String(input), init });
      return responses.shift();
    },
  });

  await client.vault("eng").from("tasks").insert([{ title: "One" }, { title: "Two", status: "todo" }]);
  await client.vault("eng").from("tasks").delete().eq("status", "done");
  await client.vault("eng").from("tasks").upsert({ id: "1", title: "Ship" }).select("id");

  assert.equal(calls[0].input, "https://akb.test/api/v1/tables/eng/tasks/rows");
  assert.equal(calls[0].init.method, "POST");
  assert.equal(new Headers(calls[0].init.headers).get("prefer"), "return=minimal");
  assert.deepEqual(JSON.parse(calls[0].init.body), [{ title: "One" }, { title: "Two", status: "todo" }]);

  assert.equal(calls[1].input, "https://akb.test/api/v1/tables/eng/tasks/rows?status=eq.done");
  assert.equal(calls[1].init.method, "DELETE");
  assert.equal(new Headers(calls[1].init.headers).get("prefer"), "return=minimal");
  assert.equal(calls[1].init.body, undefined);

  assert.equal(calls[2].input, "https://akb.test/api/v1/tables/eng/tasks/rows?select=id&on_conflict=id");
  assert.equal(calls[2].init.method, "POST");
  assert.equal(new Headers(calls[2].init.headers).get("prefer"), "return=representation");
  assert.deepEqual(JSON.parse(calls[2].init.body), { id: "1", title: "Ship" });
});

test("from write builder falls back to write AST for unsafe mutation filters", async () => {
  let seenUrl = "";
  let seenInit = {};
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      seenUrl = String(input);
      seenInit = init ?? {};
      return new Response(JSON.stringify({ kind: "table_query", columns: ["id"], items: [{ id: "1" }], total: 1 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.vault("eng").from("tasks").update({ status: "done" }).or((group) => group.eq("title", "ACME, Inc.")).select("id");

  assert.equal(seenUrl, "https://akb.test/api/v1/tables/eng/tasks/query");
  assert.equal(seenInit.method, "POST");
  assert.equal(new Headers(seenInit.headers).get("prefer"), "return=representation");
  assert.deepEqual(JSON.parse(seenInit.body), {
    update: { status: "done" },
    filter: { or: [{ col: "title", op: "eq", val: "ACME, Inc." }] },
    returning: "id",
  });
});

test("from write builder rejects unsupported read modifiers before destructive mutations", async () => {
  let called = false;
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async () => {
      called = true;
      return new Response(null, { status: 204 });
    },
  });

  const result = await client.vault("eng").from("tasks").delete().eq("status", "done").limit(1);

  assert.equal(called, false);
  assert.equal(result.data, null);
  assert.equal(result.error instanceof AkbError, true);
  assert.equal(result.error?.code, "unsupported_write_modifier");
  assert.deepEqual(result.error?.details, { modifiers: ["limit"] });
});

test("from query builder single and maybeSingle unwrap table rows", async () => {
  const responses = [
    new Response(JSON.stringify({ kind: "table_query", columns: ["id"], items: [], total: 0 }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
    new Response(JSON.stringify({ kind: "table_query", columns: ["id"], items: [{ id: "1" }], total: 2 }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  ];
  const client = createClient("https://akb.test/api/v1", {
    apiKey: fixtureApiKey,
    fetch: async () => responses.shift(),
  });

  const maybe = await client.vault("eng").from("tasks").select("id").maybeSingle();
  const tooMany = await client.vault("eng").from("tasks").select("id").single();

  assert.equal(maybe.error, null);
  assert.equal(maybe.data, null);
  assert.equal(tooMany.data, null);
  assert.equal(tooMany.error?.code, "invalid_single_result");
  assert.equal(tooMany.error instanceof AkbError, true);
  assert.throws(() => tooMany.throwOnError(), /single\(\) expected exactly one row/);
});

test("lite subpath exposes the client boundary without a separate runtime", () => {
  assert.equal(createLiteClient, createClient);
});

test("createClient rejects cross-origin absolute URLs before adding credentials", async () => {
  const fixtureValue = ["fixture", "value"].join("-");
  let called = false;
  const client = createClient({
    baseUrl: "https://akb.test/api/v1",
    token: () => fixtureValue,
    fetch: async () => {
      called = true;
      return new Response("{}", { status: 200 });
    },
  });

  await assert.rejects(
    () => client.request("https://storage.example.com/presigned"),
    /different origin/,
  );
  assert.equal(called, false);
});

test("graph facade maps typed methods to graph URLs and preserves auth envelopes", async () => {
  const calls = [];
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    defaultVault: "default vault",
    fetch: async (input, init) => {
      const url = new URL(String(input));
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        headers: Object.fromEntries(new Headers(init?.headers)),
      });
      if (url.pathname.endsWith("/graph/overview")) {
        return new Response(JSON.stringify({
          kind: "graph_overview",
          nodes: [{ uri: "akb://default vault/doc/top", name: "Top", resource_type: "doc", degree: 4 }],
          edges: [],
          nodes_total: 9,
          edges_total: 4,
          returned: 1,
          truncated: true,
          orphans_returned: 2,
          orphans_truncated: false,
        }), { status: 200, headers: { "content-type": "application/json" } });
      }
      if (url.pathname.endsWith("/graph/health")) {
        return new Response(JSON.stringify({
          kind: "graph_health",
          hubs: [{ uri: "akb://scope/doc/hub", name: "Hub", resource_type: "doc", degree: 7 }],
          orphans: { count: 3, sample: [{ uri: "akb://scope/doc/orphan", name: "Orphan", resource_type: "doc" }] },
        }), { status: 200, headers: { "content-type": "application/json" } });
      }
      return new Response(JSON.stringify({
        kind: "graph_neighbors",
        nodes: [{ uri: url.searchParams.get("uri"), name: "Center", resource_type: "doc", depth: 0 }],
        edges: [{ source: "a", target: "b", relation: "links_to", kind: "explicit" }],
      }), { status: 200, headers: { "content-type": "application/json" } });
    },
  }).actingAs({ sub: "end-user-2", app_metadata: { org_id: "org-2", role: "reader" } });

  const neighbors = await client.graph.neighbors("akb://default vault/doc/a b", { hops: 3, limit: 17 });
  const overview = await client.graph.overview({ topK: 37 });
  const health = await client.vault("scope/vault").graph.health({ hubThreshold: 7, limit: 11 });

  assert.equal(calls[0].url, "https://akb.test/api/v1/graph?uri=akb%3A%2F%2Fdefault+vault%2Fdoc%2Fa+b&hops=3&limit=17");
  assert.equal(calls[1].url, "https://akb.test/api/v1/graph/overview?vault=default+vault&top_k=37");
  assert.equal(calls[2].url, "https://akb.test/api/v1/graph/health?vault=scope%2Fvault&hub_threshold=7&limit=11");
  assert.deepEqual(calls.map((call) => call.method), ["GET", "GET", "GET"]);
  for (const call of calls) {
    assert.equal(call.headers.authorization, "Bearer service-key");
    assert.deepEqual(JSON.parse(call.headers["x-akb-claims"]), {
      sub: "end-user-2",
      app_metadata: { org_id: "org-2", role: "reader" },
    });
  }
  assert.equal(neighbors.throwOnError().data.kind, "graph_neighbors");
  assert.equal(neighbors.throwOnError().data.edges[0].relation, "links_to");
  assert.equal(overview.throwOnError().data.kind, "graph_overview");
  assert.equal(overview.throwOnError().data.nodes_total, 9);
  assert.equal(health.throwOnError().data.kind, "graph_health");
  assert.equal(health.throwOnError().data.orphans.count, 3);
});

test("graph neighbors sends edge_type only when the caller sets it, and serves titles and truncated", async () => {
  const urls = [];
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (input) => {
      urls.push(new URL(String(input)));
      return new Response(JSON.stringify({
        kind: "graph_neighbors",
        nodes: [
          { uri: "akb://eng/doc/a", name: "Alpha design", title: "Alpha design", doc_type: "spec", tags: ["graph"], path: "a", resource_type: "doc", depth: 0, updated_at: "2026-10-20T13:08:25Z" },
          { uri: "akb://eng/doc/b", name: "b", doc_type: "note", tags: [], path: "b", resource_type: "doc", depth: 1 },
        ],
        edges: [{ source: "akb://eng/doc/a", target: "akb://eng/doc/b", relation: "related_to", kind: "explicit", edge_type: "strong" }],
        truncated: true,
      }), { status: 200, headers: { "content-type": "application/json" } });
    },
  });

  const all = await client.graph.neighbors("akb://eng/doc/a", { hops: 2 });
  const strong = await client.graph.neighbors("akb://eng/doc/a", { hops: 2, limit: 50, edgeType: "strong" });
  const weak = await client.graph.neighbors("akb://eng/doc/a", { edgeType: "weak" });

  assert.equal(urls[0].searchParams.has("edge_type"), false);
  assert.equal(urls[1].search, "?uri=akb%3A%2F%2Feng%2Fdoc%2Fa&hops=2&limit=50&edge_type=strong");
  assert.equal(urls[2].searchParams.get("edge_type"), "weak");
  const data = strong.throwOnError().data;
  assert.equal(data.truncated, true);
  assert.equal(data.nodes[0].title, "Alpha design");
  assert.deepEqual(data.nodes[0].tags, ["graph"]);
  assert.equal(data.nodes[1].title, undefined);
  // The time passes through as the server wrote it, and a node without one has none.
  assert.equal(data.nodes[0].updated_at, "2026-10-20T13:08:25Z");
  assert.equal(data.nodes[1].updated_at, undefined);
  assert.equal(all.throwOnError().data.nodes[1].path, "b");
  assert.equal(weak.throwOnError().data.kind, "graph_neighbors");
});

test("graph neighbors sends direction only when the caller sets it, and composes with edgeType", async () => {
  const urls = [];
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (input) => {
      urls.push(new URL(String(input)));
      return new Response(JSON.stringify({ kind: "graph_neighbors", nodes: [], edges: [], truncated: false }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  await client.graph.neighbors("akb://eng/doc/a", { hops: 2 });
  await client.graph.neighbors("akb://eng/doc/a", { direction: "both" });
  await client.graph.neighbors("akb://eng/doc/a", { direction: "outward" });
  await client.graph.neighbors("akb://eng/doc/a", { hops: 3, limit: 40, edgeType: "strong", direction: "outward" });

  assert.equal(urls[0].searchParams.has("direction"), false);
  assert.equal(urls[1].searchParams.get("direction"), "both");
  assert.equal(urls[2].search, "?uri=akb%3A%2F%2Feng%2Fdoc%2Fa&direction=outward");
  assert.equal(urls[3].search, "?uri=akb%3A%2F%2Feng%2Fdoc%2Fa&hops=3&limit=40&edge_type=strong&direction=outward");
});

test("graph facade omits defaults, preflights vault, preserves 4xx, and keeps raw request", async () => {
  const calls = [];
  const responses = [
    new Response(JSON.stringify({ kind: "graph_neighbors", nodes: [], edges: [] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
    new Response(JSON.stringify({ kind: "graph_overview", nodes: [], edges: [], nodes_total: 0, edges_total: 0, returned: 0, truncated: false, orphans_returned: 0, orphans_truncated: false }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
    new Response(JSON.stringify({ detail: [{ loc: ["query", "limit"], msg: "Input should be less than or equal to 200" }], code: "validation_error" }), {
      status: 422,
      statusText: "Unprocessable Entity",
      headers: { "content-type": "application/json" },
    }),
    new Response(JSON.stringify({ kind: "graph_overview", nodes: [], edges: [], nodes_total: 0, edges_total: 0, returned: 0, truncated: false, orphans_returned: 0, orphans_truncated: false }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }),
  ];
  const scoped = createClient("https://akb.test/api/v1", {
    fetch: async (input, init) => {
      calls.push({ url: String(input), method: init?.method ?? "GET" });
      return responses.shift();
    },
  }).vault("reef");

  await scoped.graph.neighbors("akb://reef/doc/one");
  await scoped.graph.overview();
  const invalid = await scoped.graph.health({ limit: 999 });
  const raw = await scoped.graph.request("?vault=reef");

  assert.equal(calls[0].url, "https://akb.test/api/v1/graph?uri=akb%3A%2F%2Freef%2Fdoc%2Fone");
  assert.equal(calls[1].url, "https://akb.test/api/v1/graph/overview?vault=reef");
  assert.equal(calls[2].url, "https://akb.test/api/v1/graph/health?vault=reef&limit=999");
  assert.equal(calls[3].url, "https://akb.test/api/v1/graph/?vault=reef");
  assert.equal(invalid.data, null);
  assert.equal(invalid.error?.status, 422);
  assert.equal(invalid.error?.code, "validation_error");
  assert.throws(() => invalid.throwOnError(), AkbError);
  assert.equal(raw.throwOnError().data.kind, "graph_overview");

  let noVaultCalls = 0;
  const root = createClient("https://akb.test/api/v1", {
    fetch: async () => {
      noVaultCalls += 1;
      return new Response("{}", { status: 200 });
    },
  });
  assert.throws(() => root.graph.overview(), /Select a vault.*graph overview/i);
  assert.throws(() => root.graph.health(), /Select a vault.*graph health/i);
  assert.equal(noVaultCalls, 0);
});

test("graph relation and provenance facade maps exact root requests and preserves envelopes", async () => {
  const calls = [];
  let omittedUnlinks = 0;
  const claims = { sub: "relation-user", app_metadata: { org_id: "org-graph", role: "writer" } };
  const client = createClient("https://akb.test/api/v1/", {
    apiKey: fixtureApiKey,
    fetch: async (input, init) => {
      const url = new URL(String(input));
      const method = init?.method ?? "GET";
      const body = init && Object.hasOwn(init, "body") ? init.body : undefined;
      calls.push({
        url: String(input), method, body,
        hasBody: init ? Object.hasOwn(init, "body") : false,
        headers: Object.fromEntries(new Headers(init?.headers)),
      });
      if (url.pathname.endsWith("/provenance")) {
        const uri = url.searchParams.get("uri");
        return responseJson({
          kind: "provenance", doc_id: uri.endsWith("alpha doc") ? "doc-alpha" : "doc-beta",
          title: uri.endsWith("alpha doc") ? "Alpha" : "Beta", path: "proof.md",
          vault: uri.includes("vault one") ? "vault one" : "vault-two", uri,
          created_by: null, created_at: null, updated_at: "2026-07-20T00:00:00Z",
          current_commit: null, relations: [],
        });
      }
      if (method === "POST") return responseJson({ kind: "relation_link", ...JSON.parse(init.body) });
      if (method === "DELETE") {
        const relation = url.searchParams.get("relation");
        if (relation === null) omittedUnlinks += 1;
        return responseJson({
          kind: "relation_unlink", source: url.searchParams.get("source"),
          target: url.searchParams.get("target"), relation,
          unlinked: relation === null ? (omittedUnlinks === 1 ? 1 : 0) : 1,
        });
      }
      return responseJson({
        kind: "relations", uri: url.searchParams.get("uri"),
        relations: [{ direction: "outgoing", relation: url.searchParams.get("type") ?? "related_to",
          uri: "akb://vault-two/table/target", resource_type: "table", name: null }],
      });
    },
  }).actingAs(claims);

  const relationsA = await client.graph.relations("akb://vault one/doc/alpha doc", { direction: "outgoing", type: "links_to" });
  const relationsB = await client.graph.relations("akb://vault-two/table/source");
  const linkA = await client.graph.link({ source: "akb://vault one/doc/alpha doc", target: "akb://vault-two/table/target", relation: "references", metadata: { confidence: 0.75, source: "fixture-a" } });
  const linkB = await client.graph.link({ source: "akb://vault-two/doc/beta", target: "akb://vault-two/file/file-2", relation: "attached_to" });
  const namedUnlink = await client.graph.unlink({ source: "akb://vault one/doc/alpha doc", target: "akb://vault-two/table/target", relation: "references" });
  const unlinkInput = { source: "akb://vault-two/doc/beta", target: "akb://vault-two/file/file-2" };
  const unlinkFirst = await client.graph.unlink(unlinkInput);
  const unlinkAgain = await client.graph.unlink(unlinkInput);
  const provenanceA = await client.graph.provenance("akb://vault one/doc/alpha doc");
  const provenanceB = await client.graph.provenance("akb://vault-two/doc/beta");

  assert.equal(calls[0].url, "https://akb.test/api/v1/relations?uri=akb%3A%2F%2Fvault+one%2Fdoc%2Falpha+doc&direction=outgoing&type=links_to");
  assert.equal(calls[1].url, "https://akb.test/api/v1/relations?uri=akb%3A%2F%2Fvault-two%2Ftable%2Fsource");
  assert.equal(calls[2].url, "https://akb.test/api/v1/relations");
  assert.deepEqual(JSON.parse(calls[2].body), { source: "akb://vault one/doc/alpha doc", target: "akb://vault-two/table/target", relation: "references", metadata: { confidence: 0.75, source: "fixture-a" } });
  assert.deepEqual(JSON.parse(calls[3].body), { source: "akb://vault-two/doc/beta", target: "akb://vault-two/file/file-2", relation: "attached_to" });
  assert.equal(calls[4].url, "https://akb.test/api/v1/relations?source=akb%3A%2F%2Fvault+one%2Fdoc%2Falpha+doc&target=akb%3A%2F%2Fvault-two%2Ftable%2Ftarget&relation=references");
  assert.equal(calls[5].url, "https://akb.test/api/v1/relations?source=akb%3A%2F%2Fvault-two%2Fdoc%2Fbeta&target=akb%3A%2F%2Fvault-two%2Ffile%2Ffile-2");
  assert.equal(calls[6].url, calls[5].url);
  assert.equal(calls[7].url, "https://akb.test/api/v1/provenance?uri=akb%3A%2F%2Fvault+one%2Fdoc%2Falpha+doc");
  assert.equal(calls[8].url, "https://akb.test/api/v1/provenance?uri=akb%3A%2F%2Fvault-two%2Fdoc%2Fbeta");
  assert.deepEqual(calls.map((call) => call.method), ["GET", "GET", "POST", "POST", "DELETE", "DELETE", "DELETE", "GET", "GET"]);
  assert.ok(calls.slice(4, 7).every((call) => !call.hasBody && call.body === undefined));
  assert.ok(calls.every((call) => call.headers.authorization === "Bearer service-key"));
  assert.ok(calls.every((call) => call.headers["x-akb-claims"] === JSON.stringify(claims)));
  assert.equal(relationsA.throwOnError().data.kind, "relations");
  assert.equal(relationsA.data.relations[0].relation, "links_to");
  assert.equal(relationsB.data.relations[0].relation, "related_to");
  assert.equal(linkA.throwOnError().data.kind, "relation_link");
  assert.deepEqual(linkA.data.metadata, { confidence: 0.75, source: "fixture-a" });
  assert.equal(linkB.data.metadata, undefined);
  assert.equal(namedUnlink.throwOnError().data.kind, "relation_unlink");
  assert.equal(unlinkFirst.data.unlinked, 1);
  assert.equal(unlinkAgain.data.unlinked, 0);
  assert.equal(provenanceA.throwOnError().data.kind, "provenance");
  assert.equal(provenanceA.data.doc_id, "doc-alpha");
  assert.equal(provenanceB.data.doc_id, "doc-beta");
  assert.equal(Object.hasOwn(provenanceA.data, "provenance"), false);
});

test("graph relation and provenance facade preserves backend 4xx result behavior", async () => {
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (input, init) => (init?.method ?? "GET") === "POST"
      ? responseJson({ message: "writer role required", code: "permission_denied" }, 403, "Forbidden")
      : responseJson({ detail: "invalid document URI", code: "validation_error" }, 422, "Unprocessable Entity"),
  });
  const invalid = await client.graph.provenance("not-an-akb-uri");
  const denied = await client.graph.link({ source: "akb://reader/doc/a", target: "akb://reader/doc/b", relation: "related_to" });
  assert.equal(invalid.data, null);
  assert.equal(invalid.error.status, 422);
  assert.equal(invalid.error.code, "validation_error");
  assert.throws(() => invalid.throwOnError(), AkbError);
  assert.equal(denied.data, null);
  assert.equal(denied.error.status, 403);
  assert.equal(denied.error.code, "permission_denied");
  assert.throws(() => denied.throwOnError(), AkbError);
});

test("graph link facade sends edge_type only when the caller sets it", async () => {
  const bodies = [];
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (_input, init) => {
      bodies.push(JSON.parse(init.body));
      return responseJson({ kind: "relation_link", linked: true, edge_type: bodies.at(-1).edge_type ?? "strong" });
    },
  });
  const input = { source: "akb://eng/doc/a", target: "akb://eng/doc/b", relation: "related_to" };

  const omitted = await client.graph.link(input);
  const weak = await client.graph.link({ ...input, edge_type: "weak" });
  const strong = await client.graph.link({ ...input, edge_type: "strong" });

  assert.deepEqual(bodies[0], input);
  assert.deepEqual(bodies[1], { ...input, edge_type: "weak" });
  assert.deepEqual(bodies[2], { ...input, edge_type: "strong" });
  assert.equal(omitted.throwOnError().data.edge_type, "strong");
  assert.equal(weak.throwOnError().data.edge_type, "weak");
  assert.equal(strong.throwOnError().data.edge_type, "strong");
});

test("graph, relations and link responses from a server that predates edge_type, labels and truncated reach the caller as they are", async () => {
  // None of these fields exists in what an older server sends, and the SDK adds
  // nothing. The types therefore must not promise them (see the
  // `older*` values in graph-consumer-types.ts and relations-provenance-consumer-types.ts).
  const older = {
    neighbors: {
      kind: "graph_neighbors",
      nodes: [{ uri: "akb://eng/doc/a", name: "a", resource_type: "doc", depth: 0 }],
      edges: [{ source: "akb://eng/doc/a", target: "akb://eng/doc/b", relation: "related_to", kind: "explicit" }],
    },
    relations: {
      kind: "relations",
      uri: "akb://eng/doc/a",
      relations: [{ direction: "outgoing", relation: "related_to", uri: "akb://eng/doc/b", resource_type: "doc", kind: "explicit", name: "b" }],
    },
    link: { kind: "relation_link", linked: true, source: "akb://eng/doc/a", target: "akb://eng/doc/b", relation: "related_to" },
  };
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (input, init) => {
      const { pathname } = new URL(String(input));
      if (!pathname.endsWith("/relations")) return responseJson(older.neighbors);
      return responseJson(init?.method === "POST" ? older.link : older.relations);
    },
  });

  const neighbors = (await client.graph.neighbors("akb://eng/doc/a")).throwOnError().data;
  const relations = (await client.graph.relations("akb://eng/doc/a")).throwOnError().data;
  const link = (await client.graph.link({
    source: "akb://eng/doc/a", target: "akb://eng/doc/b", relation: "related_to",
  })).throwOnError().data;

  assert.deepEqual(neighbors, older.neighbors);
  assert.deepEqual(relations, older.relations);
  assert.deepEqual(link, older.link);
  assert.equal(neighbors.edges[0].edge_type, undefined);
  assert.equal(neighbors.truncated, undefined);
  assert.equal(neighbors.nodes[0].title, undefined);
  assert.equal(neighbors.nodes[0].updated_at, undefined);
  assert.equal(relations.relations[0].edge_type, undefined);
  assert.equal(relations.relations[0].path, undefined);
  assert.equal(link.edge_type, undefined);
});

test("storage upload sends contentHash to presign so the same bytes are not stored twice", async () => {
  const contentHash = "a".repeat(64);
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (input, init) => {
      const url = String(input);
      seen.push(url);
      if (url.includes("/upload")) {
        return responseJson({
          kind: "file",
          uri: "akb://eng/media/file/11111111-1111-4111-8111-111111111111",
          upload_url: "https://s3.test/put",
          deduplicated: true,
        });
      }
      if (url === "https://s3.test/put") return new Response(null, { status: 200 });
      return responseJson({ kind: "file", content_hash: contentHash });
    },
  });

  await client.vault("eng").storage.upload("media/logo.txt", "hello", { contentHash });

  const presign = new URL(seen.find((u) => u.includes("/upload")));
  assert.equal(presign.searchParams.get("content_hash"), contentHash);
  assert.equal(presign.searchParams.get("filename"), "logo.txt");
});

test("storage upload without contentHash sends no content_hash param", async () => {
  const seen = [];
  const client = createClient("https://akb.test/api/v1/", {
    fetch: async (input) => {
      const url = String(input);
      seen.push(url);
      if (url.includes("/upload")) {
        return responseJson({
          kind: "file",
          uri: "akb://eng/media/file/11111111-1111-4111-8111-111111111111",
          upload_url: "https://s3.test/put",
        });
      }
      if (url === "https://s3.test/put") return new Response(null, { status: 200 });
      return responseJson({ kind: "file" });
    },
  });

  await client.vault("eng").storage.upload("media/logo.txt", "hello");

  const presign = new URL(seen.find((u) => u.includes("/upload")));
  assert.equal(presign.searchParams.has("content_hash"), false);
});

function responseJson(body, status = 200, statusText = "OK") {
  return new Response(JSON.stringify(body), { status, statusText, headers: { "content-type": "application/json" } });
}
