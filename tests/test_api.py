from datetime import date, datetime, timedelta, timezone
import sqlite3

import pytest
import requests

from routes import tasks as tasks_routes
import utils.fetcher as fetcher
from services.cache_service import (
    SEARCH_TTL_SECONDS,
    count_refresh_requests,
    get_cached_search,
    get_task_ids,
    link_combo_tasks,
    make_direct_search_key,
    make_search_key,
    save_search,
    save_tasks,
)
from services.visit_service import get_visit_map, record_visit
from utils.fetcher import FetchError


def make_task(qid="Q1", label="Test Person", difficulty="beginner",
              task_type="missing_birthdate", **overrides):
    task = {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": "Missing date of birth",
        "action": "Find and add a valid birth date",
        "property": "Date of Birth (P569)",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": difficulty,
        "hint": "try obituaries",
        "fetchedAt": None,
    }
    task.update(overrides)
    return task


def seed_pool(tasks, country="Nigeria", topic="musicians", task_type="missing_birthdate"):
    save_tasks(tasks)
    key = make_search_key(country, topic, task_type)
    link_combo_tasks(key, get_task_ids(tasks))
    return key


def fail_direct_query(*args, **kwargs):
    raise FetchError("Use the local task pool for this test")


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    # Validation must not reach the live Wikidata API in unit tests.
    monkeypatch.setattr(
        tasks_routes,
        "filter_open_tasks",
        lambda tasks, memoized=False: (list(tasks), []),
    )
    with flask_app.app.test_client() as c:
        yield c


# ================= COUNTRIES ENDPOINT =================

def test_countries_returns_seed_with_africa_first(client, monkeypatch):
    from services import country_service

    def unavailable(query):
        raise AssertionError("country requests must never query WDQS")

    monkeypatch.setattr(country_service, "run_query", unavailable)

    res = client.get("/api/tasks/countries")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, list)
    assert body[0]["qid"] == "Q15"
    assert any(c["qid"] == "Q1033" and c["iso2"] == "NG" for c in body)


def test_countries_endpoint_exposes_cached_regions(client, temp_db):
    from database.db import ensure_schema

    ensure_schema()
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "INSERT INTO countries (qid, name, iso2) VALUES ('Q148', 'China', 'CN')"
    )
    conn.execute(
        """
        INSERT INTO country_regions (country_qid, region_qid)
        VALUES ('Q148', 'Q48')
        """
    )
    conn.commit()
    conn.close()

    response = client.get("/api/tasks/countries")
    body = response.get_json()

    assert response.status_code == 200
    assert body[0]["qid"] == "Q15"
    assert {
        "qid": "Q48",
        "name": "Asia",
        "iso2": None,
        "kind": "region",
    } in body
    assert {"qid": "Q148", "name": "China", "iso2": "CN"} in body


def test_topics_endpoint_exposes_catalog_metadata(client):
    from services.property_catalog import TOPICS, topic_metadata

    response = client.get("/api/tasks/topics")
    body = response.get_json()

    assert response.status_code == 200
    assert body == topic_metadata()
    assert {topic["key"] for topic in body} == set(TOPICS)
    assert all(topic["description"] and topic["entity_types"] for topic in body)


def test_all_filter_defaults_serve_the_pool(client, monkeypatch):
    tasks = [{
        "qid": "Q77",
        "label": "Global Writer",
        "country": "All countries",
        "topic": "writers",
        "taskType": "missing_birthdate",
        "message": "Missing date of birth",
        "action": "Add a date",
        "property": "Date of Birth (P569)",
        "difficulty": "beginner",
        "wikidataUrl": "http://www.wikidata.org/entity/Q77",
    }]
    seed_pool(tasks, country="All countries", topic="all", task_type="any")

    response = client.get("/api/tasks/?meta=1")
    body = response.get_json()

    assert response.status_code == 200
    assert body["total"] == 1
    assert body["tasks"][0]["country"] == "All countries"
    assert body["tasks"][0]["topic"] == "writers"
    assert body["tasks"][0]["taskType"] == "missing_birthdate"


# ================= TASKS ENDPOINT — FORMAT =================

def test_tasks_response_is_paged(client, temp_db):

    seed_pool([make_task()])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, dict)
    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["qid"] == "Q1"
    assert body["tasks"][0]["hint"] is not None
    assert "fetchedAt" in body["tasks"][0]


