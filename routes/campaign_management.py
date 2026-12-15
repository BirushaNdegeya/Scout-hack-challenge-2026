import csv
import secrets
from io import StringIO

from flask import (
    Blueprint,
    abort,
    flash,
    make_response,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from services import campaigns as campaign_service
from services.campaigns import (
    CAMPAIGN_OPTIONAL_FIELDS,
    CAMPAIGN_REQUIRED_FIELDS,
    create_campaign,
    get_campaign,
    get_campaign_publication_history,
    get_campaigns,
    get_campaign_task_estimate,
    is_campaign_maintainer,
    set_campaign_publication,
    update_campaign,
    validate_campaign_configuration,
)
from services.campaign_analytics import get_campaign_analytics_report
from services.property_catalog import get_property, get_topic

campaign_management_routes = Blueprint("campaign_management", __name__)


def _campaign_form_values():
    values = {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "country": request.form.get("country", ""),
        "geographic_scope": request.form.get("geographic_scope", ""),
        "start_date": request.form.get("start_date", ""),
        "end_date": request.form.get("end_date", ""),
        "image_url": request.form.get("image_url", ""),
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }
    allowed_fields = CAMPAIGN_REQUIRED_FIELDS | CAMPAIGN_OPTIONAL_FIELDS
    metadata_fields = {"csrf_token", "revision"}
    for field in set(request.form.keys()) - allowed_fields - metadata_fields:
        values[field] = request.form.get(field, "")
    return values


def _require_campaign_maintainer():
    user = session.get("user")
    if not user:
        return None, redirect(url_for("auth.login", next=request.path))

    username = user.get("username")
    if not is_campaign_maintainer(username):
        abort(403)
    return username, None


def _campaign_csrf_token():
    csrf_token = session.get("campaign_manage_csrf")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["campaign_manage_csrf"] = csrf_token
    return csrf_token


def _validate_campaign_csrf():
    submitted_token = request.form.get("csrf_token", "")
    expected_token = session.get("campaign_manage_csrf", "")
    if not submitted_token or not secrets.compare_digest(
        submitted_token, expected_token
    ):
        abort(400, description="Invalid campaign-management token")


def generate_campaign_task_preview(configuration):
    return campaign_service.preview_campaign_tasks(configuration)


def _preview_json(payload, status_code):
    response = jsonify(payload)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response, status_code


@campaign_management_routes.route(
    "/campaigns/manage/tasks-preview",
    methods=["POST"],
)
def campaign_tasks_preview():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    _validate_campaign_csrf()
    try:
        preview = generate_campaign_task_preview(_campaign_form_values())
    except ValueError as exc:
        return _preview_json(
            {
                "status": "error",
                "message": str(exc),
                "tasks": [],
            },
            400,
        )

    status_code = 502 if preview["status"] == "error" else 200
    return _preview_json(preview, status_code)


@campaign_management_routes.route("/campaigns/manage")
def manage_campaigns():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    campaigns = get_campaigns(include_unpublished=True, seed_if_empty=False)
    for campaign in campaigns:
        campaign["estimated_task_count"] = get_campaign_task_estimate(campaign)

    return render_template(
        "campaign_manage.html",
        campaigns=campaigns,
        publication_history=get_campaign_publication_history(),
        csrf_token=_campaign_csrf_token(),
    )


@campaign_management_routes.route("/campaigns/manage/analytics")
def campaign_analytics_dashboard():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    response = make_response(
        render_template(
            "campaign_analytics.html",
            report=get_campaign_analytics_report(),
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@campaign_management_routes.route("/campaigns/manage/analytics.csv")
def export_campaign_analytics():
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    report = get_campaign_analytics_report()
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "campaign_id",
            "status",
            "period_start_utc",
            "period_end_utc",
            "campaign_views",
            "task_opens",
            "task_completions",
        ]
    )
    for campaign in report["campaigns"]:
        writer.writerow(
            [
                campaign["campaign_id"],
                campaign["status"],
                report["period_start"],
                report["period_end"],
                campaign["campaign_views"],
                campaign["task_opens"],
                campaign["task_completions"],
            ]
        )

    response = make_response(output.getvalue())
    response.mimetype = "text/csv"
    response.headers["Content-Disposition"] = (
        'attachment; filename="campaign-analytics-90-days.csv"'
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    return response


@campaign_management_routes.route(
    "/campaigns/manage/new",
    methods=["GET", "POST"],
)
def create_campaign_form():
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    if request.method == "GET":
        return render_template(
            "campaign_create.html",
            values={"task_types": [], "start_date": "", "end_date": ""},
            csrf_token=_campaign_csrf_token(),
            error=None,
        )

    _validate_campaign_csrf()
    values = _campaign_form_values()
    try:
        changes = validate_campaign_configuration(values)
    except ValueError as exc:
        return render_template(
            "campaign_create.html",
            values=values,
            csrf_token=_campaign_csrf_token(),
            error=str(exc),
        ), 400

    campaign_id = create_campaign(changes, creator=username)
    flash(
        f"Draft saved: {changes['name']}. It remains private until published.",
        "success",
    )
    return redirect(
        url_for(
            "campaign_management.manage_campaigns",
            _anchor=f"campaign-{campaign_id}",
        )
    )


@campaign_management_routes.route(
    "/campaigns/manage/<campaign_id>/edit",
    methods=["GET", "POST"],
)
def edit_campaign(campaign_id):
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    campaign = get_campaign(
        campaign_id,
        include_unpublished=True,
        seed_if_empty=False,
    )
    if campaign is None:
        abort(404)

    csrf_token = _campaign_csrf_token()
    if request.method == "GET":
        return render_template(
            "campaign_edit.html",
            campaign=campaign,
            values=campaign,
            csrf_token=csrf_token,
            error=None,
        )

    _validate_campaign_csrf()
    try:
        expected_revision = int(request.form.get("revision", ""))
    except (TypeError, ValueError):
        abort(400, description="Invalid campaign revision")

    values = _campaign_form_values()
    try:
        changes = validate_campaign_configuration(values)
    except ValueError as exc:
        return render_template(
            "campaign_edit.html",
            campaign=campaign,
            values=values,
            csrf_token=csrf_token,
            error=str(exc),
        ), 400

    result = update_campaign(
        campaign_id,
        expected_revision,
        changes,
        updater=username,
    )
    if result is None:
        abort(404)
    if result["status"] == "stale":
        campaign = get_campaign(campaign_id, include_unpublished=True)
        if campaign is None:
            abort(404)
        return render_template(
            "campaign_edit.html",
            campaign=campaign,
            values=campaign,
            csrf_token=csrf_token,
            error=(
                "This campaign changed since you opened the editor. "
                "Your changes were not saved. Review the current version and try again."
            ),
        ), 409

    flash("Campaign changes saved.", "success")
    return redirect(url_for("campaign_management.manage_campaigns"))


def _render_campaign_preview(campaign, status=200, error=None):
    task_type = campaign["task_types"][0]
    task_definition = get_property(task_type)
    topic_definition = get_topic(campaign["topic"])
    sample_task = {
        "label": f"Example {topic_definition.label.lower()} item",
        "country": campaign["geographic_scope"] or campaign["country"],
        "topic": topic_definition.label,
        "taskType": task_type,
        "message": task_definition.message,
        "property": task_definition.display_label,
        "action": task_definition.action,
        "difficulty": task_definition.difficulty,
        "hint": task_definition.hint,
    }
    response = make_response(
        render_template(
            "campaign_preview.html",
            campaign=campaign,
            sample_task=sample_task,
            error=error,
        ),
        status,
    )
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Cache-Control"] = "private, no-store"
    return response


@campaign_management_routes.route(
    "/campaigns/manage/<campaign_id>/preview",
    methods=["GET", "POST"],
)
def preview_campaign(campaign_id):
    _, response = _require_campaign_maintainer()
    if response is not None:
        return response

    campaign = get_campaign(campaign_id, include_unpublished=True)
    if campaign is None:
        abort(404)
    if request.method == "GET":
        return _render_campaign_preview(campaign)

    _validate_campaign_csrf()
    try:
        expected_revision = int(request.form.get("revision", ""))
    except (TypeError, ValueError):
        abort(400, description="Invalid campaign revision")
    if expected_revision != campaign["revision"]:
        return _render_campaign_preview(
            campaign,
            status=409,
            error=(
                "This campaign changed since you opened the editor. "
                "This preview shows the latest saved version."
            ),
        )

    values = {
        "name": request.form.get("name", ""),
        "description": request.form.get("description", ""),
        "country": request.form.get("country", ""),
        "geographic_scope": request.form.get("geographic_scope", ""),
        "image_url": request.form.get("image_url", ""),
        "topic": request.form.get("topic", ""),
        "task_types": request.form.getlist("task_types"),
    }
    try:
        changes = validate_campaign_configuration(values)
    except ValueError as exc:
        return render_template(
            "campaign_edit.html",
            campaign=campaign,
            values=values,
            csrf_token=_campaign_csrf_token(),
            error=str(exc),
        ), 400

    return _render_campaign_preview({**campaign, **changes})


@campaign_management_routes.route(
    "/campaigns/manage/<campaign_id>/publication",
    methods=["POST"],
)
def change_campaign_publication(campaign_id):
    username, response = _require_campaign_maintainer()
    if response is not None:
        return response

    _validate_campaign_csrf()

    published_value = request.form.get("published")
    if published_value not in {"0", "1"}:
        abort(400, description="Invalid publication state")

    result = set_campaign_publication(
        campaign_id,
        published=published_value == "1",
        actor_username=username,
    )
    if result is None:
        abort(404)

    if result["changed"]:
        state = "published" if result["is_published"] else "unpublished"
        flash(f"Campaign {state}.", "success")
    else:
        flash("Campaign publication status was already up to date.", "info")
    return redirect(url_for("campaign_management.manage_campaigns"))
