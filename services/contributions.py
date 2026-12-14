"""Recent Wikidata contributions used by Scout's activity views.

Scout never edits on a user's behalf, so these helpers fetch public Wikidata
contributions and optionally filter them to items the editor opened from Scout.
"""

from datetime import datetime
from urllib.parse import quote

import requests

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
USER_AGENT = "Scout/1.0 (https://scout.toolforge.org)"
TIMEOUT = 15
PAGE_LIMIT = 500
MAX_PAGES = 5
DISPLAY_LIMIT = 50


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


def fetch_contributions(
    username,
    visits=None,
    page_limit=PAGE_LIMIT,
    max_pages=MAX_PAGES,
    display_limit=DISPLAY_LIMIT,
):
    """Return recent Wikidata edits, optionally limited to Scout-opened items.

    When ``visits`` is provided, only edits to those QIDs are kept, and edits
    made before the item was first opened from Scout are ignored.
    """
    params = {
        "action": "query",
        "list": "usercontribs",
        "ucuser": username,
        "uclimit": str(page_limit),
        "ucprop": "ids|title|timestamp|comment|size|sizediff",
        "format": "json",
        "formatversion": "2",
    }

    result = []
    for _ in range(max_pages):
        response = requests.get(
            WIKIDATA_API_URL,
            params=dict(params),
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        data = response.json() or {}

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
            if len(result) >= display_limit:
                return result

        continuation = data.get("continue")
        if not continuation or not items:
            break
        params.update(continuation)

    return result
