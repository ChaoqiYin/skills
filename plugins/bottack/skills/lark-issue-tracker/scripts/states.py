#!/usr/bin/env python3
"""Check the shape of a transition. Never authorize or perform a remote write."""

import argparse
import json


ACTIVE = {"pending", "ready", "in_progress", "in_review", "awaiting_acceptance", "awaiting_merge"}
NEXT = {
    "pending": {"ready"},
    "ready": {"pending", "in_progress"},
    "in_progress": {"in_review"},
    "in_review": {"in_progress", "awaiting_acceptance"},
    "awaiting_acceptance": {"in_progress", "in_review", "done"},
    "awaiting_merge": {"in_progress", "in_review", "done"},
    "blocked": {"cancelled"},
    "done": {"pending", "ready"},
    "cancelled": {"pending", "ready"},
}


def check(current, target, resume_state=None):
    if current not in NEXT or target not in NEXT:
        raise ValueError("Unknown task state")
    if resume_state is not None:
        if current != "blocked" or target not in ACTIVE or target != resume_state:
            raise ValueError("Restore only the verified state recorded before blocking")
    elif target not in NEXT[current] and not (current in ACTIVE and target in {"blocked", "cancelled"}):
        raise ValueError("Disallowed bot transition")
    return {"from": current, "to": target}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current")
    parser.add_argument("target")
    parser.add_argument("--resume-state")
    args = parser.parse_args()
    try:
        print(json.dumps(check(args.current, args.target, args.resume_state)))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