def test_direct_search_reuses_successful_result_cache(client, monkeypatch):
    tasks = [
        make_task(qid="Q2", label="Zulu"),
        make_task(qid="Q1", label="Alpha"),
    ]
    calls = []

    def direct_query(resolved, topic, task_type, limit):
        calls.append((resolved["name"], topic, task_type, limit))
        return tasks

    monkeypatch.setattr(tasks_routes, "_query_wikidata", direct_query)
    url = (
        "/api/tasks/?country=nigeria&topic=musicians"
        "&type=missing_birthdate&sort=title"
    )

    first = client.get(url)
    second = client.get(url)

    assert first.status_code == second.status_code == 200
    assert calls == [("Nigeria", "musicians", "missing_birthdate", 20)]
    assert second.headers["X-Scout-Cache"] == "hit"
    assert [task["qid"] for task in second.get_json()["tasks"]] == ["Q1", "Q2"]


def test_stale_direct_result_is_refreshed_without_overwriting_on_failure(
    client,
    monkeypatch,
):
    key = make_direct_search_key(
        "Nigeria", "musicians", "missing_birthdate", None, 20
    )
    stale_tasks = [make_task(qid="Q-old")]
    stale_time = (
        datetime.now(timezone.utc)
        - timedelta(seconds=SEARCH_TTL_SECONDS + 60)
    ).isoformat()
    save_search(key, stale_tasks, fetched_at=stale_time)
    calls = []

    def fail_then_succeed(resolved, topic, task_type, limit):
        calls.append(True)
        if len(calls) == 1:
            raise FetchError("WDQS temporarily unavailable")
        return [make_task(qid="Q-new")]

    monkeypatch.setattr(tasks_routes, "_query_wikidata", fail_then_succeed)
    url = (
        "/api/tasks/?country=nigeria&topic=musicians"
        "&type=missing_birthdate"
    )

    failed_refresh = client.get(url)
    assert failed_refresh.status_code == 200
    assert get_cached_search(key, max_age_seconds=None) == stale_tasks

    refreshed = client.get(url)
    assert refreshed.status_code == 200
    assert [task["qid"] for task in refreshed.get_json()["tasks"]] == ["Q-new"]
    assert get_cached_search(key, max_age_seconds=None) == [make_task(qid="Q-new")]
    assert len(calls) == 2


def test_tasks_meta_response(client, temp_db):

    seed_pool([make_task(qid=f"Q{i}") for i in range(25)])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&meta=1")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, dict)
    assert body["total"] == 25
    assert body["limit"] == 20
    assert body["cursor"] is None
    assert len(body["tasks"]) == 20
    assert body["nextCursor"] is not None


def test_tasks_keyset_pagination(client, temp_db):

    seed_pool([make_task(qid=f"Q{i}") for i in range(25)])

    first = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&meta=1&limit=10"
    ).get_json()
    second = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        f"&meta=1&limit=10&cursor={first['nextCursor']}"
    ).get_json()

    assert len(first["tasks"]) == 10
    assert len(second["tasks"]) == 10
    assert second["cursor"] == first["nextCursor"]
    assert not ({t["qid"] for t in first["tasks"]} &
                {t["qid"] for t in second["tasks"]})


@pytest.mark.parametrize(
    ("difficulty", "expected_qid"),
    [
        ("beginner", "Q1"),
        ("intermediate", "Q2"),
        ("general", "Q3"),
    ],
)
def test_tasks_difficulty_filter(
    client,
    temp_db,
    monkeypatch,
    difficulty,
    expected_qid,
):
    seed_pool([
        make_task(qid="Q1", difficulty="beginner"),
        make_task(qid="Q2", difficulty="intermediate"),
        make_task(qid="Q3", difficulty="general"),
    ])
    monkeypatch.setattr(
        tasks_routes,
        "_query_wikidata",
        fail_direct_query,
    )

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        f"&difficulty={difficulty}&meta=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert body["total"] == 1
    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["qid"] == expected_qid
    assert body["tasks"][0]["difficulty"] == difficulty


def test_tasks_difficulty_filter_paginates_matching_results(client, temp_db, monkeypatch):
    seed_pool([
        make_task(
            qid=f"Q{i}",
            difficulty="general" if i % 2 == 0 else "beginner",
        )
        for i in range(1, 25)
    ])
    monkeypatch.setattr(
        tasks_routes,
        "_query_wikidata",
        fail_direct_query,
    )

    url = (
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&difficulty=general&meta=1&limit=5"
    )
    first = client.get(url).get_json()
    second = client.get(
        url + f"&cursor={first['nextCursor']}"
    ).get_json()

    assert first["total"] == 12
    assert len(first["tasks"]) == len(second["tasks"]) == 5
    assert all(task["difficulty"] == "general" for task in first["tasks"] + second["tasks"])
    assert not ({task["qid"] for task in first["tasks"]} &
                {task["qid"] for task in second["tasks"]})


