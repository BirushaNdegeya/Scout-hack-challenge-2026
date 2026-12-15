import os
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from database import campaigns as campaign_data
from database.seed_campaigns import seed_campaigns
from services.campaign_dates import normalize_campaign_dates
from services.cache_service import count_pool_tasks, make_search_key
from services.country_service import resolve_country
from services.contributions import MAX_PAGES, PAGE_LIMIT, fetch_contributions
from services import task_search
from services.sparql_builder import QUERY_LIMIT
from services.task_schema import validate_tasks
from utils.fetcher import FetchError
from services.property_catalog import (
    TOPICS,
    campaign_task_types_are_valid,
    property_applies_to_topic,
    property_task_types,
)

CAMPAIGN_TEXT_FIELD_LIMITS = {
    "name": 120,
    "description": 1000,
    "country": 100,
    "geographic_scope": 120,
    "topic": 80,
}
CAMPAIGN_REQUIRED_FIELDS = frozenset(CAMPAIGN_TEXT_FIELD_LIMITS) | {
    "task_types",
}
CAMPAIGN_OPTIONAL_FIELDS = frozenset({
    "image_url",
    "start_date",
    "end_date",
})
CAMPAIGN_ACTIVITY_WINDOW_DAYS = 90
CAMPAIGN_ACTIVITY_VISIT_LIMIT = 500
CAMPAIGN_ACTIVITY_CONTRIBUTION_LIMIT = PAGE_LIMIT * MAX_PAGES
MAX_CAMPAIGN_TASK_PREVIEW = 5

logger = logging.getLogger(__name__)


def search_tasks(resolved_country, topic, task_type, limit):
    """Call the shared task engine through one replaceable service seam."""
    return task_search.search_tasks(resolved_country, topic, task_type, limit)


def is_campaign_maintainer(username):
    if not isinstance(username, str) or not username.strip():
        return False
    maintainers = {
        name.strip().casefold()
        for name in os.environ.get("CAMPAIGN_MAINTAINERS", "").split(",")
        if name.strip()
    }
    return username.strip().casefold() in maintainers


def get_campaigns(include_unpublished=False, seed_if_empty=True):
    campaigns = campaign_data.list_campaign_records(include_unpublished)
    if (
        not campaigns
        and seed_if_empty
        and not campaign_data.list_campaign_records(include_unpublished=True)
    ):
        seed_campaigns()
        campaigns = campaign_data.list_campaign_records(include_unpublished)

    validate_campaign_records(campaigns)

    return campaigns


def validate_campaign_records(campaigns):
    """Reject malformed stored campaign metadata before API or UI use."""
    for campaign in campaigns:
        if not isinstance(campaign, dict):
            raise ValueError("Campaign data contains invalid metadata.")
        campaign_id = campaign.get("id")
        if (
            not isinstance(campaign_id, str)
            or not campaign_id.strip()
            or campaign_id != campaign_id.strip()
        ):
            raise ValueError("Campaign data contains invalid metadata.")
        for field, max_length in CAMPAIGN_TEXT_FIELD_LIMITS.items():
            value = campaign.get(field)
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
                or len(value) > max_length
            ):
                raise ValueError("Campaign data contains invalid metadata.")
        task_types = campaign.get("task_types")
        if (
            not isinstance(task_types, list)
            or not task_types
            or any(not isinstance(task_type, str) for task_type in task_types)
        ):
            raise ValueError("Campaign data contains invalid metadata.")
        try:
            normalize_campaign_dates(
                campaign.get("start_date"),
                campaign.get("end_date"),
            )
        except ValueError as exc:
            raise ValueError(
                "Campaign data contains invalid schedule dates."
            ) from exc

    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")


def validate_campaign_filters(topic, scope, campaigns):
    """Return canonical selections only when they match available metadata."""
    if topic is not None and not isinstance(topic, str):
        raise ValueError("Unsupported campaign topic filter.")
    if scope is not None and not isinstance(scope, str):
        raise ValueError("Unsupported campaign geographic scope filter.")
    topic = topic.strip() if topic else None
    scope = scope.strip() if scope else None

    topics = {campaign["topic"] for campaign in campaigns}
    scopes = {campaign["geographic_scope"] for campaign in campaigns}
    if topic and topic not in topics:
        raise ValueError("Unsupported campaign topic filter.")
    if scope and scope not in scopes:
        raise ValueError("Unsupported campaign geographic scope filter.")
    return topic, scope


def campaign_filter_options(campaigns):
    topics = sorted(
        {campaign["topic"] for campaign in campaigns},
        key=lambda topic: TOPICS[topic].label.casefold(),
    )
    scopes = sorted(
        {campaign["geographic_scope"] for campaign in campaigns},
        key=str.casefold,
    )
    return {
        "topics": [(topic, TOPICS[topic].label) for topic in topics],
        "scopes": scopes,
    }


def filter_campaigns(campaigns, topic=None, scope=None):
    topic, scope = validate_campaign_filters(topic, scope, campaigns)
    return [
        campaign
        for campaign in campaigns
        if (topic is None or campaign["topic"] == topic)
        and (scope is None or campaign["geographic_scope"] == scope)
    ]


