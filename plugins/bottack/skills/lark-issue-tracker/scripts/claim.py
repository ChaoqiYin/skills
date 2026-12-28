#!/usr/bin/env python3
"""Decide whether a Feishu record may be claimed or promoted, and verify after writing."""

import argparse
import json
from pathlib import Path
import sys


SCRIPT = Path(__file__).resolve()
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

import record_ops
import record_query
from record_ops import DataError, RecordError


TASK_TYPE = "任务"
KNOWN_TASK_TYPES = ("缺陷", "需求", "任务")
PHASE_STATES = {
    "new": ("pending", "ready"),
    "cancelled": ("cancelled",),
    "delivery": ("in_review", "awaiting_acceptance", "awaiting_merge"),
    "recovery": ("in_progress", "blocked"),
}


class StateResolver:
    """Resolve both configured option IDs and names against the status field schema."""

    def __init__(self, key_by_option, identifier_index, names_by_key=None):
        self.key_by_option = key_by_option
        self.identifier_index = identifier_index
        self.names_by_key = names_by_key or {}

    def name(self, key):
        return self.names_by_key.get(key)

    def resolve(self, value):
        if not isinstance(value, str) or not value:
            return "conflict", None
        index = self.identifier_index.get(value)
        if index is None:
            return "unknown", None
        key = self.key_by_option.get(index)
        if key is None:
            return "unknown", None
        return "ok", key


def load_claim_config(project):
    unused_config, tracker, unused_root = record_ops.load_project(project)
    fields = record_ops.field_mapping(tracker)
    task_type_field = fields.get("taskType")
    status_field = fields.get("status")
    if not task_type_field or not status_field:
        raise RecordError("Configure issueTracker.fields.taskType and status first.",
                          "configuration", 2)
    if task_type_field == status_field:
        raise RecordError("taskType and status must use different fields.", "configuration", 2)
    states = record_ops.state_mapping(tracker)
    return tracker, task_type_field, status_field, states


def load_scan_config(project, phase):
    unused_config, tracker, unused_root = record_ops.load_project(project)
    field_keys = ("status", "taskType") if phase == "new" else ("status",)
    fields = record_ops.field_mapping(tracker, keys=field_keys)
    status_field = fields.get("status")
    if not status_field:
        raise RecordError("Configure issueTracker.fields.status first.", "configuration", 2)
    task_type_field = None
    if phase == "new":
        task_type_field = fields.get("taskType")
        if not task_type_field:
            raise RecordError("Configure issueTracker.fields.taskType and status first.",
                              "configuration", 2)
        if task_type_field == status_field:
            raise RecordError("taskType and status must use different fields.",
                              "configuration", 2)
    raw_states = tracker.get("states")
    if not isinstance(raw_states, dict):
        raise RecordError("Missing issueTracker.states mapping.", "configuration", 2)
    selected = []
    for key in PHASE_STATES[phase]:
        label = raw_states.get(key)
        if label is None:
            if phase == "new":
                raise RecordError("Incomplete issueTracker.states mapping.",
                                  "configuration", 2)
            continue
        if not isinstance(label, str) or not label.strip():
            raise RecordError("Invalid issueTracker.states mapping.", "configuration", 2)
        selected.append(key)
    if not selected:
        raise RecordError(
            f"Configure issueTracker.states for the {phase} scan phase.", "configuration", 2)
    states = {
        key: label for key, label in raw_states.items()
        if isinstance(label, str) and label.strip()
    }
    return tracker, task_type_field, status_field, states, tuple(selected)


def read_field(project, tracker, field_id):
    base, table = record_ops.target(tracker)
    data = record_ops.bot_call(
        project, "base", "+field-get", "--base-token", base, "--table-id", table,
        "--field-id", field_id)
    return record_ops.parse_field(data, field_id)


def parse_v1_field_page(data):
    if not isinstance(data, dict):
        raise DataError("Invalid v1 field list response.", "invalid")
    items = data.get("items")
    if not isinstance(items, list):
        raise DataError("v1 field list items must be an array.", "invalid")
    has_more = data.get("has_more", False)
    if not isinstance(has_more, bool):
        raise DataError("v1 field list has_more must be a boolean.", "invalid")
    next_token = data.get("page_token")
    if has_more and (not isinstance(next_token, str) or not next_token.strip()):
        raise DataError("v1 field list is missing a page token.", "invalid")
    return items, has_more, next_token


