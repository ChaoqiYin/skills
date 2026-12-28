#!/usr/bin/env python3
"""Preview or apply a task table reset."""

import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import time

SCRIPT = Path(__file__).resolve()
if str(SCRIPT.parent) not in sys.path:
    sys.path.insert(0, str(SCRIPT.parent))

import hierarchy
import record_ops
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
        "userAttachments": dict(type="attachment"),
        "acceptance": dict(type="text"),
        "attachments": dict(type="attachment"),
        "dependencies": dict(type="link", link_table=table, bidirectional=False),
        "parentRecord": dict(type="link", link_table=table, bidirectional=False, multiple=False),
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


def list_views(tracker):
    offset = 0
    visited = {0}
    pages = 0
    count = 0
    grid = []
    seen = set()
    while True:
        data = call(tracker, "+view-list", "--offset", str(offset), "--limit", "100")
        if isinstance(data, list):
            items = data
            has_more = False
            has_more_missing = False
            next_offset = None
            total = None
        elif isinstance(data, dict):
            items = data.get("views")
            if items is None:
                items = data.get("items")
            if not isinstance(items, list):
                raise ValueError("Invalid view list")
            has_more_missing = "has_more" not in data
            has_more = data.get("has_more")
            if not has_more_missing and not isinstance(has_more, bool):
                raise ValueError("Invalid view list pagination")
            next_offset = data.get("next_offset")
            if next_offset is not None and (
                    isinstance(next_offset, bool) or not isinstance(next_offset, int)
                    or next_offset < 0):
                raise ValueError("Invalid view list pagination")
            total = data.get("total")
            if total is not None and (
                    isinstance(total, bool) or not isinstance(total, int) or total < 0):
                raise ValueError("Invalid view list total")
        else:
            raise ValueError("Invalid view list")
        count += len(items)
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Invalid view in list")
            kinds = [item[key] for key in ("view_type", "type")
                     if key in item and item[key] is not None]
            if kinds and len(set(kinds)) != 1:
                raise ValueError("Conflicting view type in list")
            if (kinds[0] if kinds else None) != "grid":
                continue
            ident = resource_id(item, "view_id")
            if ident in seen:
                raise ValueError("Duplicate view ID in list")
            seen.add(ident)
            grid.append(ident)
        if has_more_missing:
            if total is None:
                has_more = False
            elif count < total:
                has_more = True
            elif count == total:
                has_more = False
            else:
                raise ValueError("Incomplete view list")
        if not has_more:
            if total is not None and count != total:
                raise ValueError("Incomplete view list")
            return grid
        if next_offset is not None:
            new_offset = next_offset
        else:
            if not items:
                raise ValueError("View pagination did not advance")
            new_offset = offset + len(items)
        if new_offset <= offset or new_offset in visited:
            raise ValueError("View pagination repeated an offset")
        if pages >= 1000:
            raise ValueError("Too many view pages")
        visited.add(new_offset)
        offset = new_offset
        pages += 1


def dependency_candidates(fields, tracker):
    mapping = tracker.get("fields", {})
    field_ids = {field["field_id"] for field in fields}
    candidates = set()
    if isinstance(mapping, dict):
        configured = mapping.get("dependencies")
        if isinstance(configured, str) and configured.strip() and configured in field_ids:
            candidates.add(configured)
    name = UI["fields"]["dependencies"]
    for field in fields:
        if field.get("name") == name and protected_relation(field, tracker["tableId"]):
            candidates.add(field["field_id"])
    return candidates


def view_hierarchy_fields(tracker, fields, selected_view, selected_field, candidates):
    hierarchy_fields = {selected_field} if selected_field else set()
    if not candidates:
        return hierarchy_fields
    field_ids = {field["field_id"] for field in fields}
    for view_id in list_views(tracker):
        if view_id == selected_view:
            continue
        data = call(tracker, "+view-get-hierarchy", "--view-id", view_id)
        try:
            field_id = hierarchy.hierarchy_field_from_view(
                data, view_id, tracker["tableId"])
        except record_ops.DataError as error:
            raise ValueError(f"Cannot verify hierarchy for view {view_id}: {error}") from None
        if field_id:
            hierarchy_fields.add(field_id)
    if any(field_id not in field_ids for field_id in hierarchy_fields):
        raise ValueError("Cannot verify a hierarchy field referenced by a table view before resetting.")
    return hierarchy_fields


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


