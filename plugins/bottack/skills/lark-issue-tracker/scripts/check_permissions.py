#!/usr/bin/env python3
"""Check issue tracker application scopes without touching the target table."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import feishu_api
import lark_bot


# Recommend the narrow scope for each operation. Accept existing alternatives.
REQUIRED = {
    "base:table:read": (),
    "base:view:read": (),
    "base:field:read": (),
    "base:record:read": (),
    "base:record:create": (),
    "base:record:update": (),
    "base:history:read": (),
    "docs:document.media:upload": ("drive:drive", "bitable:app"),
    # Reply listing accepts a subset of the comment listing scopes.
    "docs:document.comment:read": ("drive:drive", "drive:drive:readonly"),
    "docs:document.comment:create": (),
    "contact:user.base:readonly": ("contact:contact.base:readonly", "contact:contact:readonly_as_app", "contact:contact"),
}
RESET = ("base:field:create", "base:field:update", "base:field:delete")


def cli(*args):
    return subprocess.run(["lark-cli", *args], capture_output=True, check=True,
                          timeout=90, text=True).stdout


def application_scopes(project, config):
    client = None
    if "app" in config["issueTracker"]:
        client = feishu_api.Client(config, project)
        app_id = client.credentials["app_id"]
    else:
        app_id = json.loads(cli("config", "show"))["appId"]
    path = "/application/v6/applications/" + feishu_api.identifier(app_id)
    if client:
        data = client.request("GET", path, query={"lang": "zh_cn"})
    else:
        # auth scopes may filter the response to user permissions.
        raw = cli("api", "GET", "/open-apis" + path, "--params", '{"lang":"zh_cn"}',
                  "--as", "bot", "--format", "json")
        envelope = lark_bot.parse_envelope(raw, True)
        if not envelope:
            raise ValueError
        data = envelope["data"]
    app = data["app"]
    if app.get("app_id", app_id) != app_id or not isinstance(app["scopes"], list):
        raise ValueError
    return app["scopes"]


def permitted(scopes, name, alternatives):
    if name in scopes:
        return True
    if name == "docs:document.comment:create":
        # create_v2 and replys.create accept different alternatives.
        return "docs:document.comment:write_only" in scopes and bool(scopes & {
            "drive:drive", "docs:doc", "sheets:spreadsheet",
            "drive:drive:readonly", "docs:doc:readonly", "sheets:spreadsheet:readonly",
        })
    return bool(scopes.intersection(alternatives))


def compare(scopes, wiki, reset):
    required = dict(REQUIRED)
    if wiki:
        required["wiki:node:read"] = ("wiki:wiki:readonly", "wiki:wiki")
    if reset:
        required.update(dict.fromkeys(RESET, ()))

    granted, untyped = set(), set()
    for item in scopes:
        name = item["scope"]
        types = item.get("token_types")
        if not isinstance(name, str) or not name.strip():
            raise ValueError
        if types is None or types == []:
            untyped.add(name)
        elif not isinstance(types, list) or not set(types) <= {"tenant", "user"}:
            raise ValueError
        elif "tenant" in types:
            granted.add(name)

    missing, unknown = [], []
    for name, alternatives in required.items():
        if permitted(granted, name, alternatives):
            continue
        if permitted(granted | untyped, name, alternatives):
            unknown.append(name)
        else:
            missing.append(name)
    return {"missing_scopes": missing, "unverified_scopes": unknown}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--wiki", action="store_true", help="Check a new wiki link.")
    target.add_argument("--base", action="store_true", help="Check a new direct table link.")
    parser.add_argument("--reset", action="store_true", help="Include field management.")
    args = parser.parse_args(argv)
    stage = "configuration"
    try:
        config = json.loads((args.project / ".bottack/config.json").read_text(encoding="utf-8"))
        tracker = config.get("issueTracker", {})
        if tracker.get("provider", "none") == "none":
            print(json.dumps({"status": "skipped"}))
            return 0
        if tracker["provider"] != "lark-base" or tracker["identity"] != "bot":
            raise ValueError
        wiki = args.wiki or (not args.base and "/wiki/" in urlsplit(tracker.get("url") or "").path)
        stage = "application_scopes"
        scopes = application_scopes(args.project, config)
        result = compare(scopes, wiki, args.reset)
    except feishu_api.Failure as error:
        stage = error.kind
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError):
        pass
    else:
        status = "missing" if result["missing_scopes"] else "ok"
        if result["unverified_scopes"]:
            status = "unverified"
        print(json.dumps({"status": status, **result}))
        return {"ok": 0, "missing": 1, "unverified": 2}[status]
    print(json.dumps({"status": "unverified", "error": stage}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
