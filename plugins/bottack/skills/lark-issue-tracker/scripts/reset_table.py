#!/usr/bin/env python3
"""Reset one configured task table and enable project operations after verification."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()
UI = json.loads((SCRIPT.parents[1] / "assets/table-ui.json").read_text(encoding="utf-8"))
OPERATIONS = ("execute", "updateRecords", "comment", "mention")


def schema(table):
    def select(labels):
        return dict(type="select", multiple=False, options=[{"name": x} for x in labels])

    specs = {
        "number": dict(type="auto_number"),
        "title": dict(type="text"),
        "status": select(UI["states"].values()),
        "assignee": dict(type="user", multiple=False),
        "priority": select(UI["priorities"]),
        "details": dict(type="text"),
        "recordings": dict(type="attachment"),
        "dependencies": dict(type="link", link_table=table, bidirectional=True,
                             bidirectional_link_field_name=UI["reverse"]),
    }
    return {key: dict(name=UI["fields"][key], **spec) for key, spec in specs.items()}


def call(tracker, command, *args):
    result = subprocess.run(
        [sys.executable, str(SCRIPT.with_name("lark_bot.py")), "base", command,
         "--base-token", tracker["baseToken"], "--table-id", tracker["tableId"], *args],
        stdout=subprocess.PIPE, text=True, check=True,
    )
    return json.loads(result.stdout)["data"]


def unpack(data, key):
    if isinstance(data, dict):
        if data.get("has_more"):
            raise ValueError("Incomplete field list")
        data = data.get(key, data.get("items"))
    if not isinstance(data, list):
        raise ValueError("Unexpected list response")
    return data


def matches(field, target):
    for key, expected in target.items():
        value = field.get(key)
        if key == "options":
            value = [{"name": item["name"]} for item in value or []]
        elif key == "multiple" and value is None:
            value = False
        elif key == "link_table" and isinstance(value, dict):
            value = value.get("table_id")
        elif key == "bidirectional_link_field_name" and value is None:
            continue
        if value != expected:
            return False
    return True


def inspect(tracker):
    fields = unpack(call(tracker, "+field-list"), "fields")
    by_id = {field["field_id"]: field for field in fields}
    by_name = {field["name"]: field for field in fields}
    if len(fields) != len(by_id) or len(fields) != len(by_name) or not all(by_id):
        raise ValueError("Invalid or ambiguous field list")
    ids, changes = {}, {}
    for key, target in schema(tracker["tableId"]).items():
        mapped = by_id.get(tracker.get("fields", {}).get(key))
        named = by_name.get(target["name"])
        if mapped and named and mapped != named:
            raise ValueError(f"Conflicting field mapping: {key}")
        field = named or mapped
        if not field:
            changes[key] = target
            continue
        ident = field["field_id"]
        if ident in ids.values():
            raise ValueError(f"Shared field mapping: {key}")
        ids[key] = ident
        if not matches(field, target):
            changes[key] = target
    return ids, changes


def reset(path, apply):
    original = path.read_bytes()
    config = json.loads(original)
    tracker = config["issueTracker"]
    if (tracker.get("provider") != "lark-base" or tracker.get("identity") != "bot"
            or not all(tracker.get(k) for k in ("url", "baseToken", "tableId", "viewId"))):
        raise ValueError("Configure the bot, table URL, baseToken, tableId and viewId first")
    view = call(tracker, "+view-get", "--view-id", tracker["viewId"])
    if view.get("view", view).get("view_id") != tracker["viewId"]:
        raise ValueError("Cannot verify the configured view")
    ids, changes = inspect(tracker)
    print(json.dumps(dict(table=tracker["tableId"], enable=OPERATIONS,
                          create=[k for k in changes if k not in ids],
                          update={k: ids[k] for k in changes if k in ids},
                          definitions=changes), ensure_ascii=False), flush=True)
    if not apply:
        return
    for key, target in changes.items():
        if key in ids:
            current = call(tracker, "+field-get", "--field-id", ids[key])
            field = current.get("field", current)
            if field["field_id"] != ids[key]:
                raise ValueError(f"Unexpected field: {key}")
            if not matches(field, target):
                call(tracker, "+field-update", "--field-id", ids[key],
                     "--json", json.dumps(target), "--yes")
    missing = [spec for key, spec in changes.items() if key not in ids]
    if missing:
        call(tracker, "+field-create", "--json", json.dumps(missing))
    for delay in (0, 1, 2, 4):
        time.sleep(delay)
        verified, pending = inspect(tracker)
        if not pending and all(verified[k] == v for k, v in ids.items()):
            break
    else:
        raise ValueError(f"Field verification failed: {list(pending)}")
    tracker.update(fields=verified, states=UI["states"])
    auth = tracker.setdefault("authorization", {})
    auth.update(dict.fromkeys(OPERATIONS, True))
    auth["source"] = "Explicit task table reset with --apply"
    auth["scope"] = auth.get("scope") or f"Tasks in table {tracker['tableId']}"
    auth["stopConditions"] = auth.get("stopConditions") or (
        "Stop on cancellation, revoked permission, unresolved blockers or status conflict.")
    tracker["acceptanceRule"] = tracker.get("acceptanceRule") or (
        "Require successful review and acceptance before completion.")
    if path.read_bytes() != original:
        raise ValueError("Project configuration changed during reset")
    if config != json.loads(original):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as output:
            json.dump(config, output, ensure_ascii=False, indent=2)
            output.write("\n")
        Path(output.name).replace(path)
    if json.loads(path.read_bytes()) != config:
        raise ValueError("Saved configuration verification failed")
    print(json.dumps(dict(verified=verified, enabled=OPERATIONS)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--apply", action="store_true",
                        help="Replace field definitions (may lose values) and enable all four operations")
    args = parser.parse_args()
    try:
        reset(args.project / ".bottack/models.json", args.apply)
    except subprocess.CalledProcessError as error:
        return error.returncode
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
