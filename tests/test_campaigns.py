import json
import sqlite3
from pathlib import Path

from database.seed_campaigns import seed_campaigns
from services.campaigns import get_campaigns


ROOT = Path(__file__).resolve().parent.parent


def test_campaign_import_is_repeatable_and_preserves_seed_configuration(temp_db):
    with (ROOT / "data" / "seed_campaigns.json").open(encoding="utf-8") as seed_file:
        expected = json.load(seed_file)

    first_import = get_campaigns()
    assert first_import == expected

    assert seed_campaigns() == (4, 9)
    assert get_campaigns() == first_import

    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
    task_type_count = conn.execute(
        "SELECT COUNT(*) FROM campaign_task_types"
    ).fetchone()[0]
    conn.close()

    assert campaign_count == 4
    assert task_type_count == 9


def test_campaign_status_filter_is_database_backed(temp_db):
    assert {c["status"] for c in get_campaigns()} == {
        "published", "draft", "archived"
    }
    assert [c["id"] for c in get_campaigns(status="published")] == [
        "nigerian_musicians", "african_writers"
    ]
    assert [c["id"] for c in get_campaigns(status="draft")] == [
        "politicians_cleanup"
    ]
    assert get_campaigns(status="unpublished") == []


def test_campaign_import_preserves_maintainer_edits(temp_db):
    campaign = get_campaigns()[0]
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET name = ?, description = ? WHERE id = ?",
        ("Maintainer version", "An edited description.", campaign["id"]),
    )
    conn.execute(
        "DELETE FROM campaign_task_types WHERE campaign_id = ?",
        (campaign["id"],),
    )
    conn.execute(
        """
        INSERT INTO campaign_task_types (campaign_id, task_type, position)
        VALUES (?, ?, 0)
        """,
        (campaign["id"], "missing_birthdate"),
    )
    conn.commit()
    conn.close()

    seed_campaigns()

    edited = next(item for item in get_campaigns() if item["id"] == campaign["id"])
    assert edited["name"] == "Maintainer version"
    assert edited["description"] == "An edited description."
    assert edited["task_types"] == ["missing_birthdate"]


def test_campaign_dates_are_optional_and_normalized_to_utc():
    from services.campaigns import validate_campaign_update

    values = {
        "name": "Scheduled campaign",
        "description": "A campaign with optional dates.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
        "start_at": "2027-01-01T10:00",
        "end_at": "2027-01-02T10:00+01:00",
    }
    cleaned = validate_campaign_update(values)
    assert cleaned["start_at"] == "2027-01-01T10:00:00+00:00"
    assert cleaned["end_at"] == "2027-01-02T09:00:00+00:00"


def test_campaign_dates_must_be_ordered():
    import pytest
    from services.campaigns import validate_campaign_update

    values = {
        "name": "Invalid schedule",
        "description": "End date precedes start date.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
        "start_at": "2027-01-02T10:00",
        "end_at": "2027-01-01T10:00",
    }
    with pytest.raises(ValueError, match="End date and time must be later"):
        validate_campaign_update(values)


def test_public_campaigns_respect_optional_schedule(temp_db, monkeypatch):
    from datetime import datetime, timezone
    from services import campaigns as campaign_service

    campaign = get_campaigns()[0]
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET start_at = ?, end_at = ? WHERE id = ?",
        ("2027-01-01T00:00:00+00:00", "2027-01-03T00:00:00+00:00", campaign["id"]),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(
        campaign_service,
        "datetime",
        type("FixedDateTime", (), {
            "now": staticmethod(lambda tz=None: datetime(2026, 12, 31, tzinfo=timezone.utc)),
            "fromisoformat": staticmethod(datetime.fromisoformat),
        }),
    )
    assert all(item["id"] != campaign["id"] for item in get_campaigns())

    monkeypatch.setattr(
        campaign_service,
        "datetime",
        type("FixedDateTime", (), {
            "now": staticmethod(lambda tz=None: datetime(2027, 1, 2, tzinfo=timezone.utc)),
            "fromisoformat": staticmethod(datetime.fromisoformat),
        }),
    )
    assert any(item["id"] == campaign["id"] for item in get_campaigns())

    monkeypatch.setattr(
        campaign_service,
        "datetime",
        type("FixedDateTime", (), {
            "now": staticmethod(lambda tz=None: datetime(2027, 1, 3, tzinfo=timezone.utc)),
            "fromisoformat": staticmethod(datetime.fromisoformat),
        }),
    )
    assert all(item["id"] != campaign["id"] for item in get_campaigns())
    assert any(
        item["id"] == campaign["id"]
        for item in get_campaigns(include_unpublished=True)
    )


def test_campaign_create_and_update_persist_optional_dates(temp_db):
    from services.campaigns import create_campaign, update_campaign, validate_campaign_update

    changes = validate_campaign_update({
        "name": "Date Persistence",
        "description": "Checking date persistence.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
        "start_at": "2027-02-01T08:30",
        "end_at": "",
    })
    campaign_id = create_campaign(changes, creator="Test Maintainer")

    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        "SELECT start_at, end_at FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    conn.close()
    assert row == ("2027-02-01T08:30:00+00:00", None)

    updated = validate_campaign_update({
        **changes,
        "start_at": "",
        "end_at": "2027-02-05T18:00+01:00",
    })
    result = update_campaign(campaign_id, 1, updated, updater="Test Maintainer")
    assert result["status"] == "updated"

    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        "SELECT start_at, end_at FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    conn.close()
    assert row == (None, "2027-02-05T17:00:00+00:00")
def test_get_campaign_by_id_returns_complete_campaign(temp_db):
    from services.campaigns import get_campaign_by_id

    campaign = get_campaign_by_id("nigerian_musicians")

    assert campaign is not None
    assert campaign["id"] == "nigerian_musicians"
    assert campaign["name"] == "Nigerian Musicians"
    assert "description" in campaign
    assert "country" in campaign
    assert "geographic_scope" in campaign
    assert "topic" in campaign
    assert "task_types" in campaign
    assert "start_at" in campaign
    assert "end_at" in campaign
    assert "revision" in campaign


def test_get_campaign_by_id_returns_none_for_missing_campaign(temp_db):
    from services.campaigns import get_campaign_by_id

    assert get_campaign_by_id("campaign_that_does_not_exist") is None