def get_campaign(campaign_id, include_unpublished=False, seed_if_empty=True):
    campaign = campaign_data.get_campaign_record(
        campaign_id,
        include_unpublished=include_unpublished,
    )
    if campaign is None and seed_if_empty:
        if not campaign_data.list_campaign_records(include_unpublished=True):
            seed_campaigns()
            campaign = campaign_data.get_campaign_record(
                campaign_id,
                include_unpublished=include_unpublished,
            )

    if campaign:
        validate_campaign_records([campaign])
    return campaign


def get_campaign_task_estimate(campaign):
    """Count currently cached open tasks; a missing cache is unavailable."""
    resolved = resolve_country(campaign["country"])
    if not resolved:
        return None

    estimate = sum(
        count_pool_tasks(
            make_search_key(
                resolved["name"],
                campaign["topic"],
                task_type,
            )
        )
        for task_type in campaign["task_types"]
    )
    return estimate if estimate else None


def preview_campaign_tasks(configuration, limit=MAX_CAMPAIGN_TASK_PREVIEW):
    """Return a small, read-only sample using the shared task search engine."""
    changes = validate_campaign_configuration(configuration)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("Preview limit must be a positive integer.")
    preview_limit = min(limit, MAX_CAMPAIGN_TASK_PREVIEW)
    resolved = resolve_country(changes["country"])
    if not resolved:
        raise ValueError("Campaign country could not be resolved.")

    tasks = []
    seen = set()
    try:
        for task_type in changes["task_types"]:
            remaining = preview_limit - len(tasks)
            if remaining <= 0:
                break
            batch = validate_tasks(
                search_tasks(
                    resolved,
                    changes["topic"],
                    task_type,
                    min(remaining, QUERY_LIMIT),
                ),
                context="Preview task",
            )
            for task in batch:
                key = (task["qid"], task["taskType"])
                if key not in seen:
                    seen.add(key)
                    tasks.append(task)
                    if len(tasks) == preview_limit:
                        break
    except FetchError:
        logger.exception("Wikidata task preview failed")
        return {
            "status": "error",
            "message": (
                "Wikidata is temporarily unavailable. Please try the task "
                "preview again."
            ),
            "tasks": [],
        }

    if not tasks:
        return {
            "status": "empty",
            "message": (
                "No open tasks currently match this campaign configuration. "
                "Try again later or adjust the campaign filters."
            ),
            "tasks": [],
        }
    return {
        "status": "ready",
        "message": f"Showing {len(tasks)} matching task examples.",
        "tasks": tasks,
    }


def get_campaign_activity_window():
    today = datetime.now(timezone.utc).date()
    period_start = today - timedelta(days=CAMPAIGN_ACTIVITY_WINDOW_DAYS - 1)
    period_end_exclusive = today + timedelta(days=1)
    return {
        "window_days": CAMPAIGN_ACTIVITY_WINDOW_DAYS,
        "period_start": period_start.isoformat(),
        "period_end": today.isoformat(),
        "query_start": f"{period_start.isoformat()}T00:00:00+00:00",
        "query_end": f"{period_end_exclusive.isoformat()}T00:00:00+00:00",
    }


def get_editor_campaign_activity(username, campaigns):
    """Count an editor's recent campaign task visits and matched completions."""
    window = get_campaign_activity_window()
    candidates = campaign_data.list_editor_campaign_activity_candidates(
        username,
        window["query_start"],
        window["query_end"],
        CAMPAIGN_ACTIVITY_VISIT_LIMIT,
    )

    campaign_ids_by_task = {}
    for campaign in campaigns:
        resolved = resolve_country(campaign["country"])
        if not resolved:
            continue
        for task_type in campaign["task_types"]:
            key = (
                resolved["name"].casefold(),
                campaign["topic"].casefold(),
                task_type,
            )
            campaign_ids_by_task.setdefault(key, set()).add(campaign["id"])

    qids_by_campaign = {campaign["id"]: set() for campaign in campaigns}
    campaigns_by_qid = {}
    for task in candidates["tasks"]:
        key = (
            task["country"].casefold(),
            task["topic"].casefold(),
            task["task_type"],
        )
        for campaign_id in campaign_ids_by_task.get(key, ()):
            qids_by_campaign[campaign_id].add(task["qid"])
            campaigns_by_qid.setdefault(task["qid"], set()).add(campaign_id)

    completed_qids = set()
    if candidates["visits"] and campaigns_by_qid:
        edits = fetch_contributions(
            username,
            visits=candidates["visits"],
            display_limit=CAMPAIGN_ACTIVITY_CONTRIBUTION_LIMIT,
        )
        completed_qids = {
            edit["title"]
            for edit in edits
            if edit["title"] in campaigns_by_qid
        }

    campaign_activity = {}
    for campaign_id, qids in qids_by_campaign.items():
        campaign_activity[campaign_id] = {
            "available": True,
            "opened_tasks": len(qids),
            "completed_tasks": len(qids & completed_qids),
            "truncated": candidates["truncated"],
        }

    return {
        "window_days": window["window_days"],
        "period_start": window["period_start"],
        "period_end": window["period_end"],
        "campaigns": campaign_activity,
    }