def v1_status_options(project, tracker, status_field, v3_field):
    base, table = record_ops.target(tracker)
    token = None
    seen_tokens = set()
    pages = 0
    matches = []
    while True:
        arguments = [
            "base", "+field-list-v1", "--base-token", base, "--table-id", table,
            "--page-size", "100",
        ]
        if token is not None:
            arguments.extend(["--page-token", token])
        data = record_ops.bot_call(project, *arguments)
        try:
            items, has_more, next_token = parse_v1_field_page(data)
        except DataError as error:
            raise RecordError(f"Cannot verify the configured status field options: {error}",
                              "configuration", 2) from None
        for item in items:
            if not isinstance(item, dict):
                raise RecordError("Invalid v1 field entry.", "configuration", 2)
            field_id = None
            for key in ("field_id", "id"):
                if key in item:
                    value = item[key]
                    if not isinstance(value, str) or not value.strip():
                        raise RecordError("Invalid v1 field ID.", "configuration", 2)
                    if field_id is not None and field_id != value:
                        raise RecordError("Conflicting v1 field ID.", "configuration", 2)
                    field_id = value
            if field_id is None:
                raise RecordError("Missing v1 field ID.", "configuration", 2)
            if field_id == status_field:
                matches.append(item)
        pages += 1
        if not has_more:
            break
        if next_token in seen_tokens:
            raise RecordError("v1 field list pagination repeated a token.",
                              "configuration", 2)
        if pages >= 10000:
            raise RecordError("Too many v1 field list pages.", "configuration", 2)
        seen_tokens.add(next_token)
        token = next_token
    if len(matches) != 1:
        raise RecordError("Cannot verify a unique status field in v1 metadata.",
                          "configuration", 2)
    item = matches[0]
    if type(item.get("type")) is not int or item.get("type") != 3:
        raise RecordError("Configured status field must be a single-select field.",
                          "configuration", 2)
    field_name = item.get("field_name")
    if field_name is not None and field_name != v3_field.get("name"):
        raise RecordError("v3 and v1 status field names differ.", "configuration", 2)
    prop = item.get("property")
    if not isinstance(prop, dict) or not isinstance(prop.get("options"), list):
        raise RecordError("Invalid v1 status field options.", "configuration", 2)
    options = prop["options"]
    if not options:
        raise RecordError("Cannot verify configured status field options.",
                          "configuration", 2)
    return options


def add_v1_option_ids(project, tracker, status_field, v3_field, name_by_index,
                      identifier_index):
    v1_options = v1_status_options(project, tracker, status_field, v3_field)
    name_to_index = {}
    for index, name in name_by_index.items():
        if name in name_to_index:
            raise RecordError("Ambiguous status field option identifiers.",
                              "configuration", 2)
        name_to_index[name] = index
    v1_ids = {}
    v1_names = {}
    for option in v1_options:
        if not isinstance(option, dict):
            raise RecordError("Invalid option in v1 status field metadata.",
                              "configuration", 2)
        option_id = option.get("id")
        name = option.get("name")
        if not isinstance(option_id, str) or not option_id.strip():
            raise RecordError("v1 status field option is missing an ID.",
                              "configuration", 2)
        if not isinstance(name, str) or not name.strip():
            raise RecordError("v1 status field option is missing a name.",
                              "configuration", 2)
        if option_id in v1_ids:
            raise RecordError("Ambiguous v1 status field option IDs.",
                              "configuration", 2)
        if name in v1_names:
            raise RecordError("Ambiguous v1 status field option names.",
                              "configuration", 2)
        if name not in name_to_index:
            raise RecordError("v1 status field options do not match v3 options.",
                              "configuration", 2)
        v1_ids[option_id] = name
        v1_names[name] = option_id
    if set(v1_names) != set(name_to_index):
        raise RecordError("v1 status field options do not match v3 options.",
                          "configuration", 2)
    for option_id, name in v1_ids.items():
        index = name_to_index[name]
        previous = identifier_index.get(option_id)
        if previous is not None and previous != index:
            raise RecordError("Ambiguous status field option identifiers.",
                              "configuration", 2)
        identifier_index[option_id] = index