def test_tasks_sort_by_title_uses_stable_qid_fallback(
    client,
    temp_db,
    monkeypatch,
):
    seed_pool([
        make_task(qid="Q10", label="Zulu", difficulty="general"),
        make_task(qid="Q2", label="Alpha", difficulty="general"),
        make_task(qid="Q6", label=None, difficulty="general"),
        make_task(qid="Q5", label="", difficulty="general"),
        make_task(qid="Q1", label="Aardvark", difficulty="beginner"),
    ])
    monkeypatch.setattr(tasks_routes, "_query_wikidata", fail_direct_query)

    response = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&difficulty=general&sort=title"
    )

    assert response.status_code == 200
    assert [task["qid"] for task in response.get_json()["tasks"]] == [
        "Q2",
        "Q10",
        "Q5",
        "Q6",
    ]


def test_tasks_sort_by_difficulty_and_freshness(client, temp_db, monkeypatch):
    seed_pool([
        make_task(qid="Q4", difficulty=None),
        make_task(qid="Q3", difficulty="intermediate"),
        make_task(qid="Q2", difficulty="general"),
        make_task(qid="Q1", difficulty="beginner"),
    ])
    conn = sqlite3.connect(temp_db)
    conn.executemany(
        "UPDATE tasks SET fetched_at = ? WHERE qid = ?",
        [
            ("2026-01-01T00:00:00+00:00", "Q1"),
            ("2026-02-01T00:00:00+00:00", "Q2"),
            ("2026-02-01T00:00:00+00:00", "Q3"),
            (None, "Q4"),
        ],
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(tasks_routes, "_query_wikidata", fail_direct_query)

    by_difficulty = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&sort=difficulty"
    ).get_json()
    by_freshness = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&sort=freshness"
    ).get_json()

    assert [task["qid"] for task in by_difficulty["tasks"]] == [
        "Q1",
        "Q3",
        "Q2",
        "Q4",
    ]
    assert [task["qid"] for task in by_freshness["tasks"]] == [
        "Q2",
        "Q3",
        "Q1",
        "Q4",
    ]


def test_task_finder_exposes_difficulty_filter(client):
    response = client.get("/")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert '<label for="difficulty">Difficulty</label>' in html
    assert '<option value="beginner">Beginner</option>' in html
    assert '<option value="intermediate">Intermediate</option>' in html
    assert '<option value="general">Difficult</option>' in html
    assert 'params.set("difficulty", difficulty)' in html
    assert 'general: "Difficult"' in html
    assert '<label for="sort">Sort by</label>' in html
    assert '<option value="title">Task title (A-Z)</option>' in html
    assert '<option value="difficulty">Difficulty (easiest first)</option>' in html
    assert 'params.set("sort", sort)' in html


# ================= TASKS ENDPOINT — ERRORS =================

def test_tasks_unknown_country_is_400(client):

    res = client.get("/api/tasks/?country=atlantis")

    assert res.status_code == 400
    assert "Unknown country" in res.get_json()["error"]


def test_tasks_unknown_country_no_trailing_slash(client):

    res = client.get("/api/tasks?country=atlantis")

    assert res.status_code == 400


def test_tasks_invalid_difficulty_is_400(client):

    res = client.get("/api/tasks/?difficulty=impossible")

    assert res.status_code == 400


def test_tasks_invalid_sort_is_400(client):
    response = client.get("/api/tasks/?sort=unrecognized")

    assert response.status_code == 400
    assert "Unknown sort" in response.get_json()["error"]


def test_tasks_invalid_limit_is_400(client):

    res = client.get("/api/tasks/?limit=9999")

    assert res.status_code == 400


def test_tasks_unknown_topic_is_400(client):

    res = client.get("/api/tasks/?topic=chefs")

    assert res.status_code == 400
    assert "Unknown topic" in res.get_json()["error"]


def test_tasks_rejects_a_property_outside_its_topic(client):

    res = client.get(
        "/api/tasks/?country=nigeria&topic=writers&type=missing_genre"
    )

    assert res.status_code == 400
    assert "does not apply" in res.get_json()["error"]


# ================= LIVE QUERIES (mocked WDQS) =================

