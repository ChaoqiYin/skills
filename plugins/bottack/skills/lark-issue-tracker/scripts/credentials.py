"""Resolve application references without changing the process environment."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z_0-9]*)\}")
FIELDS = ("appIdEnv", "appSecretEnv")


def validate_app(app):
    if not isinstance(app, dict) or set(app) != set(FIELDS):
        raise ValueError(
            "Expected issueTracker.app with appIdEnv and appSecretEnv references.")
    names = []
    for field in FIELDS:
        value = app.get(field)
        match = isinstance(value, str) and REFERENCE.fullmatch(value)
        if not match or match[1] in names:
            raise ValueError(f"Expected a distinct ${{NAME}} reference in {field}.")
        names.append(match[1])


def application_section(config):
    tracker = config.get("issueTracker")
    if not isinstance(tracker, dict) or tracker.get("provider") != "lark-base":
        raise ValueError("Issue tracker is not enabled.")
    if tracker.get("identity") != "bot":
        raise ValueError("Expected issueTracker.identity bot for the enabled issue tracker.")
    if "app" not in tracker:
        raise ValueError(
            "Missing issueTracker.app configuration. Set issueTracker.app and top-level envFile.")
    validate_app(tracker["app"])
    return tracker["app"]


def source(project, config):
    filename = config.get("envFile")
    if (not isinstance(filename, str) or not filename.strip() or REFERENCE.fullmatch(filename)
            or any(c in filename for c in "\0\r\n")):
        raise ValueError("Expected an explicit file path in top-level envFile.")
    try:
        path = (Path(project) / Path(filename).expanduser()).resolve()
    except (RuntimeError, OSError):
        raise ValueError("Cannot resolve envFile path.") from None
    return path


def read_values(path, names):
    try:
        if not path.is_file():
            raise ValueError("Missing credential file. Check top-level envFile.")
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


def references(value):
    if isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from references(item)
    elif isinstance(value, str):
        match = REFERENCE.fullmatch(value)
        if match:
            yield match[1]


def resolve(project, config, section):
    """Resolve only the requested section, keeping saved references intact."""
    names = set(references(section))
    if not names:
        return section
    values = read_values(source(project, config), names)
    for name in names:
        value = values.get(name, "").strip()
        if not value or REFERENCE.fullmatch(value):
            raise ValueError(f"Missing value for {name}.")

    def replace(item):
        if isinstance(item, dict):
            return {key: replace(value) for key, value in item.items()}
        if isinstance(item, list):
            return [replace(value) for value in item]
        match = isinstance(item, str) and REFERENCE.fullmatch(item)
        return values[match[1]] if match else item

    return replace(section)


def application(project, config):
    app = application_section(config)
    resolved = resolve(project, config, app)
    return dict(app_id=resolved["appIdEnv"], app_secret=resolved["appSecretEnv"])


def active_sections(config):
    sections = dict(config)
    tracker = config.get("issueTracker", {})
    if not isinstance(tracker, dict) or tracker.get("provider") != "lark-base":
        sections.pop("issueTracker", None)
    else:
        application_section(config)
    return sections


def prepare(project, config):
    names = list(dict.fromkeys(references(active_sections(config))))
    if not names:
        return
    path = source(project, config)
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
        pass
    else:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.writelines(name + "=\n" for name in names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    args = parser.parse_args()
    try:
        root = args.project.resolve()
        config = json.loads((root / ".bottack/config.json").read_text(encoding="utf-8"))
        sections = active_sections(config)
        prepare(root, config)
        resolve(root, config, sections)
    except (KeyError, TypeError, OSError, subprocess.CalledProcessError, UnicodeError):
        print("Cannot prepare project credentials.", file=sys.stderr)
        return 2
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