def resolve_states(project, tracker, status_field, states, keys=None):
    try:
        field = read_field(project, tracker, status_field)
    except DataError as error:
        raise RecordError(f"Cannot verify the configured status field: {error}",
                          "configuration", 2) from None
    if (field.get("type") != "select"
            or field.get("multiple", False) not in (False, None)
            or field.get("is_primary") is True
            or not isinstance(field.get("name"), str) or not field["name"].strip()):
        raise RecordError("Configured status field must be a non-primary single-select field.",
                          "configuration", 2)
    options = field.get("options")
    if not isinstance(options, list) or not options:
        raise RecordError("Cannot verify configured status field options.",
                          "configuration", 2)
    identifier_index = {}
    name_by_index = {}
    option_has_ids = []
    for index, option in enumerate(options):
        if not isinstance(option, dict):
            raise RecordError("Invalid option in configured status field.", "configuration", 2)
        name = option.get("name")
        if not isinstance(name, str) or not name.strip():
            raise RecordError("Configured status field option is missing a name.",
                              "configuration", 2)
        name_by_index[index] = name
        identifiers = {name}
        has_id = False
        for key in ("id", "option_id"):
            if key in option and option[key] is not None:
                value = option[key]
                if not isinstance(value, str) or not value.strip():
                    raise RecordError("Invalid status field option identifier.",
                                      "configuration", 2)
                identifiers.add(value)
                has_id = True
        option_has_ids.append(has_id)
        for identifier in identifiers:
            previous = identifier_index.get(identifier)
            if previous is not None and previous != index:
                raise RecordError("Ambiguous status field option identifiers.",
                                  "configuration", 2)
            identifier_index[identifier] = index
    if keys is None:
        selected = {key: value for key, value in states.items() if value is not None}
        other_states = {}
    else:
        selected = {
            key: states[key] for key in keys
            if key in states and states[key] is not None
        }
        other_states = {
            key: value for key, value in states.items()
            if key not in keys and value is not None
        }
    v3_has_all_ids = all(option_has_ids)
    unresolved_selected = any(
        value not in identifier_index for value in selected.values())
    unknown_other = any(
        value not in identifier_index for value in other_states.values())
    if not v3_has_all_ids and (unresolved_selected or unknown_other):
        add_v1_option_ids(
            project, tracker, status_field, field, name_by_index, identifier_index)
    key_by_option = {}
    for key, configured in selected.items():
        if configured is None:
            continue
        index = identifier_index.get(configured)
        if index is None:
            raise RecordError(
                f"Cannot resolve configured state {key} against status field options. "
                "Use the actual option name if option IDs are omitted.",
                "configuration", 2)
        if index in key_by_option and key_by_option[index] != key:
            raise RecordError("Conflicting issueTracker.states mapping.", "configuration", 2)
        key_by_option[index] = key
    for key, configured in other_states.items():
        index = identifier_index.get(configured)
        if index is not None and index in key_by_option:
            raise RecordError("Conflicting issueTracker.states mapping.",
                              "configuration", 2)
    names_by_key = {
        key: name_by_index[index] for index, key in key_by_option.items()
        if index in name_by_index
    }
    return StateResolver(key_by_option, identifier_index, names_by_key)


def read_record(project, tracker, record_id, expected_field_types=None):
    base, table = record_ops.target(tracker)
    data = record_ops.bot_call(
        project, "base", "+record-get", "--base-token", base, "--table-id", table,
        "--record-id", record_id)
    return record_ops.parse_record(data, record_id, expected_field_types)


