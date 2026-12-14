#!/usr/bin/env python3
"""Inspect project repository grants or preview a confirmed setup choice."""

import argparse
import json
from pathlib import Path
import sys


DELIVERY = ("commit", "push", "createPullRequest", "updatePullRequest")
RESTRICTED = ("merge", "forcePush", "pushProtectedBranch", "deploy")


def authorization(config):
    repository = config.get("repository", {})
    if not isinstance(repository, dict) or set(repository) - {"authorization"}:
        raise ValueError("Invalid repository configuration")
    grants = repository.get("authorization", {})
    if not isinstance(grants, dict) or set(grants) - set(DELIVERY + RESTRICTED):
        raise ValueError("Invalid repository authorization keys")
    if any(type(value) is not bool for value in grants.values()):
        raise ValueError("Repository permissions must be boolean")
    if any(grants.get(key) for key in RESTRICTED):
        raise ValueError("Restricted operations cannot be authorized by the delivery preset")
    return {key: grants.get(key, False) for key in DELIVERY + RESTRICTED}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", choices=["delivery", "disabled"])
    mode.add_argument("--require", nargs="+", choices=DELIVERY)
    args = parser.parse_args()
    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("Expected a project configuration object")
        grants = authorization(config)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    if args.preview:
        grants.update(dict.fromkeys(DELIVERY, args.preview == "delivery"))
    missing = [key for key in args.require or [] if not grants[key]]
    print(json.dumps({"repository": {"authorization": grants}, "missing": missing}))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
