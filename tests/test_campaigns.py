import json
import sqlite3
from pathlib import Path

from database.seed_campaigns import seed_campaigns
from database.campaigns import create_campaign_record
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


def test_campaign_import_preserves_maintainer_edits(temp_db):
    campaigns = get_campaigns()
    campaign = campaigns[0]
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET name = ?, description = ? WHERE id = ?",
        ("Maintainer version", "A maintainer-edited description.", campaign["id"]),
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

    edited = next(
        item for item in get_campaigns() if item["id"] == campaign["id"]
    )
    assert edited["name"] == "Maintainer version"
    assert edited["description"] == "A maintainer-edited description."
    assert edited["task_types"] == ["missing_birthdate"]


def test_public_listing_does_not_seed_when_only_drafts_exist(temp_db):
    create_campaign_record(
        {
            "name": "Private Draft",
            "description": "A private campaign draft.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "image_url": None,
            "task_types": ["missing_birthdate"],
        },
        creator="Maintainer",
        created_at="2026-01-01T00:00:00+00:00",
    )

    assert get_campaigns() == []
    assert [
        campaign["id"]
        for campaign in get_campaigns(include_unpublished=True)
    ] == ["private_draft"]
