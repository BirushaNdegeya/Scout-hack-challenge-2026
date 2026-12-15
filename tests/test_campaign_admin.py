import re
import sqlite3

import pytest

from services.cache_service import (
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    save_tasks,
)
from database.seed_campaigns import seed_campaigns
from services.campaigns import (
    create_campaign,
    update_campaign,
    validate_campaign_configuration,
)


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setenv("CAMPAIGN_MAINTAINERS", "Trusted Editor")
    seed_campaigns()
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def sign_in(client, username):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "editcount": 10,
            "editcount_site": "wikidata",
        }


def _csrf_token(client):
    with client.session_transaction() as session:
        return session["campaign_manage_csrf"]


def test_campaign_management_requires_an_authorized_maintainer(client):
    anonymous = client.get("/campaigns/manage")
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].startswith("/auth/login")
    assert client.get("/campaigns/manage/new").status_code == 302

    sign_in(client, "Regular Editor")
    assert client.get("/campaigns/manage").status_code == 403
    assert client.get("/campaigns/manage/new").status_code == 403
    assert client.get("/campaigns/manage/nigerian_musicians/edit").status_code == 403
    assert client.get(
        "/campaigns/manage/nigerian_musicians/preview"
    ).status_code == 403
    assert client.get("/campaigns").status_code == 200


def test_campaign_management_routes_use_their_own_blueprint(client):
    import app as flask_app

    assert "campaign_management" in flask_app.app.blueprints
    management_endpoints = {
        rule.endpoint
        for rule in flask_app.app.url_map.iter_rules()
        if rule.rule.startswith("/campaigns/manage")
    }
    assert management_endpoints == {
        "campaign_management.manage_campaigns",
        "campaign_management.campaign_analytics_dashboard",
        "campaign_management.export_campaign_analytics",
        "campaign_management.create_campaign_form",
        "campaign_management.edit_campaign",
        "campaign_management.preview_campaign",
        "campaign_management.change_campaign_publication",
        "campaign_management.campaign_tasks_preview",
    }
    public_detail_endpoints = {
        rule.endpoint
        for rule in flask_app.app.url_map.iter_rules()
        if rule.rule == "/campaigns/<campaign_id>"
    }
    assert public_detail_endpoints == {"campaign_detail"}


def test_maintainer_can_unpublish_and_republish_without_losing_campaign_history(
    client, temp_db,
):
    sign_in(client, "trusted editor")
    manage_page = client.get("/campaigns/manage")

    assert manage_page.status_code == 200
    assert b"Unpublish" in manage_page.data
    assert b'id="publicationConfirmDialog"' in manage_page.data
    assert b"Review before publishing" in manage_page.data
    assert b"public campaigns page and its detail page" in manage_page.data
    assert b"Cancel" in manage_page.data
    assert b"Confirm publication" in manage_page.data
    assert b"Unavailable" in manage_page.data

    csrf_token = _csrf_token(client)
    campaign_id = "nigerian_musicians"
    initial_public_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id in initial_public_ids

    response = client.post(
        f"/campaigns/manage/{campaign_id}/publication",
        data={"csrf_token": csrf_token, "published": "0"},
    )
    assert response.status_code == 302

    public_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id not in public_ids
    assert client.get(f"/campaigns/{campaign_id}").status_code == 404
    assert client.get(f"/api/tasks/campaign/{campaign_id}").status_code == 404

    hidden_manage_page = client.get("/campaigns/manage")
    assert b"Nigerian Musicians" in hidden_manage_page.data
    assert b"unpublished" in hidden_manage_page.data
    assert b"Republish" in hidden_manage_page.data
    preview = client.get(f"/campaigns/manage/{campaign_id}/preview")
    assert preview.status_code == 200
    assert b"Preview only" in preview.data
    assert preview.headers["X-Robots-Tag"].startswith("noindex")

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT is_published FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    task_types = conn.execute(
        "SELECT task_type FROM campaign_task_types "
        "WHERE campaign_id = ? ORDER BY position",
        (campaign_id,),
    ).fetchall()
    history = conn.execute(
        "SELECT action, actor_username FROM campaign_publication_history "
        "WHERE campaign_id = ? ORDER BY id",
        (campaign_id,),
    ).fetchall()
    conn.close()
    assert campaign == (0,)
    assert [row[0] for row in task_types] == [
        "missing_genre",
        "missing_birthdate",
    ]
    assert history == [("unpublished", "trusted editor")]

    republish = client.post(
        f"/campaigns/manage/{campaign_id}/publication",
        data={"csrf_token": csrf_token, "published": "1"},
    )
    assert republish.status_code == 302
    restored_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id in restored_ids

    conn = sqlite3.connect(temp_db)
    history = conn.execute(
        "SELECT action, actor_username FROM campaign_publication_history "
        "WHERE campaign_id = ? ORDER BY id",
        (campaign_id,),
    ).fetchall()
    conn.close()
    assert history == [
        ("unpublished", "trusted editor"),
        ("published", "trusted editor"),
    ]