def test_live_request_queues_a_background_refresh(client, temp_db):

    res = client.get(
        "/api/tasks/?country=tanzania&topic=writers&type=missing_description&live=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert res.headers["X-Scout-Cache"] == "queued"
    assert body["discovering"] is True
    assert count_refresh_requests() >= 1


def test_first_narrow_visit_queues_refresh_without_wdqs(client, monkeypatch):

    def failing(q):
        raise AssertionError("page loads must never run SPARQL")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get(
        "/api/tasks/?country=tanzania&topic=writers&type=missing_description"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert body["tasks"] == []
    assert body["discovering"] is True
    assert count_refresh_requests() >= 1


def test_broad_combo_with_empty_pool_queues_refresh(client, monkeypatch):

    def failing(q):
        raise AssertionError("broad combos must not run SPARQL on a page load")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get("/api/tasks/?country=all&topic=all&type=any&meta=1")
    body = res.get_json()

    assert res.status_code == 200
    assert body["tasks"] == []
    assert body["discovering"] is True
    assert count_refresh_requests() >= 1


def test_broad_combo_pages_from_the_pool_without_wdqs(client, monkeypatch):

    seed_pool(
        [make_task(qid=f"Q{i}") for i in range(1, 4)],
        country="All countries", topic="all", task_type="any",
    )

    def failing(q):
        raise AssertionError("broad page loads must never query WDQS")

    monkeypatch.setattr(fetcher, "run_query", failing)

    first = client.get("/api/tasks/?country=all&topic=all&type=any&meta=1&limit=2")
    second = client.get(
        "/api/tasks/?country=all&topic=all&type=any&meta=1&limit=2"
        f"&cursor={first.get_json()['nextCursor']}"
    )
    body = first.get_json()

    assert first.status_code == 200
    assert body["limit"] == 2
    assert len(body["tasks"]) == 2
    assert body["total"] == 3
    assert body["sampled"] is True
    assert len(second.get_json()["tasks"]) == 1
    assert not ({t["qid"] for t in body["tasks"]} &
                {t["qid"] for t in second.get_json()["tasks"]})


def test_live_request_does_not_run_wdqs_on_the_page_load(client, monkeypatch):

    seed_pool([make_task(qid="Q9")])

    def failing(q):
        raise AssertionError("live=1 must queue a refresh, not query WDQS inline")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&live=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert res.headers["X-Scout-Cache"] == "queued"
    assert body["discovering"] is True
    assert [task["qid"] for task in body["tasks"]] == ["Q9"]


def test_tasks_rejects_a_limit_over_20(client, temp_db):

    seed_pool([make_task(qid=f"Q{i}") for i in range(3)])

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&limit=100"
    )

    assert res.status_code == 400
    assert "limit must be between 1 and 20" in res.get_json()["error"]


def test_live_failure_does_not_break_the_page(client, monkeypatch):

    seed_pool([make_task(qid="Q8")])

    def failing(q):
        raise FetchError("WDQS down")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&live=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert body["discovering"] is True
    assert [task["qid"] for task in body["tasks"]] == ["Q8"]


def test_default_mode_never_hits_wdqs_when_pool_is_warm(client, monkeypatch):

    seed_pool([make_task(qid="Q7")])

    def failing(q):
        raise AssertionError("live WDQS query must not happen in cache-only mode")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate")

    assert res.status_code == 200
    assert [task["qid"] for task in res.get_json()["tasks"]] == ["Q7"]


# ================= CAMPAIGNS =================

def test_campaigns_list(client):

    res = client.get("/api/tasks/campaigns")
    body = res.get_json()

    assert res.status_code == 200
    ids = {c["id"] for c in body}
    assert "nigerian_musicians" in ids
    assert "women_in_science" in ids
    assert all(c["description"] and c["geographic_scope"] for c in body)
    assert all("activity" not in campaign for campaign in body)


@pytest.mark.parametrize(
    ("query", "expected_ids"),
    [
        ("topic=musicians", ["nigerian_musicians"]),
        ("scope=Kenya", ["politicians_cleanup"]),
        ("topic=writers&scope=Ghana", ["african_writers"]),
    ],
)
def test_campaign_api_filters_by_topic_and_geographic_scope(
    client,
    query,
    expected_ids,
):
    response = client.get(f"/api/tasks/campaigns?{query}")

    assert response.status_code == 200
    assert [campaign["id"] for campaign in response.get_json()] == expected_ids


@pytest.mark.parametrize(
    ("query", "error"),
    [
        ("topic=unknown", "topic"),
        ("scope=Atlantis", "geographic scope"),
    ],
)
def test_campaign_api_rejects_unsupported_filters(client, query, error):
    response = client.get(f"/api/tasks/campaigns?{query}")

    assert response.status_code == 400
    assert error in response.get_json()["error"]


def test_campaign_page_has_shareable_validated_filter_query(client):
    response = client.get("/campaigns?topic=writers&scope=Ghana")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert '<form class="campaign-filter-form" method="get" action="/campaigns">' in html
    assert '<option value="writers" selected>Writers</option>' in html
    assert '<option value="Ghana" selected>Ghana</option>' in html
    assert "CAMPAIGN_FILTERS" in html
    assert 'params.set("scope", CAMPAIGN_FILTERS.scope)' in html


def test_campaign_page_rejects_unsupported_filter_before_rendering(client):
    response = client.get("/campaigns?scope=Atlantis")

    assert response.status_code == 400
    assert b"Unsupported campaign geographic scope filter" in response.data
    assert b'id="campaignList"' not in response.data


def test_invalid_campaign_metadata_does_not_reach_campaign_template(
    client,
    temp_db,
    monkeypatch,
):
    import app as flask_app

    client.get("/api/tasks/campaigns")
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET topic = 'unlisted_topic' "
        "WHERE id = 'nigerian_musicians'"
    )
    conn.commit()
    conn.close()
    monkeypatch.setitem(flask_app.app.config, "PROPAGATE_EXCEPTIONS", False)

    response = client.get("/campaigns")

    assert response.status_code == 500
    assert b'id="campaignList"' not in response.data


