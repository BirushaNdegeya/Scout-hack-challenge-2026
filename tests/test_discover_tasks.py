import json
from argparse import Namespace

import pytest

import discover_tasks
from discover_tasks import (
    _drain_queue,
    combo_aliases,
    concrete_pairs,
    expand_request_key,
    next_cursor,
    refresh_combo,
)
from services.cache_service import (
    USER_REQUEST_PRIORITY,
    count_pool_tasks,
    count_refresh_requests,
    ensure_combo_state,
    get_combo_state,
    get_discovery_metrics,
    get_pool_page,
    pop_refresh_request_items,
    pop_refresh_requests,
    queue_refresh,
    record_discovery_metrics,
)
from services.sparql_builder import QUERY_LIMIT
from services.task_schema import TaskSchemaError
from utils.fetcher import FetchError


def bindings(count):
    return [
        {
            "item": {"value": f"http://www.wikidata.org/entity/Q{i}"},
            "itemLabel": {"value": f"Person {i}"},
            "topicName": {"value": "musicians"},
            "taskType": {"value": "missing_birthdate"},
        }
        for i in range(1, count + 1)
    ]


def seed_combo(key, country="nigeria", topic="musicians", task_type="missing_birthdate"):
    ensure_combo_state(key, country, topic, task_type)


def worker_args(**overrides):
    values = {
        "sleep": 0,
        "interval": 999999,
        "max_requests": 10,
        "poll": 0,
        "worker_max_queries": 2,
        "worker_sweep_queries": 2,
    }
    values.update(overrides)
    return Namespace(**values)


def test_concrete_pairs_expand_broad_filters():
    pairs = concrete_pairs("all", "any")

    assert ("musicians", "missing_genre") in pairs
    assert ("musicians", "missing_place_of_birth") in pairs
    assert ("writers", "missing_birthdate") in pairs
    assert ("writers", "missing_place_of_birth") in pairs
    assert ("writers", "missing_genre") not in pairs
    assert ("footballers", "missing_birthdate") in pairs
    assert ("footballers", "missing_genre") not in pairs
    assert ("journalists", "missing_birthdate") in pairs
    assert ("journalists", "missing_place_of_birth") in pairs
    assert ("journalists", "missing_genre") not in pairs
    assert len(pairs) == 41


def test_combo_aliases_cover_broad_and_narrow_keys():
    aliases = combo_aliases("Nigeria", "musicians", "missing_birthdate")

    assert "Nigeria|musicians|missing_birthdate|" in aliases
    assert "Nigeria|all|any|" in aliases
    assert len(aliases) == 4


def test_next_cursor_advances_only_on_a_full_batch():
    assert next_cursor(0, QUERY_LIMIT) == QUERY_LIMIT
    assert next_cursor(40, QUERY_LIMIT) == 60
    assert next_cursor(40, QUERY_LIMIT - 1) == 0


def test_expand_request_key_seeds_concrete_combos(temp_db):
    keys = expand_request_key("all|all|any")

    assert len(keys) == 41
    assert all(get_combo_state(key) is not None for key in keys)


def test_refresh_combo_adds_tasks_and_links_broad_aliases(temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(3))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks: (list(tasks), [])
    )

    assert refresh_combo(key) is True
    assert len(get_pool_page(key)) == 3
    assert count_pool_tasks("Nigeria|all|any|") == 3

    state = get_combo_state(key)
    assert state["cursor"] == 0  # short batch: start over next cycle
    assert state["last_refresh"] is not None
    assert state["fail_count"] == 0


def test_refresh_combo_advances_past_a_full_batch_and_deduplicates(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(QUERY_LIMIT))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks: (list(tasks), [])
    )

    assert refresh_combo(key) is True
    assert get_combo_state(key)["cursor"] == QUERY_LIMIT
    assert count_pool_tasks(key) == QUERY_LIMIT

    # The same head of the result set must not be added twice.
    assert refresh_combo(key) is True
    assert count_pool_tasks(key) == QUERY_LIMIT


def test_refresh_combo_failure_keeps_the_pool_and_records_failure(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)

    def failing(query):
        raise FetchError("WDQS down")

    monkeypatch.setattr("discover_tasks.run_query", failing)

    assert refresh_combo(key) is False
    state = get_combo_state(key)
    assert state["cursor"] == 0
    assert state["fail_count"] == 1
    assert state["last_refresh"] is None
    assert count_pool_tasks(key) == 0


def test_refresh_combo_rejects_malformed_tasks_with_actionable_error(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: [{}])

    with pytest.raises(
        TaskSchemaError,
        match=r"SPARQL result 1.*'item'",
    ):
        refresh_combo(key)

    state = get_combo_state(key)
    assert state["cursor"] == 0
    assert state["fail_count"] == 1
    assert state["last_refresh"] is None
    assert count_pool_tasks(key) == 0


