"""RFC 8288 ``Link`` header parsing, for the subset list APIs use."""

from __future__ import annotations


class LinkHeaderError(ValueError):
    pass


def parse_link_header(value: str) -> dict[str, str]:
    """Return ``{rel: target}`` for every link-value with a ``rel`` parameter.

    Strict on structure: a malformed header, or one relation pointing at two
    different targets, raises ``LinkHeaderError`` rather than guessing.
    """
    rels: dict[str, str] = {}
    text = value
    n = len(text)
    i = 0
    seen_link = False

    def skip_ws(pos: int) -> int:
        while pos < n and text[pos] in " \t":
            pos += 1
        return pos

    while True:
        i = skip_ws(i)
        if i >= n:
            break
        if text[i] != "<":
            raise LinkHeaderError("expected '<' at the start of a link-value")
        end = text.find(">", i)
        if end < 0:
            raise LinkHeaderError("unterminated link target")
        target = text[i + 1 : end]
        i = end + 1
        seen_link = True
        rel: str | None = None
        while True:
            i = skip_ws(i)
            if i >= n or text[i] != ";":
                break
            i = skip_ws(i + 1)
            start = i
            while i < n and text[i] not in "=;,":
                i += 1
            name = text[start:i].strip().lower()
            param = ""
            if i < n and text[i] == "=":
                i = skip_ws(i + 1)
                if i < n and text[i] == '"':
                    close = text.find('"', i + 1)
                    if close < 0:
                        raise LinkHeaderError("unterminated quoted parameter")
                    param = text[i + 1 : close]
                    i = close + 1
                else:
                    start = i
                    while i < n and text[i] not in ";, \t<>\"":
                        i += 1
                    param = text[start:i]
                    if not param:
                        raise LinkHeaderError("empty parameter value")
                i = skip_ws(i)
                if i < n and text[i] not in ";,":
                    raise LinkHeaderError("unexpected text after a parameter")
            if not name:
                raise LinkHeaderError("empty parameter name")
            if name == "rel":
                rel = param
        i = skip_ws(i)
        if i < n:
            if text[i] != ",":
                raise LinkHeaderError("expected ',' between link-values")
            i += 1
        for relation in (rel or "").lower().split():
            if relation in rels and rels[relation] != target:
                raise LinkHeaderError(f"relation {relation!r} has two different targets")
            rels[relation] = target
    if not seen_link:
        raise LinkHeaderError("no link-values")
    return rels