def test_campaign_schedule_status_uses_inclusive_utc_dates():
    from services.campaign_dates import campaign_schedule_status

    today = date(2026, 12, 15)

    assert campaign_schedule_status(
        "2026-12-15", "2026-12-15", today
    ) == "active"
    assert campaign_schedule_status(None, "2026-12-15", today) == "active"
    assert campaign_schedule_status(None, "2026-12-14", today) == "expired"
    assert campaign_schedule_status("2026-12-16", None, today) == "upcoming"

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        campaign_schedule_status("2026-12-15T00:00:00-05:00", None, today)


def test_campaign_api_labels_expired_and_preserves_undated_campaigns(
    client,
    temp_db,
):
    client.get("/api/tasks/campaigns")
    today = datetime.now(timezone.utc).date()
    yesterday = (today - timedelta(days=1)).isoformat()
    tomorrow = (today + timedelta(days=1)).isoformat()
    today_text = today.isoformat()

    conn = sqlite3.connect(temp_db)
    conn.executemany(
        "UPDATE campaigns SET start_date = ?, end_date = ? WHERE id = ?",
        [
            (today_text, today_text, "nigerian_musicians"),
            (None, yesterday, "african_writers"),
            (tomorrow, None, "politicians_cleanup"),
        ],
    )
    conn.commit()
    conn.close()

    campaigns = {
        campaign["id"]: campaign
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }

    assert campaigns["nigerian_musicians"]["schedule_status"] == "active"
    assert campaigns["nigerian_musicians"]["end_date"] == today_text
    assert campaigns["african_writers"]["schedule_status"] == "expired"
    assert campaigns["politicians_cleanup"]["schedule_status"] == "upcoming"
    assert campaigns["women_in_science"]["schedule_status"] == "active"
    assert campaigns["women_in_science"]["start_date"] is None
    assert campaigns["women_in_science"]["end_date"] is None


def test_campaign_listing_is_read_only_and_does_not_query_wdqs(
    client,
    monkeypatch,
):
    def fail_wdqs(*args, **kwargs):
        raise AssertionError("Campaign listings must not query WDQS")

    monkeypatch.setattr(tasks_routes, "run_query", fail_wdqs)
    monkeypatch.setattr(
        "services.contributions.requests.get",
        fail_wdqs,
    )

    page_response = client.get("/campaigns")
    api_response = client.get("/api/tasks/campaigns")

    assert page_response.status_code == 200
    assert b"<h1>Campaigns</h1>" in page_response.data
    assert api_response.status_code == 200
    assert api_response.get_json()
    assert client.post("/campaigns").status_code == 405
    assert client.post("/api/tasks/campaigns").status_code == 405


def test_campaign_listing_handles_empty_public_campaigns(client, monkeypatch):
    monkeypatch.setattr(tasks_routes, "get_campaigns", lambda: [])

    response = client.get("/api/tasks/campaigns")
    page = client.get("/campaigns")

    assert response.status_code == 200
    assert response.get_json() == []
    assert page.status_code == 200
    assert b"No campaigns are available right now." in page.data


def test_anonymous_campaign_list_does_not_fetch_contributions(client, monkeypatch):
    def fail_get(*args, **kwargs):
        raise AssertionError("Anonymous campaign listing must not query Wikidata")

    monkeypatch.setattr("services.contributions.requests.get", fail_get)

    response = client.get("/api/tasks/campaigns")

    assert response.status_code == 200
    assert all("activity" not in campaign for campaign in response.get_json())


