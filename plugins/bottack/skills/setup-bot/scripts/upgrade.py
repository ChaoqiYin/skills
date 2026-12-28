#!/usr/bin/env python3
"""Preview and apply project upgrades by inspecting the configuration and table."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


manager = sibling("config")
DEFAULTS = manager.parse((manager.ROOT.parents[1] / "config.json").read_bytes())


def section(parent, key):
    value = parent.get(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"{key}: expected an object")
    return value


def remove_legacy_authorization(config, actions):
    """Only remove recognized legacy data. Never include project text in a preview."""
    switches = {
        "repository": ("commit", "push", "createPullRequest", "updatePullRequest", "closePullRequest",
                       "deleteBranch", "forcePush", "pushProtectedBranch", "deploy", "merge"),
        "issueTracker": ("execute", "updateRecords", "comment", "mention"),
    }
    for name, keys in switches.items():
        parent = section(config, name)
        if name == "repository" and parent.keys() - {"authorization"}:
            raise ValueError("Review unknown repository settings before upgrading.")
        if "authorization" not in parent:
            continue
        properties = dict.fromkeys(keys, {"type": "boolean"})
        if name == "issueTracker":
            properties.update(dict.fromkeys(("source", "scope", "stopConditions"),
                                            {"$ref": "#/$defs/optionalText"}))
        path = f"{name}.authorization"
        manager.check_shape(parent["authorization"], {"type": "object", "properties": properties}, path)
        del parent["authorization"]
        if name == "repository":
            actions.append(f"Remove {path}. Local switches no longer control repository actions. "
                           "This does not approve merges.")
        else:
            actions.append(f"Remove {path}, including source, scope and stopConditions. "
                           "Local switches no longer control task execution or tracker writes. "
                           "Restate any task limits in the current instructions.")
    if config.get("repository") == {}:
        del config["repository"]
        actions.append("Remove empty repository section")


def migrate(config):
    """Translate known shapes without importing default tools or app mode."""
    actions = []
    remove_legacy_authorization(config, actions)

    tracker = section(config, "issueTracker")
    text = {"$ref": "#/$defs/text"}
    legacy = {
        "decisionMakers": {"type": "array", "items": {
            "type": "object", "required": ["personId", "decisions", "source"],
            "properties": {"personId": text, "source": text,
                           "decisions": {"type": "array", "minItems": 1, "items": text}},
        }},
        "acceptanceRule": {"$ref": "#/$defs/optionalText"},
    }
    for key, rule in legacy.items():
        if key in tracker:
            manager.check_shape(tracker[key], rule, f"issueTracker.{key}")
            del tracker[key]
            actions.append(f"Remove obsolete issueTracker.{key}")

    app = section(tracker, "app")
    if "envFile" in app:
        source = app.pop("envFile")
        if source is None:
            raise ValueError("Choose an explicit credential file before migrating process environment mode")
        if "envFile" in config and config["envFile"] != source:
            raise ValueError("Conflicting envFile paths")
        config["envFile"] = source
        actions.append("Move issueTracker.app.envFile to envFile")
    if app and "envFile" not in config:
        config["envFile"] = DEFAULTS["envFile"]
        actions.append("Set envFile to the project template path")
    for key in ("appIdEnv", "appSecretEnv"):
        name = app.get(key)
        if isinstance(name, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", name):
            app[key] = "${" + name + "}"
            actions.append(f"Normalize issueTracker.app.{key} reference")

    fields = section(tracker, "fields")
    if "progress" in fields:
        if fields["progress"] is not None:
            raise ValueError("Review fields.progress manually. Keep the original remote column.")
        del fields["progress"]
        actions.append("Remove empty issueTracker.fields.progress")
    if "recordings" in fields:
        old = fields.pop("recordings")
        if old is not None and fields.get("attachments") not in (None, old):
            raise ValueError("Conflicting recordings and attachments field IDs")
        if fields.get("attachments") is None:
            fields["attachments"] = old
        actions.append("Use issueTracker.fields.attachments instead of recordings")
    if "parentRecord" in fields:
        old = fields["parentRecord"]
        if old is not None and (not isinstance(old, str)
                                or not re.fullmatch(r"[a-zA-Z0-9_-]+", old)):
            raise ValueError("Review fields.parentRecord manually. Keep remote parent fields untouched.")

    # Unconfigured tables can accept placeholders. Only a verified table supplies active mappings.
    if tracker.get("provider") == "none":
        for group in ("fields", "states"):
            if group in tracker:
                mapping = section(tracker, group)
                for key in DEFAULTS["issueTracker"][group]:
                    if key not in mapping:
                        mapping[key] = None
                        actions.append(f"Add empty issueTracker.{group}.{key}")
    return actions


def source_file(target):
    if target.parent.is_symlink() or target.is_symlink():
        raise ValueError("Expected a project-local configuration, not a symbolic link")
    source = target if target.exists() else target.with_name("models.json")
    if source.is_symlink() or not source.is_file():
        raise ValueError("Expected a regular .bottack/config.json or .bottack/models.json")
    return source


def upgrade(project, apply=None):
    project = Path(project).resolve(strict=True)
    target = project / ".bottack/config.json"
    source = source_file(target)
    original = source.read_bytes()
    config = manager.parse(original)
    actions = migrate(config)
    if source != target:
        actions.insert(0, "Create config.json and retain models.json")
    manager.validate_config(target, config)

    remote = None
    if config.get("issueTracker", {}).get("provider") == "lark-base":
        lark = sibling("upgrade_lark")
        remote = lark.plan(project, config, original)
        actions.extend(remote["actions"])
        manager.check_mappings(config["issueTracker"], creating_task_type=remote.get("createTaskType", False))
    local_change = source != target or not manager.same_json(manager.parse(original), config)
    changed = local_change or bool(remote and remote["changed"])
    snapshot = dict(source=str(source), original=hashlib.sha256(original).hexdigest(),
                    config=config, actions=actions, remote=remote)
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, allow_nan=False).encode()).hexdigest()
    report = dict(source=str(source), changed=changed, actions=actions, digest=digest,
                  remote=remote, backup=None, applied=False)
    if apply is None:
        return report
    if apply != digest:
        raise ValueError("Preview mismatch. Review a new preview before applying.")
    if not changed:
        return report

    def check_source():
        if source_file(target) != source or source.read_bytes() != original:
            raise ValueError("Configuration changed. Review a new preview.")

    lock = target.with_name("upgrade.lock")
    lock.mkdir()
    try:
        check_source()
        with tempfile.NamedTemporaryFile(dir=source.parent, prefix=source.name + ".",
                                         suffix=".bak", delete=False) as backup:
            backup.write(original)
            backup.flush()
            os.fsync(backup.fileno())
            report["backup"] = backup.name
        try:
            check_source()
            if remote and remote["changed"]:
                lark.apply(project, config, original, remote)
            check_source()
            manager.validate_config(target, config, complete=True)
            manager.save_config(target, original if source == target else None, config, section=None)
        except Exception as error:
            raise ValueError(f"Upgrade interrupted. Backup: {backup.name}. "
                             f"Check the table and preview again. {error}") from error
    finally:
        lock.rmdir()
    report["applied"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--apply", metavar="DIGEST", help="Apply the reviewed preview")
    args = parser.parse_args()
    try:
        print(json.dumps(upgrade(args.project, args.apply)))
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
