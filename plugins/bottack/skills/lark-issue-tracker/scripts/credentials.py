"""Resolve application references without changing the process environment."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z_0-9]*)\}")
DEFAULT_FILE = ".bottack/.env"
FIELDS = ("appIdEnv", "appSecretEnv")


def source(project, app):
    if not isinstance(app, dict) or set(app) - {*FIELDS, "envFile"}:
        raise ValueError("Invalid issueTracker.app configuration.")
    names = []
    for field in FIELDS:
        value = app.get(field)
        match = isinstance(value, str) and REFERENCE.fullmatch(value)
        if not match or match[1] in names:
            raise ValueError(f"Expected a distinct ${{NAME}} reference in {field}.")
        names.append(match[1])
    filename = app.get("envFile", DEFAULT_FILE)
    if filename is None:
        return None, names
    if not isinstance(filename, str) or not filename.strip() or any(c in filename for c in "\0\r\n"):
        raise ValueError("Invalid envFile path.")
    try:
        path = (Path(project) / Path(filename).expanduser()).resolve()
    except (RuntimeError, OSError):
        raise ValueError("Cannot resolve envFile path.") from None
    return path, names


def read_values(path, names):
    try:
        if not path.is_file():
            raise ValueError("Missing credential file. Check issueTracker.app.envFile.")
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise ValueError("Cannot read credential file as UTF-8.") from None
    values = {}
    for line in lines:
        key, sep, raw = re.sub(r"^\s*export\s+", "", line).partition("=")
        key = key.strip()
        if key not in names or not sep:
            continue
        if key in values:
            raise ValueError(f"Duplicate assignment for {key}.")
        raw = raw.strip()
        if raw.startswith(("'", '"')):
            value, end, rest = raw[1:].partition(raw[0])
            if not end or (rest.strip() and not rest.lstrip().startswith("#")):
                raise ValueError(f"Invalid quoted assignment for {key}.")
        else:
            value = re.split(r"\s+#", raw, maxsplit=1)[0]
            if value.startswith("#"):
                value = ""
        values[key] = value
    return values


def resolve(project, app):
    path, names = source(project, app)
    values = os.environ if path is None else read_values(path, names)
    result = {}
    for key, name in zip(("app_id", "app_secret"), names):
        value = values.get(name, "").strip()
        if not value or REFERENCE.fullmatch(value):
            raise ValueError(f"Missing value for {name}.")
        result[key] = value
    return result


def prepare(project, app):
    path, names = source(project, app)
    if path is None:
        return
    if project in path.parents:
        relative = path.relative_to(project).as_posix()
        if relative in (".gitignore", ".bottack/config.json") or ".git" in path.parts:
            raise ValueError("Invalid credential file target.")
        if any((p / ".git").exists() for p in (project, *project.parents)):
            tracked = subprocess.run(["git", "--literal-pathspecs", "ls-files", "--", relative],
                                     cwd=project, stdout=subprocess.PIPE, check=True)
            if tracked.stdout:
                raise ValueError("Credential file is tracked. Choose an untracked path.")
        ignore = project / ".gitignore"
        if ignore.is_symlink():
            raise ValueError("Refusing to edit a linked ignore file.")
        rule = "/" + re.sub(r"([\\*?\[\] ])", r"\\\1", relative)
        old = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
        if rule not in old.splitlines():
            with ignore.open("a", encoding="utf-8") as stream:
                if old and not old.endswith("\n"):
                    stream.write("\n")
                stream.write(rule + "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.writelines(name + "=\n" for name in names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    args = parser.parse_args()
    try:
        root = args.project.resolve()
        tracker = json.loads((root / ".bottack/config.json").read_text(encoding="utf-8"))["issueTracker"]
        if tracker["provider"] == "lark-base" and "app" in tracker:
            prepare(root, tracker["app"])
            resolve(root, tracker["app"])
    except (KeyError, TypeError, OSError, subprocess.CalledProcessError, UnicodeError):
        print("Cannot prepare project credentials.", file=sys.stderr)
        return 2
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
