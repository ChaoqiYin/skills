#!/usr/bin/env python3
"""Route project operations to the Feishu application API."""

import hashlib
import json
from pathlib import Path
import re
import sys

import record_query
from feishu_api import Client, Failure, execute


DOMAINS = frozenset({"base", "drive", "contact"})
IDENTIFIER = re.compile(r"[a-zA-Z0-9_-]+")
SECRET_KEYS = frozenset({
    "tenant_access_token", "appsecret", "app_secret", "accesstoken", "access_token",
    "refreshtoken", "refresh_token", "authorization", "client_secret",
})
BEARER_HEADER = re.compile(
    r"\b(Authorization\s*(?::|=)?\s*Bearer\s+)[^\s,;\"'\]\}]+",
    re.IGNORECASE,
)


def sanitize(value):
    """Redact explicit credential fields and authorization header strings."""
    if isinstance(value, dict):
        return {
            key: "[REDACTED]"
            if key.casefold() in SECRET_KEYS or key.casefold() in {"argv", "env"}
            else sanitize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    if isinstance(value, str):
        return BEARER_HEADER.sub(r"\1[REDACTED]", value)
    return value


def emit(envelope, stream):
    print(json.dumps(sanitize(envelope), ensure_ascii=True, allow_nan=False), file=stream)


def reject(error_type, message, exit_code=2, uncertain=False):
    envelope = {
        "ok": False,
        "identity": None,
        "error": {"type": error_type, "message": message},
    }
    if uncertain:
        envelope["error"]["write_may_have_occurred"] = True
        envelope["error"]["hint"] = (
            "Verify the target resource before any further action. "
            "The wrapper did not retry."
        )
    emit(envelope, sys.stderr)
    return exit_code


def forbidden_option(argument):
    name = argument.split("=", 1)[0]
    return (
        name in {"--as", "--jq", "--format", "--output", "--out"}
        or name.startswith("--output-")
        or argument.startswith("-q")
        or (argument.startswith("-o") and not argument.startswith("--"))
    )


def reject_constant(value):
    raise ValueError(value)


def validate_record_list_arguments(arguments):
    if arguments[:2] != ["base", "+record-list"]:
        return
    index = 2
    seen_filter = False
    while index < len(arguments):
        flag = arguments[index]
        if flag.startswith("--filter-json=") or flag.startswith("--field-id=") \
                or flag.startswith("--view-id=") or flag == "--view-id":
            raise ValueError
        if flag in ("--filter-json", "--field-id"):
            if index + 1 >= len(arguments):
                raise ValueError
            value = arguments[index + 1]
            if flag == "--filter-json":
                if seen_filter:
                    raise ValueError
                seen_filter = True
                record_query.parse_filter_json(value)
            elif value.startswith("@"):
                raise ValueError
            elif not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
                raise ValueError
            index += 2
            continue
        index += 1


def main(arguments):
    project = Path.cwd()
    if arguments[:1] == ["--project"] and len(arguments) > 1:
        project = Path(arguments[1])
        arguments = arguments[2:]
    digest = None
    if arguments[:1] == ["--config-sha256"] and len(arguments) > 1:
        digest = arguments[1]
        arguments = arguments[2:]
    if arguments[:1] == ["--"]:
        arguments = arguments[1:]
    if (
        len(arguments) < 2
        or arguments[0] not in DOMAINS
        or not arguments[1]
        or arguments[1].startswith("-")
        or "--" in arguments
        or any(forbidden_option(argument) for argument in arguments)
    ):
        return reject(
            "invalid_arguments",
            "Expected base, drive, or contact and a command. Identity, format, "
            "filter, output redirection, and internal separator options are forbidden.",
        )
    try:
        validate_record_list_arguments(arguments)
    except ValueError:
        return reject("invalid_arguments", "Invalid record list filter, field ID, or view ID.")
    try:
        raw = (project / ".bottack/config.json").read_bytes()
        if digest is not None and hashlib.sha256(raw).hexdigest() != digest:
            return reject("configuration", "Project configuration changed during reset.")
        config = json.loads(raw)
        tracker = config["issueTracker"]
        if (not isinstance(tracker, dict) or tracker.get("provider") != "lark-base"
                or tracker.get("identity") != "bot"):
            raise ValueError
        if not isinstance(tracker.get("app"), dict):
            raise KeyError
    except (OSError, ValueError, KeyError, TypeError):
        return reject(
            "configuration",
            "Expected an enabled bot issue tracker with issueTracker.app and "
            "top-level envFile in .bottack/config.json.",
        )
    client = None
    try:
        client = Client(config, project)
        data = execute(client, arguments)
        emit({"ok": True, "identity": "bot", "data": data}, sys.stdout)
        return 0
    except Failure as error:
        return reject(error.kind, str(error), error.status, bool(client and client.writing))
    except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError):
        return reject("api_error", "Invalid arguments, file or API response.", 1,
                      bool(client and client.writing))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