def test_campaigns_list_reads_public_records_from_database(client, temp_db):
    initial = client.get("/api/tasks/campaigns").get_json()
    original = next(
        campaign for campaign in initial
        if campaign["id"] == "nigerian_musicians"
    )
    updated_name = "Database-backed campaign title"

    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET name = ? WHERE id = ?",
        (updated_name, original["id"]),
    )
    conn.commit()
    conn.close()

    response = client.get("/api/tasks/campaigns")
    campaigns = response.get_json()
    updated = next(
        campaign for campaign in campaigns if campaign["id"] == original["id"]
    )

    assert response.status_code == 200
    assert len(campaigns) == len(initial) == 4
    assert updated["name"] == updated_name
    assert updated["task_types"] == original["task_types"]


def test_campaigns_page_serves_full_campaign_listing(client):
    res = client.get("/campaigns")

    assert res.status_code == 200
    assert b"All campaigns" in res.data
    assert b"Campaign details" in res.data
    assert b"/campaigns/${encodeURIComponent(campaign.id)}" in res.data
    assert b"Explore tasks" in res.data
    assert b'<button class="campaign-action"' in res.data
    assert b'aria-expanded="false"' in res.data
    assert b"/api/tasks/campaign/" in res.data
    assert b"const CAMPAIGN_PAGE_SIZE = 10" in res.data
    assert b"const TASK_LABELS =" in res.data
    assert b"renderCampaignSchedule" in res.data
    assert b"Expired" in res.data
    assert b'class="campaign-pagination"' in res.data
    assert b"class=\"task-title\"" in res.data
    assert b"taskDetailUrl(task)" in res.data
    assert b"class=\"task-open\"" in res.data
    assert b"Sign in to see your personal campaign task activity." in res.data


def test_campaign_list_aggregates_signed_in_activity_with_bounded_matching(
    client,
    monkeypatch,
):
    sign_in(client)
    now = datetime.now(timezone.utc)
    first_task = make_task(qid="Q42")
    second_task = make_task(
        qid="Q43",
        task_type="missing_genre",
    )
    old_task = make_task(qid="Q44")
    seed_pool([first_task, second_task, old_task])
    record_visit(
        "Example",
        "Q42",
        first_seen=(now - timedelta(hours=1)).isoformat(),
    )
    record_visit(
        "Example",
        "Q43",
        first_seen=(now + timedelta(hours=1)).isoformat(),
    )
    record_visit(
        "Example",
        "Q44",
        first_seen=(now - timedelta(days=100)).isoformat(),
    )

    requests_seen = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "query": {
                    "usercontribs": [
                        {
                            "title": "Q42",
                            "timestamp": now.isoformat(),
                            "revid": 123,
                        },
                        {
                            "title": "Q43",
                            "timestamp": now.isoformat(),
                            "revid": 124,
                        },
                        {
                            "title": "Q999",
                            "timestamp": now.isoformat(),
                            "revid": 125,
                        },
                        {
                            "title": "Q44",
                            "timestamp": now.isoformat(),
                            "revid": 126,
                        },
                    ]
                }
            }

    def fake_get(url, **kwargs):
        requests_seen.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("services.contributions.requests.get", fake_get)

    response = client.get("/api/tasks/campaigns")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    assert len(requests_seen) == 1
    assert requests_seen[0][1]["params"]["ucuser"] == "Example"
    assert requests_seen[0][1]["params"]["uclimit"] == "500"
    campaigns = response.get_json()
    musicians = next(
        campaign for campaign in campaigns
        if campaign["id"] == "nigerian_musicians"
    )
    assert musicians["activity"]["window_days"] == 90
    assert musicians["activity"]["opened_tasks"] == 2
    assert musicians["activity"]["completed_tasks"] == 1
    assert musicians["activity"]["period_start"] <= musicians["activity"]["period_end"]
    assert musicians["activity"]["available"] is True


def test_campaign_list_marks_activity_unavailable_if_wikidata_fails(
    client,
    monkeypatch,
):
    sign_in(client)
    task = make_task(qid="Q45")
    save_tasks([task])
    record_visit("Example", task["qid"])

    def fail_get(*args, **kwargs):
        raise requests.ConnectionError("Wikidata is unavailable")

    monkeypatch.setattr("services.contributions.requests.get", fail_get)

    response = client.get("/api/tasks/campaigns")
    musicians = next(
        campaign for campaign in response.get_json()
        if campaign["id"] == "nigerian_musicians"
    )

    assert response.status_code == 200
    assert musicians["activity"]["available"] is False
    assert musicians["activity"]["opened_tasks"] is None


