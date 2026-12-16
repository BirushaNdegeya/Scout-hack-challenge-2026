"""Continuously discover new Wikidata gaps into a persistent task pool.

Run on a schedule. Each concrete filter combination keeps its own WDQS OFFSET
cursor; a successful batch advances it, an empty batch resets it to zero so
already-fixed gaps drop out naturally and new ones surface over time.

Interactive requests never call this job's SPARQL path — they read the pooled
tasks from SQLite. The "Refresh from Wikidata" button queues a combo here.
"""

import argparse
import logging
import os
import time
from contextvars import ContextVar
from datetime import datetime, timezone

from database.db import ensure_schema
from services.cache_service import (
    FOLLOWUP_REQUEST_PRIORITY,
    ensure_combo_state,
    filter_unseen,
    get_combo_state,
    get_due_combo_keys,
    get_sampling_offset,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    mark_resolved,
    pop_refresh_request_items,
    record_seen,
    retry_refresh,
    save_tasks,
    set_combo_cursor,
    set_sampling_offset,
)
from services.campaigns import get_campaigns
from services.country_service import refresh_countries, resolve_country
from services.property_catalog import (
    POOL_LANGUAGE,
    TOPICS,
    property_applies_to_topic,
    property_task_types,
)
from services.sparql_builder import QUERY_LIMIT, build_query
from services.task_types import build_tasks
from services.validation_service import filter_open_tasks
from utils.fetcher import FetchError, run_query

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("discover")

SLEEP_SECONDS = 5
REFRESH_INTERVAL_SECONDS = 60 * 60
MAX_REQUESTS_PER_RUN = 10
WORKER_POLL_SECONDS = 30
WORKER_MAX_QUERIES_PER_CYCLE = 2
WORKER_SWEEP_QUERIES = 10
RETRY_DELAY_SECONDS = 300
DEFER_DELAY_SECONDS = 5

# Broad-request sampling controls. The worldwide sample bounds concrete combos
# selected for an all-countries request; the budget bounds any broad request.
WORLDWIDE_SAMPLE_SIZE = 10
CONCRETE_COMBO_BUDGET = 20
WORLDWIDE_SAMPLE_SIZE_ENV = "SCOUT_WORLDWIDE_SAMPLE_SIZE"
CONCRETE_COMBO_BUDGET_ENV = "SCOUT_CONCRETE_COMBO_BUDGET"

_SAMPLING_CONTROLS = ContextVar("discovery_sampling_controls", default=None)