def link_table_value(field):
    try:
        return record_ops.link_table_id(field)
    except record_ops.DataError:
        raise ValueError("Invalid or conflicting link table metadata before resetting") from None


def matches(field, target):
    for key, expected in target.items():
        value = field.get(key)
        if key == "options":
            value = [{"name": item.get("name") if isinstance(item, dict) else None}
                     for item in value or []]
            if target["name"] == UI["fields"]["taskType"]:
                names = [item["name"] for item in value]
                expected_names = [item["name"] for item in expected]
                if len(names) != len(expected_names) or any(name not in names for name in expected_names):
                    return False
                continue
        elif key in {"multiple", "bidirectional"} and value is None:
            value = False
        elif key == "link_table":
            try:
                value = link_table_value(field)
            except ValueError:
                return False
        if value != expected:
            return False
    return True


def valid_attachment_field(field):
    return (field.get("type") == "attachment" and field.get("is_primary") is not True
            and isinstance(field.get("name"), str) and bool(field["name"].strip()))


def valid_dependency_field(field, table_id, hierarchy_fields=None):
    if (field.get("type") != "link" or field.get("is_primary") is True
            or not isinstance(field.get("name"), str) or not field["name"].strip()
            or field.get("bidirectional") not in (False, None)
            or field.get("field_id") in (hierarchy_fields or set())):
        return False
    try:
        return link_table_value(field) == table_id
    except ValueError:
        return False


def parent_candidate_field(field, table_id):
    if (field.get("type") != "link"
            or not isinstance(field.get("name"), str) or not field["name"].strip()
            or not record_ops.false_or_missing(field, "is_primary")
            or not record_ops.false_or_missing(field, "bidirectional")
            or not record_ops.false_or_missing(field, "multiple")):
        return False
    try:
        return link_table_value(field) == table_id
    except ValueError:
        return False


def parent_ownership_conflict(field, table_id):
    return any(
        key in field and field[key] is not None and field[key] != table_id
        for key in ("table_id", "tableId"))


def valid_parent_field(field, table_id):
    return (parent_candidate_field(field, table_id)
            and not parent_ownership_conflict(field, table_id))


def protected_relation(field, table_id):
    if field.get("type") != "link":
        return False
    try:
        target = link_table_value(field)
    except ValueError:
        return True
    return target is None or target == table_id


def select_names(field):
    """Validate a single-select field without losing existing option metadata."""
    if field.get("type") != "select":
        return None
    multiple = field.get("multiple", False)
    if multiple is None:
        multiple = False
    if multiple is not False or field.get("is_primary") is True:
        return None
    options = field.get("options")
    if not isinstance(options, list):
        return None
    names = []
    seen = set()
    for option in options:
        if not isinstance(option, dict):
            return None
        name = option.get("name")
        if not isinstance(name, str) or not name.strip() or name in seen:
            return None
        names.append(name)
        seen.add(name)
        for key in ("id", "option_id"):
            if key in option:
                value = option[key]
                if not isinstance(value, str) or not value.strip() or value in seen:
                    return None
                seen.add(value)
    return names


def task_type_options(field):
    names = select_names(field)
    if not names or any(name not in UI["taskTypes"] for name in names):
        return None
    return names


def task_type_update(field):
    names = task_type_options(field)
    missing = [label for label in UI["taskTypes"] if label not in names]
    if not missing:
        return None
    options = copy.deepcopy(field["options"])
    options.extend({"name": label} for label in missing)
    definition = dict(field, options=options)
    for key in ("id", "field_id", "is_primary"):
        definition.pop(key, None)
    return definition


def configured_mapping(tracker):
    mapping = tracker.get("fields", {})
    if not isinstance(mapping, dict):
        raise ValueError("Invalid issueTracker.fields mapping before resetting.")
    by_id = {}
    for key, value in mapping.items():
        if value is None:
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
            raise ValueError(
                f"Invalid issueTracker.fields.{key} mapping before resetting.")
        if value in by_id:
            raise ValueError(
                f"Conflicting issueTracker.fields mapping for {by_id[value]} and {key} before resetting.")
        by_id[value] = key
    return mapping, by_id


