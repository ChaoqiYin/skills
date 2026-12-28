#!/usr/bin/env python3
"""Create a child record using the configured parent record field."""

import argparse
import json
from pathlib import Path
import sys


SCRIPT = Path(__file__).resolve()
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

import hierarchy
import record_ops
from record_ops import DataError, RecordError


def parent_field_for(project, tracker):
    return hierarchy.resolve_parent_field(project, tracker)


def verify_parent_record(project, tracker, parent_record_id):
    base, table = record_ops.target(tracker)
    data = record_ops.bot_call(
        project, "base", "+record-get", "--base-token", base, "--table-id", table,
        "--record-id", parent_record_id)
    try:
        hierarchy.parse_table_record(data, parent_record_id, table)
    except DataError as error:
        raise RecordError(f"Cannot verify the parent record in the target table: {error}",
                          "invalid_parent", 2) from None


def build_payload(raw, parent_field, parent_record_id):
    try:
        payload = json.loads(raw, object_pairs_hook=record_ops.unique_object,
                             parse_constant=record_ops.reject_constant)
    except (ValueError, RecursionError):
        raise RecordError("Expected a JSON object of record fields.", "invalid_arguments", 2) \
            from None
    if not isinstance(payload, dict):
        raise RecordError("Expected a JSON object of record fields.", "invalid_arguments", 2)
    if any(not isinstance(key, str) or not key.strip() for key in payload):
        raise RecordError("Field identifiers must be non-empty strings.", "invalid_arguments", 2)
    blocked = {parent_field["id"], parent_field["name"]}
    if any(key in blocked for key in payload):
        raise RecordError(
            "Do not set the parent record field in --json; use --parent-record-id.",
            "invalid_arguments", 2)
    result = dict(payload)
    result[parent_field["id"]] = [{"id": parent_record_id}]
    return result


def created_record_id(data):
    try:
        record_id = record_ops.created_record_id(data)
    except DataError as error:
        raise RecordError(f"Created record response could not be verified: {error}",
                          "verification", 1) from None
    if not record_ops.IDENTIFIER.fullmatch(record_id):
        raise RecordError("Created record ID could not be verified.", "verification", 1)
    return record_id


def link_ids(raw):
    return hierarchy.link_record_ids(raw)


def create_child(project, tracker, parent_field, parent_record_id, payload):
    base, table = record_ops.target(tracker)
    data = record_ops.bot_call(
        project, "base", "+record-upsert", "--base-token", base, "--table-id", table,
        "--json", json.dumps(payload, ensure_ascii=False, allow_nan=False))
    record_id = created_record_id(data)
    try:
        readback = record_ops.bot_call(
            project, "base", "+record-get", "--base-token", base, "--table-id", table,
            "--record-id", record_id)
    except RecordError as error:
        raise RecordError(
            f"Created child record {record_id} could not be read: {error}; "
            "inspect the table before retrying.", error.kind, error.status) from None
    try:
        fields = hierarchy.parse_table_record(
            readback, record_id, table, {parent_field["id"]: "link"})
        linked = link_ids(fields.get(parent_field["id"]))
    except DataError as error:
        raise RecordError(
            f"Created child record {record_id} could not be verified: {error}; "
            "inspect the table before retrying.", "verification", 1) from None
    if linked != [parent_record_id]:
        raise RecordError(
            f"Created child record {record_id} parent link did not match; "
            "inspect the table before retrying.", "verification", 1)
    return record_id


def emit(envelope, stream):
    print(json.dumps(envelope, ensure_ascii=False, allow_nan=False), file=stream)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--parent-record-id", required=True)
    create.add_argument("--json", required=True)
    args = parser.parse_args(argv)
    try:
        unused_config, tracker, unused_root = record_ops.load_project(args.project)
        parent_record_id = record_ops.identifier(args.parent_record_id, "parent record ID")
        parent_field = parent_field_for(args.project, tracker)
        verify_parent_record(args.project, tracker, parent_record_id)
        payload = build_payload(args.json, parent_field, parent_record_id)
        record_id = create_child(args.project, tracker, parent_field, parent_record_id, payload)
        emit({"ok": True, "identity": "bot", "data": {
            "recordId": record_id,
            "parentRecordId": parent_record_id,
            "fieldId": parent_field["id"],
            "verified": True,
        }}, sys.stdout)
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
