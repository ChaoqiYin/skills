#!/usr/bin/env python3
"""Validate the configured parent record field and read parent context without writing."""

import argparse
import json
from pathlib import Path
import sys


SCRIPT = Path(__file__).resolve()
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

import record_ops
from record_ops import DataError, RecordError


def verify_record_table(data, table_id):
    if not isinstance(data, dict):
        raise DataError("Invalid record response.", "invalid")
    for key in ("table_id", "tableId"):
        value = data.get(key)
        if value is not None and value != table_id:
            raise DataError("Record response belongs to another table.", "conflict")


def parse_table_record(data, record_id, table_id, expected_field_types=None):
    verify_record_table(data, table_id)
    return record_ops.parse_record(data, record_id, expected_field_types)


def parse_view(data, view_id, table_id):
    if not isinstance(data, dict):
        raise DataError("Invalid hierarchy view response.", "invalid")
    view = data.get("view", data)
    if not isinstance(view, dict):
        raise DataError("Invalid hierarchy view response.", "invalid")
    for container in (data, view):
        for key in ("table_id", "tableId"):
            value = container.get(key)
            if value is not None and value != table_id:
                raise DataError("Hierarchy view belongs to another table.", "conflict")
    values = []
    for key in ("view_id", "id"):
        if key in view:
            value = view[key]
            if not isinstance(value, str) or not value.strip():
                raise DataError("Invalid view ID in hierarchy response.", "invalid")
            values.append(value)
    if not values:
        raise DataError("Missing view ID in hierarchy response.", "missing")
    if len(set(values)) != 1 or values[0] != view_id:
        raise DataError("Hierarchy view ID did not match the requested view.", "conflict")
    return view


def hierarchy_field_from_view(data, view_id, table_id):
    view = parse_view(data, view_id, table_id)
    if "property" not in view or view["property"] is None:
        return None
    prop = view["property"]
    if not isinstance(prop, dict):
        raise DataError("Invalid hierarchy view properties.", "invalid")
    if "hierarchy_config" not in prop or prop["hierarchy_config"] is None:
        return None
    config = prop["hierarchy_config"]
    if not isinstance(config, dict):
        raise DataError("Invalid native hierarchy configuration.", "conflict")
    if "field_id" not in config or config["field_id"] is None:
        return None
    field_id = config["field_id"]
    if not isinstance(field_id, str) or not record_ops.IDENTIFIER.fullmatch(field_id):
        raise DataError("Invalid native hierarchy field ID.", "conflict")
    return field_id


def validate_hierarchy_field(field, field_id, table_id, mapping=None):
    if (field.get("type") != "link" or not record_ops.false_or_missing(field, "is_primary")
            or not isinstance(field.get("name"), str) or not field["name"].strip()):
        raise DataError("Parent record field must be a named non-primary link field.",
                        "conflict")
    for key in ("table_id", "tableId"):
        if key in field and field[key] is not None and field[key] != table_id:
            raise DataError("Parent record field belongs to another table.", "conflict")
    if not record_ops.false_or_missing(field, "bidirectional") \
            or not record_ops.false_or_missing(field, "multiple"):
        raise DataError("Parent record field must be single-direction and single-parent.",
                        "conflict")
    try:
        linked = record_ops.link_table_id(field)
    except DataError:
        raise DataError("Parent record field has conflicting link table metadata.",
                        "conflict") from None
    if linked != table_id:
        raise DataError("Parent record field must link to the configured task table.",
                        "conflict")
    if isinstance(mapping, dict):
        for key, value in mapping.items():
            if value == field_id and key != "parentRecord":
                raise DataError(
                    f"Parent record field conflicts with issueTracker.fields.{key}.", "conflict")


def resolve_parent_field(project, tracker):
    mapping = record_ops.field_mapping(tracker)
    field_id = mapping.get("parentRecord")
    if field_id is None:
        raise RecordError("Configure issueTracker.fields.parentRecord first.",
                          "configuration", 2)
    base, table = record_ops.target(tracker)
    data = record_ops.bot_call(
        project, "base", "+field-get", "--base-token", base, "--table-id", table,
        "--field-id", field_id)
    try:
        field = record_ops.parse_field(data, field_id)
        validate_hierarchy_field(field, field_id, table, mapping)
    except DataError as error:
        raise RecordError(f"Cannot verify the parent record field: {error}",
                          "hierarchy", 2) from None
    return {"id": field_id, "name": field["name"]}


def link_record_ids(raw):
    if raw is None:
        return []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        raise DataError("Invalid parent record cell.", "conflict")
    result = []
    for item in raw:
        if isinstance(item, str) and record_ops.IDENTIFIER.fullmatch(item):
            result.append(item)
        elif isinstance(item, dict):
            values = [item[key] for key in ("id", "record_id", "recordId") if key in item]
            if not values or len(set(map(str, values))) != 1 \
                    or not isinstance(values[0], str) \
                    or not record_ops.IDENTIFIER.fullmatch(values[0]):
                raise DataError("Invalid parent record cell.", "conflict")
            result.append(values[0])
        else:
            raise DataError("Invalid parent record cell.", "conflict")
    return result


def read_parent(project, tracker, record_id):
    record_id = record_ops.identifier(record_id, "record ID")
    parent_field = resolve_parent_field(project, tracker)
    field_id = parent_field["id"]
    base, table = record_ops.target(tracker)
    data = record_ops.bot_call(
        project, "base", "+record-get", "--base-token", base, "--table-id", table,
        "--record-id", record_id)
    try:
        fields = parse_table_record(data, record_id, table, {field_id: "link"})
    except DataError as error:
        raise RecordError(f"Cannot verify record parent: {error}",
                          "hierarchy", 1) from None
    if field_id not in fields:
        raise RecordError("Record response is missing the parent record field.",
                          "hierarchy", 1)
    try:
        parents = link_record_ids(fields.get(field_id))
    except DataError as error:
        raise RecordError(f"Invalid or ambiguous parent record value: {error}",
                          "hierarchy", 2) from None
    result = {"recordId": record_id, "fieldId": field_id,
              "parentRecordId": None, "parentFields": None}
    if not parents:
        return result
    if len(parents) != 1:
        raise RecordError("Record parent field contains multiple parent records.",
                          "hierarchy", 2)
    parent_id = parents[0]
    data = record_ops.bot_call(
        project, "base", "+record-get", "--base-token", base, "--table-id", table,
        "--record-id", parent_id)
    try:
        parent_fields = parse_table_record(data, parent_id, table)
    except DataError as error:
        raise RecordError(f"Parent record could not be verified: {error}",
                          "invalid_parent", 2) from None
    result["parentRecordId"] = parent_id
    result["parentFields"] = parent_fields
    return result


def emit(envelope, stream):
    print(json.dumps(envelope, ensure_ascii=False, allow_nan=False), file=stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    parent = commands.add_parser("read-parent")
    parent.add_argument("--record-id", required=True)
    args = parser.parse_args(argv)
    try:
        unused_config, tracker, unused_root = record_ops.load_project(args.project)
        data = read_parent(args.project, tracker, args.record_id)
        emit({"ok": True, "identity": "bot", "data": data}, sys.stdout)
        return 0
    except RecordError as error:
        emit({"ok": False, "identity": None,
              "error": {"type": error.kind, "message": str(error)}}, sys.stderr)
        return error.status
    except (ValueError, KeyError, TypeError, OSError) as error:
        emit({"ok": False, "identity": None,
              "error": {"type": "api_error", "message": str(error)}}, sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
