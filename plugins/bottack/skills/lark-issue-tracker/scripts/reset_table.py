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
        "attachments": dict(type="attachment"),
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


def inspect(tracker, attachments_only=False):
    fields = unpack(call(tracker, "+field-list"), "fields")
    identifiers = [field["field_id"] for field in fields]
    if not fields or not all(identifiers) or len(set(identifiers)) != len(fields):
        raise ValueError("Invalid field list")
    targets = schema(tracker["tableId"])
    attachment = targets["attachments"]
    candidates = [f for f in fields if f["name"] in (UI["legacyAttachmentName"], attachment["name"])]
    if len(candidates) > 1:
        raise ValueError("Conflicting attachment columns; reconcile their files before resetting")
    if attachments_only:
        if not candidates or candidates[0]["type"] != "attachment":
            raise ValueError("Expected an existing attachment column")
        ident = candidates[0]["field_id"]
        updates = {} if matches(candidates[0], attachment) else {ident: attachment}
        return {"attachments": ident}, {}, updates, []

    primary = [f for f in fields if f.get("is_primary") is True]
    if len(primary) != 1:
        raise ValueError("Cannot identify the primary field")
    title = primary[0]
    title_spec = targets.pop("title")
    update = {} if matches(title, title_spec) else {title["field_id"]: title_spec}
    ids = {"title": title["field_id"]}
    delete = {}
    names = {spec["name"]: key for key, spec in targets.items()}
    for field in fields:
        if field is title:
            continue
        if field["name"] == UI["legacyAttachmentName"] and field["type"] == "attachment":
            ids["attachments"] = field["field_id"]
            update[field["field_id"]] = targets.pop("attachments")
            continue
        key = names.get(field["name"])
        if key in targets and matches(field, targets[key]):
            ids[key] = field["field_id"]
            del targets[key]
        else:
            delete[field["field_id"]] = field["name"]
    return ids, delete, update, list(targets.values())


def save(path, original, config):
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


def reset(path, apply, attachments_only=False):
    original = path.read_bytes()
    config = json.loads(original)
    tracker = config["issueTracker"]
    if (tracker.get("provider") != "lark-base" or tracker.get("identity") != "bot"
            or not all(tracker.get(k) for k in ("url", "baseToken", "tableId", "viewId"))):
        raise ValueError("Configure the bot, table URL, baseToken, tableId and viewId first")
    view = call(tracker, "+view-get", "--view-id", tracker["viewId"])
    if view.get("view", view).get("view_id") != tracker["viewId"]:
        raise ValueError("Cannot verify the configured view")
    ids, delete, update, create = inspect(tracker, attachments_only)
    enabled = () if attachments_only else OPERATIONS
    print(json.dumps(dict(table=tracker["tableId"], enable=enabled,
                          primary=ids.get("title"), delete=delete, update=update,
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
    for ident, definition in update.items():
        call(tracker, "+field-update", "--field-id", ident,
             "--json", json.dumps(definition), "--yes")
    if create:
        call(tracker, "+field-create", "--json", json.dumps(create))
    for delay in (0, 1, 2, 4):
        time.sleep(delay)
        verified, extra, pending, missing = inspect(tracker, attachments_only)
        if attachments_only:
            if verified.get("attachments") == ids["attachments"] and ids["attachments"] not in pending:
                fields = tracker.setdefault("fields", {})
                fields.pop("recordings", None)
                fields["attachments"] = ids["attachments"]
                save(path, original, config)
                print(json.dumps({"verified": {"attachments": ids["attachments"]}}))
                return
        elif not (extra or pending or missing) and all(verified.get(k) == v for k, v in ids.items()):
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
    save(path, original, config)
    print(json.dumps(dict(verified=verified, enabled=OPERATIONS)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--attachments-only", action="store_true",
                        help="Rename the existing recording column in place without resetting the table")
    parser.add_argument("--apply", action="store_true",
                        help="Delete extra and mismatched fields with their data and enable all four operations")
    args = parser.parse_args()
    try:
        reset(args.project / ".bottack/models.json", args.apply, args.attachments_only)
    except subprocess.CalledProcessError as error:
        return error.returncode
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
