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
        "acceptance": dict(type="text"),
        "recordings": dict(type="attachment"),
        "dependencies": dict(type="link", link_table=table, bidirectional=False),
    }
    return {key: dict(name=name, **specs[key]) for key, name in UI["fields"].items()}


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
        elif key in {"multiple", "bidirectional"} and value is None:
            value = False
        elif key == "link_table" and isinstance(value, dict):
            value = value.get("table_id")
        if value != expected:
            return False
    return True


def inspect(tracker):
    fields = unpack(call(tracker, "+field-list"), "fields")
    identifiers = [field["field_id"] for field in fields]
    if not fields or not all(identifiers) or len(set(identifiers)) != len(fields):
        raise ValueError("Invalid field list")
    primary = [f for f in fields if f.get("is_primary") is True]
    if not primary and not any("is_primary" in f for f in fields):
        primary = fields[:1]
    if len(primary) != 1:
        raise ValueError("Cannot identify the primary field")

    title = primary[0]
    targets = schema(tracker["tableId"])
    title_spec = targets.pop("title")
    update = None if matches(title, title_spec) else title_spec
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
    ids, delete, update, create = inspect(tracker)
    print(json.dumps(dict(table=tracker["tableId"], enable=OPERATIONS,
                          primary=ids["title"], delete=delete, update=update,
                          create=create), ensure_ascii=False), flush=True)
    if not apply:
        return
    if path.read_bytes() != original:
        raise ValueError("Project configuration changed before reset")
    for ident in delete:
        try:
            call(tracker, "+field-delete", "--field-id", ident, "--yes")
        except subprocess.CalledProcessError:
            # Deleting a two-way link can remove its reciprocal field as well.
            remaining = unpack(call(tracker, "+field-list"), "fields")
            if not remaining or any(field["field_id"] == ident for field in remaining):
                raise
    if update:
        call(tracker, "+field-update", "--field-id", ids["title"],
             "--json", json.dumps(update), "--yes")
    if create:
        call(tracker, "+field-create", "--json", json.dumps(create))
    for delay in (0, 1, 2, 4):
        time.sleep(delay)
        verified, extra, pending, missing = inspect(tracker)
        if not (extra or pending or missing) and verified["title"] == ids["title"]:
            break
    else:
        raise ValueError("Field verification failed: table does not match the template")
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
                        help="Delete extra and mismatched fields with their data and enable all four operations")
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
