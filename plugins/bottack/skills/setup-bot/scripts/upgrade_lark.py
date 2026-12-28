"""Upgrade task types and status options without rewriting task records or hierarchy."""

import copy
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
TASK_TYPE = dict(name=UI["fields"]["taskType"], type="select", multiple=False,
                 options=[dict(name=label) for label in UI["taskTypes"]])
USER_ATTACHMENT = dict(name=UI["fields"]["userAttachments"], type="attachment")
PARENT_RECORD = dict(name=UI["fields"]["parentRecord"], type="link",
                     bidirectional=False, multiple=False)
APP_FIELDS = ("appIdEnv", "appSecretEnv")
REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z_0-9]*)\}")


def require_credentials(config):
    """Validate explicit credential references and envFile without reading secrets."""
    tracker = config.get("issueTracker")
    app = tracker.get("app") if isinstance(tracker, dict) else None
    if not isinstance(app, dict) or set(app) != set(APP_FIELDS):
        raise ValueError("Configure issueTracker.app with application credential references.")
    names = []
    for field in APP_FIELDS:
        value = app.get(field)
        match = isinstance(value, str) and REFERENCE.fullmatch(value)
        if not match or match[1] in names:
            raise ValueError(
                f"issueTracker.app.{field}: expected a distinct ${{NAME}} reference.")
        names.append(match[1])
    filename = config.get("envFile")
    if (not isinstance(filename, str) or not filename.strip()
            or REFERENCE.fullmatch(filename) or any(c in filename for c in "\0\r\n")):
        raise ValueError("Expected an explicit top-level envFile path.")
    try:
        path = (Path(filename).expanduser())
    except (RuntimeError, OSError):
        raise ValueError("Cannot resolve envFile path.") from None
    return app, path


def false_or_missing(field, key):
    value = field.get(key, False)
    return value is False or value is None


def check_source(project, original):
    path = project / ".bottack/config.json"
    if not path.exists():
        path = path.with_name("models.json")
    if path.is_symlink() or path.read_bytes() != original:
        raise ValueError("Project settings changed. Preview again.")


def call(project, config, original, command, *args):
    """Run the existing bot with migrated references, without touching the project."""
    tracker = config["issueTracker"]
    app, env_file = require_credentials(config)
    settings = {"provider": "lark-base", "identity": "bot", "app": app}
    candidate = {
        "issueTracker": settings,
        "envFile": str((project / env_file).resolve()),
    }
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
             *args],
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
    data = call(project, config, original, "+field-get", "--field-id", field_id)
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
            raise ValueError("Invalid select option")
        for key in ("name", "id", "option_id"):
            if key != "name" and key not in option:
                continue
            value = option.get(key)
            if (not isinstance(value, str) or not value.strip()
                    or index.setdefault(value, position) != position):
                raise ValueError("Missing or ambiguous select option name or ID")
    return index


def read_fields(project, config, original):
    data = call(project, config, original, "+field-list")
    fields = data.get("fields", data.get("items")) if isinstance(data, dict) else data
    if not isinstance(fields, list) or not fields or (isinstance(data, dict) and (
            data.get("has_more") or data.get("total", len(fields)) != len(fields))):
        raise ValueError("Expected a complete field list")
    seen = set()
    for field in fields:
        if not isinstance(field, dict) or not isinstance(field.get("name"), str) or not field["name"].strip():
            raise ValueError("Invalid field in table")
        ident = field.get("field_id", field.get("id"))
        if (not isinstance(ident, str) or not ident.strip() or field.get("id", ident) != ident
                or ident in seen):
            raise ValueError("Invalid or duplicate field ID")
        seen.add(ident)
    return fields


def validate_task_type_column(field):
    if (field.get("type") != "select" or not false_or_missing(field, "multiple")
            or field.get("is_primary") or not isinstance(field.get("options"), list)):
        raise ValueError("Ambiguous or invalid task type column")
    option_index(field["options"])
    names = [item["name"] for item in field["options"]]
    if not names or any(name not in UI["taskTypes"] for name in names):
        raise ValueError("Unexpected task type options")


