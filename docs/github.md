# A real source: GitHub REST

How `resultfence github` fences GitHub's paginated REST endpoints, how `Link` pagination is decided, and where the HTTP boundary sits. Back to the [README](../README.md).

`resultfence github` fences one documented GitHub REST endpoint (API version `2022-11-28`): `tags`, `branches`, `releases`, `issues` or `pulls` for a repository, or `search-repositories`. All of these paginate with RFC 8288 `Link` headers. Three small runs were recorded live and unauthenticated on 2026-12-05, and they ship in the package so they replay offline:

| Fixture | Request | Decision |
|---|---|---|
| `markupsafe-tags` | `GET /repos/pallets/markupsafe/tags`, `per_page=10` | ALLOW · `EXHAUSTED`, 39 tags over 4 pages |
| `pallets-jinja-search` | `GET /search/repositories?q=org:pallets jinja`, `per_page=1` | ALLOW · `EXHAUSTED`, 4 of 4 over 4 pages; BLOCK with `--require-total` |
| `microsoft-search-cap` | `GET /search/repositories?q=org:microsoft`, `per_page=1` | BLOCK · `SOURCE_INCOMPLETE` after one page |

The last one is the case a plain client gets wrong: GitHub reports 8,334 matches but serves at most 1,000 results per search. Following every link would stop at page 1,000, the last page GitHub advertises, and look complete. Genuine output:

```text
$ resultfence github --fixture microsoft-search-cap
ResultFence · GitHub REST · GET /search/repositories (q=org:microsoft)
Mode: offline fixture recorded 2026-12-05T09:51:30Z; per_page=1
Contract: github.search-repositories v2022-11-28 (Link-header pagination; total_count is an estimate; 1,000-result cap)
   decision     BLOCK
   collection   PARTIAL           1 observed · 1 distinct · 8,334 expected
   consistency  NOT_PROVIDED
   delivery     NOT_CHECKED       (no payload built)
   pages        1 read of 1 attempted · 1 fetch attempt
   reasons      SOURCE_INCOMPLETE
   explanation  The source caps this result set (source reports 8,334 results; at most 1,000 are reachable), so pagination cannot reach all of it.
   recovery     - Narrow the query (for example by date range) so the source can return all of it.
                - An operator can review evidence ev_4d6c3be10ecb1277.
   evidence     ev_4d6c3be10ecb1277 (in memory; pass --evidence PATH to persist)
   records      withheld: none reached the application
```

Live runs take the same flags as the demo, plus `--per-page`, `--param NAME=VALUE`, `--require-total` and `--max-pages`:

```bash
resultfence github tags --repo pallets/markupsafe --per-page 10                     # unauthenticated
resultfence github issues --repo OWNER/REPO --param state=all --token-env GITHUB_TOKEN
resultfence github tags --repo pallets/markupsafe --record tags.json                # then: --fixture tags.json
```

**How Link pagination is decided.** The run ends when a page has no `rel="next"`, which includes a page with no `Link` header at all; that is how GitHub marks a single page. Only the continuation values (`page`) are taken from a link. Every request is rebuilt from the approved origin and path, so the gate never requests a URL the server supplied. GitHub's links point at `/repositories/{id}/...`, so the path is not compared. The origin and every other query parameter must match the request, or the run blocks with `CONTINUATION_OUT_OF_SCOPE` before anything is sent. The page number must advance by exactly one. `rel="last"` must stay the same on every page and must equal the page where pagination ends; otherwise the run blocks with `METADATA_CONFLICT`.

**Search.** ResultFence treats search `total_count` as an estimate. A search run is therefore `EXHAUSTED` at best, never `COUNT_MATCHED`, and `--require-total` blocks it. A reported total above the documented 1,000-result cap, a run that reaches the cap, and `incomplete_results: true` all block with `SOURCE_INCOMPLETE`.

**The HTTP boundary belongs to the operator.** `HttpEndpoint(base_url, path, headers, token_env, max_response_bytes)` names one destination:
- It must be `https`. Plain `http` is accepted only for loopback hosts.
- It may not carry userinfo, and the path is fixed.
- `Authorization`, `Cookie` and `Host` cannot be set as static headers.
- The token is read at request time from the environment variable named by `token_env`. It is sent only to that origin and never appears in evidence, replay bundles, fixtures or `repr`.
- Redirects are refused, not followed, so a credential never travels to another host.
- A response is read up to `max_response_bytes` (default 4 MiB).
- Compressed bodies are refused (`unexpected_encoding`).

A page that still fails after its retries blocks the run with `PAGE_FETCH_FAILED`. Evidence records the failure's error class:

| Response | Error class | Retried |
|---|---|---|
| 3xx | `redirect_refused` | No |
| 401, 403 | `http_401`, `http_403` | No |
| 429, or 403 with `x-ratelimit-remaining: 0` or `retry-after` | `rate_limited` | No |
| 500, 502, 503, 504 | `http_500` … `http_504` | Yes, within the run's bounds |
| Any other non-200 status | `http_<status>` | No |
| Timeout, connection failure, short body | `timeout`, `connection`, `incomplete_body` | Yes, within the run's bounds |

**Fixtures.** `--record` keeps the request path and query, the status, four response headers (`link`, `content-type`, `content-length`, `content-encoding`) and the body. Request headers are never kept. Record only data you may keep; the packaged fixtures are public repository data, recorded unauthenticated. A replay serves each exchange by path and query. A request the fixture lacks fails closed as `fixture_miss`.
