"""Task copy and difficulty derived from the central property catalog."""

from collections.abc import Mapping, Sequence
from typing import Any, Optional, TypedDict, Union

from services.property_catalog import (
    RULE_MISSING_DESCRIPTION,
    get_property,
    implemented_properties,
)
from services.task_schema import TaskSchemaError, validate_task


class TaskDefinition(TypedDict):
    message: str
    action: str
    property: str
    difficulty: str
    hint: Optional[str]
    language: Optional[str]


class GeneratedTask(TypedDict):
    qid: str
    label: str
    country: str
    topic: str
    taskType: str
    message: str
    action: str
    property: str
    wikidataUrl: str
    difficulty: str
    hint: Optional[str]
    language: Optional[str]
    fetchedAt: Optional[str]


TASK_DEFINITIONS: dict[str, TaskDefinition] = {
    prop.key: {
        "message": prop.message,
        "action": prop.action,
        "property": prop.display_label,
        "difficulty": prop.difficulty,
        "hint": prop.hint,
        "language": (
            prop.generation.language
            if prop.generation.kind == RULE_MISSING_DESCRIPTION
            else None
        ),
    }
    for prop in implemented_properties()
}


def generate_task_details(task_type: str) -> tuple[str, str, str]:
    definition = TASK_DEFINITIONS.get(task_type)

    if not definition:
        return ("Incomplete data", "Improve this item", "General")

    return (definition["message"], definition["action"], definition["property"])


def get_difficulty(task_type: str) -> str:
    definition = TASK_DEFINITIONS.get(task_type)
    return definition["difficulty"] if definition else "general"


def get_hint(task_type: str) -> Optional[str]:
    definition = TASK_DEFINITIONS.get(task_type)
    return definition["hint"] if definition else None


def get_language(task_type: str) -> Optional[str]:
    """Return the exact target language code for description tasks."""
    definition = get_property(task_type)
    if (
        not definition
        or definition.generation.kind != RULE_MISSING_DESCRIPTION
    ):
        return None
    return definition.generation.language or None


def build_tasks(
    data: Sequence[Mapping[str, Any]],
    country: Union[str, Mapping[str, str]],
    topic: str,
    task_type: str,
    fetched_at: Optional[str] = None,
) -> list[GeneratedTask]:
    country_name = country if isinstance(country, str) else country["name"]

    tasks: list[GeneratedTask] = []

    for index, item in enumerate(data, start=1):
        if not isinstance(item, Mapping):
            raise TaskSchemaError(
                f"SPARQL result {index} must be a mapping, "
                f"got {type(item).__name__}."
            )

        item_binding = item.get("item")
        item_value = (
            item_binding.get("value")
            if isinstance(item_binding, Mapping)
            else None
        )
        if not isinstance(item_value, str) or not item_value.strip():
            raise TaskSchemaError(
                f"SPARQL result {index} is missing required binding 'item' "
                "with a non-empty value."
            )
        qid = item_value.split('/')[-1]

        # SPARQL no longer carries labels; validation fills them from the
        # Wikidata API. Until then the QID is a better fallback than "No label".
        label_binding = item.get("itemLabel")
        raw_label = (
            label_binding.get("value")
            if isinstance(label_binding, Mapping)
            else None
        )
        label = (
            raw_label
            if isinstance(raw_label, str) and raw_label.strip()
            else qid
        )

        if task_type == "any":
            task_type_binding = item.get("taskType")
            raw_task_type = (
                task_type_binding.get("value")
                if isinstance(task_type_binding, Mapping)
                else None
            )
            if not isinstance(raw_task_type, str) or not raw_task_type.strip():
                raise TaskSchemaError(
                    f"SPARQL result {index} is missing required binding "
                    "'taskType' for an any-property query."
                )
            item_task_type = raw_task_type
        else:
            item_task_type = task_type

        if topic == "all":
            topic_binding = item.get("topicName")
            raw_topic = (
                topic_binding.get("value")
                if isinstance(topic_binding, Mapping)
                else None
            )
            if not isinstance(raw_topic, str) or not raw_topic.strip():
                raise TaskSchemaError(
                    f"SPARQL result {index} is missing required binding "
                    "'topicName' for an all-topics query."
                )
            item_topic = raw_topic
        else:
            item_topic = topic

        message, action, property_name = generate_task_details(item_task_type)
        difficulty = get_difficulty(item_task_type)
        hint = get_hint(item_task_type)
        language = get_language(item_task_type)

        task = {
            "qid": qid,
            "label": label,
            "country": country_name,
            "topic": item_topic,
            "taskType": item_task_type,
            "message": message,
            "action": action,
            "property": property_name,
            "wikidataUrl": item_value,
            "difficulty": difficulty,
            "hint": hint,
            "language": language,
            "fetchedAt": fetched_at,
        }
        validate_task(
            task,
            context=f"Task {index} ({qid} / {item_task_type})",
        )
        tasks.append(task)

    return tasks
