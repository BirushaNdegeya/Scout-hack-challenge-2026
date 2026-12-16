import os
from contextlib import closing
from datetime import datetime, timezone

from database.db import ensure_schema, get_connection
from database.seed_campaigns import seed_campaigns
from services.cache_service import count_pool_tasks, make_search_key
from services.country_service import resolve_country
from services.property_catalog import campaign_task_types_are_valid


VALID_CAMPAIGN_STATUSES = ("draft", "published", "unpublished", "archived")


def _parse_campaign_datetime(value, field_name):
    """Normalize an optional ISO-8601 campaign datetime to UTC.

    Datetimes without an explicit offset are interpreted as UTC so behaviour
    is consistent across servers and clients.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name.replace('_', ' ').capitalize()} must be a valid date and time.")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(
            f"{field_name.replace('_', ' ').capitalize()} must be a valid date and time."
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _campaign_is_in_schedule(campaign, now=None):
    """Whether a campaign is within its optional public visibility window."""
    now = now or datetime.now(timezone.utc)
    start_at = campaign.get("start_at")
    end_at = campaign.get("end_at")
    if start_at and now < datetime.fromisoformat(start_at):
        return False
    if end_at and now >= datetime.fromisoformat(end_at):
        return False
    return True


def is_campaign_maintainer(username):
    if not isinstance(username, str) or not username.strip():
        return False
    maintainers = {
        name.strip().casefold()
        for name in os.environ.get("CAMPAIGN_MAINTAINERS", "").split(",")
        if name.strip()
    }
    return username.strip().casefold() in maintainers


def get_campaigns(status=None, search=None, include_unpublished=False):
    ensure_schema()
    with closing(get_connection()) as conn:
        has_campaigns = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM campaigns)"
        ).fetchone()[0]
    if not has_campaigns:
        seed_campaigns()

    with closing(get_connection()) as conn:
        rows = conn.execute(
            f"""
            SELECT c.id, c.name, c.description, c.country, c.geographic_scope,
                   c.topic, c.status, c.is_published, c.updated_at, c.updated_by,
                   c.revision, c.start_at, c.end_at, t.task_type
            FROM campaigns AS c
            LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
            {" " if include_unpublished else "WHERE c.is_published = 1"}
            ORDER BY c.position, t.position
            """
        ).fetchall()

    campaigns_by_id = {}
    for row in rows:
        campaign = campaigns_by_id.get(row["id"])
        if campaign is None:
            campaign = {
                "id": row["id"],
                "name": row["name"],
                "description": row["description"],
                "country": row["country"],
                "geographic_scope": row["geographic_scope"],
                "topic": row["topic"],
                                "status": row["status"],
                "task_types": [],
            }

            # Include optional dates only when a schedule is configured.
            if row["start_at"] is not None or row["end_at"] is not None:
                campaign["start_at"] = row["start_at"]
                campaign["end_at"] = row["end_at"]
            
            if include_unpublished:
                campaign["is_published"] = bool(row["is_published"])
                campaign["updated_at"] = row["updated_at"]
                campaign["updated_by"] = row["updated_by"]
                campaign["revision"] = row["revision"]
            campaigns_by_id[row["id"]] = campaign
        if row["task_type"] is not None:
            campaign["task_types"].append(row["task_type"])

    campaigns = list(campaigns_by_id.values())
    if not include_unpublished:
        now = datetime.now(timezone.utc)
        campaigns = [
            campaign for campaign in campaigns
            if _campaign_is_in_schedule(campaign, now)
        ]
    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    if status in VALID_CAMPAIGN_STATUSES:
        campaigns = [campaign for campaign in campaigns if campaign["status"] == status]
    search_text = search.strip().casefold() if isinstance(search, str) else ""
    if search_text:
        campaigns = [
            campaign
            for campaign in campaigns
            if search_text in campaign["name"].casefold()
            or search_text in campaign["description"].casefold()
        ]
    return campaigns

def get_campaign_by_id(campaign_id):
    """Return one campaign by its stable ID, or None if it does not exist."""
    ensure_schema()

    with closing(get_connection()) as conn:
        has_campaigns = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM campaigns)"
        ).fetchone()[0]

    if not has_campaigns:
        seed_campaigns()

    with closing(get_connection()) as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.name, c.description, c.country,
                   c.geographic_scope, c.topic, c.status,
                   c.is_published, c.updated_at, c.updated_by,
                   c.revision, c.start_at, c.end_at, t.task_type
            FROM campaigns AS c
            LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
            WHERE c.id = ?
            ORDER BY t.position
            """,
            (campaign_id,),
        ).fetchall()

    if not rows:
        return None

    row = rows[0]
    campaign = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "country": row["country"],
        "geographic_scope": row["geographic_scope"],
        "topic": row["topic"],
        "status": row["status"],
        "is_published": bool(row["is_published"]),
        "updated_at": row["updated_at"],
        "updated_by": row["updated_by"],
        "revision": row["revision"],
        "start_at": row["start_at"],
        "end_at": row["end_at"],
        "task_types": [],
    }

    for item in rows:
        if item["task_type"] is not None:
            campaign["task_types"].append(item["task_type"])

    return campaign

