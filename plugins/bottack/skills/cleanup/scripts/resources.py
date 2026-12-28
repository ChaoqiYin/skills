"""Manage task-owned output. The caller verifies terminal state and shared references."""

import argparse
from contextlib import contextmanager
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from unicodedata import normalize
from urllib.parse import quote, unquote
import uuid


HANDOFF = Path(__file__).resolve().parents[2] / "bot-mode/scripts/handoff.py"
spec = importlib.util.spec_from_file_location("handoff", HANDOFF)
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)

KINDS = ("audit", "deliveries", "handoffs", "resources")
RUN = re.compile("[0-9a-f]{32}")
ERRORS = (OSError, ValueError, RuntimeError)
COORDINATES = ("baseToken", "tableId", "recordId")
COORDINATE_CONTAINERS = ("binding", "record", "taskBinding")
IDENTIFIER = re.compile("[A-Za-z0-9_-]+")
CANONICAL_TASK = re.compile("[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+")


def task_key(task):
    if (not isinstance(task, str) or not task.strip() or not task.isprintable()
            or "\\" in task or any(part in ("", ".", "..") for part in task.split("/"))):
        raise ValueError("Invalid task identifier")
    return quote(task, safe="")


def directory(path):
    if path.resolve() != path or not path.is_dir() or path.is_mount():
        raise ValueError(f"Unsafe directory: {path}")
    return path


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or path.is_mount():
        raise ValueError(f"Expected a private regular file: {path}")
    return info.st_size


def save(run, record):
    with tempfile.NamedTemporaryFile(mode="w", dir=run, delete=False) as stream:
        json.dump(record, stream)
    os.replace(stream.name, run / "record.json")


def read(run):
    file = directory(run) / "record.json"
    regular(file)
    data = handoff.load_json(file)
    if (not isinstance(data, dict) or data.get("run") != run.name
            or not isinstance(data.get("removed"), dict)):
        raise ValueError("Invalid run metadata")
    task_key(data.get("task"))
    return data


def coordinate_mapping(mapping, allow_all_null=False):
    present = [key for key in COORDINATES if key in mapping]
    if not present:
        return None, None
    values = [mapping.get(key) for key in COORDINATES]
    if all(value is None for value in values):
        if allow_all_null:
            return None, None
        return None, "Incomplete Feishu record coordinates"
    if any(value is None for value in values):
        return None, "Incomplete Feishu record coordinates"
    if any(not isinstance(value, str) or not IDENTIFIER.fullmatch(value)
           for value in values):
        return None, "Invalid Feishu record coordinates"
    return tuple(values), None


def handoff_coordinates(record):
    return [coordinate_mapping(record["task"], allow_all_null=True)]


def record_coordinates(record):
    result = []
    if any(key in record for key in COORDINATES):
        result.append(coordinate_mapping(record))
    for name in COORDINATE_CONTAINERS:
        value = record.get(name)
        if isinstance(value, dict) and any(key in value for key in COORDINATES):
            result.append(coordinate_mapping(value))
    return result


def annotate(pairs):
    pairs = list(pairs)
    groups = {}
    own = {}
    for _, entry in pairs:
        declarations = entry.pop("_coordinates", [])
        if "error" in entry or not isinstance(entry.get("task"), str):
            continue
        hints = []
        coordinates = set()
        for value, hint in declarations:
            if hint:
                hints.append(hint)
            elif value is not None:
                coordinates.add(value)
        own[id(entry)] = (hints, coordinates)
        groups.setdefault(entry["task"], []).append(entry)
    for task, entries in groups.items():
        valid = set()
        group_hints = []
        for entry in entries:
            hints, coordinates = own[id(entry)]
            valid.update(coordinates)
            group_hints.extend(hints)
        group_hints = list(dict.fromkeys(group_hints))
        canonical = tuple(task.split("/")) if CANONICAL_TASK.fullmatch(task) else None
        conflict = len(valid) > 1 or (
            canonical is not None and any(value != canonical for value in valid))
        if valid:
            value = next(iter(valid)) if len(valid) == 1 and not conflict else None
        else:
            value = canonical if not group_hints else None
        for entry in entries:
            hints, _ = own[id(entry)]
            if conflict:
                entry["recordHint"] = "Conflicting Feishu record coordinates"
            elif value is not None and not hints:
                entry["record"] = dict(zip(COORDINATES, value))
            elif hints:
                entry["recordHint"] = "; ".join(dict.fromkeys(hints))
            elif value is None and group_hints:
                entry["recordHint"] = "; ".join(group_hints)
    return pairs


