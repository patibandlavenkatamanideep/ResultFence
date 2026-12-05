# Changelog

Nothing is released yet. Version numbers follow the package version in `pyproject.toml`.

## Unreleased

### Added

- **First external integration: GitHub REST.** `resultfence github` fences one documented endpoint (`tags`, `branches`, `releases`, `issues`, `pulls`, `search-repositories`; API version `2022-11-28`), live or from a recorded fixture. Search treats `total_count` as an estimate and blocks with `SOURCE_INCOMPLETE` when the source reports more than its 1,000-result cap, when a run reaches the cap, or on `incomplete_results: true`.
- **`LinkContract`** for RFC 8288 `Link` header pagination, with a strict `Link` parser.
  - Only continuation values are taken from a link. Requests are rebuilt from the approved origin and path, and a link to another origin, scheme, userinfo or query blocks with the new reason `CONTINUATION_OUT_OF_SCOPE`.
  - The page number must advance by exactly one. `rel="last"` must stay the same and must match the final page.
  - `total_is_exact=False` and `result_cap` cover sources whose totals are estimates or capped.
- **Operator-configured HTTP source** (`resultfence.http_source`), built on the standard library only.
  - Destinations are https only, except loopback.
  - Credentials come from an environment variable and are sent only to the configured origin. Static `Authorization`, `Cookie` and `Host` headers are refused.
  - Redirects are refused, reads are size-bounded, compressed bodies are refused, and short bodies are detected against `Content-Length`.
  - Statuses map to recorded error classes; only 500, 502, 503 and 504, timeouts, connection failures and short bodies are retried.
- **Recorded fixtures.** `--record` writes `resultfence.http-fixture.v1` files that keep no request headers. Three public fixtures, recorded unauthenticated on 2026-12-05, ship in the package: `markupsafe-tags` (ALLOW), `pallets-jinja-search` (ALLOW) and `microsoft-search-cap` (BLOCK, `SOURCE_INCOMPLETE`).
- **Tests.**
  - A `Link` family in the generative sweep. The sweep is now 1,410 cases in 47 classes: 0 false allows, 0 false blocks, 180 counted blind spots.
  - Tests that replay the recorded fixtures with planted faults.
  - HTTP source tests against a local server through the real `urllib` transport.
  - The clean-wheel check now replays the packaged fixtures offline.
- **Documentation.** The README covers the GitHub integration, the HTTP boundary, and the new blind spots: a first page that loses its `Link` header, an early end without `rel="last"`, a short middle page, and no snapshot on GitHub lists.

### Changed

- `FetchError` carries an optional `category`, recorded in evidence as the page's error class.
- The cap's `SOURCE_INCOMPLETE` explanation names the cap, and its numbers are comma-formatted.
- The demo's text renderer moved to `resultfence.report` and is shared with `resultfence github`. Demo output is unchanged.

## v0.1 gate (merged in #1, not released)

- Cursor and offset contracts, bounded collection, pure verification, a final-bytes delivery check, evidence with HMAC scope IDs, versioned replay bundles, the three-scenario invoice demo, the generative sweep and the clean-wheel check.