def get_campaign_task_estimate(campaign):
    """Return the number of currently cached open tasks for a campaign."""
    resolved = resolve_country(campaign["country"])
    if not resolved:
        return None

    estimate = sum(
        count_pool_tasks(
            make_search_key(resolved["name"], campaign["topic"], task_type)
        )
        for task_type in campaign["task_types"]
    )
    return estimate if estimate else None


def validate_campaign_update(values):
    text_fields = {
        "name": 120,
        "description": 1000,
        "country": 100,
        "geographic_scope": 120,
        "topic": 80,
    }
    cleaned = {}
    for field, max_length in text_fields.items():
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

    cleaned["start_at"] = _parse_campaign_datetime(values.get("start_at"), "start_at")
    cleaned["end_at"] = _parse_campaign_datetime(values.get("end_at"), "end_at")
    if cleaned["start_at"] and cleaned["end_at"]:
        start = datetime.fromisoformat(cleaned["start_at"])
        end = datetime.fromisoformat(cleaned["end_at"])
        if end <= start:
            raise ValueError("End date and time must be later than the start date and time.")

    task_types = values.get("task_types")
    if not isinstance(task_types, (list, tuple)):
        raise ValueError("Select at least one task type.")
    if any(not isinstance(item, str) for item in task_types):
        raise ValueError("Task types must be valid identifiers.")
    task_types = [
        item.strip() for item in task_types if item.strip()
    ]
    if not task_types:
        raise ValueError("Select at least one task type.")
    if len(task_types) != len(set(task_types)):
        raise ValueError("Each task type can only be selected once.")
    if not resolve_country(cleaned["country"]):
        raise ValueError("Select a country or region that Scout recognizes.")
    if not campaign_task_types_are_valid(
        [{"topic": cleaned["topic"], "task_types": task_types}]
    ):
        raise ValueError("Select task types that apply to the selected topic.")
    cleaned["task_types"] = task_types
    return cleaned


def _slugify_campaign_id(name):
    import re
    slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    return slug or "campaign"