def valid_task_type_field(field):
    return (field.get("type") == "select"
            and isinstance(field.get("name"), str) and bool(field["name"].strip())
            and task_type_options(field) is not None)


def plan_fields(tracker, fields, hierarchy_field=None, hierarchy_fields=None):
    targets = schema(tracker["tableId"])
    title = primary_field(tracker, fields)
    mapping, by_id = configured_mapping(tracker)
    field_by_id = {field["field_id"]: field for field in fields}
    template_names = {key: spec["name"] for key, spec in targets.items()}
    labels = {"attachments": "attachment", "userAttachments": "user attachment",
              "taskType": "task type", "dependencies": "dependency",
              "parentRecord": "parent record"}
    protected_ids = {
        field["field_id"] for field in fields
        if field["field_id"] != title["field_id"]
        and protected_relation(field, tracker["tableId"])
    }
    all_hierarchies = set(hierarchy_fields or ())
    if hierarchy_field:
        all_hierarchies.add(hierarchy_field)
    for field_id in all_hierarchies:
        if field_id not in field_by_id:
            raise ValueError("Cannot verify a hierarchy field before resetting.")
        protected_ids.add(field_id)
    for field_id, key in by_id.items():
        if field_id in all_hierarchies and key != "parentRecord":
            raise ValueError(
                f"Hierarchy field conflicts with issueTracker.fields.{key} before resetting.")
    for field_id, key in by_id.items():
        field = field_by_id.get(field_id)
        if field is None:
            continue
        for other_key, other_name in template_names.items():
            if other_key != key and field.get("name") == other_name:
                raise ValueError(
                    f"Conflicting {labels.get(key, key)} field mapping names with "
                    f"{labels.get(other_key, other_key)} ({key}/{other_key}) before resetting.")
    special = {}
    checks = (
        ("userAttachments", "user attachment", valid_attachment_field),
        ("dependencies", "dependency",
         lambda field: valid_dependency_field(field, tracker["tableId"], all_hierarchies)),
        ("taskType", "task type", valid_task_type_field),
    )
    for key, label, valid in checks:
        mapped_id = mapping.get(key)
        if mapped_id:
            if mapped_id not in field_by_id:
                raise ValueError(
                    f"Cannot verify the configured {label} field before resetting.")
            field = field_by_id[mapped_id]
            try:
                ok = field is not title and valid(field)
            except ValueError:
                ok = False
            if not ok:
                raise ValueError(
                    f"Conflicting {label} mapping. Check its type or hierarchy before resetting.")
            if field.get("name") != template_names[key] and any(
                    item.get("name") == template_names[key]
                    for item in fields if item is not field):
                raise ValueError(
                    f"Conflicting {label} column name. Check its mapping before resetting.")
            special[key] = field
            targets[key] = dict(targets[key], name=field["name"])
        else:
            named = [item for item in fields if item.get("name") == template_names[key]]
            if len(named) > 1:
                raise ValueError(
                    f"Conflicting {label} columns; reconcile them before resetting")
            if named:
                field = named[0]
                try:
                    ok = field is not title and valid(field)
                except ValueError:
                    ok = False
                if not ok:
                    raise ValueError(
                        f"Conflicting {label} column. Check its type or hierarchy before resetting.")
                special[key] = field
    dependency_id = special["dependencies"]["field_id"] if "dependencies" in special else None

    def parent_valid(field):
        return field is not title and valid_parent_field(field, tracker["tableId"])

    parent_name = template_names["parentRecord"]
    parent_mapped = mapping.get("parentRecord")
    hierarchy_parents = {}
    for field_id in sorted(all_hierarchies):
        field = field_by_id[field_id]
        if not parent_valid(field):
            raise ValueError(
                "Conflicting hierarchy field before resetting. Check its type or link metadata.")
        hierarchy_parents[field_id] = field
    parent_candidates = {}
    if parent_mapped:
        if parent_mapped not in field_by_id:
            raise ValueError("Cannot verify the configured parent record field before resetting.")
        field = field_by_id[parent_mapped]
        if not parent_valid(field):
            raise ValueError(
                "Conflicting parent record mapping. Check its type or hierarchy before resetting.")
        if field.get("name") != parent_name and any(
                item.get("name") == parent_name for item in fields if item is not field):
            raise ValueError(
                "Conflicting parent record column name. Check its mapping before resetting.")
        parent_candidates[parent_mapped] = field
    else:
        named = [item for item in fields if item.get("name") == parent_name]
        if len(named) > 1:
            raise ValueError("Conflicting parent record columns; reconcile them before resetting")
        if named:
            field = named[0]
            if not parent_valid(field):
                raise ValueError(
                    "Conflicting parent record column. Check its type or hierarchy before resetting.")
            parent_candidates[field["field_id"]] = field
        if not hierarchy_parents:
            unverified = [
                field for field in fields
                if field["field_id"] not in by_id
                and field["field_id"] != dependency_id
                and field["field_id"] not in parent_candidates
                and parent_candidate_field(field, tracker["tableId"])
            ]
            if any(parent_ownership_conflict(field, tracker["tableId"])
                   for field in unverified):
                raise ValueError(
                    "Conflicting parent record field ownership before resetting.")
            if unverified:
                raise ValueError(
                    "Unverified same-table parent relation candidate. Verify it and configure "
                    "issueTracker.fields.parentRecord explicitly before resetting.")
    for field_id, field in hierarchy_parents.items():
        parent_candidates.setdefault(field_id, field)
    if len(parent_candidates) > 1:
        raise ValueError(
            "Conflicting parent record candidates; reconcile the parent field before resetting.")
    if parent_candidates:
        field = next(iter(parent_candidates.values()))
        special["parentRecord"] = field
        targets["parentRecord"] = dict(targets["parentRecord"], name=field["name"])
    parent_id = special["parentRecord"]["field_id"] if "parentRecord" in special else None
    for field_id in sorted(protected_ids):
        if field_id == dependency_id:
            continue
        field = field_by_id[field_id]
        for key, template_name in template_names.items():
            if field_id == parent_id and key == "parentRecord":
                continue
            if field.get("name") == template_name:
                raise ValueError(
                    f"Conflicting {labels.get(key, key)} column. Protected hierarchy or "
                    "same-table link column uses the same name before resetting.")
    for key, label in (("attachments", "attachment"), ("userAttachments", "user attachment"),
                       ("dependencies", "dependency"), ("taskType", "task type"),
                       ("parentRecord", "parent record")):
        if sum(field.get("name") == targets[key]["name"] for field in fields) > 1:
            raise ValueError(f"Conflicting {label} columns; reconcile them before resetting")
    ids = {"title": title["field_id"]}
    update = {}
    assigned = {title["field_id"]}
    for key, label in (("userAttachments", "user attachment"),
                       ("dependencies", "dependency"),
                       ("taskType", "task type"),
                       ("parentRecord", "parent record")):
        if key not in special:
            continue
        field = special[key]
        if field["field_id"] in assigned:
            raise ValueError(f"Conflicting {label} column. Check its mapping before resetting.")
        ids[key] = field["field_id"]
        assigned.add(field["field_id"])
        if key == "taskType":
            definition = task_type_update(field)
            if definition is not None:
                update[field["field_id"]] = definition
        del targets[key]
    title_spec = targets.pop("title")
    if not matches(title, title_spec):
        update[title["field_id"]] = title_spec
    delete = {}
    names = {spec["name"]: key for key, spec in targets.items()}
    for field in fields:
        if field["field_id"] in assigned or field is title:
            continue
        if field["field_id"] in protected_ids:
            continue
        key = names.get(field["name"])
        if key in targets and matches(field, targets[key]):
            ids[key] = field["field_id"]
            assigned.add(field["field_id"])
            del targets[key]
        else:
            delete[field["field_id"]] = field["name"]
    context = {
        "taskTypeBefore": copy.deepcopy(special["taskType"]) if "taskType" in special else None,
        "hierarchy": hierarchy_field,
        "hierarchies": sorted(all_hierarchies),
        "protected": {
            field_id: field_by_id[field_id].get("name")
            for field_id in sorted(protected_ids) if field_id in field_by_id
        },
    }
    return ids, delete, update, list(targets.values()), context


