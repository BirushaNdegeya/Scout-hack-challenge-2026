import logging
import os
import secrets
from flask import Flask, abort, jsonify, render_template, request, session
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from database.db import ensure_schema
from routes.auth import auth_routes, fetch_wikidata_editcount
from routes.contributions import contributions_routes
from routes.language import language_routes
from routes.tasks import task_routes
from services.campaigns import get_campaigns
from services.property_catalog import (
    property_applicability_map,
    property_options,
    task_labels,
    topic_options,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024
MAX_QUERY_VALUE_LENGTH = 256


@app.before_request
def validate_request_limits():
    for key, value in request.args.items(multi=True):
        if len(key) > MAX_QUERY_VALUE_LENGTH or len(value) > MAX_QUERY_VALUE_LENGTH:
            return jsonify(error="Query parameter is too long."), 400

    if request.content_length and request.content_length > app.config["MAX_CONTENT_LENGTH"]:
        return 
        jsonify(error="Request body is too large."), 400


@app.errorhandler(RequestEntityTooLarge)
def handle_request_too_large(error):
    return jsonify(error="Request body is too large."), 400

CORS(app)

secret_key = os.environ.get("SECRET_KEY")
if not secret_key:
    # Fine for local development, but sign-ins will not survive a restart.
    secret_key = secrets.token_hex(32)
    logging.warning(
        "SECRET_KEY is not set; generated a temporary one. "
        "Set SECRET_KEY in the environment for stable sessions."
    )
app.secret_key = secret_key

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
)

# Toolforge terminates TLS in front of gunicorn, so trust its forwarded
# headers when building the OAuth callback URL.
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)

ensure_schema()

app.register_blueprint(task_routes, url_prefix="/api/tasks")
app.register_blueprint(auth_routes)
app.register_blueprint(contributions_routes)
app.register_blueprint(language_routes)


@app.context_processor
def inject_property_catalog():
    return {
        "topic_options": topic_options(),
        "property_options": property_options(),
        "property_topics_json": property_applicability_map(),
        "task_labels_json": task_labels(),
    }


@app.context_processor
def inject_current_user():
    user = session.get("user")
    if user and user.get("editcount_site") != "wikidata":
        # Sessions created before the switch still hold the global SUL count;
        # replace it with the Wikidata count once, on the next page render.
        try:
            editcount = fetch_wikidata_editcount(user.get("username", ""))
        except Exception as exc:
            logging.warning("Could not refresh the Wikidata edit count: %s", exc)
            editcount = None
        user = dict(user)
        user["editcount"] = editcount
        user["editcount_site"] = "wikidata"
        session["user"] = user
    return {"current_user": user}


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/campaigns")
def campaigns():
    return render_template("campaigns.html")


@app.route("/campaigns/<campaign_id>")
def campaign_detail(campaign_id):
    campaign = next(
        (item for item in get_campaigns() if item["id"] == campaign_id),
        None,
    )
    if campaign is None:
        abort(404)
    return render_template("campaign_detail.html", campaign=campaign)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