def create_campaign(changes, creator):
    ensure_schema()
    # Ensure seed data does not create duplicates before choosing a new ID.
    get_campaigns(include_unpublished=True)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    slug = _slugify_campaign_id(changes["name"])

    with closing(get_connection()) as conn:
        with conn:
            campaign_id = slug
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone():
                campaign_id = f"{slug}_{suffix}"
                suffix += 1

            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM campaigns"
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO campaigns (
                    id, name, description, country, geographic_scope, topic,
                    status, is_published, position, updated_at, updated_by, revision,
                    start_at, end_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'draft', 0, ?, ?, ?, 1, ?, ?)
                """,
                (
                    campaign_id,
                    changes["name"],
                    changes["description"],
                    changes["country"],
                    changes["geographic_scope"],
                    changes["topic"],
                    position,
                    created_at,
                    creator,
                    changes.get("start_at"),
                    changes.get("end_at"),
                ),
            )
            conn.executemany(
                """
                INSERT INTO campaign_task_types (campaign_id, task_type, position)
                VALUES (?, ?, ?)
                """,
                [
                    (campaign_id, task_type, index)
                    for index, task_type in enumerate(changes["task_types"])
                ],
            )

    return campaign_id


def update_campaign(campaign_id, expected_revision, changes, updater):
    ensure_schema()
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(get_connection()) as conn:
        with conn:
            current = conn.execute(
                "SELECT revision FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            if current is None:
                return None
            if current["revision"] != expected_revision:
                return {"status": "stale"}
            next_revision = expected_revision + 1
            result = conn.execute(
                """
                UPDATE campaigns
                SET name = ?, description = ?, country = ?, geographic_scope = ?,
                    topic = ?, start_at = ?, end_at = ?, updated_at = ?,
                    updated_by = ?, revision = ?
                WHERE id = ? AND revision = ?
                """,
                (
    changes["name"],
    changes["description"],
    changes["country"],
    changes["geographic_scope"],
    changes["topic"],
    changes.get("start_at"),
    changes.get("end_at"),
    updated_at,
    updater,
    next_revision,
    campaign_id,
    expected_revision,
)
            )
            if result.rowcount != 1:
                return {"status": "stale"}
            conn.execute(
                "DELETE FROM campaign_task_types WHERE campaign_id = ?",
                (campaign_id,),
            )
            conn.executemany(
                """
                INSERT INTO campaign_task_types (campaign_id, task_type, position)
                VALUES (?, ?, ?)
                """,
                [
                    (campaign_id, task_type, position)
                    for position, task_type in enumerate(changes["task_types"])
                ],
            )
    return {"status": "updated", "updated_at": updated_at, "revision": next_revision}


def set_campaign_publication(campaign_id, published, actor_username):
    ensure_schema()
    changed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(get_connection()) as conn:
        with conn:
            campaign = conn.execute(
                """
                SELECT id, name, description, country, topic, status, is_published
                FROM campaigns WHERE id = ?
                """,
                (campaign_id,),
            ).fetchone()
            if campaign is None:
                return None
            was_published = bool(campaign["is_published"])
            if was_published == published:
                return {"is_published": was_published, "changed": False}
            if published:
                task_rows = conn.execute(
                    "SELECT task_type FROM campaign_task_types "
                    "WHERE campaign_id = ? ORDER BY position",
                    (campaign_id,),
                ).fetchall()
                candidate = {
                    "topic": campaign["topic"],
                    "task_types": [row["task_type"] for row in task_rows],
                }
                required = (
                    campaign["name"], campaign["description"],
                    campaign["country"], campaign["topic"],
                    candidate["task_types"],
                )
                if not all(required):
                    raise ValueError("Campaign is missing required configuration")
                if not campaign_task_types_are_valid([candidate]):
                    raise ValueError("Campaign uses invalid task types")
            action = "published" if published else "unpublished"
            conn.execute(
                "UPDATE campaigns SET is_published = ?, status = ? WHERE id = ?",
                (int(published), "published" if published else "unpublished", campaign_id),
            )
            conn.execute(
                """
                INSERT INTO campaign_publication_history
                (campaign_id, action, actor_username, changed_at)
                VALUES (?, ?, ?, ?)
                """,
                (campaign_id, action, actor_username, changed_at),
            )
            return {"is_published": published, "changed": True}


def get_campaign_publication_history():
    ensure_schema()
    with closing(get_connection()) as conn:
        rows = conn.execute(
            f"""
            SELECT h.campaign_id, c.name AS campaign_name, h.action,
                   h.actor_username, h.changed_at
            FROM campaign_publication_history AS h
            JOIN campaigns AS c ON c.id = h.campaign_id
            ORDER BY h.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]
