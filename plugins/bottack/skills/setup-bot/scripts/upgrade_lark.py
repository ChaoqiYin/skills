"""Inspect the configured status field and append missing options in place."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile


TRACKER = Path(__file__).resolve().parents[2] / "lark-issue-tracker"
BOT = TRACKER / "scripts/lark_bot.py"
UI = json.loads((TRACKER / "assets/table-ui.json").read_bytes())
STATES = UI["states"]


def check_source(project, original):
    path = project / ".bottack/config.json"
    if not path.exists():
        path = path.with_name("models.json")
    if path.is_symlink() or path.read_bytes() != original:
        raise ValueError("Project settings changed. Preview again.")


def call(project, config, original, command, *args):
    """Run the existing bot with migrated references, without touching the project."""
    tracker = config["issueTracker"]
    settings = {"provider": "lark-base", "identity": "bot"}
    candidate = {"issueTracker": settings}
    if "app" in tracker:
        settings["app"] = tracker["app"]
        candidate["envFile"] = str((project / Path(config["envFile"]).expanduser()).resolve())
    raw = json.dumps(candidate).encode()
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / ".bottack/config.json"
        path.parent.mkdir()
        path.write_bytes(raw)
        check_source(project, original)
        result = subprocess.run(
            [sys.executable, "-B", str(BOT), "--project", root,
             "--config-sha256", hashlib.sha256(raw).hexdigest(), "base", command,
             "--base-token", tracker["baseToken"], "--table-id", tracker["tableId"],
             "--field-id", tracker["fields"]["status"], *args],
            capture_output=True,
        )
    if result.returncode:
        raise ValueError(f"{command} failed ({result.returncode}). Check the remote field before retrying.")
    reply = json.loads(result.stdout)
    if (not isinstance(reply, dict) or reply.get("ok") is not True
            or reply.get("identity") != "bot" or "data" not in reply):
        raise ValueError("Unverified bot response. Check the remote field before retrying.")
    return reply["data"]


def read_field(project, config, original):
    tracker = config["issueTracker"]
    field_id = tracker.get("fields", {}).get("status")
    if (tracker.get("identity") != "bot" or tracker.get("provider") != "lark-base"
            or not all(isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", v)
                       for v in (tracker.get("baseToken"), tracker.get("tableId"), field_id))):
        raise ValueError("Configure bot access and the base, table and status field IDs.")
    data = call(project, config, original, "+field-get")
    field = data.get("field", data) if isinstance(data, dict) else None
    if (not isinstance(field, dict) or field.get("field_id", field.get("id")) != field_id
            or field.get("id", field_id) != field_id or field.get("type") != "select"
            or field.get("multiple", False) is not False or field.get("is_primary")
            or not isinstance(field.get("name"), str) or not field["name"].strip()
            or not isinstance(field.get("options"), list)):
        raise ValueError("Cannot verify the configured single-select status field.")
    return field


def option_index(options):
    index = {}
    for position, option in enumerate(options):
        if not isinstance(option, dict):
            raise ValueError("Invalid status option")
        for key in ("name", "id", "option_id"):
            if key != "name" and key not in option:
                continue
            value = option.get(key)
            if (not isinstance(value, str) or not value.strip()
                    or index.setdefault(value, position) != position):
                raise ValueError("Missing or ambiguous status option name or ID")
    return index


def inspect(project, config, original):
    tracker = config["issueTracker"]
    field = read_field(project, config, original)
    options = list(field["options"])
    index = option_index(options)
    actions = []
    states = tracker.setdefault("states", {})
    if field["name"] != UI["fields"]["status"]:
        if field["name"] in UI["fields"].values() or not any(
                (states.get(key) or label) in index for key, label in STATES.items()):
            raise ValueError("Cannot identify the selected column as the task status field.")
    used = set()
    for key, label in STATES.items():
        if states.get(key) is None:
            states[key] = label
            actions.append(f"Map issueTracker.states.{key}")
        value = states[key]
        if value == label and value in index and options[index[value]]["name"] != value:
            raise ValueError(f"Status label conflicts with an option ID for {key}")
        if value not in index:
            if value != label:
                raise ValueError(f"Cannot resolve custom status mapping for {key}")
            actions.append(f"Append status option for {key}")
            index[value] = len(options)
            options.append({"name": value})
        if index[value] in used:
            raise ValueError(f"Conflicting status mapping for {key}")
        used.add(index[value])

    target = dict(field, options=options)
    for key in ("id", "field_id", "is_primary"):
        target.pop(key, None)
    snapshot = [tracker["baseToken"], tracker["tableId"], field, target, states]
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    return dict(changed=options != field["options"], digest=digest, actions=actions,
                tableId=tracker["tableId"], fieldId=tracker["fields"]["status"]), target


def plan(project, config, original):
    return inspect(project, config, original)[0]


def apply(project, config, original, plan):
    current, target = inspect(project, config, original)
    if current["digest"] != plan["digest"]:
        raise ValueError("The remote status field changed. Preview again.")
    if not current["changed"]:
        return
    call(project, config, original, "+field-update", "--json", json.dumps(target), "--yes")
    updated = read_field(project, config, original)
    actual = updated["options"]
    option_index(actual)
    if (updated["name"] != target["name"] or len(actual) != len(target["options"])
            or any(any(after.get(k) != v for k, v in before.items())
                   for before, after in zip(target["options"], actual))):
        raise ValueError("Status field verification failed. Inspect the table before retrying.")