def test_campaign_activity_caps_recent_visit_candidates(client, monkeypatch, temp_db):
    sign_in(client)
    now = datetime.now(timezone.utc).isoformat()
    task_count = 501
    tasks = [
        make_task(qid=f"Q{10000 + index}")
        for index in range(task_count)
    ]
    save_tasks(tasks)
    conn = sqlite3.connect(temp_db)
    conn.executemany(
        """
        INSERT INTO scout_visits (username, qid, first_seen)
        VALUES (?, ?, ?)
        """,
        [("Example", task["qid"], now) for task in tasks],
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(
        "services.contributions.requests.get",
        lambda *args, **kwargs: type(
            "FakeResponse",
            (),
            {
                "raise_for_status": lambda self: None,
                "json": lambda self: {"query": {"usercontribs": []}},
            },
        )(),
    )

    response = client.get("/api/tasks/campaigns")
    musicians = next(
        campaign for campaign in response.get_json()
        if campaign["id"] == "nigerian_musicians"
    )

    assert response.status_code == 200
    assert musicians["activity"]["opened_tasks"] == 500
    assert musicians["activity"]["truncated"] is True


def test_published_campaigns_have_stable_detail_pages(client):
    campaigns = client.get("/api/tasks/campaigns").get_json()

    for campaign in campaigns:
        response = client.get(f"/campaigns/{campaign['id']}")

        assert response.status_code == 200
        assert campaign["name"].encode() in response.data
        assert b"Published" in response.data
        assert b"Campaign tasks" in response.data
        assert b"taskTypeFilter" in response.data
        assert b"difficultyFilter" in response.data
        assert b"taskSearch" in response.data
        assert b"Refresh tasks" in response.data
        assert b"Open in task finder" in response.data
        assert b"taskDetailUrl(task)" in response.data


def test_unknown_campaign_detail_is_404(client):
    assert client.get("/campaigns/not-a-published-campaign").status_code == 404


def test_task_detail_shows_catalog_guidance_and_wikidata_link(client):
    response = client.get(
        "/tasks/Q42/missing_birthdate"
        "?label=Example%20Editor&country=Nigeria&topic=musicians"
    )

    assert response.status_code == 200
    assert b"Example Editor" in response.data
    assert b"Q42" in response.data
    assert b"Missing information" in response.data
    assert b"Date of Birth (P569)" in response.data
    assert b"https://www.wikidata.org/wiki/Q42" in response.data
    assert b"Open and edit this item on Wikidata" in response.data
    assert b"Nigeria" in response.data
    assert b"Musicians" in response.data


def test_task_detail_exposes_description_language_to_editor(client):
    response = client.get(
        "/tasks/Q42/missing_description?label=Nigerian%20Writer"
    )
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert '"language": "en"' in html
    assert "language: rawTask.language" in html


def test_task_pages_load_privacy_safe_edit_analytics_module(client):
    for path in ("/", "/tasks/Q42/missing_description"):
        response = client.get(path)
        assert response.status_code == 200
        assert (
            '<script src="/static/edit-analytics.js"></script>'
            in response.get_data(as_text=True)
        )


def test_task_detail_reuses_shared_inline_editor(client):
    response = client.get(
        "/tasks/Q42/missing_reference"
        "?label=Example%20Editor&country=Nigeria&topic=politicians"
    )
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert '<script src="/static/task-editor.js"></script>' in html
    assert "data-task-detail-edit" in html
    assert (
        'aria-label="Edit task: missing_reference for Example Editor"'
        in html
    )
    assert "Open and edit this item on Wikidata" in html
    assert "https://www.wikidata.org/wiki/Q42" in html
    # The editor form itself is rendered by the shared editor module.
    assert "data-task-editor-form" not in html


@pytest.mark.parametrize(
    "path",
    [
        "/tasks/not-a-qid/missing_birthdate",
        "/tasks/Q42/unknown_task_type",
        "/tasks/Q42/missing_genre?topic=writers",
    ],
)
def test_invalid_task_detail_identifiers_and_topics_are_404(client, path):
    assert client.get(path).status_code == 404


def test_task_detail_escapes_query_parameter_label(client):
    response = client.get(
        "/tasks/Q42/missing_birthdate?label=%3Cimg%20src%3Dx%3E"
    )

    assert response.status_code == 200
    assert b"&lt;img src=x&gt;" in response.data
    assert b"<img src=x>" not in response.data


def test_finder_task_titles_link_to_detail_page(client):
    response = client.get("/")

    assert response.status_code == 200
    assert b"taskDetailUrl(task)" in response.data
    assert b"/tasks/${encodeURIComponent(task.qid)}" in response.data


def test_finder_task_cards_expose_accessible_edit_task_action(client):
    response = client.get("/")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert 'class="task-edit"' in html
    assert "data-task-edit" in html
    assert 'data-task-type="${esc(task.taskType)}"' in html
    assert 'aria-label="Edit task: ${esc(task.taskType)}' in html
    assert ">Edit task</button>" in html
    assert 'class="task-title"' in html
    assert 'class="task-open"' in html
    assert "scout:edit-task" in html


def test_home_page_restores_campaign_and_account_navigation(client):
    res = client.get("/")

    assert res.status_code == 200
    assert b'href="/campaigns"' in res.data
    assert b'<nav class="site-nav" aria-label="Main navigation">' in res.data
    assert b'href="/#finder" aria-current="page">Task finder</a>' in res.data
    assert b'href="/auth/login?next=/"' in res.data
    assert b'<form id="taskForm">' in res.data
    assert b"Country or region" in res.data
    assert b'kind === "region"' in res.data
    assert b'<option value="all">All topics</option>' in res.data
    assert b'<option value="footballers">Footballers</option>' in res.data
    assert b"TOPIC_METADATA_BY_KEY" in res.data
    assert b"topic.description" in res.data
    assert b'<select id="difficulty" name="difficulty">' in res.data
    assert b'<select id="sort" name="sort">' in res.data


def test_campaign_unknown_is_404(client):

    res = client.get("/api/tasks/campaign/nonexistent")

    assert res.status_code == 404


def test_campaign_run_merges_task_types_and_dedupes(client, monkeypatch):

    def failing(q):
        raise AssertionError("campaign page loads must never run SPARQL")

    monkeypatch.setattr(fetcher, "run_query", failing)

    seed_pool(
        [make_task(qid="Q1", task_type="missing_genre"),
         make_task(qid="Q2", topic="musicians", task_type="missing_genre")],
        topic="musicians", task_type="missing_genre",
    )
    seed_pool(
        [make_task(qid="Q1", task_type="missing_birthdate"),
         make_task(qid="Q2", topic="musicians", task_type="missing_birthdate")],
        topic="musicians", task_type="missing_birthdate",
    )

    res = client.get("/api/tasks/campaign/nigerian_musicians")
    body = res.get_json()

    assert res.status_code == 200
    qids = [t["qid"] for t in body]
    q1_tasks = [t for t in body if t["qid"] == "Q1"]

    # Same item may appear once per gap type (item + property + task type dedup)
    assert len(q1_tasks) == 2
    assert {t["taskType"] for t in q1_tasks} == {"missing_genre", "missing_birthdate"}
    assert set(qids) == {"Q1", "Q2"}


def test_campaign_never_calls_wdqs(client, monkeypatch):

    def failing(q):
        raise AssertionError("campaign requests must never query WDQS")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get("/api/tasks/campaign/nigerian_musicians")

    assert res.status_code == 200
    assert res.get_json() == []


# ================= HOME PAGE =================

def test_home_page_serves(client):
    res = client.get("/")
    assert res.status_code == 200


# ================= SCOUT VISITS =================

def sign_in(client, username="Example"):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "sub": 42,
            "editcount": 5088,
            "editcount_site": "wikidata",
        }


