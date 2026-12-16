import sqlite3

import pytest

from database.db import ensure_schema
from routes import tasks as tasks_routes
from services.cache_service import (
    get_cached_search,
    get_cached_tasks,
    get_pool_page,
    get_task_ids,
    link_combo_tasks,
    replace_combo_tasks,
    save_search,
    save_tasks,
)
from services.task_schema import (
    REQUIRED_TASK_FIELDS,
    TaskSchemaError,
    validate_task,
    validate_tasks,
)
from services.task_types import build_tasks


def make_task(qid="Q1", **overrides):
    task = {
        "qid": qid,
        "label": f"Person {qid}",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_birthdate",
        "message": "Missing date of birth",
        "action": "Find and add a valid birth date from a reliable source",
        "property": "Date of Birth (P569)",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": "beginner",
        "hint": "Use a reliable source.",
        "fetchedAt": None,
    }
    task.update(overrides)
    return task


def test_required_fields_match_task_dictionary_contract():
    assert REQUIRED_TASK_FIELDS == (
        "qid",
        "label",
        "country",
        "topic",
        "taskType",
        "message",
        "action",
        "property",
        "wikidataUrl",
        "difficulty",
    )
    task = make_task()
    assert validate_task(task) is task
    assert validate_tasks([task]) == [task]


def test_missing_required_fields_report_task_and_every_missing_field():
    task = make_task()
    del task["message"]
    del task["wikidataUrl"]
    del task["difficulty"]

    with pytest.raises(TaskSchemaError) as exc_info:
        validate_task(task)

    message = str(exc_info.value)
    assert isinstance(exc_info.value, ValueError)
    assert "Q1 / missing_birthdate" in message
    assert "missing required field(s)" in message
    for field in ("message", "wikidataUrl", "difficulty"):
        assert field in message


def test_validate_tasks_reports_position_and_rejects_non_task_values():
    valid = make_task("Q1")
    broken = make_task("Q2")
    broken.pop("property")

    with pytest.raises(
        TaskSchemaError,
        match=r"Task 2 \(Q2 / missing_birthdate\).*property",
    ):
        validate_tasks([valid, broken])

    with pytest.raises(TaskSchemaError, match="must be an iterable"):
        validate_tasks({"qid": "Q1"})
    with pytest.raises(TaskSchemaError, match="must be a task dictionary"):
        validate_task("not a task")
    with pytest.raises(TaskSchemaError, match="invalid field value"):
        validate_task(make_task(message=""))
    fallback_task = make_task(label=None, difficulty=None)
    assert validate_task(fallback_task) is fallback_task


def test_missing_genre_payload_accepts_single_genre_only():
    single = make_task(taskType="missing_genre", genre="Afrobeats")
    assert validate_task(single) is single

    cleared = make_task(taskType="missing_genre", genre=None)
    assert validate_task(cleared) is cleared

    with pytest.raises(
        TaskSchemaError,
        match="genre must be a string or null",
    ):
        validate_task(
            make_task(
                taskType="missing_genre",
                genre=["Afrobeats", "Highlife"],
            )
        )


@pytest.mark.parametrize(
    "invalid_language",
    [["en"], "", "   ", 42],
)
def test_task_language_metadata_accepts_non_empty_string_or_null(
    invalid_language,
):
    french = make_task(
        taskType="missing_description",
        language="fr",
    )
    assert validate_task(french) is french

    cleared = make_task(
        taskType="missing_description",
        language=None,
    )
    assert validate_task(cleared) is cleared

    with pytest.raises(
        TaskSchemaError,
        match="language must be a non-empty string or null",
    ):
        validate_task(
            make_task(
                taskType="missing_description",
                language=invalid_language,
            )
        )


