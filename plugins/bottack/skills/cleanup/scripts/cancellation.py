#!/usr/bin/env python3
"""Plan one remote operation from a reconciled cancellation snapshot."""

import json
import re
import sys


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate snapshot keys")
    return result


def text(value):
    return isinstance(value, str) and value.strip() == value and bool(value)


def plan(data):
    if (data["state"] != "cancelled"
            or data["writersStopped"] is not True or data["reconciled"] is not True):
        raise ValueError("Confirm cancellation, stopped writers and prior results")

    expected, actual = data["expected"], data["actual"]
    for field in ("record", "source", "branch", "destination", "target", "head"):
        if not text(expected[field]) or expected[field] != actual[field]:
            raise ValueError(f"Missing or mismatched {field}")
    head, branch = expected["head"], expected["branch"]
    if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", head) or not head.strip("0"):
        raise ValueError("Expected a full commit ID")
    if (not text(data["defaultBranch"]) or branch in {data["defaultBranch"], expected["target"]}
            or branch.lower() in {"main", "master", "trunk"} or branch.startswith(("refs/", "-"))
            or data["protected"] is not False or data["shared"] is not False
            or data["exclusive"] is not True):
        raise ValueError("Expected an exclusive, unprotected task branch")

    url, status = expected["pullRequest"], data["status"]
    if (url != actual["pullRequest"] or data["merged"] is not False
            or data["reopened"] is not False or data["mergePending"] is not False):
        raise ValueError("Request changed, reopened, merged or pending merge")
    if url is None:
        if status != "absent":
            raise ValueError("Confirm absence of a pull request")
    elif not text(url) or status not in ("open", "closed"):
        raise ValueError("Expected an open or closed pull request")

    tip = data["branchHead"]
    if data["branchAbsent"] is not (tip is None) or (tip is not None and tip != head):
        raise ValueError("Branch moved")
    if status == "open":
        return dict(action="closePullRequest", url=url, head=head)
    if data["historyRetained"] is not True:
        raise ValueError("Require durable commit history before deletion or completion")
    if tip is None:
        return dict(action="complete")
    if data["conditionalDelete"] is not True:
        raise ValueError("Require conditional deletion")
    return dict(action="deleteBranch", source=expected["source"], branch=branch, expectedHead=head)


if __name__ == "__main__":
    try:
        print(json.dumps(plan(json.load(sys.stdin, object_pairs_hook=unique))))
    except (KeyError, TypeError, ValueError) as error:
        sys.exit(f"Cancellation check failed: {error}")