def evaluate(fields, task_type_field, status_field, state_resolver, transition, verify=False):
    key = "verified" if verify else "eligible"
    type_status, raw_type = record_ops.select_value(fields, task_type_field)
    state_status, raw_state = record_ops.select_value(fields, status_field)
    result = {
        "transition": transition,
        key: False,
        "reason": "ok",
        "taskType": raw_type if isinstance(raw_type, str) else None,
        "state": None,
        "stateLabel": raw_state if isinstance(raw_state, str) else None,
    }

    def fail(reason):
        result["reason"] = reason
        return result

    if type_status == "missing":
        return fail("missing_type")
    if type_status == "conflict":
        return fail("conflict")
    type_ok = raw_type == TASK_TYPE
    if not type_ok and raw_type not in KNOWN_TASK_TYPES:
        return fail("unknown_type")
    if state_status == "missing":
        return fail("missing_state")
    if state_status == "conflict":
        return fail("conflict")
    state_status, logical = state_resolver.resolve(raw_state)
    if state_status == "conflict":
        return fail("conflict")
    if state_status == "unknown" or logical is None:
        return fail("unknown_state")
    result["state"] = logical
    if not type_ok:
        return fail("type_changed" if verify else "not_task")
    expected = ("in_progress" if transition == "claim" else "ready") if verify \
        else ("ready" if transition == "claim" else "pending")
    if logical != expected:
        return fail("state_mismatch")
    result[key] = True
    return result


def scan_filter(task_type_field, status_field, state_resolver, phase):
    keys = [key for key in PHASE_STATES[phase]
            if phase == "new" or state_resolver.name(key) is not None]
    if not keys:
        raise RecordError(f"No configured statuses are available for the {phase} phase.",
                          "configuration", 2)
    labels = []
    for key in keys:
        label = state_resolver.name(key)
        if not isinstance(label, str) or not label:
            raise RecordError(
                f"Cannot resolve configured state {key} for the {phase} phase.",
                "configuration", 2)
        labels.append(label)
    conditions = [[status_field, "intersects", labels]]
    field_ids = [status_field]
    expected = {status_field: "select"}
    if task_type_field is not None:
        conditions.append([task_type_field, "intersects", [TASK_TYPE]])
        field_ids.append(task_type_field)
        expected[task_type_field] = "select"
    try:
        record_filter = record_query.build_filter(conditions, "and")
    except ValueError as error:
        raise RecordError(f"Cannot build record query filter: {error}",
                          "configuration", 2) from None
    return keys, field_ids, expected, record_filter


def scan(project, tracker, task_type_field, status_field, states, page_size=100,
         phase="new"):
    base, table = record_ops.target(tracker)
    keys, field_ids, expected_types, query_filter = scan_filter(
        task_type_field, status_field, states, phase)
    filter_text = record_query.serialize_filter(query_filter)
    offset = 0
    pages = 0
    seen = {}
    conflicts = set()
    order = []
    skipped = []
    schema = None
    visited = {offset}
    while True:
        arguments = [
            "base", "+record-list", "--base-token", base, "--table-id", table,
            "--offset", str(offset), "--limit", str(page_size),
            "--filter-json", filter_text,
        ]
        for field_id in field_ids:
            arguments.extend(["--field-id", field_id])
        data = record_ops.bot_call(project, *arguments)
        try:
            matrix = record_ops.parse_matrix(data)
            record_ops.validate_matrix_field_types(matrix, expected_types)
        except DataError as error:
            raise RecordError(str(error), "invalid_record_response", 1) from None
        current_schema = (tuple(matrix["fields"]), tuple(matrix["fieldIds"]),
                          tuple(matrix["fieldTypes"]), matrix["timezone"])
        if schema is None:
            schema = current_schema
        elif current_schema != schema:
            raise RecordError("Record schema changed between pages.", "invalid_record_response", 1)
        pages += 1
        for record in matrix["records"]:
            record_id = record["recordId"]
            fields = record["fields"]
            if not isinstance(record_id, str) or not record_ops.IDENTIFIER.fullmatch(record_id):
                skipped.append({"recordId": record_id, "reason": "invalid"})
                continue
            signature = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            if record_id in seen:
                if seen[record_id][0] != signature:
                    conflicts.add(record_id)
                    skipped.append({"recordId": record_id, "reason": "conflict"})
                continue
            seen[record_id] = (signature, fields)
            order.append(record_id)
        if matrix["hasMore"]:
            if matrix["nextOffset"] is not None:
                new_offset = matrix["nextOffset"]
                if new_offset <= offset:
                    raise RecordError("Record pagination did not advance.", "invalid_record_response", 1)
            else:
                if matrix["rowCount"] <= 0:
                    raise RecordError("Record pagination did not advance.", "invalid_record_response", 1)
                new_offset = offset + matrix["rowCount"]
            if new_offset in visited:
                raise RecordError("Record pagination repeated an offset.", "invalid_record_response", 1)
            if pages >= 10000:
                raise RecordError("Too many record pages.", "api_error", 1)
            visited.add(new_offset)
            offset = new_offset
            continue
        break
    if phase != "new":
        groups = {key: [] for key in keys}
        records = []
        for record_id in order:
            if record_id in conflicts:
                continue
            fields = seen[record_id][1]
            status, raw_state = record_ops.select_value(fields, status_field)
            if status == "conflict":
                skipped.append({"recordId": record_id, "reason": "conflict"})
                continue
            if status != "ok":
                continue
            resolved, logical = states.resolve(raw_state)
            if resolved != "ok" or logical not in groups:
                continue
            item = {"recordId": record_id, "state": logical}
            groups[logical].append(item)
            records.append(item)
        result = {"records": records}
        result.update(groups)
        result.update({"skipped": skipped, "pages": pages})
        return result
    pending = []
    ready = []
    records = []
    for record_id in order:
        if record_id in conflicts:
            continue
        fields = seen[record_id][1]
        decision = evaluate(fields, task_type_field, status_field, states, "claim", verify=False)
        if decision["eligible"]:
            item = {"recordId": record_id, "taskType": decision["taskType"],
                    "state": decision["state"], "transition": "claim",
                    "eligible": True, "reason": "ok"}
            ready.append(item)
            records.append(item)
            continue
        decision = evaluate(fields, task_type_field, status_field, states, "promote", verify=False)
        if decision["eligible"]:
            item = {"recordId": record_id, "taskType": decision["taskType"],
                    "state": decision["state"], "transition": "promote",
                    "eligible": True, "reason": "ok"}
            pending.append(item)
            records.append(item)
    return {"records": records, "pending": pending, "ready": ready,
            "skipped": skipped, "pages": pages}


