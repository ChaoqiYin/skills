#!/usr/bin/env python3
"""Create, read, validate, and atomically update local blocker handoffs."""

import argparse
import copy
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile


SCHEMA_PATH = Path(__file__).resolve().parents[1] / "assets/handoff.schema.json"
SCHEMA = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
INCOMPLETE = {"pending", "failed", "unknown", "not_authorized"}


class HandoffError(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise HandoffError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise HandoffError(f"Invalid JSON constant: {value}")


def load_json(path):
    text = sys.stdin.read() if str(path) == "-" else Path(path).read_text(encoding="utf-8")
    return json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)


def check_schema(value, schema, location="handoff"):
    if "$ref" in schema:
        reference = SCHEMA
        for part in schema["$ref"].removeprefix("#/").split("/"):
            reference = reference[part]
        return check_schema(value, reference, location)
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            try:
                check_schema(value, option, location)
                return
            except HandoffError:
                pass
        raise HandoffError(f"{location}: no allowed shape matches")
    kinds = {
        "object": lambda item: type(item) is dict,
        "array": lambda item: type(item) is list,
        "string": lambda item: type(item) is str,
        "integer": lambda item: type(item) is int,
        "null": lambda item: item is None,
    }
    expected = schema.get("type")
    if expected:
        options = expected if isinstance(expected, list) else [expected]
        if not any(kinds[option](value) for option in options):
            raise HandoffError(f"{location}: expected {expected}")
    if "const" in schema and (type(value) is not type(schema["const"]) or value != schema["const"]):
        raise HandoffError(f"{location}: invalid constant")
    if "enum" in schema and value not in schema["enum"]:
        raise HandoffError(f"{location}: unsupported value")
    if type(value) is dict:
        properties = schema.get("properties", {})
        if set(schema.get("required", [])) - value.keys():
            raise HandoffError(f"{location}: missing required fields")
        if schema.get("additionalProperties") is False and value.keys() - properties.keys():
            raise HandoffError(f"{location}: unknown fields")
        for name, item in value.items():
            if name in properties:
                check_schema(item, properties[name], f"{location}.{name}")
    if type(value) is list:
        if len(value) < schema.get("minItems", 0):
            raise HandoffError(f"{location}: too few items")
        if schema.get("uniqueItems") and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            raise HandoffError(f"{location}: duplicate items")
        for index, item in enumerate(value):
            check_schema(item, schema.get("items", {}), f"{location}[{index}]")
    if type(value) is str:
        if not value.strip() or len(value) < schema.get("minLength", 0):
            raise HandoffError(f"{location}: empty string")
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            raise HandoffError(f"{location}: invalid identifier")
        if schema.get("format") == "date-time":
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
                    raise ValueError("Invalid timestamp syntax")
                timestamp = datetime.fromisoformat(value)
                if timestamp.tzinfo is None:
                    raise ValueError("Missing timezone")
            except ValueError as error:
                raise HandoffError(f"{location}: expected a timestamp with timezone") from error
    if type(value) is int and value < schema.get("minimum", value):
        raise HandoffError(f"{location}: below minimum")