def inventory(path):
    if path.name in {".busy", ".handoff.lock"}:
        raise ValueError("Item in use")
    if stat.S_ISDIR(path.lstat().st_mode):
        return sum(inventory(child) for child in directory(path).iterdir())
    return regular(path)


def seal(run, task, version):
    lock = directory(run) / ".busy"
    lock.mkdir()
    try:
        data = read(run)
        if data["task"] != task or not version.strip():
            raise ValueError("Check task and version")
        if data.get("version", version) != version:
            raise ValueError("Run already sealed for another version")
        data["version"] = version
        save(run, data)
        return data
    finally:
        lock.rmdir()


def identify(path, entry):
    kind = entry["kind"]
    if kind == "resources":
        if not RUN.fullmatch(path.name):
            raise ValueError("Unknown run directory")
        record = read(path)
        entry.update(run=path.name, task=record["task"], version=record.get("version"))
        entry["_coordinates"] = record_coordinates(record)
        if not isinstance(entry["version"], str) or not entry["version"].strip():
            raise ValueError("Run not sealed")
        if os.path.lexists(path / ".busy"):
            raise ValueError("Run busy")
    elif kind == "handoffs":
        if not re.fullmatch(r"blk_[0-9a-f]{24}\.json", path.name):
            raise ValueError("Unknown handoff file")
        regular(path)
        record = handoff.validate(handoff.load_json(path))
        if record["blockerKey"] != path.stem:
            raise ValueError("Handoff name does not match its contents")
        entry["task"] = record["task"]["id"]
        entry["_coordinates"] = handoff_coordinates(record)
    else:
        if kind == "audit":
            regular(path)
            if path.suffix != ".tsv":
                raise ValueError("Unknown audit file")
            key = path.stem
        else:
            directory(path)
            key = path.name
        task = unquote(key, errors="strict")
        if task_key(task) != key:
            raise ValueError("Noncanonical task filename")
        entry["task"] = task


def candidates(root):
    for kind in KINDS:
        folder = root / kind
        if not os.path.lexists(folder):
            continue
        try:
            children = sorted(directory(folder).iterdir())
        except ERRORS as error:
            yield folder, dict(kind=kind, path=str(folder.relative_to(root.parent)), error=str(error))
            continue
        for path in children:
            if kind == "handoffs" and path.name == ".handoff.lock":
                continue
            entry = dict(kind=kind, path=str(path.relative_to(root.parent)))
            try:
                identify(path, entry)
                entry["taskKey"] = task_key(entry["task"])
            except ERRORS as error:
                entry["error"] = str(error)
            yield path, entry


def comparison_path(path):
    # Keep references conservative on case-insensitive filesystems.
    return Path(normalize("NFC", str(path)).casefold())


