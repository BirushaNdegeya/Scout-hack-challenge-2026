import pytest

from discover_tasks import concrete_pairs
from routes import tasks as tasks_routes
from services import property_catalog as catalog
from services.sparql_builder import build_query


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.setattr(
        tasks_routes,
        "filter_open_tasks",
        lambda tasks, memoized=False: (list(tasks), []),
    )
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_journalists_topic_is_defined_as_a_person_topic():
    topic = catalog.get_topic("journalists")

    assert topic is not None
    assert topic.key == "journalists"
    assert topic.label == "Journalists"
    assert topic.description == (
        "People whose occupation is journalist (Q1930187)."
    )
    assert topic.occupation_qid == "Q1930187"
    assert topic.occupation == "wd:Q1930187"
    assert topic.entity_types == ("person",)
    assert topic.patterns == ("?item wdt:P106 wd:Q1930187.",)

    assert dict(catalog.topic_options())["journalists"] == "Journalists"
    metadata = {
        entry["key"]: entry for entry in catalog.topic_metadata()
    }
    assert metadata["journalists"] == {
        "key": "journalists",
        "label": "Journalists",
        "description": "People whose occupation is journalist (Q1930187).",
        "entity_types": [{"key": "person", "label": "Person"}],
    }


def test_journalists_topic_applicability_and_validation():
    assert catalog.property_applies_to_topic(
        "missing_birthdate", "journalists"
    ) is True
    assert catalog.property_applies_to_topic(
        "missing_place_of_birth", "journalists"
    ) is True
    assert catalog.property_applies_to_topic(
        "missing_genre", "journalists"
    ) is False

    assert catalog.validate_selection(
        "journalists", "missing_birthdate"
    ) is None
    assert catalog.validate_selection("journalists", "any") is None
    with pytest.raises(ValueError, match="does not apply"):
        catalog.validate_selection("journalists", "missing_genre")

    assert catalog.campaign_task_types_are_valid([{
        "topic": "journalists",
        "task_types": ["missing_birthdate", "missing_description"],
    }]) is True


def test_journalists_topic_builds_specific_and_any_queries():
    specific = build_query("nigeria", "journalists", "missing_birthdate")

    assert "wdt:P27 wd:Q1033" in specific
    assert "wdt:P106 wd:Q1930187" in specific
    assert 'BIND("journalists" AS ?topicName)' in specific
    assert "wdt:P106 wd:Q639669" not in specific

    any_query = build_query("nigeria", "journalists", "any")

    assert "wdt:P106 wd:Q1930187" in any_query
    assert '"missing_birthdate"' in any_query
    assert '"missing_genre"' not in any_query
    assert "wdt:P106 wd:Q639669" not in any_query


def test_new_topic_configured_through_topicdef_flows_through_queries(
    monkeypatch,
):
    monkeypatch.setitem(
        catalog.TOPICS,
        "painters",
        catalog.TopicDef(
            key="painters",
            label="Painters",
            description="People whose occupation is painter (Q1028181).",
            entity_types=("person",),
            occupation_qid="Q1028181",
        ),
    )

    assert dict(catalog.topic_options())["painters"] == "Painters"
    query = build_query("nigeria", "painters", "missing_birthdate")
    assert "wdt:P106 wd:Q1028181" in query
    assert 'BIND("painters" AS ?topicName)' in query

    all_any = build_query("nigeria", "all", "any")
    assert "wdt:P106 wd:Q1028181" in all_any


def test_journalists_topic_appears_in_selector_and_topics_api(client):
    topics = client.get("/api/tasks/topics").get_json()
    journalists = next(
        entry for entry in topics if entry["key"] == "journalists"
    )

    assert journalists["label"] == "Journalists"
    assert journalists["description"] == (
        "People whose occupation is journalist (Q1930187)."
    )
    assert journalists["entity_types"] == [
        {"key": "person", "label": "Person"}
    ]

    html = client.get("/").get_data(as_text=True)
    assert '<option value="journalists">Journalists</option>' in html


def test_journalists_topic_works_for_specific_and_any_api_searches(
    client, monkeypatch
):
    calls = []

    def fake_search(resolved, topic, task_type, limit):
        calls.append((resolved["name"], topic, task_type, limit))
        return [{
            "qid": "Q77",
            "label": "Example Journalist",
            "country": resolved["name"],
            "topic": topic if topic != "all" else "journalists",
            "taskType": (
                "missing_birthdate" if task_type == "any" else task_type
            ),
            "message": "Missing date of birth",
            "action": "Find and add a valid birth date from a reliable source",
            "property": "Date of Birth (P569)",
            "wikidataUrl": "https://www.wikidata.org/wiki/Q77",
            "difficulty": "beginner",
            "hint": "Use a reliable source.",
            "fetchedAt": None,
        }]

    monkeypatch.setattr(tasks_routes, "search_tasks", fake_search)

    specific = client.get(
        "/api/tasks/?country=nigeria&topic=journalists"
        "&type=missing_birthdate"
    )
    assert specific.status_code == 200
    specific_tasks = specific.get_json()["tasks"]
    assert [task["topic"] for task in specific_tasks] == ["journalists"]
    assert [task["taskType"] for task in specific_tasks] == [
        "missing_birthdate"
    ]

    any_response = client.get(
        "/api/tasks/?country=nigeria&topic=journalists&type=any"
    )
    assert any_response.status_code == 200
    any_tasks = any_response.get_json()["tasks"]
    assert [task["topic"] for task in any_tasks] == ["journalists"]

    assert calls == [
        ("Nigeria", "journalists", "missing_birthdate", 20),
        ("Nigeria", "journalists", "any", 20),
    ]


def test_journalists_topic_rejects_musician_only_property_via_api(client):
    response = client.get(
        "/api/tasks/?country=nigeria&topic=journalists"
        "&type=missing_genre"
    )

    assert response.status_code == 400
    assert "does not apply" in response.get_json()["error"]


def test_journalists_topic_is_hidden_when_not_configured(
    client, monkeypatch
):
    monkeypatch.delitem(catalog.TOPICS, "journalists")

    assert catalog.get_topic("journalists") is None
    assert "journalists" not in dict(catalog.topic_options())
    assert all(
        entry["key"] != "journalists" for entry in catalog.topic_metadata()
    )
    assert all(
        topic != "journalists" for topic, _ in concrete_pairs("all", "any")
    )

    with pytest.raises(ValueError, match="Unknown topic"):
        catalog.validate_selection("journalists", "missing_birthdate")
    with pytest.raises(ValueError, match="Unknown topic"):
        build_query("nigeria", "journalists", "missing_birthdate")

    html = client.get("/").get_data(as_text=True)
    assert '<option value="journalists">Journalists</option>' not in html
    topics = client.get("/api/tasks/topics").get_json()
    assert all(entry["key"] != "journalists" for entry in topics)

    response = client.get(
        "/api/tasks/?country=nigeria&topic=journalists"
        "&type=missing_birthdate"
    )
    assert response.status_code == 400
    assert "Unknown topic" in response.get_json()["error"]