def find_task_type(fields, mapping):
    seen = {field.get("field_id", field.get("id")): field for field in fields}
    if mapping["status"] not in seen:
        raise ValueError("Field list does not include the verified task status field")
    configured = mapping.get("taskType")
    if configured is not None:
        if (not isinstance(configured, str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]+", configured)
                or any(value == configured and key != "taskType"
                       for key, value in mapping.items())):
            raise ValueError("Conflicting issueTracker.fields mapping for task type")
        field = seen.get(configured)
        if field is None:
            raise ValueError("Cannot verify the configured task type field")
        if any(item is not field and item.get("name") == TASK_TYPE["name"]
               for item in fields):
            raise ValueError("Ambiguous or invalid task type column")
        if field.get("name") in {name for key, name in UI["fields"].items()
                                 if key != "taskType"}:
            raise ValueError("Conflicting task type column name")
        validate_task_type_column(field)
        return configured
    match = None
    for field in fields:
        if field["name"] != TASK_TYPE["name"]:
            continue
        ident = field.get("field_id", field.get("id"))
        if (match or any(value == ident and key != "taskType"
                         for key, value in mapping.items())):
            raise ValueError("Ambiguous or invalid task type column")
        validate_task_type_column(field)
        match = ident
    return match


def read_task_type(project, config, original):
    return find_task_type(read_fields(project, config, original), config["issueTracker"]["fields"])


