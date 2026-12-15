"""Bounded Wikidata contribution matching for Scout-opened tasks."""

from datetime import datetime
from urllib.parse import quote

import requests

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
USER_AGENT = "Scout/1.0 (https://scout.toolforge.org)"
TIMEOUT = 15
PAGE_LIMIT = 50
LEGACY_PAGE_LIMIT = 500
MAX_PAGES = 5
DISPLAY_LIMIT = 50


class ContinuationExpiredError(ValueError):
    """Raised when Wikidata no longer accepts a contribution continuation."""


def _encode_title(value):
    return quote(value.replace(" ", "_"), safe=":/")


def _page_url(title):
    return f"https://www.wikidata.org/wiki/{_encode_title(title)}"


def _as_datetime(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _format_timestamp(value):
    parsed = _as_datetime(value)
    if not parsed:
        return value or ""
    return parsed.strftime("%d %b %Y, %H:%M") + " UTC"


def fetch_contribution_page(
    username,
    visits=None,
    page_limit=PAGE_LIMIT,
    max_pages=MAX_PAGES,
    display_limit=DISPLAY_LIMIT,
    continuation=None,
):
    """Fetch one bounded, filtered page and return its Wikidata continuation."""
    params = {
        "action": "query",
        "list": "usercontribs",
        "ucuser": username,
        "uclimit": str(page_limit),
        "ucprop": "ids|title|timestamp|comment|size|sizediff",
        "format": "json",
        "formatversion": "2",
    }
    current_continuation = dict(continuation) if continuation else None
    if current_continuation:
        params.update(current_continuation)

    result = []
    seen_revisions = set()
    for _ in range(max_pages):
        response = requests.get(
            WIKIDATA_API_URL,
            params=dict(params),
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        data = response.json() or {}
        api_error = data.get("error")
        if api_error:
            code = api_error.get("code") if isinstance(api_error, dict) else None
            if current_continuation and code in {"badcontinue", "invalidparam"}:
                raise ContinuationExpiredError(
                    "Wikidata no longer accepts this continuation."
                )
            raise ValueError("Wikidata returned an error while loading contributions.")

        items = (data.get("query") or {}).get("usercontribs") or []
        for item in items:
            title = item.get("title") or ""

            if visits is not None:
                if title not in visits:
                    continue
                first_seen = _as_datetime(visits[title])
                changed_at = _as_datetime(item.get("timestamp"))
                if first_seen and changed_at and changed_at < first_seen:
                    continue

            revid = item.get("revid")
            revision_key = str(revid) if revid is not None else None
            if revision_key is not None and revision_key in seen_revisions:
                continue
            if revision_key is not None:
                seen_revisions.add(revision_key)

            page_url = _page_url(title)
            result.append(
                {
                    "title": title,
                    "page_url": page_url,
                    "diff_url": (
                        f"https://www.wikidata.org/wiki/Special:Diff/{revid}"
                        if revid
                        else page_url
                    ),
                    "timestamp": _format_timestamp(item.get("timestamp")),
                    "comment": item.get("comment") or "",
                    "size": item.get("size"),
                    "sizediff": item.get("sizediff"),
                }
            )

        next_continuation = data.get("continue")
        if not next_continuation:
            return result, None
        if (
            not isinstance(next_continuation, dict)
            or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in next_continuation.items()
            )
        ):
            raise ValueError("Wikidata returned an invalid continuation.")
        if next_continuation == current_continuation:
            raise ValueError("Wikidata repeated a contribution continuation.")

        current_continuation = next_continuation
        if not items or len(result) >= display_limit:
            break
        params.update(current_continuation)

    return result, current_continuation


def fetch_contributions(
    username,
    visits=None,
    page_limit=LEGACY_PAGE_LIMIT,
    max_pages=MAX_PAGES,
    display_limit=DISPLAY_LIMIT,
):
    """Return bounded recent edits, optionally matching Scout task visits."""
    items, _ = fetch_contribution_page(
        username,
        visits=visits,
        page_limit=page_limit,
        max_pages=max_pages,
        display_limit=display_limit,
    )
    return items[:display_limit]