def emit(envelope, stream):
    print(json.dumps(envelope, ensure_ascii=False, allow_nan=False), file=stream)


def decision_output(record_id, transition, verify, decision=None, reason=None):
    key = "verified" if verify else "eligible"
    data = decision if decision is not None else {
        "transition": transition,
        key: False,
        "reason": reason or "conflict",
        "taskType": None,
        "state": None,
        "stateLabel": None,
    }
    data = dict(data, recordId=record_id)
    emit({"ok": bool(data.get(key)), "identity": "bot", "data": data}, sys.stdout)
    return 0 if data.get(key) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "verify"):
        command = commands.add_parser(name)
        command.add_argument("--record-id", required=True)
        command.add_argument("--transition", choices=["claim", "promote"], required=True)
    scan_command = commands.add_parser("scan")
    scan_command.add_argument("--page-size", type=int, default=100)
    scan_command.add_argument("--phase", default="new")
    args = parser.parse_args(argv)
    try:
        if args.command == "scan":
            if args.phase not in PHASE_STATES:
                raise RecordError("Invalid scan phase.", "invalid_arguments", 2)
            if not 1 <= args.page_size <= 200:
                raise RecordError("Invalid page size.", "invalid_arguments", 2)
            tracker, task_type_field, status_field, states, keys = load_scan_config(
                args.project, args.phase)
            state_resolver = resolve_states(
                args.project, tracker, status_field, states, keys=keys)
            data = scan(args.project, tracker, task_type_field, status_field, state_resolver,
                        page_size=args.page_size, phase=args.phase)
            emit({"ok": True, "identity": "bot", "data": data}, sys.stdout)
            return 0
        tracker, task_type_field, status_field, states = load_claim_config(args.project)
        state_resolver = resolve_states(args.project, tracker, status_field, states)
        record_id = record_ops.identifier(args.record_id, "record ID")
        verify = args.command == "verify"
        try:
            fields = read_record(
                args.project, tracker, record_id,
                {task_type_field: "select", status_field: "select"})
        except DataError as error:
            return decision_output(record_id, args.transition, verify, reason=error.reason)
        decision = evaluate(fields, task_type_field, status_field, state_resolver,
                            args.transition, verify=verify)
        return decision_output(record_id, args.transition, verify, decision=decision)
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