def test_build_tasks_validates_generated_tasks_and_sparql_bindings():
    data = [{
        "item": {"value": "http://www.wikidata.org/entity/Q1"},
    }]

    tasks = build_tasks(data, "Nigeria", "musicians", "missing_birthdate")

    assert len(tasks) == 1
    assert tasks[0]["qid"] == "Q1"
    assert tasks[0]["label"] == "Q1"
    assert validate_task(tasks[0]) is tasks[0]

    with pytest.raises(TaskSchemaError, match=r"SPARQL result 1.*'item'"):
        build_tasks([{}], "Nigeria", "musicians", "missing_birthdate")
    with pytest.raises(TaskSchemaError, match=r"SPARQL result 1.*'taskType'"):
        build_tasks(
            [{"item": {"value": "http://www.wikidata.org/entity/Q1"}}],
            "Nigeria",
            "musicians",
            "any",
        )
    with pytest.raises(TaskSchemaError, match=r"SPARQL result 1.*'topicName'"):
        build_tasks(
            [{
                "item": {"value": "http://www.wikidata.org/entity/Q1"},
                "taskType": {"value": "missing_birthdate"},
            }],
            "Nigeria",
            "all",
            "any",
        )


def test_save_tasks_rejects_malformed_tasks_without_writing(temp_db):
    ensure_schema()
    broken = make_task("Q2")
    broken.pop("action")

    with pytest.raises(
        TaskSchemaError,
        match=r"Task 2 \(Q2 / missing_birthdate\).*action",
    ):
        save_tasks([make_task("Q1"), broken])

    conn = sqlite3.connect(temp_db)
    count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    conn.close()
    assert count == 0


def test_replace_combo_tasks_validates_before_deleting_existing_rows(temp_db):
    save_tasks([make_task("Q1")])
    broken = make_task("Q2")
    broken.pop("message")

    with pytest.raises(TaskSchemaError, match="message"):
        replace_combo_tasks(
            [broken],
            "Nigeria",
            "musicians",
            "missing_birthdate",
        )

    cached = get_cached_tasks(
        "Nigeria",
        "musicians",
        "missing_birthdate",
    )
    assert [task["qid"] for task in cached] == ["Q1"]


def test_valid_cached_tasks_pass_and_malformed_rows_fail_actionably(temp_db):
    task = make_task("Q1")
    save_tasks([task])
    combo_key = "Nigeria|musicians|missing_birthdate|"
    link_combo_tasks(combo_key, get_task_ids([task]))

    cached = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    pool = get_pool_page(combo_key)
    assert validate_task(cached[0]) is cached[0]
    assert validate_task(pool[0]) is pool[0]

    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE tasks SET message = NULL WHERE qid = 'Q1'")
    conn.commit()
    conn.close()

    with pytest.raises(
        TaskSchemaError,
        match=r"Cached task Q1 / missing_birthdate.*message",
    ):
        get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    with pytest.raises(
        TaskSchemaError,
        match=r"Cached task Q1 / missing_birthdate.*message",
    ):
        get_pool_page(combo_key)


def test_search_cache_validates_tasks_on_save_and_read(temp_db):
    broken = make_task("Q1")
    broken.pop("property")

    with pytest.raises(TaskSchemaError, match="property"):
        save_search("direct-bad", [broken])
    with pytest.raises(TaskSchemaError, match="property"):
        save_search("warm-bad", {"tasks": [broken]})

    save_search("direct-good", [make_task("Q1")])
    save_search("warm-good", {"tasks": [make_task("Q2")], "total": 1})
    assert get_cached_search("direct-good") == [make_task("Q1")]
    assert get_cached_search("warm-good") == {
        "tasks": [make_task("Q2")],
        "total": 1,
    }

    save_search("corrupt", [make_task("Q1")])
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE task_searches SET payload = ? WHERE search_key = ?",
        ('[{"qid": "Q1"}]', "corrupt"),
    )
    conn.commit()
    conn.close()
    with pytest.raises(TaskSchemaError, match="missing required field"):
        get_cached_search("corrupt")


def test_task_finder_api_rejects_malformed_direct_tasks(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.setattr(
        tasks_routes,
        "_query_wikidata",
        lambda *args: [{"qid": "Q1"}],
    )
    monkeypatch.setattr(
        tasks_routes,
        "filter_open_tasks",
        lambda tasks, memoized=False: (list(tasks), []),
    )

    with flask_app.app.test_client() as client:
        response = client.get(
            "/api/tasks/?country=nigeria&topic=musicians"
            "&type=missing_birthdate"
        )

    assert response.status_code == 400
    error = response.get_json()["error"]
    assert "missing required field(s)" in error
    assert "country" in error
    assert "wikidataUrl" in error
