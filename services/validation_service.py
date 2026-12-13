"""Check whether cached tasks still represent real Wikidata gaps.

wbgetentities can validate 50 items in one request, so this is cheap enough to
run both in the scheduled job and for the page being shown to a user. The same
response also supplies item labels, replacing the expensive label service that
was removed from the SPARQL queries.

Labels are hydrated in the requested language through a deterministic chain
(see ``label_language_chain``): the selected language, then Wikidata's
language-neutral "mul" label, then English. If the item cannot be fetched the
stored label is kept, and the QID is the last resort. Each task records the
language its label came from in ``labelLanguage`` (``None`` when unknown).

The same language decides which description a "missing description" gap is
checked against, matching the WDQS filter built for that request. The pool is
discovered in ``POOL_LANGUAGE``; a gap that is closed only in another language
is hidden from that request but never marks the shared pool row resolved.
"""

import logging
import time

from services.property_catalog import (
    DEFAULT_LABEL_LANGUAGE,
    POOL_LANGUAGE,
    entity_languages,
    gap_language,
    is_gap_open,
    label_language_chain,
)
from utils.wikidata_api import WikidataApiError, get_entities

logger = logging.getLogger(__name__)

MEMO_TTL_SECONDS = 600
_memo = {}  # (qid, task_type, gap_language) -> (timestamp, is_open)
_label_memo = {}  # (qid, language) -> (timestamp, label, label_language)

PLACEHOLDER_LABELS = ("No label",)


def label_from_entity(entity, chain):
    """Return ``(label, language)`` for the first language in ``chain``."""
    labels = (entity or {}).get("labels", {}) or {}
    for code in chain:
        value = str((labels.get(code) or {}).get("value") or "").strip()
        if value:
            return value, code
    return None, None


def _has_stored_label(task):
    label = task.get("label")
    return bool(label) and label != task["qid"] and label not in PLACEHOLDER_LABELS


def _apply_label(task, label, label_language):
    task["label"] = label or task["qid"]
    task["labelLanguage"] = label_language if label else None


def _apply_memoized_label(task, language, now):
    """Use a fresh memoized label; return False when it must be fetched."""
    hit = _label_memo.get((task["qid"], language))
    if hit and now - hit[0] < MEMO_TTL_SECONDS:
        _apply_label(task, hit[1], hit[2])
        return True
    return False


def _hydrate_labels(tasks, entities, chain, language, now, memoize):
    for task in tasks:
        entity = entities.get(task["qid"])
        if entity is None:
            # Unknown item or API failure: keep what discovery stored.
            if _has_stored_label(task):
                task.setdefault("labelLanguage", None)
            else:
                _apply_label(task, None, None)
            continue

        label, label_language = label_from_entity(entity, chain)
        _apply_label(task, label, label_language)
        if memoize:
            _label_memo[(task["qid"], language)] = (now, label, label_language)


def gap_is_open(task, entity, language=None):
    """Return True when the task's gap is still present on the Wikidata item."""
    return is_gap_open(task.get("taskType"), entity, language)


def _resolves_pool_row(checked_language):
    """A closed gap resolves the pool row only if checked in the pool's terms."""
    return checked_language is None or checked_language == POOL_LANGUAGE


def filter_open_tasks(tasks, memoized=False, language=None):
    """Return ``(open_tasks, resolved_keys)`` and hydrate labels.

    Labels use ``language`` (a configured label language; the server default
    when omitted) with the fallback chain described in the module docstring.
    Description gaps are validated in that same language and the task's
    ``gapLanguage`` is updated to it. ``resolved_keys`` lists only gaps that
    are closed in the pool's terms; other closed gaps are just left out.

    Validation failures fail open: cached tasks are shown rather than hiding
    everything because the Wikidata API is temporarily unavailable. In that
    case stored labels are kept and missing ones fall back to the QID.
    """
    if not tasks:
        return [], []

    language = language or DEFAULT_LABEL_LANGUAGE
    chain = label_language_chain(language)
    now = time.time()
    cached, pending = {}, []

    def memo_key(task):
        task_type = task.get("taskType")
        return (task["qid"], task_type, gap_language(task_type, chain[0]))

    for task in tasks:
        key = (task["qid"], task.get("taskType"))
        hit = _memo.get(memo_key(task)) if memoized else None
        if hit and now - hit[0] < MEMO_TTL_SECONDS:
            cached[key] = hit[1]
        else:
            pending.append(task)

    needs_labels = [
        task for task in tasks
        if not (memoized and _apply_memoized_label(task, chain[0], now))
    ]
    qids = list(dict.fromkeys(
        [task["qid"] for task in pending]
        + [task["qid"] for task in needs_labels]
    ))

    entities = {}
    api_failed = False
    if qids:
        try:
            entities = get_entities(qids, languages="|".join(entity_languages(chain[0])))
        except WikidataApiError as e:
            logger.warning("Validation failed — keeping cached tasks. %s", e)
            api_failed = True

    fresh = {}
    checked = set()  # keys actually validated in this call's language
    for task in pending:
        key = (task["qid"], task.get("taskType"))
        entity = None if api_failed else entities.get(task["qid"])
        if entity is None:
            is_open = True  # fail open: unknown is not resolved
        else:
            is_open = gap_is_open(task, entity, chain[0])
            checked.add(key)
            if memoized:
                _memo[memo_key(task)] = (now, is_open)
        fresh[key] = is_open

    _hydrate_labels(
        needs_labels, entities, chain, chain[0], now,
        memoize=memoized and not api_failed,
    )

    results = {**cached, **fresh}
    checked.update(cached)
    for task in tasks:
        key = (task["qid"], task.get("taskType"))
        if key in checked:
            task["gapLanguage"] = gap_language(key[1], chain[0])

    open_tasks = [
        task for task in tasks
        if results.get((task["qid"], task.get("taskType")), True)
    ]
    resolved = [
        key for key, is_open in results.items()
        if not is_open
        and _resolves_pool_row(gap_language(key[1], chain[0]))
    ]

    return open_tasks, resolved


def localize_labels(tasks, language=None):
    """Hydrate labels in ``language`` without re-validating the gaps.

    Used where tasks come straight from the pool (e.g. campaigns). Results are
    memoized per item and language; API failures keep the stored labels.
    """
    if not tasks:
        return tasks

    chain = label_language_chain(language or DEFAULT_LABEL_LANGUAGE)
    now = time.time()
    needs_labels = [
        task for task in tasks if not _apply_memoized_label(task, chain[0], now)
    ]
    if not needs_labels:
        return tasks

    try:
        entities = get_entities(
            [task["qid"] for task in needs_labels],
            props="labels",
            languages="|".join(chain),
        )
        api_failed = False
    except WikidataApiError as e:
        logger.warning("Label hydration failed — keeping stored labels. %s", e)
        entities, api_failed = {}, True

    _hydrate_labels(needs_labels, entities, chain, chain[0], now, memoize=not api_failed)
    return tasks


def clear_memo():
    _memo.clear()
    _label_memo.clear()