def test_track_visit_ignores_signed_out_requests(client):
    res = client.post("/api/tasks/visits", json={"qid": "Q42"})

    assert res.status_code == 204
    assert get_visit_map("Example") == {}


def test_track_visit_records_only_the_first_visit(client):
    sign_in(client)

    assert client.post("/api/tasks/visits", json={"qid": "Q42"}).status_code == 204
    first_seen = get_visit_map("Example")["Q42"]

    assert client.post("/api/tasks/visits", json={"qid": "Q42"}).status_code == 204
    assert get_visit_map("Example") == {"Q42": first_seen}


def test_track_visit_rejects_invalid_qids(client):
    sign_in(client)

    for qid in ["P31", "Q", "Qabc", "", "https://www.wikidata.org/entity/Q42"]:
        assert client.post("/api/tasks/visits", json={"qid": qid}).status_code == 400

    assert get_visit_map("Example") == {}


def test_signed_in_home_page_enables_visit_tracking(client):
    sign_in(client)

    html = client.get("/").get_data(as_text=True)

    assert 'data-track-visits="true"' in html
    assert "/static/visit-tracking.js?v=1" in html
    assert 'data-scout-qid="${esc(task.qid)}"' in html


def test_signed_out_home_page_does_not_enable_visit_tracking(client):
    html = client.get("/").get_data(as_text=True)

    assert "data-track-visits" not in html
