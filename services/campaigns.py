from contextlib import closing
from datetime import datetime, timezone
from database.db import ensure_schema, get_connection
from database.seed_campaigns import seed_campaigns
from services.property_catalog import campaign_task_types_are_valid


VALID_CAMPAIGN_STATUSES = ("draft", "published", "unpublished", "archived")
def publish_campaign(campaign_id, username):
    ensure_schema()

    if not username:
        raise ValueError("A publisher username is required")

    with closing(get_connection()) as conn:
        row = conn.execute(
            """
            SELECT c.id, c.name, c.description, c.country,
                   c.geographic_scope, c.topic, c.status,
                   GROUP_CONCAT(t.task_type) AS task_types
            FROM campaigns AS c
            LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
            WHERE c.id = ?
            GROUP BY c.id
            """,
            (campaign_id,),
        ).fetchone()

        if row is None:
            return None

        campaign = dict(row)
        campaign["task_types"] = (
            campaign["task_types"].split(",")
            if campaign["task_types"]
            else []
        )

        required = (
            "name", "description", "country",
            "geographic_scope", "topic",
        )
        if any(not campaign[field] for field in required):
            raise ValueError("Campaign configuration is incomplete")

        if not campaign["task_types"]:
            raise ValueError("Campaign must have at least one task type")

        if not campaign_task_types_are_valid([campaign]):
            raise ValueError("Campaign task types are not valid")

        if campaign["status"] != "draft":
            raise ValueError("Only draft campaigns can be published")

        published_at = datetime.now(timezone.utc).isoformat()

        conn.execute(
            """
            UPDATE campaigns
            SET status = 'published', published_by = ?, published_at = ?
            WHERE id = ?
            """,
            (username, published_at, campaign_id),
        )
        conn.commit()

    return {
        "id": campaign_id,
        "status": "published",
        "published_by": username,
        "published_at": published_at,
    }

def get_campaigns(status=None):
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
            SELECT c.id, c.name, c.description, c.country, c.geographic_scope,
                   c.topic, c.status, t.task_type
            FROM campaigns AS c
            LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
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
            campaigns_by_id[row["id"]] = campaign
        if row["task_type"] is not None:
            campaign["task_types"].append(row["task_type"])

    campaigns = list(campaigns_by_id.values())
    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    if status in VALID_CAMPAIGN_STATUSES:
        campaigns = [campaign for campaign in campaigns if campaign["status"] == status]
    return campaigns
