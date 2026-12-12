from contextlib import closing

from database.db import ensure_schema, get_connection
from database.seed_campaigns import seed_campaigns
from services.property_catalog import campaign_task_types_are_valid


def get_campaigns():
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
                   c.topic, t.task_type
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
                "task_types": [],
            }
            campaigns_by_id[row["id"]] = campaign
        if row["task_type"] is not None:
            campaign["task_types"].append(row["task_type"])

    campaigns = list(campaigns_by_id.values())
    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    return campaigns
