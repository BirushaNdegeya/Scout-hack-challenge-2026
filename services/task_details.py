import re
from typing import Optional, TypedDict

from services.property_catalog import (
    get_property,
    get_topic,
    property_applies_to_topic,
)
from services.task_types import get_language


class TaskDetail(TypedDict):
    qid: str
    label: str
    country: Optional[str]
    topic: Optional[str]
    task_type: str
    property: str
    message: str
    explanation: str
    action: str
    hint: Optional[str]
    language: Optional[str]
    difficulty: str
    wikidata_url: str


def build_task_detail(
    qid: str,
    task_type: str,
    label: Optional[str] = None,
    country: Optional[str] = None,
    topic: Optional[str] = None,
) -> TaskDetail:
    if not isinstance(qid, str) or not re.fullmatch(r"Q\d{1,19}", qid):
        raise ValueError("Invalid Wikidata item ID.")

    task_definition = get_property(task_type)
    if not task_definition or not task_definition.generation.is_implemented():
        raise ValueError("Unknown task type.")

    if label is not None and not isinstance(label, str):
        raise ValueError("Task label must be text.")
    if country is not None and not isinstance(country, str):
        raise ValueError("Country label must be text.")
    if topic is not None and not isinstance(topic, str):
        raise ValueError("Topic must be text.")

    topic_label = None
    if topic:
        if topic == "all":
            topic_label = "All topics"
        else:
            topic_definition = get_topic(topic)
            if (
                not topic_definition
                or not property_applies_to_topic(task_type, topic)
            ):
                raise ValueError(
                    "Task type does not apply to the requested topic."
                )
            topic_label = topic_definition.label

    if country is not None and len(country) > 120:
        raise ValueError("Country label is too long.")
    if label is not None and len(label) > 250:
        raise ValueError("Task label is too long.")

    label = " ".join(label.split()) if label else qid
    country = " ".join(country.split()) if country else None
    return {
        "qid": qid,
        "label": label,
        "country": country,
        "topic": topic_label,
        "task_type": task_definition.key,
        "property": task_definition.display_label,
        "message": task_definition.message,
        "explanation": task_definition.description,
        "action": task_definition.action,
        "hint": task_definition.hint,
        "language": get_language(task_definition.key),
        "difficulty": task_definition.difficulty,
        "wikidata_url": f"https://www.wikidata.org/wiki/{qid}",
    }
