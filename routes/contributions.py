"""Recent Wikidata contributions to tasks opened from Scout.

Scout never edits on a user's behalf, so it records which task items a signed-in
editor opens. This page then filters the editor's public Wikidata contributions
down to those items, keeping the history focused on Scout work.
"""

from urllib.parse import quote

from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    session,
    url_for,
)

from services.visit_service import get_visit_map
from services.contributions import fetch_contributions

contributions_routes = Blueprint("contributions", __name__)

WIKIDATA_CONTRIBUTIONS_URL = (
    "https://www.wikidata.org/wiki/Special:Contributions/{username}"
)


def _encode_title(value):
    return quote(value.replace(" ", "_"), safe=":/")


@contributions_routes.route("/contributions")
def contributions():
    user = session.get("user")
    if not user:
        return redirect(
            url_for("auth.login", next=url_for("contributions.contributions"))
        )

    username = user.get("username", "")
    visits = get_visit_map(username)
    error = None
    items = []

    if visits:
        try:
            items = fetch_contributions(username, visits=visits)
        except Exception as exc:  # network, HTTP or malformed response
            current_app.logger.warning(
                "Could not load Wikidata contributions for %s: %s", username, exc
            )
            error = (
                "We couldn't load your Wikidata contributions right now. "
                "You can still open your full history on Wikidata."
            )

    return render_template(
        "contributions.html",
        username=username,
        contributions=items,
        tracked_count=len(visits),
        error=error,
        full_url=WIKIDATA_CONTRIBUTIONS_URL.format(
            username=_encode_title(username)
        ),
    )