def test_refresh_combo_rejects_malformed_task_dictionaries(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr(
        "discover_tasks.build_tasks",
        lambda *args: [{"qid": "Q1"}],
    )
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks",
        lambda tasks: (list(tasks), []),
    )

    with pytest.raises(
        TaskSchemaError,
        match=r"missing required field\(s\).*country",
    ):
        refresh_combo(key)

    state = get_combo_state(key)
    assert state["fail_count"] == 1
    assert count_pool_tasks(key) == 0


def test_main_prioritises_queued_refresh_requests(temp_db, monkeypatch):
    monkeypatch.setattr("discover_tasks.refresh_countries", lambda: None)
    refreshed = []
    monkeypatch.setattr(
        "discover_tasks.refresh_combo",
        lambda key: refreshed.append(key) or True,
    )
    monkeypatch.setattr("discover_tasks.get_due_combo_keys", lambda interval: [])
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--sleep", "0", "--interval", "999999"],
    )

    queue_refresh("Nigeria|musicians|missing_birthdate|")

    import discover_tasks
    discover_tasks.main()

    assert "Nigeria|musicians|missing_birthdate|" in refreshed
    assert len(refreshed) == 1


def test_main_refreshes_country_cache_in_the_background(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "discover_tasks.refresh_countries", lambda: calls.append(True)
    )
    monkeypatch.setattr("discover_tasks.seed_combos", lambda: set())
    monkeypatch.setattr("discover_tasks.pop_refresh_request_items", lambda limit: [])
    monkeypatch.setattr("discover_tasks.get_due_combo_keys", lambda interval: [])
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--sleep", "0", "--interval", "999999"],
    )

    import discover_tasks
    discover_tasks.main()

    assert calls == [True]


def test_drain_queue_defers_extra_combos_for_the_next_cycle(temp_db, monkeypatch):
    monkeypatch.setattr(
        "discover_tasks.expand_request_key",
        lambda key: ["Nigeria|writers|missing_birthdate|",
                     "Nigeria|writers|missing_description|",
                     "Nigeria|writers|missing_reference|"],
    )
    monkeypatch.setattr("discover_tasks.refresh_combo", lambda key: True)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    queue_refresh("Nigeria|writers|any|")

    ok, attempted = _drain_queue(set(), 10, 2, 0)

    assert (ok, attempted) == (2, 2)
    assert count_refresh_requests() == 1  # the third combo is deferred


def test_drain_queue_retries_failed_combos_later(temp_db, monkeypatch):
    monkeypatch.setattr(
        "discover_tasks.expand_request_key",
        lambda key: ["Nigeria|musicians|missing_birthdate|"],
    )
    monkeypatch.setattr("discover_tasks.refresh_combo", lambda key: False)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    queue_refresh("Nigeria|musicians|missing_birthdate|")

    ok, attempted = _drain_queue(set(), 10, None, 0)

    assert (ok, attempted) == (0, 1)
    assert pop_refresh_requests() == []
    assert count_refresh_requests() == 1


def test_drain_queue_keeps_direct_selection_at_the_front(temp_db, monkeypatch):
    key = "Ghana|writers|missing_description|"
    monkeypatch.setattr("discover_tasks.expand_request_key", lambda key: [key])
    monkeypatch.setattr("discover_tasks.refresh_combo", lambda key: True)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr("discover_tasks.DEFER_DELAY_SECONDS", 0)
    queue_refresh(key)

    _drain_queue(set(), 10, 0, 0)

    assert pop_refresh_request_items() == [
        {"combo_key": key, "priority": USER_REQUEST_PRIORITY}
    ]


def test_worker_cycle_records_structured_metrics_and_tasks_saved(
        temp_db, monkeypatch, caplog):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    queue_refresh(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(2))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks: (list(tasks), [])
    )
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    caplog.set_level("INFO", logger="discover")
    last_routine = 1234567890.0

    metrics, updated_last = discover_tasks.run_worker_cycle(
        worker_args(), last_routine
    )

    assert updated_last == last_routine
    assert metrics["mode"] == "worker"
    assert metrics["query_count"] == 1
    assert metrics["successes"] == 1
    assert metrics["failures"] == 0
    assert metrics["queued_requests"] == 1
    assert metrics["queued_requests_remaining"] == 0
    assert metrics["tasks_saved"] == 2
    assert metrics["duration_ms"] >= 0
    assert metrics["query_duration_ms"] >= 0
    assert metrics["started_at"] <= metrics["finished_at"]
    assert get_discovery_metrics(limit=1)[0] == metrics
    assert count_pool_tasks(key) == 2

    log_messages = [
        record.getMessage()
        for record in caplog.records
        if "discovery_cycle_metrics" in record.getMessage()
    ]
    assert len(log_messages) == 1
    logged = json.loads(log_messages[0].split(" ", 1)[1])
    assert logged == metrics
    assert "secret" not in log_messages[0].lower()


