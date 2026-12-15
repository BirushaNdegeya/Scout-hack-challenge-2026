import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import date, timedelta

from database.db import ensure_schema, get_connection
from services.campaign_lifecycle import derive_campaign_state


class CampaignDataError(RuntimeError):
    """Raised when a campaign database operation fails."""


@contextmanager
def _connection(operation):
    try:
        ensure_schema()
        with closing(get_connection()) as conn:
            yield conn
    except sqlite3.Error as exc:
        raise CampaignDataError(f"Failed to {operation}.") from exc


def _campaigns_from_rows(rows, include_unpublished):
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
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "task_types": [],
            }
            if row["image_url"] is not None or include_unpublished:
                campaign["image_url"] = row["image_url"]
            if include_unpublished:
                campaign["is_published"] = bool(row["is_published"])
                campaign["status"] = derive_campaign_state(
                    is_published=bool(row["is_published"]),
                    has_publication_history=bool(row["has_publication_history"]),
                )
                campaign["created_at"] = row["created_at"]
                campaign["created_by"] = row["created_by"]
                campaign["updated_at"] = row["updated_at"]
                campaign["updated_by"] = row["updated_by"]
                campaign["revision"] = row["revision"]
            campaigns_by_id[row["id"]] = campaign
        if row["task_type"] is not None:
            campaign["task_types"].append(row["task_type"])

    return list(campaigns_by_id.values())


def _fetch_campaign_rows(campaign_id=None, include_unpublished=False):
    where_parts = []
    parameters = []
    if not include_unpublished:
        where_parts.append("c.is_published = 1")
    if campaign_id is not None:
        where_parts.append("c.id = ?")
        parameters.append(campaign_id)
    where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""

    query = f"""
        SELECT c.id, c.name, c.description, c.country, c.geographic_scope,
               c.image_url, c.topic, c.start_date, c.end_date, c.is_published,
               c.created_at, c.created_by, c.updated_at, c.updated_by,
               c.revision,
               EXISTS(
                   SELECT 1 FROM campaign_publication_history AS h
                   WHERE h.campaign_id = c.id
               ) AS has_publication_history,
               t.task_type
        FROM campaigns AS c
        LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
        {where_clause}
        ORDER BY c.position, t.position
    """
    with _connection("read campaign data") as conn:
        return conn.execute(query, parameters).fetchall()


def get_campaign_record(campaign_id, include_unpublished=False):
    rows = _fetch_campaign_rows(
        campaign_id=campaign_id,
        include_unpublished=include_unpublished,
    )
    campaigns = _campaigns_from_rows(rows, include_unpublished)
    return campaigns[0] if campaigns else None


def list_campaign_records(include_unpublished=False):
    rows = _fetch_campaign_rows(include_unpublished=include_unpublished)
    return _campaigns_from_rows(rows, include_unpublished)


def create_campaign_record(changes, creator, created_at):
    slug = re.sub(r"[^a-z0-9]+", "_", changes["name"].casefold()).strip("_")
    slug = slug or "campaign"

    with _connection("create campaign") as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            campaign_id = slug
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM campaigns WHERE id = ?",
                (campaign_id,),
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
                    start_date, end_date, image_url, position, is_published,
                    created_at, created_by, updated_at, updated_by,
                    revision
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, 1)
                """,
                (
                    campaign_id,
                    changes["name"],
                    changes["description"],
                    changes["country"],
                    changes["geographic_scope"],
                    changes["topic"],
                    changes.get("start_date"),
                    changes.get("end_date"),
                    changes["image_url"],
                    position,
                    created_at,
                    creator,
                    created_at,
                    creator,
                ),
            )
            conn.executemany(
                """
                INSERT INTO campaign_task_types (campaign_id, task_type, position)
                VALUES (?, ?, ?)
                """,
                [
                    (campaign_id, task_type, task_position)
                    for task_position, task_type in enumerate(changes["task_types"])
                ],
            )

    return campaign_id


def update_campaign_record(
    campaign_id,
    expected_revision,
    changes,
    updater,
    updated_at,
):
    with _connection("update campaign") as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT revision FROM campaigns WHERE id = ?",
                (campaign_id,),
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
                    topic = ?, start_date = ?, end_date = ?, image_url = ?,
                    updated_at = ?, updated_by = ?,
                    revision = ?
                WHERE id = ? AND revision = ?
                """,
                (
                    changes["name"],
                    changes["description"],
                    changes["country"],
                    changes["geographic_scope"],
                    changes["topic"],
                    changes.get("start_date"),
                    changes.get("end_date"),
                    changes["image_url"],
                    updated_at,
                    updater,
                    next_revision,
                    campaign_id,
                    expected_revision,
                ),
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

    return {
        "status": "updated",
        "updated_at": updated_at,
        "revision": next_revision,
    }