def test_maintainer_sees_cached_task_estimate_with_staleness_note(client):
    sign_in(client, "Trusted Editor")
    task = {
        "qid": "Q900001",
        "label": "Cached musician",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_genre",
        "message": "Missing genre",
        "action": "Add a sourced genre",
        "property": "Genre",
        "difficulty": "intermediate",
        "wikidataUrl": "https://www.wikidata.org/entity/Q900001",
    }
    save_tasks([task])
    key = make_search_key("Nigeria", "musicians", "missing_genre")
    link_combo_tasks(key, get_task_ids([task]))

    response = client.get("/campaigns/manage")

    assert response.status_code == 200
    assert b"About 1 available task" in response.data
    assert b"cached estimate; counts may change as Scout refreshes Wikidata" in response.data


def test_campaign_dashboard_shows_empty_state_and_create_action(client, temp_db):
    sign_in(client, "Trusted Editor")
    conn = sqlite3.connect(temp_db)
    conn.execute("DELETE FROM campaign_task_types")
    conn.execute("DELETE FROM campaigns")
    conn.commit()
    conn.close()

    response = client.get("/campaigns/manage")

    assert response.status_code == 200
    assert b"No campaigns yet" in response.data
    assert b"Create your first campaign" in response.data
    assert b"/campaigns/manage/new" in response.data
    assert b"0 campaigns managed" in response.data


def test_campaign_dashboard_shows_persistent_campaign_metadata_and_loading_state(client):
    sign_in(client, "Trusted Editor")

    response = client.get("/campaigns/manage")

    assert response.status_code == 200
    assert b"Country or region" in response.data
    assert b"Nigeria" in response.data
    assert b"Topic" in response.data
    assert b"Last updated" in response.data
    assert b'data-loading-label="Updating' in response.data
    assert b"aria-busy" in response.data
    assert b"Edit campaign" in response.data
    assert b"Create campaign" in response.data


def test_publication_change_rejects_invalid_csrf_and_invalid_state(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage")
    csrf_token = _csrf_token(client)

    invalid_csrf = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"csrf_token": "wrong-token", "published": "0"},
    )
    invalid_state = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"csrf_token": csrf_token, "published": "yes"},
    )

    assert invalid_csrf.status_code == 400
    assert invalid_state.status_code == 400
    assert any(
        campaign["id"] == "nigerian_musicians"
        for campaign in client.get("/api/tasks/campaigns").get_json()
    )


def test_campaign_management_requires_csrf_token(client):
    sign_in(client, "Trusted Editor")
    page = client.get("/campaigns/manage")
    assert re.search(rb'name="csrf_token" value="[^"]+"', page.data)

    response = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"published": "0"},
    )
    assert response.status_code == 400


def test_maintainer_can_save_a_private_campaign_draft(client, temp_db):
    sign_in(client, "Trusted Editor")
    form = client.get("/campaigns/manage/new")

    assert form.status_code == 200
    assert b"Save as draft" in form.data
    assert b"private draft" in form.data
    assert b"Campaign details" in form.data
    assert b"Scope and topic" in form.data
    assert b"Task types" in form.data
    assert b"Campaign banner" in form.data
    assert b'aria-describedby="campaign-country-help"' in form.data
    assert b"Recommended banner size: 1200 x 400 pixels (3:1)." in form.data
    assert b'name="start_date" type="date"' in form.data
    assert b'name="end_date" type="date"' in form.data

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "New Draft Campaign",
            "description": "A draft campaign for Nigerian musicians.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "start_date": "2026-01-01",
            "end_date": "9999-12-31",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/example.png",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Draft saved: New Draft Campaign" in response.data
    assert b"Campaign dashboard" in response.data
    assert b"id=\"campaign-new_draft_campaign\"" in response.data
    assert b"campaign-status--draft" in response.data
    assert b"Draft" in response.data
    assert b"Publish" in response.data

    public_campaign_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert "new_draft_campaign" not in public_campaign_ids
    assert client.get("/campaigns/new_draft_campaign").status_code == 404
    assert client.get(
        "/api/tasks/campaign/new_draft_campaign"
    ).status_code == 404

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT name, is_published, image_url, start_date, end_date, "
        "updated_by, updated_at, revision, created_by, created_at "
        "FROM campaigns WHERE id = 'new_draft_campaign'"
    ).fetchone()
    task_types = conn.execute(
        "SELECT task_type FROM campaign_task_types "
        "WHERE campaign_id = 'new_draft_campaign' ORDER BY position"
    ).fetchall()
    conn.close()
    assert campaign[0:2] == (
        "New Draft Campaign",
        0,
    )
    assert campaign[2] == "https://upload.wikimedia.org/wikipedia/commons/example.png"
    assert campaign[3:5] == ("2026-01-01", "9999-12-31")
    assert campaign[5] == "Trusted Editor"
    assert campaign[6]
    assert campaign[7] == 1
    assert campaign[8] == "Trusted Editor"
    assert campaign[9]
    assert task_types == [("missing_birthdate",)]