def _positive_int_setting(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a positive integer.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a positive integer.") from exc
    if number < 1:
        raise ValueError(f"{label} must be a positive integer.")
    return number


def get_worldwide_sample_size(explicit=None):
    if explicit is not None:
        return _positive_int_setting(explicit, "Worldwide sample size")
    raw = os.environ.get(WORLDWIDE_SAMPLE_SIZE_ENV)
    if raw is not None and str(raw).strip():
        return _positive_int_setting(raw.strip(), "Worldwide sample size")
    return _positive_int_setting(WORLDWIDE_SAMPLE_SIZE, "Worldwide sample size")


def get_concrete_combo_budget(explicit=None):
    if explicit is not None:
        return _positive_int_setting(explicit, "Concrete combo budget")
    raw = os.environ.get(CONCRETE_COMBO_BUDGET_ENV)
    if raw is not None and str(raw).strip():
        return _positive_int_setting(raw.strip(), "Concrete combo budget")
    return _positive_int_setting(CONCRETE_COMBO_BUDGET, "Concrete combo budget")


def _sampling_controls(args):
    return {
        "worldwide_sample_size": get_worldwide_sample_size(
            getattr(args, "worldwide_sample_size", None)
        ),
        "concrete_combo_budget": get_concrete_combo_budget(
            getattr(args, "concrete_combo_budget", None)
        ),
    }


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def next_cursor(current, batch_size):
    """Advance by a full batch; restart from zero once the gaps are exhausted.

    Resetting on a short batch means the next cycle scans from the start again
    and picks up newly opened gaps without paying an ever-growing OFFSET.
    """
    return current + batch_size if batch_size >= QUERY_LIMIT else 0


def concrete_pairs(topic, task_type):
    """Expand broad filters into concrete queries with implemented rules."""
    topics = list(TOPICS) if topic == "all" else [topic]
    types = property_task_types() if task_type == "any" else [task_type]

    pairs = []
    for candidate_topic in topics:
        if candidate_topic not in TOPICS:
            continue
        for candidate_type in types:
            if property_applies_to_topic(candidate_type, candidate_topic):
                pairs.append((candidate_topic, candidate_type))
    return pairs


def combo_aliases(country_name, topic, task_type):
    """Every filter key that should surface a task found by a concrete query."""
    return [
        make_search_key(country_name, alias_topic, alias_type)
        for alias_topic in (topic, "all")
        for alias_type in (task_type, "any")
    ]


def default_combos():
    combos = [("all", "all", "any"), ("africa", "all", "any")]
    combos.extend(("africa", topic, "any") for topic in TOPICS)
    for campaign in get_campaigns():
        for task_type in campaign["task_types"]:
            combos.append((campaign["country"], campaign["topic"], task_type))
    return combos


def expand_request_key(
    combo_key,
    *,
    concrete_combo_budget=None,
    worldwide_sample_size=None,
):
    """Turn a requested filter key into a fair, bounded concrete-combo slice.

    All concrete combos keep their existing ``combo_state`` rows (including
    cursors). Broad expansions are capped by the concrete-combo budget, and
    worldwide requests are additionally capped by the worldwide sample size.
    Selection rotates fairly from a persisted offset so repeated broad requests
    eventually cover every concrete combo without resetting per-combo state.
    """
    parts = str(combo_key).split("|")
    if len(parts) < 3:
        return []

    country, topic, task_type = parts[0], parts[1], parts[2]
    resolved = resolve_country(country)
    if not resolved:
        logger.warning("Queued combo has unknown country: %s", country)
        return []

    candidates = []
    for concrete_topic, concrete_type in concrete_pairs(topic, task_type):
        key = make_search_key(resolved["name"], concrete_topic, concrete_type)
        ensure_combo_state(key, country, concrete_topic, concrete_type)
        candidates.append(key)

    if not candidates:
        return []

    controls = _SAMPLING_CONTROLS.get() or {}
    if concrete_combo_budget is None:
        concrete_combo_budget = controls.get("concrete_combo_budget")
    if worldwide_sample_size is None:
        worldwide_sample_size = controls.get("worldwide_sample_size")
    budget = get_concrete_combo_budget(concrete_combo_budget)
    sample_size = get_worldwide_sample_size(worldwide_sample_size)

    limit = min(len(candidates), budget)
    if resolved["qid"] == "ALL":
        limit = min(limit, sample_size)
    if limit >= len(candidates):
        return candidates

    scope_key = make_search_key(resolved["name"], topic, task_type)
    offset = get_sampling_offset(scope_key)
    start = offset % len(candidates)
    selected = [
        candidates[(start + index) % len(candidates)]
        for index in range(limit)
    ]
    set_sampling_offset(scope_key, (start + limit) % len(candidates))
    return selected


def seed_combos():
    seeded = set()
    for country, topic, task_type in default_combos():
        resolved = resolve_country(country)
        if not resolved:
            continue
        for concrete_topic, concrete_type in concrete_pairs(topic, task_type):
            key = make_search_key(resolved["name"], concrete_topic, concrete_type)
            ensure_combo_state(key, country, concrete_topic, concrete_type)
            seeded.add(key)
    return seeded


def refresh_combo(combo_key):
    """Query one WDQS batch, validate it, and append new tasks to the pool."""
    state = get_combo_state(combo_key)
    if not state:
        return False

    resolved = resolve_country(state["country"])
    if not resolved:
        logger.warning("Skipping unresolvable country for %s", combo_key)
        set_combo_cursor(combo_key, 0, success=False)
        return False

    try:
        query = build_query(
            resolved["qid"], state["topic"], state["task_type"],
            limit=QUERY_LIMIT, offset=state["cursor"], language=POOL_LANGUAGE,
        )
    except ValueError as e:
        logger.warning("Skipping %s: %s", combo_key, e)
        set_combo_cursor(combo_key, state["cursor"], success=False)
        return False

    try:
        data = run_query(query)
    except FetchError as e:
        logger.error("WDQS failed for %s — keeping pool. %s", combo_key, e)
        set_combo_cursor(combo_key, state["cursor"], success=False)
        return False

    tasks = build_tasks(
        data, resolved, state["topic"], state["task_type"], language=POOL_LANGUAGE
    )

    # The pool is shared by every visitor, so it always stores the English
    # label (or "mul"); other languages are hydrated per request.
    open_tasks, resolved_keys = filter_open_tasks(
        tasks, language=POOL_LANGUAGE
    )
    if resolved_keys:
        mark_resolved(resolved_keys)

    new_tasks = filter_unseen(combo_key, open_tasks)
    if new_tasks:
        save_tasks(new_tasks)
        task_ids = get_task_ids(new_tasks)
        discovered_at = _now_iso()
        for alias in combo_aliases(
            resolved["name"], state["topic"], state["task_type"]
        ):
            link_combo_tasks(alias, task_ids, discovered_at)

    # Record every returned QID, including ones already seen or now resolved,
    # so the next batch moves forward instead of returning the same head again.
    record_seen(combo_key, [task["qid"] for task in tasks])

    cursor = next_cursor(state["cursor"], len(data or []))
    set_combo_cursor(combo_key, cursor, success=True)

    logger.info(
        "Discovered %s | %s | %s: %s returned, %s new, cursor %s",
        state["country"], state["topic"], state["task_type"],
        len(data or []), len(new_tasks), cursor,
    )
    return True


def _refresh_country_cache():
    """Country data is refreshed here, never on a user request."""
    try:
        refresh_countries()
    except Exception as e:
        logger.warning("Country refresh failed — keeping cached list. %s", e)


def _drain_queue(refreshed, max_requests, max_queries, sleep_seconds):
    """Serve queued filter requests first, a few WDQS queries at a time."""
    ok = 0
    attempted = 0

    for request in pop_refresh_request_items(limit=max_requests):
        requested = request["combo_key"]
        keys = expand_request_key(requested)
        # A concrete user selection keeps its priority when it has to wait for
        # the next cycle. Leftovers from a broad expansion stay below new
        # selections but above the routine backlog.
        child_priority = (
            request["priority"]
            if keys == [requested]
            else FOLLOWUP_REQUEST_PRIORITY
        )

        for key in keys:
            if max_queries is not None and attempted >= max_queries:
                # A broad filter expands into many concrete combos. Leave the
                # rest queued so the next cycle picks them up without a burst.
                retry_refresh(key, DEFER_DELAY_SECONDS, child_priority)
                continue
            if key in refreshed:
                continue
            refreshed.add(key)
            attempted += 1
            if refresh_combo(key):
                ok += 1
            else:
                # WDQS failures are retried later, not in a tight loop.
                retry_refresh(key, RETRY_DELAY_SECONDS, child_priority)
            time.sleep(sleep_seconds)

    return ok, attempted


def _sweep_due(refreshed, interval, max_queries, sleep_seconds):
    """Refresh combos that have not been checked recently."""
    ok = 0
    attempted = 0

    for key in get_due_combo_keys(interval):
        if key in refreshed:
            continue
        if max_queries is not None and attempted >= max_queries:
            break
        refreshed.add(key)
        attempted += 1
        if refresh_combo(key):
            ok += 1
        time.sleep(sleep_seconds)

    return ok, attempted


def run_worker(args):
    """Keep draining filter requests with a small, rate-friendly WDQS load."""
    logger.info(
        "Worker started: poll=%ss, queued queries per cycle=%s",
        args.poll, args.worker_max_queries,
    )
    # The first sweep is an hour away; on startup all capacity goes to filter
    # selections that users are actually waiting for.
    last_routine = time.time()

    sampling_token = _SAMPLING_CONTROLS.set(_sampling_controls(args))
    try:
        while True:
            refreshed = set()
            ok, attempted = _drain_queue(
                refreshed, args.max_requests,
                args.worker_max_queries, args.sleep,
            )

            routine_ok = routine_attempted = 0
            if not attempted and time.time() - last_routine >= args.interval:
                routine_ok, routine_attempted = _sweep_due(
                    refreshed, args.interval,
                    args.worker_sweep_queries, args.sleep,
                )
                last_routine = time.time()
                logger.info(
                    "Routine sweep: %s/%s batches refreshed",
                    routine_ok, routine_attempted,
                )

            if not attempted and not routine_attempted:
                time.sleep(args.poll)
    finally:
        _SAMPLING_CONTROLS.reset(sampling_token)


def main():
    parser = argparse.ArgumentParser(description="Discover new Scout tasks")
    parser.add_argument("--sleep", type=int, default=SLEEP_SECONDS,
                        help="Seconds between WDQS queries")
    parser.add_argument("--interval", type=int,
                        default=REFRESH_INTERVAL_SECONDS,
                        help="How often a combo should be refreshed (seconds)")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS_PER_RUN,
                        help="Queued refresh requests handled per run")
    parser.add_argument("--worker", action="store_true",
                        help="Run continuously and drain refresh requests")
    parser.add_argument("--poll", type=int, default=WORKER_POLL_SECONDS,
                        help="Seconds between empty worker polls")
    parser.add_argument("--worker-max-queries", type=int,
                        default=WORKER_MAX_QUERIES_PER_CYCLE,
                        help="WDQS queries per worker cycle")
    parser.add_argument("--worker-sweep-queries", type=int,
                        default=WORKER_SWEEP_QUERIES,
                        help="Routine sweeps per worker hour")
    parser.add_argument(
        "--worldwide-sample-size",
        type=int,
        default=None,
        help=(
            "Concrete combos sampled per broad worldwide request "
            f"(default {WORLDWIDE_SAMPLE_SIZE}; env "
            f"{WORLDWIDE_SAMPLE_SIZE_ENV})"
        ),
    )
    parser.add_argument(
        "--concrete-combo-budget",
        type=int,
        default=None,
        help=(
            "Maximum concrete combos expanded per broad request "
            f"(default {CONCRETE_COMBO_BUDGET}; env "
            f"{CONCRETE_COMBO_BUDGET_ENV})"
        ),
    )
    args = parser.parse_args()

    ensure_schema()
    _refresh_country_cache()
    seed_combos()

    if args.worker:
        run_worker(args)
        return

    sampling_token = _SAMPLING_CONTROLS.set(_sampling_controls(args))
    try:
        refreshed = set()
        ok, attempted = _drain_queue(
            refreshed, args.max_requests, None, args.sleep
        )
        sweep_ok, sweep_attempted = _sweep_due(
            refreshed, args.interval, None, args.sleep
        )
    finally:
        _SAMPLING_CONTROLS.reset(sampling_token)

    print(
        f"Done. {ok + sweep_ok}/{attempted + sweep_attempted} "
        f"discovery batches refreshed."
    )


if __name__ == "__main__":
    main()
