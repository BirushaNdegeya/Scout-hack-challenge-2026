import sqlite3

import pytest

from database import campaigns as campaign_data
from database.campaigns import CampaignDataError


def _changes(name="Data Layer Campaign"):
    return {
        "name": name,
        "description": "A test campaign.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "image_url": None,
        "task_types": ["missing_birthdate", "missing_description"],
    }


def test_campaign_data_layer_supports_create_read_list_update_and_state_changes(
    temp_db,
):
    campaign_id = campaign_data.create_campaign_record(
        _changes(),
        creator="Data Layer Tester",
        created_at="2026-01-01T00:00:00+00:00",
    )
    assert campaign_id == "data_layer_campaign"
    assert campaign_data.get_campaign_record(campaign_id) is None

    draft = campaign_data.get_campaign_record(
        campaign_id,
        include_unpublished=True,
    )
    assert draft["status"] == "draft"
    assert draft["created_at"] == "2026-01-01T00:00:00+00:00"
    assert draft["created_by"] == "Data Layer Tester"
    assert draft["task_types"] == [
        "missing_birthdate",
        "missing_description",
    ]
    assert campaign_data.list_campaign_records() == []
    assert campaign_data.list_campaign_records(include_unpublished=True) == [draft]

    update_result = campaign_data.update_campaign_record(
        campaign_id,
        expected_revision=1,
        changes=_changes("Updated Data Layer Campaign"),
        updater="Second Editor",
        updated_at="2026-01-02T00:00:00+00:00",
    )
    assert update_result == {
        "status": "updated",
        "updated_at": "2026-01-02T00:00:00+00:00",
        "revision": 2,
    }
    updated = campaign_data.get_campaign_record(
        campaign_id,
        include_unpublished=True,
    )
    assert updated["created_at"] == "2026-01-01T00:00:00+00:00"
    assert updated["created_by"] == "Data Layer Tester"
    assert updated["updated_at"] == "2026-01-02T00:00:00+00:00"
    assert updated["updated_by"] == "Second Editor"
    assert updated["revision"] == 2
    assert campaign_data.update_campaign_record(
        campaign_id,
        expected_revision=1,
        changes=_changes(),
        updater="Stale Editor",
        updated_at="2026-01-03T00:00:00+00:00",
    ) == {"status": "stale"}

    assert campaign_data.set_campaign_publication_state(
        campaign_id,
        published=True,
        actor_username="Publisher",
        changed_at="2026-01-04T00:00:00+00:00",
    ) == {"is_published": True, "changed": True}
    assert campaign_data.set_campaign_publication_state(
        campaign_id,
        published=True,
        actor_username="Publisher",
        changed_at="2026-01-05T00:00:00+00:00",
    ) == {"is_published": True, "changed": False}
    assert campaign_data.get_campaign_record(campaign_id)["name"] == (
        "Updated Data Layer Campaign"
    )

    assert campaign_data.set_campaign_publication_state(
        campaign_id,
        published=False,
        actor_username="Publisher",
        changed_at="2026-01-06T00:00:00+00:00",
    ) == {"is_published": False, "changed": True}
    assert campaign_data.list_campaign_records() == []
    assert [
        row["action"]
        for row in campaign_data.list_campaign_publication_history()
    ] == ["unpublished", "published"]
    assert campaign_data.set_campaign_publication_state(
        "missing-campaign",
        published=True,
        actor_username="Publisher",
        changed_at="2026-01-07T00:00:00+00:00",
    ) is None


def test_campaign_data_layer_uses_campaign_ids_as_values(temp_db):
    campaign_id = campaign_data.create_campaign_record(
        _changes(),
        creator="Data Layer Tester",
        created_at="2026-01-01T00:00:00+00:00",
    )

    assert campaign_data.get_campaign_record(
        f"{campaign_id}' OR 1=1 --",
        include_unpublished=True,
    ) is None
    assert campaign_data.update_campaign_record(
        f"{campaign_id}' OR 1=1 --",
        expected_revision=1,
        changes=_changes("Should Not Update"),
        updater="Attacker",
        updated_at="2026-01-02T00:00:00+00:00",
    ) is None
    assert len(campaign_data.list_campaign_records(include_unpublished=True)) == 1


def test_campaign_data_layer_wraps_database_errors(monkeypatch):
    def fail_schema():
        raise sqlite3.OperationalError("database unavailable")

    monkeypatch.setattr(campaign_data, "ensure_schema", fail_schema)

    with pytest.raises(CampaignDataError, match="Failed to read campaign data") as exc:
        campaign_data.list_campaign_records()

    assert isinstance(exc.value.__cause__, sqlite3.OperationalError)
