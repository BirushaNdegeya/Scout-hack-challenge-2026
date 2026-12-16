"""Validation for task dictionaries crossing SPARQL/API and template boundaries.

SPARQL result rows and wbgetentities responses are converted into task
dictionaries by ``services.task_types.build_tasks``. Cached tasks are rebuilt
from SQLite by ``services.cache_service``. Both paths, direct search cache
payloads, and inline task-editor edit payloads must satisfy the same field
contract before templates or backend handlers consume them.
"""

from collections.abc import Iterable, Mapping

REQUIRED_TASK_FIELDS = (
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
OPTIONAL_TASK_FIELDS = (
    "hint",
    "fetchedAt",
    # Single-value missing_genre edit payload field (MVP decision); arrays
    # such as ``genres`` are not part of the contract.
    "genre",
    # Exact target language code for language-specific tasks such as
    # missing_description, supplied from task metadata.
    "language",
)
TASK_FIELDS = REQUIRED_TASK_FIELDS + OPTIONAL_TASK_FIELDS


class TaskSchemaError(ValueError):
    """Raised when a task dictionary is missing required or malformed fields."""


def _task_context(task, index, context):
    prefix = f"{context} {index}" if index is not None else context
    if isinstance(task, Mapping):
        details = []
        qid = task.get("qid")
        task_type = task.get("taskType")
        if isinstance(qid, str) and qid.strip():
            details.append(qid.strip())
        if isinstance(task_type, str) and task_type.strip():
            details.append(task_type.strip())
        if details:
            prefix += f" ({' / '.join(details)})"
    return prefix


def validate_task(task, *, context=None):
    """Validate one task dictionary and return it unchanged.

    Raises :class:`TaskSchemaError` with the task identifier and every missing
    or invalid field so callers and tests can report an actionable error.
    """
    prefix = context or _task_context(task, None, "Task")

    if not isinstance(task, Mapping):
        raise TaskSchemaError(
            f"{prefix} must be a task dictionary, got {type(task).__name__}."
        )

    missing = [
        field for field in REQUIRED_TASK_FIELDS
        if field not in task
    ]
    if missing:
        raise TaskSchemaError(
            f"{prefix} is missing required field(s): {', '.join(missing)}."
        )

    invalid = []
    for field in REQUIRED_TASK_FIELDS:
        value = task[field]
        if field in {"label", "difficulty"}:
            if value is not None and not isinstance(value, str):
                invalid.append(f"{field} must be a string or null")
        elif not isinstance(value, str) or not value.strip():
            invalid.append(f"{field} must be a non-empty string")
    for field in OPTIONAL_TASK_FIELDS:
        if field in task:
            value = task[field]
            if field == "language":
                if value is not None and (
                    not isinstance(value, str) or not value.strip()
                ):
                    invalid.append(
                        "language must be a non-empty string or null"
                    )
            elif value is not None and not isinstance(value, str):
                invalid.append(f"{field} must be a string or null")

    if invalid:
        raise TaskSchemaError(
            f"{prefix} has invalid field value(s): {'; '.join(invalid)}."
        )

    return task


def validate_tasks(tasks, *, context="Task"):
    """Validate an iterable of task dictionaries and return a list copy."""
    if isinstance(tasks, (str, bytes, Mapping)):
        raise TaskSchemaError(
            f"{context}s must be an iterable of task dictionaries."
        )
    if not isinstance(tasks, Iterable):
        raise TaskSchemaError(
            f"{context}s must be an iterable of task dictionaries."
        )

    validated = []
    for index, task in enumerate(tasks, start=1):
        prefix = _task_context(task, index, context)
        validate_task(task, context=prefix)
        validated.append(task)
    return validated