def validate_campaign_configuration(values):
    if not isinstance(values, dict):
        raise ValueError("Campaign settings must be submitted as a configuration.")

    allowed_fields = CAMPAIGN_REQUIRED_FIELDS | CAMPAIGN_OPTIONAL_FIELDS
    unknown_fields = sorted(
        str(field) for field in values if field not in allowed_fields
    )
    if unknown_fields:
        raise ValueError(
            "Unsupported campaign field(s): "
            + ", ".join(unknown_fields)
            + ". Remove them and submit only supported campaign settings."
        )

    cleaned = {}
    for field, max_length in CAMPAIGN_TEXT_FIELD_LIMITS.items():
        value = values.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field.replace('_', ' ').capitalize()} is required.")
        value = value.strip()
        if len(value) > max_length:
            raise ValueError(
                f"{field.replace('_', ' ').capitalize()} must be "
                f"{max_length} characters or fewer."
            )
        cleaned[field] = value

    if cleaned["topic"] not in TOPICS:
        supported_topics = ", ".join(topic for topic in TOPICS if topic != "all")
        raise ValueError(
            "Choose a supported campaign topic and select task types that apply "
            f"to the selected topic. Supported topics: {supported_topics}."
        )

    image_url = values.get("image_url", "")
    if image_url is None:
        image_url = ""
    if not isinstance(image_url, str):
        raise ValueError("Image URL must be a valid HTTPS Wikimedia image URL.")
    image_url = image_url.strip()
    if len(image_url) > 2048:
        raise ValueError("Image URL must be 2048 characters or fewer.")
    if image_url:
        try:
            parsed_url = urlsplit(image_url)
            port = parsed_url.port
        except ValueError as exc:
            raise ValueError(
                "Image URL must be a direct HTTPS JPG, PNG, or WebP image "
                "hosted on upload.wikimedia.org."
            ) from exc
        if (
            parsed_url.scheme.lower() != "https"
            or parsed_url.hostname != "upload.wikimedia.org"
            or parsed_url.username is not None
            or parsed_url.password is not None
            or port not in (None, 443)
            or parsed_url.query
            or parsed_url.fragment
            or not parsed_url.path.lower().endswith(
                (".jpg", ".jpeg", ".png", ".webp")
            )
        ):
            raise ValueError(
                "Image URL must be a direct HTTPS JPG, PNG, or WebP image "
                "hosted on upload.wikimedia.org."
            )
    cleaned["image_url"] = image_url or None
    cleaned["start_date"], cleaned["end_date"] = normalize_campaign_dates(
        values.get("start_date"),
        values.get("end_date"),
    )

    task_types = values.get("task_types")
    if not isinstance(task_types, (list, tuple)):
        raise ValueError("Select at least one task type.")
    if any(not isinstance(task_type, str) for task_type in task_types):
        raise ValueError("Task types must be valid identifiers.")
    task_types = [task_type.strip() for task_type in task_types if task_type.strip()]
    if not task_types:
        raise ValueError("Select at least one task type.")
    if len(task_types) != len(set(task_types)):
        raise ValueError("Each task type can only be selected once.")

    supported_task_types = property_task_types()
    unknown_task_types = [
        task_type for task_type in task_types
        if task_type not in supported_task_types
    ]
    if unknown_task_types:
        raise ValueError(
            "Unknown task type(s): "
            + ", ".join(unknown_task_types)
            + ". Supported task types: "
            + ", ".join(supported_task_types)
            + "."
        )

    if not resolve_country(cleaned["country"]):
        raise ValueError("Select a country or region that Scout recognizes.")

    inapplicable_task_types = [
        task_type for task_type in task_types
        if not property_applies_to_topic(task_type, cleaned["topic"])
    ]
    if inapplicable_task_types:
        raise ValueError(
            "These task types do not apply to the selected topic: "
            + ", ".join(inapplicable_task_types)
            + ". Choose task types that apply to "
            + cleaned["topic"].replace("_", " ")
            + "."
        )

    cleaned["task_types"] = task_types
    return cleaned


def create_campaign(changes, creator):
    changes = validate_campaign_configuration(changes)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return campaign_data.create_campaign_record(changes, creator, created_at)


def update_campaign(campaign_id, expected_revision, changes, updater):
    changes = validate_campaign_configuration(changes)
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return campaign_data.update_campaign_record(
        campaign_id,
        expected_revision,
        changes,
        updater,
        updated_at,
    )


def set_campaign_publication(campaign_id, published, actor_username):
    current_time = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return campaign_data.set_campaign_publication_state(
        campaign_id,
        published,
        actor_username,
        current_time,
    )


def get_campaign_publication_history():
    return campaign_data.list_campaign_publication_history()
