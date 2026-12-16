"""Manage isolated, disposable build and verification output per run."""
import argparse
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

KINDS = ("cache", "evidence")


def directory(path):
    if path.resolve() != path or not path.is_dir() or path.is_mount():
        raise ValueError(f"Unsafe directory: {path}")
    return path


def save(run, record):
    with tempfile.NamedTemporaryFile(mode="w", dir=run, delete=False) as stream:
        json.dump(record, stream)
    os.replace(stream.name, run / "record.json")


def read(run):
    file = directory(run) / "record.json"
    if file.is_symlink() or not file.is_file():
        raise ValueError("Invalid record")
    data = json.loads(file.read_text())
    if (not isinstance(data, dict) or data.get("run") != run.name
            or not isinstance(data.get("removed"), dict)
            or not isinstance(data.get("task"), str) or not data["task"].strip()):
        raise ValueError("Invalid run metadata")
    return data


def inventory(path):
    total = 0
    for item in directory(path).iterdir():
        info = item.lstat()
        if stat.S_ISDIR(info.st_mode):
            total += inventory(item)
        elif stat.S_ISREG(info.st_mode):
            total += info.st_size
        elif not stat.S_ISLNK(info.st_mode):
            raise ValueError(f"Unexpected file: {item}")
    return total


def update(run, args):
    lock = directory(run) / ".busy"
    writing = args.command == "seal" or args.apply
    if writing:
        lock.mkdir()
    elif os.path.lexists(lock):
        raise ValueError("Run busy")
    try:
        data = read(run)
        if args.task != data["task"] or not args.version.strip():
            raise ValueError("Check task and version")
        if args.command == "seal":
            if data.get("version", args.version) != args.version:
                raise ValueError("Run already sealed for another version")
            data["version"] = args.version
            save(run, data)
            return data
        if data.get("version") != args.version:
            raise ValueError("Run is active or version differs")
        kind = args.kind
        if kind in data["removed"]:
            return {"skipped": "already removed"}
        path = run / kind
        size = inventory(path)
        if not args.apply:
            return {"preview": str(path), "bytes": size}
        if not args.accepted or (kind == "evidence" and not args.archived):
            raise ValueError("Confirm acceptance and evidence archive")
        shutil.rmtree(path)
        if os.path.lexists(path):
            raise ValueError("Removal incomplete")
        data["removed"][kind] = {"bytes": size, "at": datetime.now(timezone.utc).isoformat()}
        save(run, data)
        return data
    finally:
        if writing:
            lock.rmdir()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("init").add_argument("task")
    for name in ("seal", "clean"):
        command = commands.add_parser(name)
        command.add_argument("run")
        command.add_argument("task")
        command.add_argument("version")
    # Only clean accepts deletion flags.
    command.add_argument("kind", choices=KINDS)
    for flag in ("apply", "accepted", "archived"):
        command.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    for part in (".bottack", "resources"):
        root = root / part
        if args.command == "init":
            root.mkdir(exist_ok=True)
        elif args.command == "list" and not os.path.lexists(root):
            return []
        directory(root)
    if args.command == "init":
        if not args.task.strip():
            raise ValueError("Missing task")
        run = root / uuid.uuid4().hex
        run.mkdir(mode=0o700)
        for kind in KINDS:
            (run / kind).mkdir()
        data = {"run": run.name, "task": args.task, "removed": {}}
        save(run, data)
        return dict(data, directory=str(run))
    if args.command == "list":
        pending = []
        for run in sorted(root.iterdir()):
            if not re.fullmatch("[0-9a-f]{32}", run.name):
                continue
            try:
                data = read(run)
                if not all(k in data["removed"] for k in KINDS):
                    pending.append(data)
            except (OSError, ValueError) as error:
                pending.append({"run": run.name, "error": str(error)})
        return pending
    if not re.fullmatch("[0-9a-f]{32}", args.run):
        parser.error("Invalid run ID")
    return update(root / args.run, args)


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error))
