#!/usr/bin/env python3
"""Validate project settings, initialize a file or merge a targeted change."""

import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "assets/config.schema.json").read_bytes())
PROPERTIES = SCHEMA["properties"]
SECTIONS = ("roles", "tools", "verification", "issueTracker")
TYPES = {"string": str, "array": list, "object": dict, "boolean": bool, "null": type(None)}
FIELD_ID = re.compile(r"[a-zA-Z0-9_-]+")


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate configuration keys")
    return result


def parse(data):
    obj = json.loads(data, object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError("Expected a JSON object")
    return obj


def check_shape(value, rule, name):
    """Use the small subset of JSON Schema in config.schema.json without dependencies."""
    if "$ref" in rule:
        rule = SCHEMA["$defs"][rule["$ref"].split("/")[-1]]
    if "const" in rule and (type(value) is not type(rule["const"]) or value != rule["const"]):
        raise ValueError(f"{name}: expected {rule['const']}")
    if "enum" in rule and value not in rule["enum"]:
        raise ValueError(f"{name}: invalid choice")
    if "allOf" in rule:
        for part in rule["allOf"]:
            check_shape(value, part, name)
    if "if" in rule:
        try:
            check_shape(value, rule["if"], name)
        except ValueError:
            pass
        else:
            if "then" in rule:
                check_shape(value, rule["then"], name)
    kinds = rule.get("type")
    if kinds is not None:
        if isinstance(kinds, str):
            kinds = [kinds]
        if not isinstance(value, tuple(TYPES[k] for k in kinds)):
            raise ValueError(f"{name}: expected {kinds}")
    if isinstance(value, dict):
        properties = rule.get("properties", {})
        for key in rule.get("required", []):
            if key not in value:
                raise ValueError(f"{name}.{key}: required")
        for key, item in value.items():
            if key not in properties:
                if rule.get("additionalProperties") is False or (
                        "properties" in rule and "additionalProperties" not in rule
                        and "type" in rule):
                    raise ValueError(f"{name}.{key}: unknown property")
                continue
            check_shape(item, properties[key], f"{name}.{key}")
    elif isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            raise ValueError(f"{name}: too few items")
        if "items" in rule:
            for index, item in enumerate(value):
                check_shape(item, rule["items"], f"{name}[{index}]")
    elif isinstance(value, str) and "pattern" in rule \
            and ("\0" in value or not re.search(rule["pattern"], value)):
        raise ValueError(f"{name}: invalid text")


def local_path(project, text, name):
    target = (project / text).resolve()
    if Path(text).is_absolute() or project not in target.parents:
        raise ValueError(f"{name}: expected a project-relative path")
    return target


def check_field_mappings(tracker):
    mapping = tracker.get("fields", {})
    if not isinstance(mapping, dict):
        return
    seen = {}
    for key, value in mapping.items():
        if value is None:
            continue
        if not isinstance(value, str) or not FIELD_ID.fullmatch(value):
            raise ValueError(f"issueTracker.fields.{key}: invalid field ID")
        if value in seen:
            raise ValueError(
                "Conflicting issueTracker.fields mapping: duplicate mapping for "
                f"{seen[value]} and {key}")
        seen[value] = key


def check_tracker(project, config, complete):
    tracker = config.get("issueTracker", {})
    if "handoffDirectory" in tracker:
        directory = local_path(project, tracker["handoffDirectory"], "handoffDirectory")
        if directory.exists() and not directory.is_dir():
            raise ValueError("handoffDirectory: expected a directory")
    check_field_mappings(tracker)
    if tracker.get("provider") != "lark-base":
        return
    if tracker.get("identity") != "bot":
        raise ValueError("issueTracker.identity: expected bot")
    if not isinstance(tracker.get("app"), dict):
        raise ValueError("issueTracker.app: required for lark-base")
    spec = importlib.util.spec_from_file_location(
        "credentials", ROOT.parent / "lark-issue-tracker/scripts/credentials.py")
    credentials = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(credentials)
    credentials.validate_app(tracker["app"])
    credentials.source(project, config)
    if not complete:
        return
    check_mappings(tracker)


def check_mappings(tracker, *, creating_task_type=False):
    check_field_mappings(tracker)
    missing = [key for key in ("url", "baseToken", "tableId") if not tracker.get(key)]
    for key in ("fields", "states"):
        mapping = tracker.get(key, {})
        keys = PROPERTIES["issueTracker"]["properties"][key]["properties"]
        missing.extend(f"{key}.{k}" for k in keys if not mapping.get(k)
                       and not (creating_task_type and key == "fields" and k == "taskType")
                       and not (key == "fields" and k in ("userAttachments", "parentRecord")))
        if key == "fields" and mapping.get("userAttachments") == mapping.get("attachments") \
                and mapping.get("userAttachments"):
            raise ValueError("issueTracker.fields: userAttachments must differ from attachments")
        values = [v for v in mapping.values() if v]
        if len(values) != len(set(values)):
            raise ValueError(f"issueTracker.{key}: duplicate mapping")
    if missing:
        raise ValueError("Incomplete issueTracker: " + ", ".join(missing))


def validate_config(path, config, section=None, complete=False):
    if not isinstance(config, dict) or section not in (None, *SECTIONS):
        raise ValueError("Invalid configuration or section")
    parent = Path(path).absolute().parent
    project = (parent.parent if parent.name == ".bottack" else parent).resolve()
    if section is None:
        check_shape(config, SCHEMA, "config")
    else:
        keys = ("tools", "roles") if section in ("tools", "roles") else (section,)
        for key in keys:
            if key not in config:
                raise ValueError(f"Missing section: {key}")
            check_shape(config[key], PROPERTIES[key], key)
    if section in (None, "tools", "roles"):
        for role, choice in config["roles"].items():
            for client in choice if role == "candidates" else [choice]:
                if client not in config["tools"]:
                    raise ValueError(f"roles.{role}: undefined tool {client}")
    if section in (None, "issueTracker"):
        check_tracker(project, config, complete)
    if section in (None, "verification"):
        skill = config.get("verification", {}).get("skillPath")
        if skill:
            target = local_path(project, skill, "skillPath")
            if not target.is_file():
                raise ValueError("skillPath: missing skill")
            header = re.match(r"\A---\n(.*?)\n---(?:\n|$)", target.read_text(encoding="utf-8"), re.S)
            if not header or not all(re.search(rf"^{field}:[ \t]*\S", header[1], re.M)
                                     for field in ("name", "description")):
                raise ValueError("skillPath: expected name and description in front matter")


def changed_table(old, new):
    return isinstance(old, dict) and isinstance(new, dict) and any(
        old.get(key) and old[key] != new.get(key) for key in ("baseToken", "tableId"))


def check_table_change(before, config):
    old, new = before.get("issueTracker"), config.get("issueTracker")
    if not changed_table(old, new):
        return
    for key in ("fields", "states"):
        if any(new.get(key, {}).values()):
            raise ValueError(f"Clear issueTracker.{key} before changing the table")


def same_json(left, right):
    # Python's dictionary equality treats true and 1 as the same value.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def save_config(path, original, config, section="issueTracker"):
    """Compare the caller's byte snapshot under a writer lock, then replace and verify."""
    path = Path(path)
    validate_config(path, config, section)
    before = parse(original) if original is not None else {}
    if section in (None, "issueTracker"):
        check_table_change(before, config)
    if section and not same_json({**before, section: None}, {**config, section: None}):
        raise ValueError("Unexpected changes outside the selected section")
    payload = (json.dumps(config, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("Another configuration writer holds the lock") from None
    try:
        with tempfile.TemporaryDirectory(dir=path.parent) as directory:
            pending = Path(directory) / path.name
            pending.write_bytes(payload)
            pending.chmod(0o600)
            if path.is_symlink() or (path.read_bytes() if path.exists() else None) != original:
                raise ValueError("Configuration changed before save")
            if original is not None and same_json(before, config):
                return
            pending.replace(path)
            if path.read_bytes() != payload:
                raise ValueError("Saved configuration verification failed")
    finally:
        lock.rmdir()


def merge(target, patch):
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            merge(target[key], value)
        else:
            target[key] = value


def apply_patch(config, patch):
    tracker = patch.get("issueTracker")
    current = config.get("issueTracker")
    if (isinstance(current, dict) and isinstance(tracker, dict)
            and changed_table(current, {**current, **tracker})):
        defaults = parse((ROOT.parents[1] / "config.json").read_bytes())["issueTracker"]
        for key in ("url", "viewId", "fields", "states"):
            current[key] = defaults[key]
        if tracker.get("baseToken", current.get("baseToken")) != current.get("baseToken"):
            current["tableId"] = None
    merge(config, patch)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init")
    for command in ("check", "update"):
        actions.add_parser(command).add_argument("--section", choices=SECTIONS)
    args = parser.parse_args()
    path = args.path
    if args.action == "init":
        config = parse(sys.stdin.buffer.read())
        original = path.read_bytes() if path.exists() else None
        if original is not None and not same_json(parse(original), config):
            raise ValueError("Configuration exists. Use update for changes")
        save_config(path, original, config, None)
    else:
        original = path.read_bytes()
        config = parse(original)
        if args.action == "check":
            validate_config(path, config, args.section, complete=True)
        else:
            patch = parse(sys.stdin.buffer.read())
            if args.section:
                patch = {args.section: patch}
            apply_patch(config, patch)
            save_config(path, original, config, args.section)
    print(json.dumps({"ok": True, "action": args.action}))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        sys.exit(2)