def blocker_key(task_id, issue_key):
    identity = json.dumps([task_id, issue_key], ensure_ascii=True, separators=(",", ":"))
    return "blk_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def validate(document):
    check_schema(document, SCHEMA)
    if document["blockerKey"] != blocker_key(document["task"]["id"], document["issueKey"]):
        raise HandoffError("blockerKey does not match the task and issue key")
    identifiers = [condition["id"] for condition in document["resumeConditions"]]
    if len(set(identifiers)) != len(identifiers):
        raise HandoffError("Resume condition identifiers must be unique")
    for condition in document["resumeConditions"]:
        if condition["status"] == "met" and not condition["evidence"]:
            raise HandoffError("A met resume condition requires evidence")
    if document["status"] == "resolved" and any(
        condition["status"] != "met" for condition in document["resumeConditions"]
    ):
        raise HandoffError("All resume conditions must be met before resolving a blocker")
    if document["status"] == "resolved" and (
        document["task"]["url"] or document["task"]["recordId"]
    ) and document["remoteOperations"]["resumeRecord"]["status"] == "not_required":
        raise HandoffError("A resolved linked task must retain its remote resume intent")
    if (document["status"] == "resolved" and document["resumeState"] == "unknown"
            and (document["task"]["url"] or document["task"]["recordId"])):
        raise HandoffError("Verify the pre-block state before resolving a linked task")
    if document["category"] == "business_decision" and document["decision"] is None:
        raise HandoffError("A business decision requires its decision details")
    for name, operation in document["remoteOperations"].items():
        if operation["status"] == "succeeded" and not operation["evidence"]:
            raise HandoffError(f"{name}: success requires evidence")
        if operation["status"] == "succeeded" and operation["error"] is not None:
            raise HandoffError(f"{name}: a successful operation cannot retain an error")
        if name == "comment" and operation["status"] == "succeeded" and not operation["id"]:
            raise HandoffError("A successful comment requires a comment identifier")
        if operation["status"] in {"failed", "unknown", "not_authorized"} and operation["error"] is None:
            raise HandoffError(f"{name}: this status requires a reason")
    if parse_timestamp(document["updatedAt"]) < parse_timestamp(document["createdAt"]):
        raise HandoffError("updatedAt must not precede createdAt")
    return document


def parse_timestamp(value):
    return datetime.fromisoformat(value)


def now():
    return datetime.now(timezone.utc).isoformat()


def handoff_directory(project_root, override=None):
    root = Path(project_root).resolve(strict=True)
    configuration_path = root / ".bottack/models.json"
    directory = override if override is not None else ".bottack/handoffs"
    if override is None and configuration_path.exists():
        configuration = load_json(configuration_path)
        if not isinstance(configuration, dict):
            raise HandoffError("The project configuration must be an object")
        tracker = configuration.get("issueTracker", {})
        if not isinstance(tracker, dict):
            raise HandoffError("issueTracker must be an object")
        directory = tracker.get("handoffDirectory", directory)
    if not isinstance(directory, str) or not directory.strip() or Path(directory).is_absolute():
        raise HandoffError("handoffDirectory must be a nonempty relative path")
    destination = (root / directory).resolve()
    if destination == root or not destination.is_relative_to(root):
        raise HandoffError("handoffDirectory must stay inside the project")
    return destination


def handoff_path(directory, key):
    if not re.fullmatch(r"blk_[0-9a-f]{24}", key):
        raise HandoffError("Invalid blocker key")
    path = directory / f"{key}.json"
    if path.is_symlink():
        raise HandoffError("Handoff files must not be symbolic links")
    return path