def protected_paths(root, keep):
    project = root.parent
    paths = set()
    for text in keep:
        item = Path(text)
        if not item.parts or item.is_absolute() or ".." in item.parts:
            raise ValueError("--keep requires a project-relative path")
        paths.add(project / item)

    config = root / "config.json"
    if os.path.lexists(config):
        regular(config)
        settings = handoff.load_json(config)
        if not isinstance(settings, dict):
            raise ValueError("Invalid project configuration")
        for section, key in ((None, "envFile"), ("verification", "skillPath"),
                             ("issueTracker", "handoffDirectory")):
            source = settings if not section else settings.get(section, {})
            if not isinstance(source, dict):
                raise ValueError(f"Invalid {section} configuration")
            value = source.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Invalid {key}")
            target = project / Path(value).expanduser()
            if key == "handoffDirectory" and target == root / "handoffs":
                continue
            paths.add(target)
    return {comparison_path(item) for path in paths for item in (path, path.resolve())}


@contextmanager
def handoff_lock(folder):
    """Use the same lock as handoff.py without waiting on a writer."""
    lock = directory(folder) / ".handoff.lock"
    if os.path.lexists(lock):
        regular(lock)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def attachment_entry(root, run_id, task=None):
    path = root / "resources" / run_id / "cache/user-attachments"
    entry = dict(kind="userAttachments", path=str(path.relative_to(root.parent)),
                 run=run_id)
    if task is not None:
        entry.update(task=task, taskKey=task_key(task))
    return entry


def attachment_candidates(root):
    runs = root / "resources"
    if not os.path.lexists(runs):
        return []
    result = []
    try:
        children = sorted(directory(runs).iterdir())
    except ERRORS as error:
        return [dict(kind="userAttachments",
                     path=str(runs.relative_to(root.parent)), error=str(error))]
    for path in children:
        if not RUN.fullmatch(path.name):
            continue
        entry = attachment_entry(root, path.name)
        try:
            directory(path)
            record = read(path)
            task = record["task"]
            entry.update(task=task, taskKey=task_key(task))
            cache = path / "cache"
            if not os.path.lexists(cache):
                continue
            directory(cache)
            target = cache / "user-attachments"
            if not os.path.lexists(target):
                continue
            directory(target)
            entry["version"] = record.get("version")
            entry["bytes"] = inventory(target)
            entry["busy"] = (os.path.lexists(path / ".busy")
                             or os.path.lexists(root / ".cleanup.lock"))
            result.append(entry)
        except ERRORS as error:
            entry["error"] = str(error)
            result.append(entry)
    return result


def clean_user_attachments(root, task, run_id, apply=False):
    key = task_key(task)
    result = dict(task=task, taskKey=key, run=run_id, preview=[], removed=[], skipped=[])
    if not RUN.fullmatch(run_id):
        raise ValueError("Invalid run ID")
    runs = root / "resources"
    if not os.path.lexists(runs):
        return result
    entry = attachment_entry(root, run_id, task)
    try:
        run = directory(runs) / run_id
        if not os.path.lexists(run):
            return result
        directory(run)
        record = read(run)
        if record["task"] != task:
            raise ValueError("Run belongs to another task")
        entry["version"] = record.get("version")
        cache = run / "cache"
        if not os.path.lexists(cache):
            return result
        directory(cache)
        target = cache / "user-attachments"
        if not os.path.lexists(target):
            return result
        if not apply and os.path.lexists(root / ".cleanup.lock"):
            raise ValueError("Project cleanup lock is busy")
        directory(target)
        entry["bytes"] = inventory(target)
        if os.path.lexists(run / ".busy"):
            raise ValueError("Run is busy")
        if apply:
            with marker(run / ".busy"):
                record = read(run)
                if record["task"] != task:
                    raise ValueError("Run belongs to another task")
                directory(cache)
                directory(target)
                entry["bytes"] = inventory(target)
                shutil.rmtree(target)
            result["removed"].append(entry)
        else:
            result["preview"].append(entry)
    except ERRORS as error:
        result["skipped"].append(dict(entry, error=str(error)))
    return result


