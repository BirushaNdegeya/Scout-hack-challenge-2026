import os
from datetime import datetime, timezone
from urllib.parse import urlsplit

from database import campaigns as campaign_data
from database.seed_campaigns import seed_campaigns
from services.cache_service import count_pool_tasks, make_search_key
from services.country_service import resolve_country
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
CAMPAIGN_OPTIONAL_FIELDS = frozenset({"image_url"})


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

    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    return campaigns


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

    if campaign and not campaign_task_types_are_valid([campaign]):
        raise ValueError("A campaign uses a task type that is not applicable")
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
