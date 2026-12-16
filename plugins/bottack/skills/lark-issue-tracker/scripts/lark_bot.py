#!/usr/bin/env python3
"""Route project operations to Feishu or the local bot CLI."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


DOMAINS = frozenset({"base", "drive", "contact"})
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


def parse_envelope(raw, expected_ok):
    try:
        envelope = json.loads(
            raw,
            parse_constant=reject_constant,
        )
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(envelope, dict)
        or envelope.get("ok") is not expected_ok
        or envelope.get("identity") != "bot"
    ):
        return None
    return envelope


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
        raw = (project / ".bottack/config.json").read_bytes()
        if digest is not None and hashlib.sha256(raw).hexdigest() != digest:
            return reject("configuration", "Project configuration changed during reset.")
        config = json.loads(raw)
        tracker = config["issueTracker"]
        if (not isinstance(tracker, dict) or tracker.get("provider") != "lark-base"
                or tracker.get("identity") != "bot"):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return reject("configuration", "Expected an enabled bot in .bottack/config.json.")
    if "app" in tracker:
        from feishu_api import Client, Failure, execute
        client = None
        try:
            client = Client(tracker["app"], project)
            data = execute(client, arguments)
            emit({"ok": True, "identity": "bot", "data": data}, sys.stdout)
            return 0
        except Failure as error:
            return reject(error.kind, str(error), error.status, bool(client and client.writing))
        except (ValueError, KeyError, TypeError, OSError, IndexError, AttributeError):
            return reject("api_error", "Invalid arguments, file or API response.", 1,
                          bool(client and client.writing))
    try:
        result = subprocess.run(
            ["lark-cli", *arguments, "--as", "bot", "--format", "json"],
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError:
        return reject("launch_failed", "Unable to launch lark-cli.", exit_code=127)

    exit_code = result.returncode
    if exit_code < 0:
        exit_code = 128 - exit_code
    envelope = parse_envelope(
        result.stdout if exit_code == 0 else result.stderr,
        expected_ok=exit_code == 0,
    )
    if envelope is None:
        return reject(
            "invalid_upstream_envelope",
            "The CLI result could not be verified as a bot JSON envelope. "
            "A write may already have occurred.",
            exit_code=exit_code or 1,
            uncertain=True,
        )
    emit(envelope, sys.stdout if exit_code == 0 else sys.stderr)
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