def test_worker_cycle_records_failure_and_requeued_request(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    queue_refresh(key)

    def failing(query):
        raise FetchError("WDQS down")

    monkeypatch.setattr("discover_tasks.run_query", failing)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)

    metrics, _ = discover_tasks.run_worker_cycle(
        worker_args(), last_routine=1234567890.0
    )

    assert metrics["query_count"] == 1
    assert metrics["successes"] == 0
    assert metrics["failures"] == 1
    assert metrics["tasks_saved"] == 0
    assert metrics["queued_requests"] == 1
    assert metrics["queued_requests_remaining"] == 1
    assert get_discovery_metrics(limit=1)[0] == metrics


def test_worker_cycle_sweep_records_query_and_task_metrics(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr(
        "discover_tasks.pop_refresh_request_items", lambda limit: []
    )
    monkeypatch.setattr(
        "discover_tasks.get_due_combo_keys", lambda interval: [key]
    )
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(1))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks: (list(tasks), [])
    )
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)

    metrics, updated_last = discover_tasks.run_worker_cycle(
        worker_args(interval=0), last_routine=0.0
    )

    assert updated_last > 0
    assert metrics["query_count"] == 1
    assert metrics["successes"] == 1
    assert metrics["failures"] == 0
    assert metrics["queued_requests"] == 0
    assert metrics["tasks_saved"] == 1
    assert get_discovery_metrics(limit=1)[0] == metrics


def test_discovery_metrics_projects_allowlist_and_omits_secrets(temp_db):
    recorded = record_discovery_metrics({
        "mode": "worker",
        "duration_ms": 12.5,
        "query_count": 3,
        "query_duration_ms": 4.5,
        "successes": 2,
        "failures": 1,
        "queued_requests": 5,
        "queued_requests_remaining": 1,
        "tasks_saved": 7,
        "secret_key": "super-secret",
        "authorization": "Bearer secret-token",
        "raw_query": "SELECT ?item WHERE { ?item wdt:P569 ?date. }",
    })

    assert recorded["query_count"] == 3
    assert recorded["query_duration_ms"] == 4.5
    assert recorded["duration_ms"] == 12.5
    assert recorded["successes"] == 2
    assert recorded["failures"] == 1
    assert recorded["queued_requests"] == 5
    assert recorded["queued_requests_remaining"] == 1
    assert recorded["tasks_saved"] == 7
    assert "secret_key" not in recorded
    assert "authorization" not in recorded
    assert "raw_query" not in recorded

    stored = get_discovery_metrics(limit=1)[0]
    assert stored == recorded
    serialized = json.dumps(stored, sort_keys=True)
    assert "super-secret" not in serialized
    assert "secret-token" not in serialized
    assert "SELECT ?item" not in serialized


def test_show_metrics_cli_inspects_without_network(
        temp_db, monkeypatch, capsys):
    record_discovery_metrics({
        "mode": "worker",
        "query_count": 4,
        "successes": 3,
        "failures": 1,
        "tasks_saved": 6,
    })
    monkeypatch.setattr(
        "discover_tasks._refresh_country_cache",
        lambda: pytest.fail("metrics inspection must not refresh countries"),
    )
    monkeypatch.setattr(
        "discover_tasks.seed_combos",
        lambda: pytest.fail("metrics inspection must not seed combos"),
    )
    monkeypatch.setattr(
        "sys.argv", ["discover_tasks.py", "--show-metrics"]
    )

    discover_tasks.main()

    printed = json.loads(capsys.readouterr().out)
    assert len(printed) == 1
    assert printed[0]["query_count"] == 4
    assert printed[0]["failures"] == 1
    assert printed[0]["tasks_saved"] == 6


def test_single_run_main_records_cycle_metrics(temp_db, monkeypatch):
    monkeypatch.setattr("discover_tasks.refresh_countries", lambda: None)
    monkeypatch.setattr("discover_tasks.seed_combos", lambda: set())
    monkeypatch.setattr(
        "discover_tasks.pop_refresh_request_items", lambda limit: []
    )
    monkeypatch.setattr(
        "discover_tasks.get_due_combo_keys", lambda interval: []
    )
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--sleep", "0", "--interval", "999999"],
    )

    discover_tasks.main()

    stored = get_discovery_metrics()
    assert len(stored) == 1
    assert stored[0]["mode"] == "single_run"
    assert stored[0]["query_count"] == 0
    assert stored[0]["successes"] == 0
    assert stored[0]["failures"] == 0
    assert stored[0]["tasks_saved"] == 0
