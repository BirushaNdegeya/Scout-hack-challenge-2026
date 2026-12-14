"""Recent Wikidata contributions to tasks opened from Scout.

Scout never edits on a user's behalf, so it records which task items a signed-in
editor opens. This page then filters the editor's public Wikidata contributions
down to those items, keeping the history focused on Scout work.
"""

import requests  # Kept module-level so existing tests can patch requests.get.
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from services.contributions import (
    WIKIDATA_API_URL,
    _encode_title,
    fetch_contributions,
)
from services.i18n import available_languages
from services.preferences_service import (
    get_preferences,
    save_preferences,
)
from services.visit_service import get_visit_map

contributions_routes = Blueprint("contributions", __name__)

WIKIDATA_CONTRIBUTIONS_URL = (
    "https://www.wikidata.org/wiki/Special:Contributions/{username}"
)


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

    preferences = get_preferences(username)
    return render_template(
        "contributions.html",
        username=username,
        contributions=items,
        tracked_count=len(visits),
        error=error,
        full_url=WIKIDATA_CONTRIBUTIONS_URL.format(
            username=_encode_title(username)
        ),
        preferences=preferences,
        available_languages=available_languages(),
    )


@contributions_routes.route("/contributions/preferences", methods=["POST"])
def save_user_preferences():
    user = session.get("user")
    if not user:
        return redirect(
            url_for("auth.login", next=url_for("contributions.contributions"))
        )

    username = user.get("username", "")
    try:
        prefs = save_preferences(
            username,
            {
                "locale": request.form.get("locale"),
                "task_density": request.form.get("task_density"),
            },
        )
    except ValueError:
        flash("Please choose a supported language and task display density.", "error")
        return redirect(url_for("contributions.contributions"))

    session["preferences"] = prefs
    response = redirect(url_for("contributions.contributions"))
    # Keep the existing language cookie in sync with the saved locale preference.
    response.set_cookie(
        "scout_lang",
        prefs["locale"],
        max_age=60 * 60 * 24 * 365,
        secure=request.is_secure,
        httponly=True,
        samesite="Lax",
    )
    flash("Preferences saved.", "success")
    return response
