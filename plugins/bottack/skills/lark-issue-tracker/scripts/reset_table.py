#!/usr/bin/env python3
"""Preview or apply a task table reset."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time

SCRIPT = Path(__file__).resolve()
UI = json.loads((SCRIPT.parents[1] / "assets/table-ui.json").read_text(encoding="utf-8"))
CONFIG = importlib.util.spec_from_file_location(
    "project_config", SCRIPT.parents[2] / "setup-bot/scripts/config.py")
project_config = importlib.util.module_from_spec(CONFIG)
CONFIG.loader.exec_module(project_config)


def schema(table):
    def select(labels):
        return dict(type="select", multiple=False, options=[{"name": x} for x in labels])

    specs = {
        "number": dict(type="auto_number"),
        "title": dict(type="text"),
        "status": select(UI["states"].values()),
        "taskType": select(UI["taskTypes"]),
        "assignee": dict(type="user", multiple=False),
        "priority": select(UI["priorities"]),
        "details": dict(type="text"),
        "acceptance": dict(type="text"),
        "attachments": dict(type="attachment"),
        "dependencies": dict(type="link", link_table=table, bidirectional=False),
    }
    return {key: dict(name=name, **specs[key]) for key, name in UI["fields"].items()}


def call(tracker, command, *args):
    result = subprocess.run(
        [sys.executable, str(SCRIPT.with_name("lark_bot.py")), "--project", str(tracker.project),
         "--config-sha256", tracker.digest, "base", command,
         "--base-token", tracker["baseToken"], "--table-id", tracker["tableId"], *args],
        stdout=subprocess.PIPE, text=True, check=True,
    )
    return json.loads(result.stdout)["data"]


def resource_id(item, key):
    ident = item.get(key, item.get("id"))
    if not isinstance(ident, str) or not ident.strip() or item.get("id", ident) != ident:
        raise ValueError(f"Missing or conflicting {key}")
    return ident


def list_fields(tracker):
    data = call(tracker, "+field-list")
    fields = data.get("fields", data.get("items")) if isinstance(data, dict) else data
    if not isinstance(fields, list) or not fields:
        raise ValueError("Invalid field list")
    if isinstance(data, dict) and (data.get("has_more") or data.get("total", len(fields)) != len(fields)):
        raise ValueError("Incomplete field list")
    fields = [dict(f, field_id=resource_id(f, "field_id")) for f in fields]
    if len({f["field_id"] for f in fields}) != len(fields):
        raise ValueError("Duplicate field ID")
    return fields


def primary_field(tracker, fields):
    marked = [f for f in fields if f.get("is_primary") is True]
    if len(marked) == 1:
        return marked[0]
    if not marked:
        data = call(tracker, "+table-get")
        table = data.get("table", data)
        if resource_id(table, "table_id") != tracker["tableId"]:
            raise ValueError("Cannot verify the configured table")
        for field in fields:
            if field["field_id"] == table.get("primary_field") and "is_primary" not in field:
                return field
    raise ValueError("Cannot identify the primary field")


def matches(field, target):
    for key, expected in target.items():
        value = field.get(key)
        if key == "options":
            value = [{"name": item["name"]} for item in value or []]
            if target["name"] == UI["fields"]["taskType"]:
                if len(value) != len(expected) or any(item not in value for item in expected):
                    return False
                continue
        elif key in {"multiple", "bidirectional"} and value is None:
            value = False
        elif key == "link_table" and isinstance(value, dict):
            value = value.get("table_id")
        if value != expected:
            return False
    return True


def inspect(tracker, fields):
    targets = schema(tracker["tableId"])
    if sum(f["name"] == targets["attachments"]["name"] for f in fields) > 1:
        raise ValueError("Conflicting attachment columns; reconcile their files before resetting")
    title = primary_field(tracker, fields)
    mapped = tracker.get("fields", {}).get("taskType")
    task_types = [f for f in fields if f["name"] == targets["taskType"]["name"]]
    other_ids = {value for key, value in tracker.get("fields", {}).items() if key != "taskType"}
    if (len(task_types) > 1 or (mapped and (not task_types or task_types[0]["field_id"] != mapped))
            or any(f is title or f["field_id"] in other_ids or not matches(f, targets["taskType"])
                   for f in task_types)):
        raise ValueError("Conflicting task type column. Check the mapping and options before resetting.")
    title_spec = targets.pop("title")
    update = {} if matches(title, title_spec) else {title["field_id"]: title_spec}
    ids = {"title": title["field_id"]}
    delete = {}
    names = {spec["name"]: key for key, spec in targets.items()}
    for field in fields:
        if field is title:
            continue
        key = names.get(field["name"])
        if key in targets and matches(field, targets[key]):
            ids[key] = field["field_id"]
            del targets[key]
        else:
            delete[field["field_id"]] = field["name"]
    return ids, delete, update, list(targets.values())


class Tracker(dict):
    """Keep the project path out of the serialized configuration."""


def reset(path, apply=None):
    original = path.read_bytes()
    config = project_config.parse(original)
    project_config.validate_config(path, config, section="issueTracker", complete=False)
    tracker = config["issueTracker"] = Tracker(config["issueTracker"])
    tracker.project = path.absolute().parents[1]
    tracker.digest = hashlib.sha256(original).hexdigest()
    if (tracker.get("provider") != "lark-base" or tracker.get("identity") != "bot"
            or not all(tracker.get(k) for k in ("url", "baseToken", "tableId", "viewId"))):
        raise ValueError("Configure the bot, table URL, baseToken, tableId and viewId first")
    view = call(tracker, "+view-get", "--view-id", tracker["viewId"])
    if resource_id(view.get("view", view), "view_id") != tracker["viewId"]:
        raise ValueError("Cannot verify the configured view")
    fields = list_fields(tracker)
    ids, delete, update, create = inspect(tracker, fields)
    plan = dict(table=tracker["tableId"], view=tracker["viewId"], primary=ids["title"],
                delete=delete, update=update, create=create)
    snapshot = dict(config=tracker.digest, fields=sorted(fields, key=lambda f: f["field_id"]), plan=plan)
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    if apply is None:
        print(json.dumps(dict(plan, digest=digest), ensure_ascii=False))
        return digest
    if apply != digest:
        raise ValueError("Preview mismatch. Review a new preview before applying.")
    if path.read_bytes() != original:
        raise ValueError("Project configuration changed before reset")
    for ident in delete:
        try:
            call(tracker, "+field-delete", "--field-id", ident, "--yes")
        except subprocess.CalledProcessError:
            # Deleting a two-way link can remove its reciprocal field as well.
            remaining = list_fields(tracker)
            if any(field["field_id"] == ident for field in remaining):
                raise
    for ident, definition in update.items():
        call(tracker, "+field-update", "--field-id", ident,
             "--json", json.dumps(definition), "--yes")
    if create:
        call(tracker, "+field-create", "--json", json.dumps(create))
    for delay in (0, 1, 2, 4):
        time.sleep(delay)
        verified, extra, pending, missing = inspect(tracker, list_fields(tracker))
        if not (extra or pending or missing) and all(verified.get(k) == v for k, v in ids.items()):
            break
    else:
        raise ValueError("Field verification failed: table does not match the template")
    tracker.update(fields=verified, states=UI["states"])
    project_config.save_config(path, original, config, section="issueTracker")
    print(json.dumps(dict(verified=verified)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--apply", metavar="DIGEST",
                        help="Apply the reviewed preview, deleting mismatched fields and their data")
    args = parser.parse_args()
    try:
        reset(args.project / ".bottack/config.json", args.apply)
    except subprocess.CalledProcessError as error:
        return error.returncode
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