def inspect(tracker, fields, hierarchy_field=None, hierarchy_fields=None):
    ids, delete, update, create, unused_context = plan_fields(
        tracker, fields, hierarchy_field=hierarchy_field, hierarchy_fields=hierarchy_fields)
    return ids, delete, update, create


def verify_task_type(fields, expected_id, context):
    field = next((item for item in fields if item["field_id"] == expected_id), None)
    if field is None:
        return False
    before = context.get("taskTypeBefore")
    if before is None:
        if (field.get("type") != "select" or field.get("is_primary") is True
                or field.get("multiple", False) not in (False, None)
                or field.get("name") != UI["fields"]["taskType"]
                or not isinstance(field.get("options"), list)):
            return False
        if [item.get("name") if isinstance(item, dict) else None
                for item in field["options"]] != list(UI["taskTypes"]):
            return False
        return task_type_options(field) is not None
    for key, value in before.items():
        if key not in ("options", "field_id", "id") and field.get(key) != value:
            return False
    if (field.get("type") != "select" or field.get("is_primary") is True
            or field.get("multiple", False) not in (False, None)):
        return False
    before_options = before.get("options")
    options = field.get("options")
    if not isinstance(before_options, list) or not isinstance(options, list):
        return False
    before_names = [item.get("name") if isinstance(item, dict) else None
                    for item in before_options]
    expected_names = before_names + [label for label in UI["taskTypes"] if label not in before_names]
    if [item.get("name") if isinstance(item, dict) else None
            for item in options] != expected_names:
        return False
    for original, current in zip(before_options, options[:len(before_options)]):
        if not isinstance(original, dict) or not isinstance(current, dict):
            return False
        if any(current.get(key) != value for key, value in original.items()):
            return False
    return task_type_options(field) is not None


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
    view_hierarchy = call(tracker, "+view-get-hierarchy", "--view-id", tracker["viewId"])
    try:
        hierarchy_field = hierarchy.hierarchy_field_from_view(
            view_hierarchy, tracker["viewId"], tracker["tableId"])
    except record_ops.DataError as error:
        raise ValueError(f"Cannot verify the selected view hierarchy: {error}") from None
    fields = list_fields(tracker)
    if hierarchy_field:
        field_by_id = {field["field_id"]: field for field in fields}
        if hierarchy_field not in field_by_id:
            raise ValueError("Cannot verify the selected view hierarchy field before resetting.")
        mapping, by_id = configured_mapping(tracker)
        if hierarchy_field in by_id and by_id[hierarchy_field] != "parentRecord":
            raise ValueError(
                "Hierarchy field conflicts with "
                f"issueTracker.fields.{by_id[hierarchy_field]} before resetting.")
        try:
            hierarchy.validate_hierarchy_field(
                field_by_id[hierarchy_field], hierarchy_field, tracker["tableId"],
                {key: value for key, value in mapping.items() if key != "parentRecord"})
        except record_ops.DataError as error:
            raise ValueError(
                f"Conflicting hierarchy field before resetting: {error}") from None
    candidates = dependency_candidates(fields, tracker)
    hierarchy_fields = view_hierarchy_fields(
        tracker, fields, tracker["viewId"], hierarchy_field, candidates)
    ids, delete, update, create, context = plan_fields(
        tracker, fields, hierarchy_field=hierarchy_field, hierarchy_fields=hierarchy_fields)
    plan = dict(table=tracker["tableId"], view=tracker["viewId"], primary=ids["title"],
                hierarchy=context["hierarchy"], hierarchies=context["hierarchies"],
                protected=context["protected"], delete=delete, update=update, create=create)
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
        current_fields = list_fields(tracker)
        verified, extra, pending, missing = inspect(
            tracker, current_fields, hierarchy_field=hierarchy_field,
            hierarchy_fields=context["hierarchies"])
        task_type_id = ids.get("taskType") or verified.get("taskType")
        if (not (extra or pending or missing)
                and task_type_id is not None
                and verify_task_type(current_fields, task_type_id, context)
                and all(verified.get(k) == v for k, v in ids.items())):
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