def remove(path, entry):
    kind = entry["kind"]
    if kind == "handoffs":
        with handoff_lock(path.parent):
            current = {"kind": kind}
            identify(path, current)
            if current["task"] != entry["task"]:
                raise ValueError("Handoff owner changed")
            path.unlink()
    elif kind == "audit":
        path.unlink()
    elif kind == "deliveries":
        shutil.rmtree(path)
    else:
        # Leave ownership metadata until all output has gone so retries can find the run.
        with marker(path / ".busy"):
            record = read(path)
            if (record["task"], record.get("version")) != (entry["task"], entry["version"]):
                raise ValueError("Run changed")
            for child in path.iterdir():
                if child.name not in ("record.json", ".busy"):
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
            (path / "record.json").unlink()
        path.rmdir()


@contextmanager
def marker(lock):
    lock.mkdir()
    try:
        yield
    finally:
        lock.rmdir()


def clean(root, args):
    result = dict(task=args.task, taskKey=task_key(args.task), preview=[], removed=[], skipped=[])
    protected = protected_paths(root, args.keep)
    for path, entry in annotate(candidates(root)):
        if entry.get("task", args.task) != args.task:
            continue
        if "error" in entry:
            result["skipped"].append(entry)
            continue
        try:
            candidate = comparison_path(path)
            if any(candidate.is_relative_to(item) or item.is_relative_to(candidate) for item in protected):
                raise ValueError("Shared or protected path")
            entry["bytes"] = inventory(path)
            if args.apply:
                remove(path, entry)
            result["removed" if args.apply else "preview"].append(entry)
        except ERRORS as error:
            result["skipped"].append(dict(entry, error=str(error)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("list-user-attachments")
    commands.add_parser("init").add_argument("task")
    command = commands.add_parser("seal")
    command.add_argument("run")
    command.add_argument("task")
    command.add_argument("version")
    command = commands.add_parser("clean")
    command.add_argument("task")
    command.add_argument("--state", choices=["done", "cancelled"], required=True, help="Verified task state")
    command.add_argument("--keep", action="append", default=[], metavar="RELPATH",
                         help="Protect the item containing this project-relative path. Repeat as needed.")
    command.add_argument("--apply", action="store_true", help="Delete eligible items instead of previewing")
    command = commands.add_parser("clean-user-attachments")
    command.add_argument("--task", required=True)
    command.add_argument("--run", required=True)
    command.add_argument("--apply", action="store_true",
                         help="Delete the run's user attachment cache instead of previewing")
    args = parser.parse_args()
    root = args.project.resolve(strict=True) / ".bottack"
    if args.command == "init":
        key = task_key(args.task)
        root.mkdir(exist_ok=True)
        runs = directory(root) / "resources"
        runs.mkdir(exist_ok=True)
        run = directory(runs) / uuid.uuid4().hex
        run.mkdir(mode=0o700)
        for kind in ("cache", "evidence"):
            (run / kind).mkdir()
        data = {"run": run.name, "task": args.task, "removed": {}}
        save(run, data)
        return dict(data, taskKey=key, directory=str(run))

    if os.path.lexists(root):
        directory(root)
    if args.command == "list":
        return [entry for _, entry in annotate(candidates(root))]
    if args.command == "list-user-attachments":
        if not os.path.lexists(root):
            return []
        return attachment_candidates(root)
    if args.command == "seal":
        if not RUN.fullmatch(args.run):
            parser.error("Invalid run ID")
        return seal(directory(root / "resources") / args.run, args.task, args.version)
    if args.command == "clean-user-attachments":
        if not RUN.fullmatch(args.run):
            parser.error("Invalid run ID")
        task_key(args.task)
        if args.apply and root.exists():
            with marker(root / ".cleanup.lock"):
                return clean_user_attachments(root, args.task, args.run, apply=True)
        return clean_user_attachments(root, args.task, args.run, apply=False)
    if args.apply and root.exists():
        with marker(root / ".cleanup.lock"):
            return clean(root, args)
    return clean(root, args)


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except ERRORS as error:
        raise SystemExit(str(error))
