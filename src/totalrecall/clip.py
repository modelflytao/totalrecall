from __future__ import annotations


def clip(text: str, limit: int) -> str:
    """Shorten `text` to about `limit` chars, keeping head and tail, and SAY SO in place.

    An unlabelled cut looks to the analyzer like the user's session was really truncated;
    that produced the library's top "truncated prompt / truncated response" patterns.
    """
    if len(text) <= limit:
        return text
    tail = limit // 3
    head = limit - tail
    return f"{text[:head]}…[TotalRecall omitted {len(text) - limit} chars]…{text[-tail:]}"
