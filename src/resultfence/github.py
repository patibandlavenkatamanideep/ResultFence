"""GitHub REST API: documented, read-only list and search endpoints.

Contracts follow GitHub's pagination documentation. Pages are linked by the
``Link`` header; the last page has no ``rel="next"``; page numbers advance by
one. Repository list endpoints return a bare JSON array with no total. The
search endpoint returns ``total_count`` (treated as an estimate) and
``incomplete_results``, and serves at most 1,000 results, so a larger result
set is reported as incomplete rather than exhausted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from .collector import Source
from .config import ConfigurationError
from .contracts import LinkContract
from .http_source import FIXTURE_SCHEMA, FixtureTransport, HttpEndpoint, HttpFetcher, Transport

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
API_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": API_VERSION}
SEARCH_RESULT_CAP = 1000
MAX_PER_PAGE = 100

_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


@dataclass(frozen=True)
class GitHubEndpoint:
    name: str
    path: str
    key_field: str
    key_type: str
    about: str
    search: bool = False


ENDPOINTS: dict[str, GitHubEndpoint] = {
    e.name: e
    for e in (
        GitHubEndpoint("tags", "/repos/{owner}/{repo}/tags", "name", "str", "repository tags"),
        GitHubEndpoint("branches", "/repos/{owner}/{repo}/branches", "name", "str", "repository branches"),
        GitHubEndpoint("releases", "/repos/{owner}/{repo}/releases", "id", "int", "repository releases"),
        GitHubEndpoint("issues", "/repos/{owner}/{repo}/issues", "id", "int", "issues and pull requests"),
        GitHubEndpoint("pulls", "/repos/{owner}/{repo}/pulls", "id", "int", "pull requests"),
        GitHubEndpoint("search-repositories", "/search/repositories", "id", "int", "repository search", search=True),
    )
}


def contract_for(endpoint: str, per_page: int = 30) -> LinkContract:
    ep = _endpoint(endpoint)
    if isinstance(per_page, bool) or not isinstance(per_page, int) or not 1 <= per_page <= MAX_PER_PAGE:
        raise ConfigurationError(f"per_page must be an integer from 1 to {MAX_PER_PAGE}")
    common: dict[str, Any] = dict(
        name=f"github.{ep.name}",
        version=API_VERSION,
        key_field=ep.key_field,
        key_type=ep.key_type,
        next_params=("page",),
        page_param="page",
        first_page=1,
        limit_param="per_page",
        page_size=per_page,
    )
    if ep.search:
        return LinkContract(
            items_field="items",
            total_field="total_count",
            total_is_exact=False,
            incomplete_field="incomplete_results",
            result_cap=SEARCH_RESULT_CAP,
            **common,
        )
    return LinkContract(items_field=None, **common)


@dataclass(frozen=True)
class GitHubTarget:
    """A configured, protected GitHub source: everything ResultFence needs."""

    endpoint: str
    source: Source
    contract: LinkContract
    scope: Mapping[str, Any]
    path: str


def github_target(
    endpoint: str,
    *,
    repo: str | None = None,
    query: str | None = None,
    per_page: int = 30,
    params: Mapping[str, Any] | None = None,
    token_env: str | None = None,
    transport: Transport | None = None,
    base_url: str = API_BASE,
) -> GitHubTarget:
    ep = _endpoint(endpoint)
    scope = dict(params or {})
    if ep.search:
        if repo is not None:
            raise ConfigurationError("search endpoints take --query, not --repo")
        if not isinstance(query, str) or not query.strip():
            raise ConfigurationError("search endpoints need a query")
        scope["q"] = query
        path = ep.path
    else:
        if query is not None:
            raise ConfigurationError("repository endpoints take --repo, not --query")
        owner, name = _split_repo(repo)
        path = ep.path.format(owner=owner, repo=name)
    contract = contract_for(endpoint, per_page)
    overlap = contract.continuation_params & set(scope)
    if overlap:
        raise ConfigurationError(f"scope may not set continuation parameters: {sorted(overlap)}")
    http_endpoint = HttpEndpoint(base_url=base_url, path=path, headers=API_HEADERS, token_env=token_env)
    fetcher = HttpFetcher(http_endpoint, transport=transport)
    source = Source(f"github:{ep.name}", fetcher, read_only=True, retryable=True)
    return GitHubTarget(ep.name, source, contract, scope, path)


def _endpoint(name: str) -> GitHubEndpoint:
    try:
        return ENDPOINTS[name]
    except KeyError:
        raise ConfigurationError(f"unknown GitHub endpoint {name!r}; known: {sorted(ENDPOINTS)}") from None


def _split_repo(repo: str | None) -> tuple[str, str]:
    if not isinstance(repo, str) or repo.count("/") != 1:
        raise ConfigurationError("repo must be OWNER/REPO")
    owner, name = repo.split("/")
    if not _OWNER.match(owner) or not _REPO.match(name) or name in (".", ".."):
        raise ConfigurationError("repo must be OWNER/REPO with valid GitHub names")
    return owner, name


# --- fixtures -----------------------------------------------------------------


def fixture_document(target: GitHubTarget, *, repo: str | None, query: str | None, per_page: int,
                     exchanges: list[dict[str, Any]], recorded_at: str, base_url: str = API_BASE) -> dict[str, Any]:
    return {
        "fixture_schema": FIXTURE_SCHEMA,
        "recorded_at": recorded_at,
        "note": "Public GitHub REST API responses recorded unauthenticated by `resultfence github --record`. "
        "Only path, query, status, a few response headers and bodies are kept.",
        "config": {
            "endpoint": target.endpoint,
            "repo": repo,
            "query": query,
            "per_page": per_page,
            "params": {k: v for k, v in target.scope.items() if k != "q"},
        },
        "base_url": base_url,
        "exchanges": exchanges,
    }


def packaged_fixtures() -> list[str]:
    folder = resources.files("resultfence").joinpath("fixtures/github")
    return sorted(p.name[:-5] for p in folder.iterdir() if p.name.endswith(".json"))


def load_fixture(name_or_path: str) -> dict[str, Any]:
    path = Path(name_or_path)
    if path.suffix == ".json" or path.exists():
        text = path.read_text(encoding="utf-8")
    else:
        resource = resources.files("resultfence").joinpath(f"fixtures/github/{name_or_path}.json")
        if not resource.is_file():
            raise ConfigurationError(f"no fixture {name_or_path!r}; packaged: {packaged_fixtures()}")
        text = resource.read_text(encoding="utf-8")
    doc = json.loads(text)
    if not isinstance(doc, dict) or doc.get("fixture_schema") != FIXTURE_SCHEMA:
        raise ConfigurationError("not a ResultFence HTTP fixture")
    _check_fixture(doc)
    return doc


def _check_fixture(doc: Mapping[str, Any]) -> None:
    cfg = doc.get("config")
    if not isinstance(cfg, dict) or not isinstance(cfg.get("endpoint"), str) or not isinstance(cfg.get("per_page"), int):
        raise ConfigurationError("fixture config needs an endpoint and per_page")
    if not isinstance(doc.get("base_url"), str):
        raise ConfigurationError("fixture needs a base_url")
    exchanges = doc.get("exchanges")
    if not isinstance(exchanges, list):
        raise ConfigurationError("fixture needs a list of exchanges")
    for ex in exchanges:
        ok = (
            isinstance(ex, dict)
            and isinstance(ex.get("path"), str)
            and isinstance(ex.get("query"), list)
            and all(isinstance(q, list) and len(q) == 2 and all(isinstance(v, str) for v in q) for q in ex["query"])
            and isinstance(ex.get("status"), int)
            and isinstance(ex.get("headers"), dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in ex["headers"].items())
            and isinstance(ex.get("body", ex.get("body_b64")), str)
        )
        if not ok:
            raise ConfigurationError("fixture exchange needs path, query pairs, status, headers and a body")


def fixture_target(doc: Mapping[str, Any]) -> tuple[GitHubTarget, FixtureTransport]:
    """Rebuild the recorded configuration, served offline from the fixture."""
    _check_fixture(doc)
    cfg = doc["config"]
    transport = FixtureTransport(doc["base_url"], doc["exchanges"])
    target = github_target(
        cfg["endpoint"],
        repo=cfg.get("repo"),
        query=cfg.get("query"),
        per_page=cfg["per_page"],
        params=cfg.get("params") or {},
        transport=transport,
        base_url=doc["base_url"],
    )
    return target, transport
