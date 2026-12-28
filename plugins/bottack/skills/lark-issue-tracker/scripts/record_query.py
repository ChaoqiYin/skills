#!/usr/bin/env python3
"""Shared validation and composition for Base v3 record list filters."""

import json
import math


ALLOWED_OPERATORS = frozenset({
    "==", "!=", ">", ">=", "<", "<=",
    "intersects", "disjoint",
    "empty", "non_empty",
})


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(value)


def scalar_value(value):
    if isinstance(value, (str, bool, int)):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def validate_value(value, depth=0):
    if scalar_value(value):
        return
    if isinstance(value, list):
        if depth >= 1:
            raise ValueError("Filter values are nested too deeply.")
        for item in value:
            validate_value(item, depth + 1)
        return
    if isinstance(value, dict):
        if depth > 1 or not value:
            raise ValueError("Invalid filter object value.")
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("Invalid filter object key.")
            if scalar_value(item):
                continue
            if isinstance(item, list) and all(scalar_value(entry) for entry in item):
                continue
            raise ValueError("Invalid filter object field.")
        return
    raise ValueError("Invalid filter value.")


def validate_condition(condition):
    if isinstance(condition, dict):
        validate_filter(condition, nested=True)
        return
    if not isinstance(condition, list) or len(condition) not in (2, 3):
        raise ValueError("Invalid filter condition.")
    field, operator = condition[:2]
    if not isinstance(field, str) or not field.strip():
        raise ValueError("Invalid filter field name or ID.")
    if not isinstance(operator, str) or operator not in ALLOWED_OPERATORS:
        raise ValueError("Invalid filter operator.")
    if len(condition) == 2:
        if operator not in ("empty", "non_empty"):
            raise ValueError("Invalid filter condition.")
        return
    values = condition[2]
    if not isinstance(values, list):
        if not scalar_value(values):
            raise ValueError("Filter values must be an array or scalar.")
        return
    for value in values:
        validate_value(value)


def validate_filter(payload, nested=False):
    if not isinstance(payload, dict) or set(payload) != {"logic", "conditions"}:
        raise ValueError("Invalid filter object.")
    if payload["logic"] not in ("and", "or"):
        raise ValueError("Invalid filter logic.")
    conditions = payload["conditions"]
    if not isinstance(conditions, list):
        raise ValueError("Filter conditions must be an array.")
    if payload["logic"] == "or" and not conditions:
        raise ValueError("Nested or empty OR filters are not allowed.")
    for condition in conditions:
        validate_condition(condition)
    return payload


def parse_filter_json(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("Missing filter JSON.")
    if raw.lstrip().startswith("@"):
        raise ValueError("Filter file references are not allowed.")
    try:
        payload = json.loads(raw, object_pairs_hook=unique_object,
                             parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise ValueError("Invalid filter JSON.") from None
    validate_filter(payload)
    if not payload["conditions"]:
        raise ValueError("Filter requires at least one condition.")
    return payload


def serialize_filter(payload):
    validate_filter(payload)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False)


def build_filter(conditions, logic="and"):
    return validate_filter({"logic": logic, "conditions": conditions})
