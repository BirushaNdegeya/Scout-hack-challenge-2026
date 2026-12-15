"""Build the data shown on the individual task detail page."""

import re

from services.property_catalog import (
    get_property,
    get_topic,
    property_applies_to_topic,
)

QID_PATTERN = re.compile(r"Q\d{1,19}")

MAX_LABEL_LENGTH = 250
MAX_COUNTRY_LENGTH = 120
MAX_TOPIC_LENGTH = 50


def _clean_text(value, field, max_length):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text.")
    if len(value) > max_length:
        raise ValueError(f"{field} is too long.")
    return " ".join(value.split()) or None


def build_task_detail(qid, task_type, label=None, country=None, topic=None):
    """Return the display data for one task, or raise ValueError if invalid."""
    if not isinstance(qid, str) or not QID_PATTERN.fullmatch(qid):
        raise ValueError("Invalid Wikidata item ID.")

    if not isinstance(task_type, str):
        raise ValueError("Unknown task type.")

    task_definition = get_property(task_type)
    if not task_definition or not task_definition.generation.is_implemented():
        raise ValueError("Unknown task type.")

    label = _clean_text(label, "Task label", MAX_LABEL_LENGTH)
    country = _clean_text(country, "Country label", MAX_COUNTRY_LENGTH)
    topic = _clean_text(topic, "Topic", MAX_TOPIC_LENGTH)

    topic_label = None
    if topic and topic != "all":
        topic_definition = get_topic(topic)
        if (
            not topic_definition
            or not property_applies_to_topic(task_type, topic)
        ):
            raise ValueError("Task type does not apply to the requested topic.")
        topic_label = topic_definition.label

    return {
        "qid": qid,
        "label": label or qid,
        "country": country,
        "topic": topic_label,
        "task_type": task_definition.key,
        "property": task_definition.display_label,
        "message": task_definition.message,
        "explanation": task_definition.description,
        "action": task_definition.action,
        "hint": task_definition.hint,
        "difficulty": task_definition.difficulty,
        "wikidata_url": f"https://www.wikidata.org/wiki/{qid}",
    }