@contextmanager
def write_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ".handoff.lock"
    if path.is_symlink():
        raise HandoffError("The lock file must not be a symbolic link")
    with path.open("a", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


def atomic_write(path, document):
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary_path = Path(stream.name)
            json.dump(document, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def initialize(arguments, directory):
    key = blocker_key(arguments.task_id, arguments.issue_key)
    path = handoff_path(directory, key)
    timestamp = now()
    linked = bool(arguments.record_url or arguments.record_id)
    operations = {}
    for name in SCHEMA["properties"]["remoteOperations"]["properties"]:
        required = linked and name in {"blockRecord", "comment", "mention"}
        operations[name] = {
            "status": "pending" if required else "not_required",
            "id": None,
            "error": None,
            "evidence": [],
        }
    document = {
        "version": 1,
        "revision": 1,
        "task": {
            "id": arguments.task_id,
            "number": arguments.task_number,
            "url": arguments.record_url,
            "baseToken": arguments.base_token,
            "tableId": arguments.table_id,
            "recordId": arguments.record_id,
        },
        "runId": arguments.run_id,
        "blockerKey": key,
        "issueKey": arguments.issue_key,
        "phase": arguments.phase,
        "category": arguments.category,
        "status": "open",
        "summary": arguments.summary,
        "evidence": arguments.evidence,
        "attempts": [{
            "runId": arguments.run_id,
            "action": arguments.attempt,
            "result": arguments.attempt_result,
            "evidence": arguments.evidence,
        }],
        "resumeConditions": [
            {"id": f"condition-{index}", "description": value, "status": "pending", "evidence": []}
            for index, value in enumerate(arguments.condition, 1)
        ],
        "resumeState": arguments.resume_state,
        "nextStep": arguments.next_step,
        "completedWork": arguments.completed,
        "dependencies": arguments.dependency,
        "decision": {
            "personId": None, "authoritySource": None, "question": arguments.summary,
            "recommendation": None, "replyIds": [],
        } if arguments.category == "business_decision" else None,
        "remoteOperations": operations,
        "remoteHistory": [],
        "createdAt": timestamp,
        "updatedAt": timestamp,
    }
    validate(document)
    with write_lock(directory):
        if path.exists():
            current = validate(load_json(path))
            if current["task"]["id"] != arguments.task_id or current["issueKey"] != arguments.issue_key:
                raise HandoffError("The existing handoff has a different identity")
            return {"path": str(path), "created": False, "handoff": current}
        atomic_write(path, document)
    return {"path": str(path), "created": True, "handoff": document}


def update(arguments, directory):
    document = load_json(arguments.input)
    check_schema(document, SCHEMA)
    if document["status"] == "resolved" and (
        document["task"]["url"] or document["task"]["recordId"]
    ) and document["remoteOperations"]["resumeRecord"]["status"] == "not_required":
        document["remoteOperations"]["resumeRecord"]["status"] = "pending"
    validate(document)
    path = handoff_path(directory, document["blockerKey"])
    with write_lock(directory):
        current = validate(load_json(path))
        if document["revision"] != current["revision"]:
            raise HandoffError("Revision conflict: read the latest handoff and reconcile before writing")
        if any(document[name] != current[name] for name in ("createdAt", "issueKey", "blockerKey")):
            raise HandoffError("Handoff identity and creation time cannot change")
        if current["resumeState"] != "unknown" and current["resumeState"] != document["resumeState"]:
            if len(document["evidence"]) <= len(current["evidence"]):
                raise HandoffError("Correcting the resume state requires new evidence")
        if document["task"]["id"] != current["task"]["id"]:
            raise HandoffError("The task identity cannot change")
        for name in ("baseToken", "tableId", "recordId"):
            if current["task"][name] is not None and document["task"][name] != current["task"][name]:
                raise HandoffError("An established remote task identifier cannot change")
        for name in ("evidence", "attempts", "completedWork", "dependencies"):
            if document[name][:len(current[name])] != current[name]:
                raise HandoffError(f"{name}: preserve previous entries and append new evidence")
        old_conditions = {item["id"]: item["description"] for item in current["resumeConditions"]}
        new_conditions = {item["id"]: item["description"] for item in document["resumeConditions"]}
        if any(new_conditions.get(key) != value for key, value in old_conditions.items()):
            raise HandoffError("Existing resume condition identifiers and descriptions must be preserved")
        incoming_conditions = {item["id"]: item for item in document["resumeConditions"]}
        for condition in current["resumeConditions"]:
            incoming = incoming_conditions[condition["id"]]
            if incoming["evidence"][:len(condition["evidence"])] != condition["evidence"]:
                raise HandoffError("Resume condition evidence must be preserved and appended")
        if document["remoteHistory"] != current["remoteHistory"]:
            raise HandoffError("remoteHistory is managed by the writer and cannot be edited")
        history = copy.deepcopy(current["remoteHistory"])
        for name, operation in current["remoteOperations"].items():
            incoming = document["remoteOperations"][name]
            if incoming["evidence"][:len(operation["evidence"])] != operation["evidence"]:
                raise HandoffError(f"{name}: preserve previous remote evidence")
            if name in {"comment", "mention"} and operation["status"] == "succeeded" and (
                incoming["status"] != "succeeded" or incoming["id"] != operation["id"]
            ):
                raise HandoffError(f"{name}: preserve successful results and identifiers")
            if operation["status"] == "unknown" and incoming["status"] == "pending":
                raise HandoffError(f"{name}: an unknown result must be reconciled before retrying")
            if operation["status"] == "unknown" and incoming["status"] != "unknown" and (
                len(incoming["evidence"]) <= len(operation["evidence"])
            ):
                raise HandoffError(f"{name}: reconciling an unknown result requires new evidence")
            if incoming != operation:
                history.append({
                    "operation": name, **copy.deepcopy(operation),
                    "runId": current["runId"], "recordedAt": current["updatedAt"],
                })
        comparable = {name: value for name, value in document.items() if name != "updatedAt"}
        previous = {name: value for name, value in current.items() if name != "updatedAt"}
        if comparable == previous:
            return {"path": str(path), "revision": current["revision"], "changed": False}
        document["revision"] += 1
        document["updatedAt"] = now()
        document["remoteHistory"] = history
        validate(document)
        atomic_write(path, document)
    return {"path": str(path), "revision": document["revision"], "changed": True}


def list_handoffs(directory, include_all):
    results = []
    for path in sorted(directory.glob("*.json")):
        if path.is_symlink():
            raise HandoffError("Handoff files must not be symbolic links")
        document = validate(load_json(path))
        if path.name != document["blockerKey"] + ".json":
            raise HandoffError("A handoff filename does not match its blocker key")
        pending = [name for name, value in document["remoteOperations"].items() if value["status"] in INCOMPLETE]
        if include_all or document["status"] == "open" or pending:
            results.append({
                "path": str(path), "blockerKey": document["blockerKey"],
                "taskId": document["task"]["id"], "runId": document["runId"],
                "phase": document["phase"], "category": document["category"],
                "status": document["status"], "revision": document["revision"],
                "pendingOperations": pending,
            })
    return {"handoffs": results}


def parser():
    command = argparse.ArgumentParser(description=__doc__)
    actions = command.add_subparsers(dest="action", required=True)
    initialize_command = actions.add_parser("init", help="Create a handoff without replacing an existing one")
    for flag in ("task-id", "run-id", "issue-key", "summary", "attempt", "attempt-result", "next-step"):
        initialize_command.add_argument("--" + flag, required=True)
    for flag, property_name in (("phase", "phase"), ("category", "category")):
        initialize_command.add_argument("--" + flag, required=True, choices=SCHEMA["properties"][property_name]["enum"])
    for flag in ("evidence", "condition"):
        initialize_command.add_argument("--" + flag, action="append", required=True)
    for flag in ("completed", "dependency"):
        initialize_command.add_argument("--" + flag, action="append", default=[])
    for flag in ("task-number", "record-url", "base-token", "table-id", "record-id"):
        initialize_command.add_argument("--" + flag)
    initialize_command.add_argument("--resume-state", choices=SCHEMA["properties"]["resumeState"]["enum"], default="unknown")
    read_command = actions.add_parser("read", help="Read one validated handoff")
    read_command.add_argument("--blocker-key", required=True)
    list_command = actions.add_parser("list", help="List open handoffs and unfinished remote operations")
    list_command.add_argument("--all", action="store_true")
    write_command = actions.add_parser("write", help="Validate and atomically update an existing handoff")
    write_command.add_argument("--input", required=True, help="JSON file, or - for standard input")
    for action in (initialize_command, read_command, list_command, write_command):
        action.add_argument("--project-root", required=True)
        action.add_argument("--handoff-directory", help="Explicit relative directory when the project configuration cannot be read")
    validate_command = actions.add_parser("validate", help="Validate a JSON file without changing it")
    validate_command.add_argument("--file", required=True)
    return command


def main(arguments=None):
    arguments = parser().parse_args(arguments)
    try:
        if arguments.action == "validate":
            document = validate(load_json(arguments.file))
            result = {"valid": True, "blockerKey": document["blockerKey"], "revision": document["revision"]}
        else:
            directory = handoff_directory(arguments.project_root, arguments.handoff_directory)
            if arguments.action == "init":
                result = initialize(arguments, directory)
            elif arguments.action == "read":
                path = handoff_path(directory, arguments.blocker_key)
                result = validate(load_json(path))
                if result["blockerKey"] != arguments.blocker_key:
                    raise HandoffError("The requested blocker key does not match the file")
            elif arguments.action == "write":
                result = update(arguments, directory)
            else:
                result = list_handoffs(directory, arguments.all)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    except (HandoffError, OSError, UnicodeError, json.JSONDecodeError, RecursionError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