def test_invalid_campaign_draft_is_not_persisted(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "Invalid Draft",
            "description": "This campaign should not be saved.",
            "country": "Not a real country",
            "geographic_scope": "Somewhere",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 400
    assert b"Scout recognizes" in response.data
    assert b'role="alert"' in response.data
    assert b'value="Invalid Draft"' in response.data
    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE id LIKE 'invalid_draft%'"
    ).fetchone()[0]
    conn.close()
    assert campaign_count == 0


def test_campaign_form_rejects_fields_outside_supported_configuration(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "Unsupported field campaign",
            "description": "A valid description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
            "is_published": "true",
        },
    )

    assert response.status_code == 400
    assert b"Unsupported campaign field" in response.data
    assert b"is_published" in response.data


def test_maintainer_can_edit_campaign_and_changes_are_public(client, temp_db):
    sign_in(client, "Trusted Editor")
    edit_page = client.get("/campaigns/manage/nigerian_musicians/edit")

    assert edit_page.status_code == 200
    assert b'name="revision" value="1"' in edit_page.data
    assert b"Task types" in edit_page.data

    response = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={
            "csrf_token": _csrf_token(client),
            "revision": "1",
            "name": "Nigerian Musicians - updated",
            "description": "Updated campaign description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "start_date": "2020-01-01",
            "end_date": "9999-12-31",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/example.png",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 302
    public_campaign = next(
        campaign
        for campaign in client.get("/api/tasks/campaigns").get_json()
        if campaign["id"] == "nigerian_musicians"
    )
    assert public_campaign["name"] == "Nigerian Musicians - updated"
    assert public_campaign["image_url"] == (
        "https://upload.wikimedia.org/wikipedia/commons/example.png"
    )
    assert public_campaign["start_date"] == "2020-01-01"
    assert public_campaign["end_date"] == "9999-12-31"
    detail_page = client.get("/campaigns/nigerian_musicians")
    assert b"Nigerian Musicians - updated" in detail_page.data
    assert b'class="campaign-image"' in detail_page.data
    assert b"src=\"https://upload.wikimedia.org/wikipedia/commons/example.png\"" in detail_page.data
    manage_page = client.get("/campaigns/manage")
    assert b"Last updated" in manage_page.data
    assert b"Trusted Editor" in manage_page.data

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT description, image_url, updated_by, updated_at, revision "
        "FROM campaigns WHERE id = 'nigerian_musicians'"
    ).fetchone()
    task_types = conn.execute(
        "SELECT task_type FROM campaign_task_types "
        "WHERE campaign_id = 'nigerian_musicians' ORDER BY position"
    ).fetchall()
    conn.close()
    assert campaign[0] == "Updated campaign description."
    assert campaign[1] == "https://upload.wikimedia.org/wikipedia/commons/example.png"
    assert campaign[2] == "Trusted Editor"
    assert campaign[3]
    assert campaign[4] == 2
    assert task_types == [("missing_birthdate",)]


def test_campaign_edit_rejects_stale_revision_without_overwriting(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")
    csrf_token = _csrf_token(client)
    original_changes = {
        "csrf_token": csrf_token,
        "revision": "1",
        "name": "First saved name",
        "description": "First saved description.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }

    first_save = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data=original_changes,
    )
    stale_save = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={**original_changes, "name": "Stale edit"},
    )

    assert first_save.status_code == 302
    assert stale_save.status_code == 409
    assert b"Your changes were not saved" in stale_save.data
    public_campaign = next(
        campaign
        for campaign in client.get("/api/tasks/campaigns").get_json()
        if campaign["id"] == "nigerian_musicians"
    )
    assert public_campaign["name"] == "First saved name"


