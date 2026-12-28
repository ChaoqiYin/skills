#!/usr/bin/env python3
"""Shared bot record access with strict v3 matrix parsing for claiming and child records."""

import contextlib
import io
import json
from pathlib import Path
import re
import sys


SCRIPT = Path(__file__).resolve()
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

import lark_bot


IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]+")
REPEATED_STRING_TYPES = frozenset({"select"})
REPEATED_OBJECT_TYPES = frozenset({
    "user", "group_chat", "created_by", "updated_by", "link", "attachment",
})
TEXT_TYPES = frozenset({
    "text", "formula", "lookup", "auto_number", "datetime", "created_at", "updated_at",
})


class RecordError(Exception):
    def __init__(self, message, kind="invalid_arguments", status=2):
        super().__init__(message)
        self.kind = kind
        self.status = status


class DataError(Exception):
    def __init__(self, message, reason="conflict"):
        super().__init__(message)
        self.reason = reason


def identifier(value, name):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise RecordError(f"Invalid {name}.", "invalid_arguments", 2)
    return value


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError(value)


def load_project(project):
    try:
        root = Path(project).resolve(strict=True)
        raw = (root / ".bottack/config.json").read_text(encoding="utf-8")
        config = json.loads(raw, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (OSError, ValueError, UnicodeError):
        raise RecordError("Cannot read project configuration.", "configuration", 2) from None
    tracker = config.get("issueTracker") if isinstance(config, dict) else None
    if (not isinstance(tracker, dict) or tracker.get("provider") != "lark-base"
            or tracker.get("identity") != "bot"):
        raise RecordError("Expected an enabled bot issue tracker.", "configuration", 2)
    identifier(tracker.get("baseToken"), "base token")
    identifier(tracker.get("tableId"), "table ID")
    return config, tracker, root


def target(tracker):
    return (identifier(tracker.get("baseToken"), "base token"),
            identifier(tracker.get("tableId"), "table ID"))


def field_mapping(tracker, keys=None):
    fields = tracker.get("fields")
    if not isinstance(fields, dict):
        raise RecordError("Missing issueTracker.fields mapping.", "configuration", 2)
    result = {}
    seen = {}
    for key, value in fields.items():
        if keys is not None and key not in keys:
            continue
        if value is None:
            continue
        if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
            raise RecordError("Invalid issueTracker.fields mapping.", "configuration", 2)
        if value in seen:
            raise RecordError("Conflicting issueTracker.fields mapping.", "configuration", 2)
        seen[value] = key
        result[key] = value
    return result


def state_mapping(tracker, required=("pending", "ready", "in_progress"), keys=None):
    states = tracker.get("states")
    if not isinstance(states, dict):
        raise RecordError("Missing issueTracker.states mapping.", "configuration", 2)
    result = {}
    seen = set()
    for key, label in states.items():
        if keys is not None and key not in keys:
            continue
        if label is None:
            continue
        if not isinstance(label, str) or not label.strip():
            raise RecordError("Invalid issueTracker.states mapping.", "configuration", 2)
        if label in seen:
            raise RecordError("Conflicting issueTracker.states mapping.", "configuration", 2)
        seen.add(label)
        result[key] = label
    for key in required:
        if key not in states or not isinstance(states[key], str) or not states[key].strip():
            raise RecordError("Incomplete issueTracker.states mapping.", "configuration", 2)
    return result


def bot_call(project, *arguments):
    """Run one base command through lark_bot and verify its JSON envelope."""
    args = ["--project", str(project), *arguments]
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        status = lark_bot.main(args)
    stream = stdout.getvalue() if status == 0 else stderr.getvalue()
    try:
        envelope = json.loads(stream, object_pairs_hook=unique_object,
                              parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise RecordError("Unverified bot response.", "invalid_upstream_envelope",
                          1 if status == 0 else (status or 1)) from None
    if status == 0:
        if (not isinstance(envelope, dict) or envelope.get("ok") is not True
                or envelope.get("identity") != "bot" or "data" not in envelope):
            raise RecordError("Unverified bot response.", "invalid_upstream_envelope", 1)
        return envelope["data"]
    error = envelope.get("error") if isinstance(envelope, dict) else None
    kind = error.get("type") if isinstance(error, dict) and isinstance(error.get("type"), str) \
        else "api_error"
    message = error.get("message") if isinstance(error, dict) \
        and isinstance(error.get("message"), str) else "Bot request failed."
    raise RecordError(message, kind, status or 1)


def string_list(value, name):
    if not isinstance(value, list):
        raise DataError(f"{name} must be an array of strings.", "invalid")
    result = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise DataError(f"{name} must contain non-empty strings.", "invalid")
        result.append(item)
    return result


def normalize_cell(field_type, value):
    if not isinstance(field_type, str) or not field_type:
        raise DataError("Missing field type in record matrix.", "invalid")
    if value is None:
        if field_type == "checkbox":
            return False
        if field_type in REPEATED_STRING_TYPES or field_type in REPEATED_OBJECT_TYPES:
            return []
        return None
    if field_type in REPEATED_STRING_TYPES:
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise DataError("Invalid select cell in record matrix.", "conflict")
        return list(value)
    if field_type in REPEATED_OBJECT_TYPES:
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            raise DataError("Invalid object array cell in record matrix.", "conflict")
        return list(value)
    if field_type in TEXT_TYPES:
        if not isinstance(value, str):
            raise DataError("Invalid text cell in record matrix.", "conflict")
        return value
    if field_type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DataError("Invalid number cell in record matrix.", "conflict")
        return value
    if field_type == "checkbox":
        if not isinstance(value, bool):
            raise DataError("Invalid checkbox cell in record matrix.", "conflict")
        return value
    if field_type == "location":
        if not isinstance(value, dict):
            raise DataError("Invalid location cell in record matrix.", "conflict")
        return value
    if field_type == "button":
        raise DataError("Invalid button cell in record matrix.", "conflict")
    return value


def parse_matrix(data):
    """Parse the shared Base v3 matrix response into records keyed by field ID."""
    if not isinstance(data, dict):
        raise DataError("Invalid record response.", "invalid")
    timezone = data.get("timezone")
    if not isinstance(timezone, str) or not timezone.strip():
        raise DataError("Record matrix timezone must be a non-empty string.", "invalid")
    fields = string_list(data.get("fields"), "fields")
    field_ids = string_list(data.get("field_id_list"), "field_id_list")
    field_types = string_list(data.get("field_type_list"), "field_type_list")
    if len(fields) != len(field_ids) or len(fields) != len(field_types):
        raise DataError("Record matrix parallel column arrays differ in length.", "invalid")
    if len(set(field_ids)) != len(field_ids):
        raise DataError("Record matrix contains duplicate field IDs.", "conflict")
    record_ids = string_list(data.get("record_id_list"), "record_id_list")
    raw_rows = data.get("data")
    if not isinstance(raw_rows, list):
        raise DataError("Record matrix data must be an array of rows.", "invalid")
    if len(record_ids) != len(raw_rows):
        raise DataError("Record matrix record_id_list and data lengths differ.", "invalid")
    not_found = set()
    if "record_not_found" in data and data["record_not_found"] is not None:
        not_found.update(string_list(data["record_not_found"], "record_not_found"))
    has_more = data.get("has_more", False)
    if not isinstance(has_more, bool):
        raise DataError("Record matrix has_more must be a boolean.", "invalid")
    next_offset = data.get("next_offset")
    if next_offset is not None:
        if isinstance(next_offset, bool) or not isinstance(next_offset, int) or next_offset < 0:
            raise DataError("Record matrix next_offset must be a non-negative integer.", "invalid")
    rev = data.get("rev")
    if rev is not None:
        if isinstance(rev, bool) or not isinstance(rev, int) or rev < 0:
            raise DataError("Record matrix rev must be a non-negative integer.", "invalid")
    if "query_context" in data and data["query_context"] is not None \
            and not isinstance(data["query_context"], dict):
        raise DataError("Record matrix query_context must be an object.", "invalid")
    records = []
    for index, row in enumerate(raw_rows):
        if not isinstance(row, list):
            raise DataError(f"Record matrix row {index + 1} must be an array.", "invalid")
        if len(row) != len(field_ids):
            raise DataError(f"Record matrix row {index + 1} has {len(row)} cells; "
                            f"schema has {len(field_ids)} columns.", "invalid")
        record_id = record_ids[index]
        if record_id in not_found:
            continue
        cells = {}
        for column, field_id in enumerate(field_ids):
            cells[field_id] = normalize_cell(field_types[column], row[column])
        records.append({"recordId": record_id, "fields": cells})
    return {
        "fields": fields,
        "fieldIds": field_ids,
        "fieldTypes": field_types,
        "timezone": timezone,
        "hasMore": has_more,
        "nextOffset": next_offset,
        "recordNotFound": sorted(not_found),
        "records": records,
        "rowCount": len(raw_rows),
        "rev": rev,
    }


def parse_record_page(data):
    return parse_matrix(data)


def validate_matrix_field_types(matrix, expected_field_types):
    if expected_field_types is None:
        return
    field_types = dict(zip(matrix["fieldIds"], matrix["fieldTypes"]))
    for field_id, field_type in expected_field_types.items():
        if field_id not in field_types:
            raise DataError(f"Record matrix is missing field {field_id}.", "invalid")
        if field_types[field_id] != field_type:
            raise DataError(
                f"Record matrix field {field_id} must be a {field_type} column.", "invalid")


def parse_record(data, record_id, expected_field_types=None):
    matrix = parse_matrix(data)
    validate_matrix_field_types(matrix, expected_field_types)
    if record_id in matrix["recordNotFound"]:
        raise DataError("Record not found in response.", "not_found")
    matches = [item["fields"] for item in matrix["records"] if item["recordId"] == record_id]
    if len(matches) > 1:
        raise DataError("Response contains duplicate records.", "conflict")
    if not matches:
        if matrix["records"]:
            raise DataError("Response contains another record.", "conflict")
        raise DataError("Record not found in response.", "not_found")
    if len(matrix["records"]) != 1:
        raise DataError("Response contains another record.", "conflict")
    return matches[0]


def field_entry(raw, field_id):
    if not isinstance(raw, dict):
        raise DataError("Invalid field response.", "invalid")
    values = []
    for key in ("field_id", "id"):
        if key in raw:
            values.append(raw[key])
    if not values:
        raise DataError("Missing field ID in response.", "missing")
    if len(set(map(str, values))) != 1:
        raise DataError("Conflicting field ID in response.", "conflict")
    ident = values[0]
    if not isinstance(ident, str) or not ident.strip():
        raise DataError("Invalid field ID in response.", "missing")
    if ident != field_id:
        raise DataError("Response contains another field.", "conflict")
    return raw


def parse_field(data, field_id):
    if not isinstance(data, dict):
        raise DataError("Invalid field response.", "invalid")
    if "field" in data:
        if data["field"] is None:
            raise DataError("Missing field in response.", "missing")
        candidates = [data["field"]]
    elif isinstance(data.get("fields"), list):
        if len(data["fields"]) != 1:
            raise DataError("Conflicting field list in response.", "conflict")
        candidates = data["fields"]
    else:
        candidates = [data]
    matches = [field_entry(raw, field_id) for raw in candidates]
    if len(matches) != 1:
        raise DataError("Conflicting duplicate fields in response.", "conflict")
    return matches[0]


def select_value(fields, field_id):
    if not isinstance(fields, dict) or field_id not in fields:
        return "missing", None
    raw = fields[field_id]
    if raw is None or raw == []:
        return "missing", None
    if not isinstance(raw, list):
        return "conflict", None
    if len(raw) != 1 or not isinstance(raw[0], str) or not raw[0].strip():
        return "conflict", None
    return "ok", raw[0]


def link_table_id(field):
    if not isinstance(field, dict):
        raise DataError("Invalid link table in field.", "invalid")
    values = []
    for key in ("link_table", "link_table_id"):
        value = field.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            if not IDENTIFIER.fullmatch(value):
                raise DataError("Invalid link table in field.", "invalid")
            values.append(value)
        elif isinstance(value, dict):
            found = False
            for name in ("table_id", "id"):
                if name in value:
                    item = value[name]
                    if not isinstance(item, str) or not IDENTIFIER.fullmatch(item):
                        raise DataError("Invalid link table in field.", "invalid")
                    values.append(item)
                    found = True
            if not found:
                raise DataError("Invalid link table in field.", "invalid")
        else:
            raise DataError("Invalid link table in field.", "invalid")
    if not values:
        return None
    if len(set(values)) != 1:
        raise DataError("Conflicting link table in field.", "conflict")
    return values[0]


def false_or_missing(field, key):
    value = field.get(key, False)
    return value is False or value is None


def _record_id_from(raw):
    if not isinstance(raw, dict):
        raise DataError("Invalid record response.", "invalid")
    values = []
    for key in ("record_id", "id"):
        if key in raw:
            values.append(raw[key])
    if not values:
        return None
    if len(set(map(str, values))) != 1:
        raise DataError("Conflicting record ID in response.", "conflict")
    value = values[0]
    if not isinstance(value, str) or not value.strip():
        raise DataError("Invalid record ID in response.", "invalid")
    return value


def extract_record_id(raw):
    return _record_id_from(raw)


def created_record_id(data):
    """Extract the single created record ID from direct or CLI wrapped responses."""
    if not isinstance(data, dict):
        raise DataError("Invalid created record response.", "invalid")
    identifiers = set()
    top = _record_id_from(data)
    if top is not None:
        identifiers.add(top)
    if "record" in data:
        record = data["record"]
        if record is None:
            raise DataError("Missing created record in response.", "missing")
        if isinstance(record, list):
            if len(record) != 1:
                raise DataError("Conflicting created records in response.", "conflict")
            record = record[0]
        inner = _record_id_from(record)
        if inner is not None:
            identifiers.add(inner)
    if "record_id_list" in data:
        items = data["record_id_list"]
        if not isinstance(items, list) or not items or any(
                not isinstance(item, str) or not item for item in items):
            raise DataError("Invalid created record list in response.", "invalid")
        identifiers.update(items)
    if not identifiers:
        raise DataError("Missing created record ID in response.", "missing")
    if len(identifiers) != 1:
        raise DataError("Conflicting created record IDs in response.", "conflict")
    return next(iter(identifiers))
