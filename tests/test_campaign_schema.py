import sqlite3

from database import campaigns as campaign_data
from database.db import ensure_schema
from migrations import apply_migrations, rollback_migration


def _changes(name="Schema Test Campaign"):
    return {
        "name": name,
        "description": "A campaign used to verify schema invariants.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "image_url": None,
        "task_types": ["missing_birthdate"],
    }


def _columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _indexes(conn):
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }


def _foreign_keys(conn, table):
    return {
        (row[2], row[3], row[6])
        for row in conn.execute(f"PRAGMA foreign_key_list({table})")
    }


def test_campaign_schema_exposes_audit_fields_and_design_indexes(temp_db):
    ensure_schema()

    conn = sqlite3.connect(temp_db)
    campaign_columns = _columns(conn, "campaigns")
    indexes = _indexes(conn)
    task_type_keys = _foreign_keys(conn, "campaign_task_types")
    history_keys = _foreign_keys(conn, "campaign_publication_history")
    analytics_keys = _foreign_keys(conn, "campaign_analytics_daily")
    conn.close()

    assert {
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
        "revision",
    } <= campaign_columns
    assert "idx_campaigns_publication_position" in indexes
    assert "idx_campaign_task_types_task_type" in indexes
    assert "idx_campaign_publication_history_campaign" in indexes
    assert "idx_campaign_analytics_retention" in indexes
    assert ("campaigns", "campaign_id", "CASCADE") in task_type_keys
    assert ("campaigns", "campaign_id", "NO ACTION") in history_keys
    assert ("campaigns", "campaign_id", "CASCADE") in analytics_keys


def test_campaign_creator_metadata_is_persisted_and_preserved_on_update(temp_db):
    campaign_id = campaign_data.create_campaign_record(
        _changes(),
        creator="Original Creator",
        created_at="2026-02-01T10:00:00+00:00",
    )

    updated = campaign_data.update_campaign_record(
        campaign_id,
        expected_revision=1,
        changes=_changes("Updated Campaign"),
        updater="Second Editor",
        updated_at="2026-02-02T11:00:00+00:00",
    )

    assert updated == {
        "status": "updated",
        "updated_at": "2026-02-02T11:00:00+00:00",
        "revision": 2,
    }
    record = campaign_data.get_campaign_record(
        campaign_id,
        include_unpublished=True,
    )
    assert record["created_at"] == "2026-02-01T10:00:00+00:00"
    assert record["created_by"] == "Original Creator"
    assert record["updated_at"] == "2026-02-02T11:00:00+00:00"
    assert record["updated_by"] == "Second Editor"
    assert record["revision"] == 2


def test_rollback_of_audit_migration_preserves_campaign_data(temp_db):
    db_path = temp_db
    apply_migrations(db_path)
    campaign_id = campaign_data.create_campaign_record(
        _changes(),
        creator="Original Creator",
        created_at="2026-02-01T10:00:00+00:00",
    )

    rolled_back = rollback_migration(db_path, "004_campaign_audit_and_indexes")

    assert rolled_back == ["004_campaign_audit_and_indexes"]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        assert "created_at" not in _columns(conn, "campaigns")
        assert "created_by" not in _columns(conn, "campaigns")
        assert "idx_campaigns_publication_position" not in _indexes(conn)
        assert "idx_campaign_task_types_task_type" not in _indexes(conn)
        campaign = conn.execute(
            "SELECT id, name, revision FROM campaigns WHERE id = ?",
            (campaign_id,),
        ).fetchone()
        assert tuple(campaign) == (campaign_id, "Schema Test Campaign", 1)
        task_types = conn.execute(
            "SELECT task_type FROM campaign_task_types WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchall()
        assert [row[0] for row in task_types] == ["missing_birthdate"]
    finally:
        conn.close()

    assert apply_migrations(db_path) == ["004_campaign_audit_and_indexes"]
    conn = sqlite3.connect(db_path)
    try:
        assert {"created_at", "created_by"} <= _columns(conn, "campaigns")
        assert conn.execute(
            "SELECT COUNT(*) FROM campaigns WHERE id = ?",
            (campaign_id,),
        ).fetchone()[0] == 1
    finally:
        conn.close()