def test_campaign_preview_is_private_unindexed_and_uses_public_presentation(client):
    sign_in(client, "Trusted Editor")

    response = client.get("/campaigns/manage/nigerian_musicians/preview")

    assert response.status_code == 200
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow, noarchive"
    assert b'<meta name="robots" content="noindex, nofollow, noarchive">' in response.data
    assert b"class=\"campaign-image-fallback\"" in response.data
    assert b"Campaign filters" in response.data
    assert b"Illustrative sample" in response.data
    assert b"task-list" in response.data
    assert b"Preview only" in response.data


def test_campaign_preview_shows_unsaved_changes_without_persisting(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")
    csrf_token = _csrf_token(client)

    response = client.post(
        "/campaigns/manage/nigerian_musicians/preview",
        data={
            "csrf_token": csrf_token,
            "revision": "1",
            "name": "Preview-only campaign name",
            "description": "Preview-only description.",
            "country": "Nigeria",
            "geographic_scope": "Northern Nigeria",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/preview.png",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 200
    assert response.headers["X-Robots-Tag"].startswith("noindex")
    assert b"Preview-only campaign name" in response.data
    assert b"Northern Nigeria" in response.data
    assert b"src=\"https://upload.wikimedia.org/wikipedia/commons/preview.png\"" in response.data
    assert b"Date of birth" in response.data

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT name, description, image_url FROM campaigns "
        "WHERE id = 'nigerian_musicians'"
    ).fetchone()
    conn.close()
    assert campaign == (
        "Nigerian Musicians",
        "Help document Nigerian musicians by adding missing birth dates and music genres.",
        None,
    )


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"country": "Not a real country"}, b"Scout recognizes"),
        ({"topic": "unknown_topic"}, b"apply to the selected topic"),
        ({"task_types": []}, b"Select at least one task type"),
        (
            {"image_url": "http://upload.wikimedia.org/example.jpg"},
            b"direct HTTPS JPG",
        ),
        (
            {"image_url": "https://images.example.com/campaign.jpg"},
            b"direct HTTPS JPG",
        ),
        (
            {"image_url": "https://upload.wikimedia.org/example.svg"},
            b"direct HTTPS JPG",
        ),
    ],
)
def test_invalid_campaign_edits_are_not_saved(client, updates, message):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")
    values = {
        "csrf_token": _csrf_token(client),
        "revision": "1",
        "name": "Changed name",
        "description": "Changed description.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    values.update(updates)

    response = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data=values,
    )

    assert response.status_code == 400
    assert message in response.data
    public_campaign = next(
        campaign
        for campaign in client.get("/api/tasks/campaigns").get_json()
        if campaign["id"] == "nigerian_musicians"
    )
    assert public_campaign["name"] == "Nigerian Musicians"


def test_campaign_update_validation_rejects_duplicate_task_types():
    with pytest.raises(ValueError, match="only be selected once"):
        validate_campaign_configuration({
            "name": "Valid campaign",
            "description": "A valid description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate", "missing_birthdate"],
        })


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"unexpected": "value"}, "Unsupported campaign field"),
        ({"name": "x" * 121}, "120 characters or fewer"),
        ({"topic": "all"}, "Choose a supported campaign topic"),
        ({"task_types": ["unknown_task"]}, "Unknown task type"),
        (
            {"topic": "writers", "task_types": ["missing_genre"]},
            "do not apply to the selected topic",
        ),
        ({"start_date": "2026-02-30"}, "valid date"),
        (
            {"start_date": "2026-12-31", "end_date": "2026-12-30"},
            "on or after start date",
        ),
    ],
)
def test_campaign_configuration_rejects_unsupported_values(updates, message):
    values = {
        "name": "Valid campaign",
        "description": "A valid description.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    values.update(updates)

    with pytest.raises(ValueError, match=message):
        validate_campaign_configuration(values)


def test_campaign_data_layer_validates_create_and_update_inputs(client, temp_db):
    valid_changes = {
        "name": "Validated service campaign",
        "description": "A valid description.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    with pytest.raises(ValueError, match="Unsupported campaign field"):
        create_campaign({**valid_changes, "unexpected": True}, "Trusted Editor")

    with pytest.raises(ValueError, match="Unknown task type"):
        update_campaign(
            "nigerian_musicians",
            1,
            {**valid_changes, "task_types": ["unknown_task"]},
            "Trusted Editor",
        )

    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE id LIKE 'validated_service_campaign%'"
    ).fetchone()[0]
    revision = conn.execute(
        "SELECT revision FROM campaigns WHERE id = 'nigerian_musicians'"
    ).fetchone()[0]
    conn.close()
    assert campaign_count == 0
    assert revision == 1
