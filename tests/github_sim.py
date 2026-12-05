"""A transport that mimics GitHub REST pagination, for offline tests.

Matches what the live API was observed to do: list endpoints return a bare
JSON array; ``Link`` targets use ``/repositories/{id}/...`` rather than the
requested path; ``rel="next"`` and ``rel="last"`` appear on every page but the
last; later pages add ``rel="first"`` and ``rel="prev"``.
"""

from __future__ import annotations

import json
import math
from typing import Any, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit


def tag_items(n: int) -> list[dict[str, Any]]:
    return [{"name": f"v{i}.0", "commit": {"sha": f"{i:040x}"}} for i in range(n, 0, -1)]


def repo_items(n: int) -> list[dict[str, Any]]:
    return [{"id": 1000 + i, "full_name": f"org/repo-{i}"} for i in range(n)]


Mutator = Callable[[int, int, dict[str, str], bytes], tuple[int, dict[str, str], bytes]]


class GitHubSim:
    def __init__(
        self,
        items: list[dict[str, Any]],
        *,
        search: bool = False,
        total: int | None = None,
        incomplete: bool = False,
        link_base: str = "https://api.github.com/repositories/734244/tags",
        mutate: Mutator | None = None,
    ) -> None:
        self.items = items
        self.search = search
        self.total = total
        self.incomplete = incomplete
        self.link_base = "https://api.github.com/search/repositories" if search else link_base
        self.mutate = mutate
        self.requests: list[tuple[str, dict[str, str]]] = []

    def link(self, query: dict[str, str], page: int) -> str:
        params = {k: v for k, v in query.items() if k != "page"}
        params["page"] = str(page)
        return f"<{self.link_base}?{urlencode(params)}>"

    def __call__(self, url: str, headers: Any, timeout: float, max_bytes: int):
        self.requests.append((url, dict(headers)))
        query = dict(parse_qsl(urlsplit(url).query))
        per = int(query.get("per_page", 30))
        page = int(query.get("page", 1))
        reachable = self.items[:1000] if self.search else self.items
        last = max(1, math.ceil(len(reachable) / per))
        chunk = reachable[(page - 1) * per : page * per]
        rels = []
        if page < last:
            rels += [f'{self.link(query, page + 1)}; rel="next"', f'{self.link(query, last)}; rel="last"']
        if page > 1:
            rels += [f'{self.link(query, 1)}; rel="first"', f'{self.link(query, page - 1)}; rel="prev"']
        if self.search:
            total = self.total if self.total is not None else len(self.items)
            doc: Any = {"total_count": total, "incomplete_results": self.incomplete, "items": chunk}
        else:
            doc = chunk
        body = json.dumps(doc).encode("utf-8")
        hdrs = {"content-type": "application/json; charset=utf-8", "content-length": str(len(body))}
        if rels:
            hdrs["link"] = ", ".join(rels)
        status = 200
        if self.mutate:
            status, hdrs, body = self.mutate(page, status, hdrs, body)
        return status, hdrs, body
