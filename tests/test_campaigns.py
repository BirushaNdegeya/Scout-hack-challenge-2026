import json
import sqlite3
from pathlib import Path

from database.seed_campaigns import seed_campaigns
from services.campaigns import get_campaigns, publish_campaign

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
    
def test_draft_campaign_can_be_published_with_publisher_metadata(temp_db):    
    get_campaigns()
    result = publish_campaign("politicians_cleanup", "Example")

    assert result["id"] == "politicians_cleanup"
    assert result["status"] == "published"
    assert result["published_by"] == "Example"
    assert result["published_at"]

    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        """
        SELECT status, published_by, published_at
        FROM campaigns
        WHERE id = ?
        """,
        ("politicians_cleanup",),
    ).fetchone()
    conn.close()

    assert row[0] == "published"
    assert row[1] == "Example"
    assert row[2] == result["published_at"]