def set_campaign_publication_state(
    campaign_id,
    published,
    actor_username,
    changed_at,
):
    with _connection("change campaign publication state") as conn:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            campaign = conn.execute(
                "SELECT is_published FROM campaigns WHERE id = ?",
                (campaign_id,),
            ).fetchone()
            if campaign is None:
                return None

            was_published = bool(campaign["is_published"])
            if was_published == published:
                return {"is_published": was_published, "changed": False}

            action = "published" if published else "unpublished"
            conn.execute(
                "UPDATE campaigns SET is_published = ? WHERE id = ?",
                (int(published), campaign_id),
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


def list_campaign_publication_history():
    with _connection("read campaign publication history") as conn:
        rows = conn.execute(
            """
            SELECT h.campaign_id, c.name AS campaign_name, h.action,
                   h.actor_username, h.changed_at
            FROM campaign_publication_history AS h
            JOIN campaigns AS c ON c.id = h.campaign_id
            ORDER BY h.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def _increment_campaign_metric(conn, campaign_id, metric, metric_date):
    conn.execute(
        """
        INSERT INTO campaign_analytics_daily (
            campaign_id, metric, metric_date, event_count
        ) VALUES (?, ?, ?, 1)
        ON CONFLICT(campaign_id, metric, metric_date)
        DO UPDATE SET event_count = event_count + 1
        """,
        (campaign_id, metric, metric_date),
    )


def _prune_campaign_metrics(conn, retention_start):
    conn.execute(
        "DELETE FROM campaign_analytics_daily WHERE metric_date < ?",
        (retention_start,),
    )


def record_campaign_view(campaign_id, metric_date):
    retention_start = (
        date.fromisoformat(metric_date) - timedelta(days=89)
    ).isoformat()
    with _connection("record campaign view") as conn:
        with conn:
            _prune_campaign_metrics(conn, retention_start)
            _increment_campaign_metric(
                conn,
                campaign_id,
                "campaign_view",
                metric_date,
            )


def record_campaign_task_open(campaign_id, qid, country, metric_date):
    retention_start = (
        date.fromisoformat(metric_date) - timedelta(days=89)
    ).isoformat()
    with _connection("record campaign task open") as conn:
        with conn:
            task_matches_campaign = conn.execute(
                """
                SELECT EXISTS(
                    SELECT 1
                    FROM campaigns AS c
                    JOIN campaign_task_types AS ct ON ct.campaign_id = c.id
                    JOIN tasks AS t
                      ON t.task_type = ct.task_type
                     AND t.topic = c.topic
                     AND t.country = ?
                    WHERE c.id = ?
                      AND c.is_published = 1
                      AND t.qid = ?
                )
                """,
                (country, campaign_id, qid),
            ).fetchone()[0]
            if not task_matches_campaign:
                return False

            _prune_campaign_metrics(conn, retention_start)
            _increment_campaign_metric(
                conn,
                campaign_id,
                "task_open",
                metric_date,
            )
    return True


def list_campaign_analytics_totals(retention_start):
    with _connection("read campaign analytics") as conn:
        with conn:
            _prune_campaign_metrics(conn, retention_start)
            rows = conn.execute(
                """
                SELECT campaign_id, metric, SUM(event_count) AS event_count
                FROM campaign_analytics_daily
                WHERE metric_date >= ?
                GROUP BY campaign_id, metric
                """,
                (retention_start,),
            ).fetchall()
    return _campaign_analytics_totals_by_campaign(rows)


def list_editor_campaign_activity_candidates(
    username,
    period_start,
    period_end_exclusive,
    limit,
):
    """Read a bounded set of recent editor visits and their cached task fields."""
    if limit < 1:
        raise ValueError("Activity candidate limit must be positive.")

    with _connection("read editor campaign activity") as conn:
        visit_rows = conn.execute(
            """
            SELECT qid, first_seen
            FROM scout_visits
            WHERE username = ?
              AND first_seen >= ?
              AND first_seen < ?
            ORDER BY first_seen DESC, qid
            LIMIT ?
            """,
            (
                username,
                period_start,
                period_end_exclusive,
                limit + 1,
            ),
        ).fetchall()

        truncated = len(visit_rows) > limit
        visits = visit_rows[:limit]
        qids = [row["qid"] for row in visits]
        task_rows = []
        if qids:
            placeholders = ",".join("?" for _ in qids)
            task_rows = conn.execute(
                f"""
                SELECT DISTINCT qid, country, topic, task_type
                FROM tasks
                WHERE qid IN ({placeholders})
                """,
                qids,
            ).fetchall()

    return {
        "visits": {row["qid"]: row["first_seen"] for row in visits},
        "tasks": [dict(row) for row in task_rows],
        "truncated": truncated,
    }


def _campaign_analytics_totals_by_campaign(rows):
    totals = {}
    metric_fields = {
        "campaign_view": "campaign_views",
        "task_open": "task_opens",
    }
    for row in rows:
        campaign_totals = totals.setdefault(
            row["campaign_id"],
            {"campaign_views": 0, "task_opens": 0},
        )
        campaign_totals[metric_fields[row["metric"]]] = row["event_count"]
    return totals


def list_resolved_campaign_task_breakdown(
    campaign_id,
    country,
    topic,
    period_start,
    period_end_exclusive,
):
    with _connection("count resolved campaign tasks") as conn:
        rows = conn.execute(
            """
            SELECT t.task_type, COUNT(DISTINCT t.id) AS task_count
            FROM campaigns AS c
            JOIN campaign_task_types AS ct ON ct.campaign_id = c.id
            JOIN tasks AS t
              ON t.task_type = ct.task_type
             AND t.country = ?
             AND t.topic = ?
            WHERE c.id = ?
              AND t.resolved_at >= ?
              AND t.resolved_at < ?
            GROUP BY t.task_type
            """,
            (
                country,
                topic,
                campaign_id,
                period_start,
                period_end_exclusive,
            ),
        ).fetchall()
    return {row["task_type"]: row["task_count"] for row in rows}