def find_user_attachment(fields, tracker):
    mapping = tracker.get("fields", {})
    configured = mapping.get("userAttachments")
    other_ids = {value for key, value in mapping.items()
                 if key != "userAttachments" and isinstance(value, str) and value}
    if configured is not None:
        if (not isinstance(configured, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", configured)
                or configured in other_ids):
            raise ValueError("Invalid or conflicting issueTracker.fields.userAttachments mapping")
        match = [field for field in fields if field.get("field_id", field.get("id")) == configured]
        if len(match) != 1:
            raise ValueError("Cannot verify the configured user attachment field")
        field = match[0]
        if field.get("type") != "attachment" or field.get("is_primary") is True:
            raise ValueError("Configured user attachment field is not a valid attachment column")
        return configured, False
    named = [field for field in fields if field["name"] == USER_ATTACHMENT["name"]]
    if len(named) > 1:
        raise ValueError("Multiple user attachment columns; resolve the ambiguity before upgrading")
    if named:
        field = named[0]
        ident = field.get("field_id", field.get("id"))
        if (field.get("type") != "attachment" or field.get("is_primary") is True
                or ident in other_ids):
            raise ValueError("Existing user attachment column has an invalid type or conflicts")
        return ident, False
    return None, True


def link_table_id(field):
    values = []
    for key in ("link_table", "link_table_id"):
        value = field.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
                raise ValueError("Invalid link table metadata")
            values.append(value)
        elif isinstance(value, dict):
            found = []
            for name in ("table_id", "id"):
                if name in value:
                    item = value[name]
                    if not isinstance(item, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", item):
                        raise ValueError("Invalid link table metadata")
                    found.append(item)
            if not found:
                raise ValueError("Invalid link table metadata")
            values.extend(found)
        else:
            raise ValueError("Invalid link table metadata")
    if not values:
        return None
    if len(set(values)) != 1:
        raise ValueError("Conflicting link table metadata")
    return values[0]


def field_table_id(field):
    values = []
    for key in ("table_id", "tableId"):
        if key not in field:
            continue
        value = field.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
            raise ValueError("Invalid field table metadata")
        values.append(value)
    if len(set(values)) > 1:
        raise ValueError("Conflicting field table metadata")
    return values[0] if values else None


def validate_parent_record_column(field, field_id, table_id, mapping):
    name = field.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Parent record column must have a non-empty name")
    if field.get("type") != "link" or not false_or_missing(field, "is_primary"):
        raise ValueError("Parent record column must be a non-primary link field")
    if not false_or_missing(field, "bidirectional") \
            or not false_or_missing(field, "multiple"):
        raise ValueError("Parent record column must be single-direction and single-value")
    owner = field_table_id(field)
    if owner is not None and owner != table_id:
        raise ValueError("Parent record column belongs to another table")
    try:
        linked = link_table_id(field)
    except ValueError as error:
        raise ValueError(f"Parent record column has {error}") from None
    if linked != table_id:
        raise ValueError("Parent record column must link to the current table")
    if any(key != "parentRecord" and value == field_id
           for key, value in mapping.items()):
        raise ValueError("Conflicting issueTracker.fields mapping for parent record")


def is_parent_record_candidate(field, table_id, mapping):
    ident = field.get("field_id", field.get("id"))
    if any(key != "parentRecord" and value == ident
           for key, value in mapping.items()):
        return False
    name = field.get("name")
    if not isinstance(name, str) or not name.strip() \
            or name == UI["fields"]["dependencies"]:
        return False
    if (field.get("type") != "link" or not false_or_missing(field, "is_primary")
            or not false_or_missing(field, "bidirectional")
            or not false_or_missing(field, "multiple")):
        return False
    try:
        if link_table_id(field) != table_id:
            return False
    except ValueError:
        return False
    owner = field_table_id(field)
    if owner is not None and owner != table_id:
        raise ValueError("Parent record column belongs to another table")
    return True


def find_parent_record(fields, tracker):
    mapping = tracker.get("fields", {})
    table_id = tracker["tableId"]
    configured = mapping.get("parentRecord")
    if configured is not None:
        if (not isinstance(configured, str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]+", configured)):
            raise ValueError("Invalid issueTracker.fields.parentRecord mapping")
        other = [field for field in fields
                 if field.get("field_id", field.get("id")) != configured
                 and field.get("name") == PARENT_RECORD["name"]]
        if other:
            raise ValueError("Ambiguous or invalid parent record column")
        match = [field for field in fields
                 if field.get("field_id", field.get("id")) == configured]
        if len(match) != 1:
            raise ValueError("Cannot verify the configured parent record field")
        field = match[0]
        if field.get("name") in {name for key, name in UI["fields"].items()
                                 if key != "parentRecord"}:
            raise ValueError("Conflicting parent record column name")
        validate_parent_record_column(field, configured, table_id, mapping)
        return configured, False, field
    named = [field for field in fields if field.get("name") == PARENT_RECORD["name"]]
    if len(named) > 1:
        raise ValueError("Multiple parent record columns; resolve the ambiguity before upgrading")
    if any(field.get("name") != PARENT_RECORD["name"]
           and is_parent_record_candidate(field, table_id, mapping) for field in fields):
        raise ValueError(
            "Ambiguous parent record column. Verify the existing self-link field and configure "
            "its field ID in issueTracker.fields.parentRecord before upgrading.")
    if named:
        field = named[0]
        ident = field.get("field_id", field.get("id"))
        validate_parent_record_column(field, ident, table_id, mapping)
        return ident, False, field
    return None, True, None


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
    fields = read_fields(project, config, original)
    task_type = find_task_type(fields, tracker["fields"])
    task_type_field = next((item for item in fields
                            if item.get("field_id", item.get("id")) == task_type), None)
    task_type_target = None
    task_type_missing = []
    if not task_type:
        actions.append("Create single-select field for issueTracker.fields.taskType")
    else:
        if not tracker["fields"].get("taskType"):
            tracker["fields"]["taskType"] = task_type
            actions.append("Map issueTracker.fields.taskType")
        names = [item["name"] for item in task_type_field["options"]]
        task_type_missing = [label for label in UI["taskTypes"] if label not in names]
        if task_type_missing:
            actions.append("Append task type option for issueTracker.fields.taskType: "
                           + ", ".join(task_type_missing))
            merged = copy.deepcopy(task_type_field["options"])
            merged.extend({"name": label} for label in task_type_missing)
            task_type_target = dict(task_type_field, options=merged)
            for key in ("id", "field_id", "is_primary"):
                task_type_target.pop(key, None)
    user_attachment, create_user_attachment = find_user_attachment(fields, tracker)
    if create_user_attachment:
        actions.append("Create attachment field for issueTracker.fields.userAttachments")
    elif tracker["fields"].get("userAttachments") != user_attachment:
        tracker["fields"]["userAttachments"] = user_attachment
        actions.append("Map issueTracker.fields.userAttachments")
    parent_record, create_parent_record, parent_field = find_parent_record(fields, tracker)
    if create_parent_record:
        actions.append("Create link field for issueTracker.fields.parentRecord")
    elif tracker["fields"].get("parentRecord") != parent_record:
        tracker["fields"]["parentRecord"] = parent_record
        actions.append("Map issueTracker.fields.parentRecord")
    snapshot = [tracker["baseToken"], tracker["tableId"], field, target, states, task_type,
                task_type_field, task_type_target, TASK_TYPE, user_attachment,
                USER_ATTACHMENT, create_user_attachment, parent_record, parent_field,
                PARENT_RECORD, create_parent_record]
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    update = options != field["options"]
    update_task_type = bool(task_type_missing)
    context = dict(statusTarget=target, taskTypeId=task_type, taskTypeBefore=task_type_field,
                   taskTypeTarget=task_type_target)
    return dict(changed=(update or update_task_type or not task_type
                         or create_user_attachment or create_parent_record),
                digest=digest, actions=actions,
                createTaskType=not task_type, createUserAttachments=create_user_attachment,
                createParentRecord=create_parent_record,
                updateStatus=update, updateTaskType=update_task_type, tableId=tracker["tableId"],
                fieldId=tracker["fields"]["status"], taskTypeFieldId=task_type), context


def plan(project, config, original):
    return inspect(project, config, original)[0]


def apply(project, config, original, plan):
    current, context = inspect(project, config, original)
    if current["digest"] != plan["digest"]:
        raise ValueError("The remote status, task type or parent record field changed. Preview again.")
    if current["updateStatus"]:
        update_status(project, config, original, current["fieldId"], context["statusTarget"])
    if current["updateTaskType"]:
        update_task_type(project, config, original, current, context)
    if current["createTaskType"]:
        if (current["updateStatus"] or current["updateTaskType"]) and read_task_type(
                project, config, original):
            raise ValueError("Task type field appeared during upgrade. Preview again.")
        call(project, config, original, "+field-create", "--json", json.dumps([TASK_TYPE]))
        fields = read_fields(project, config, original)
        ident = find_task_type(fields, config["issueTracker"]["fields"])
        created = next((item for item in fields
                        if item.get("field_id", item.get("id")) == ident), None) if ident else None
        if (not ident or created is None or created.get("type") != "select"
                or not false_or_missing(created, "multiple")
                or created.get("is_primary") is True
                or not isinstance(created.get("options"), list)
                or [item.get("name") if isinstance(item, dict) else None
                    for item in created["options"]] != list(UI["taskTypes"])):
            raise ValueError("Task type creation could not be verified. Preview again.")
        option_index(created["options"])
        config["issueTracker"]["fields"]["taskType"] = ident
    if current["createUserAttachments"]:
        fields = read_fields(project, config, original)
        _, create_user_attachment = find_user_attachment(fields, config["issueTracker"])
        if not create_user_attachment:
            raise ValueError("User attachment field appeared during upgrade. Preview again.")
        call(project, config, original, "+field-create", "--json", json.dumps([USER_ATTACHMENT]))
        fields = read_fields(project, config, original)
        ident, create_user_attachment = find_user_attachment(fields, config["issueTracker"])
        if not ident or create_user_attachment:
            raise ValueError("User attachment creation could not be verified. Preview again.")
        config["issueTracker"]["fields"]["userAttachments"] = ident
    if current["createParentRecord"]:
        fields = read_fields(project, config, original)
        _, create_parent_record, _ = find_parent_record(fields, config["issueTracker"])
        if not create_parent_record:
            raise ValueError("Parent record field appeared during upgrade. Preview again.")
        target = dict(PARENT_RECORD, link_table=config["issueTracker"]["tableId"])
        call(project, config, original, "+field-create", "--json", json.dumps([target]))
        fields = read_fields(project, config, original)
        ident, create_parent_record, created = find_parent_record(fields, config["issueTracker"])
        if (not ident or create_parent_record or created is None
                or created.get("name") != PARENT_RECORD["name"]):
            raise ValueError("Parent record creation could not be verified. Preview again.")
        config["issueTracker"]["fields"]["parentRecord"] = ident


def update_status(project, config, original, field_id, target):
    call(project, config, original, "+field-update", "--field-id", field_id,
         "--json", json.dumps(target), "--yes")
    updated = read_field(project, config, original)
    actual = updated["options"]
    option_index(actual)
    if (updated["name"] != target["name"] or len(actual) != len(target["options"])
            or any(any(after.get(k) != v for k, v in before.items())
                   for before, after in zip(target["options"], actual))):
        raise ValueError("Status field verification failed. Inspect the table before retrying.")


def update_task_type(project, config, original, current, context):
    fields = read_fields(project, config, original)
    task_type = read_task_type(project, config, original)
    field = next((item for item in fields
                  if item.get("field_id", item.get("id")) == task_type), None)
    before = context["taskTypeBefore"]
    target = context["taskTypeTarget"]
    if (task_type != current["taskTypeFieldId"] or field is None
            or field.get("options") != before.get("options")
            or field.get("name") != before.get("name")
            or field.get("type") != before.get("type")
            or field.get("multiple", False) != before.get("multiple", False)):
        raise ValueError("Task type field changed during upgrade. Preview again.")
    call(project, config, original, "+field-update", "--field-id", current["taskTypeFieldId"],
         "--json", json.dumps(target), "--yes")
    fields = read_fields(project, config, original)
    updated_id = find_task_type(fields, config["issueTracker"]["fields"])
    if updated_id != current["taskTypeFieldId"]:
        raise ValueError("Task type field verification failed. Inspect the table before retrying.")
    updated = next((item for item in fields
                    if item.get("field_id", item.get("id")) == updated_id), None)
    if updated is None:
        raise ValueError("Task type field verification failed. Inspect the table before retrying.")
    actual = updated["options"]
    option_index(actual)
    if (updated.get("name") != target["name"] or updated.get("type") != "select"
            or not false_or_missing(updated, "multiple")
            or len(actual) != len(target["options"])
            or any(any(after.get(k) != v for k, v in before_item.items())
                   for before_item, after in zip(target["options"], actual))):
        raise ValueError("Task type field verification failed. Inspect the table before retrying.")
