#!/usr/bin/env python3
"""Plan the next delivery operation from verified evidence. Never write to Lark."""

import json
import sys


def merge_step(data):
    request = data.get("pullRequest")
    approval = data.get("manualMergeApproval")
    if not isinstance(request, dict) or not isinstance(approval, dict):
        raise ValueError("Missing pull request or manual approval")
    target = request.get("target")
    if not all(isinstance(value, str) and value.strip()
               for value in (target, approval.get("actor"))):
        raise ValueError("Missing merge scope or approver")
    scope = dict(record=data["record"], version=data["version"], target=target)
    if request.get("head") != data["version"] or any(
            approval.get(key) != value for key, value in scope.items()):
        raise ValueError("Merge approval does not match the delivery")
    optional = {}
    for key in ("url", "branch"):
        req_val, app_val = request.get(key), approval.get(key)
        if req_val is not None or app_val is not None:
            if not isinstance(req_val, str) or not req_val.strip() or req_val != app_val:
                raise ValueError(f"Mismatched or invalid {key}")
            optional[key] = req_val
    if request.get("status") == "merged":
        commit = request.get("mergeCommit")
        if not isinstance(commit, str) or not commit.strip():
            raise ValueError("Missing confirmed merge commit")
        return None
    if (request.get("status") != "open" or request.get("ready") is not True
            or request.get("mergeCommit") is not None):
        raise ValueError("Pull request is not ready to merge")
    return dict(action="merge", target=target, head=data["version"], **optional)


def add_session(sessions, session):
    if not isinstance(session, str) or not session or session != session.strip() or session in sessions:
        raise ValueError("Expected distinct nonempty session identifiers")
    sessions.add(session)


def plan(data):
    state = data["state"]
    if state not in {"in_review", "awaiting_acceptance", "awaiting_merge"}:
        raise ValueError("Unexpected delivery state")
    record, version = data["record"], data["version"]
    if not all(isinstance(item, str) and item.strip() for item in (record, version)):
        raise ValueError("Missing record or version")
    if not isinstance(data["implementers"], list) or not data["implementers"]:
        raise ValueError("Identify the sessions that produced the deliverable")
    sessions = set()
    for session in data["implementers"]:
        add_session(sessions, session)
    reviews = data["reviews"]
    if not isinstance(reviews, list) or not reviews:
        raise ValueError("Missing review")
    for check in [*reviews, data["verification"]]:
        if not isinstance(check, dict):
            raise ValueError("Expected a review or verification object")
        add_session(sessions, check.get("session"))
        evidence = check.get("evidence")
        if (check["version"] != version or check["status"] != "PASS"
                or not isinstance(evidence, str) or not evidence.strip()):
            raise ValueError("Missing or stale evidence")

    kind = "acceptance" if state == "in_review" else "completion"
    files = data["files"]
    if (not isinstance(files, list) or not all(isinstance(name, str) and name.strip() for name in files)
            or len(files) != len(set(files))):
        raise ValueError("Invalid delivery manifest")
    if data["recordingRequired"] is not False and not data.get("recording"):
        raise ValueError("Missing required recording")
    if data["diagramRequired"] is not False and not data.get("diagram"):
        raise ValueError("Missing required diagram")
    for name in ("recording", "diagram"):
        if data.get(name) and data[name] not in files:
            raise ValueError(f"Missing {name} in manifest")
    if data["reconciled"] is not True:
        raise ValueError("Reconcile remote results before retrying")
    confirmed = data["confirmed"]
    if not isinstance(confirmed, list) or not all(isinstance(item, dict) for item in confirmed):
        raise ValueError("Expected a list of confirmed remote results")
    items = [item for item in confirmed if item["record"] == record and item["version"] == version
             and isinstance(item.get("id"), str) and item["id"].strip()]
    uploaded = {item["file"] for item in items if item["kind"] == "attachment"}
    missing = [name for name in files if name not in uploaded]
    reports = {item["kind"] for item in items}
    if state in {"awaiting_acceptance", "awaiting_merge"}:
        if missing or "acceptance" not in reports:
            raise ValueError("Missing acceptance materials")
        if state == "awaiting_merge":
            if data.get("acceptedVersion") != version:
                raise ValueError("Missing acceptance for the merge version")
            step = merge_step(data)
            if step:
                return step
        elif "pullRequest" not in data:
            raise ValueError("Specify the pull request or explicitly confirm its absence")
        elif data.get("acceptedVersion") != version or data["pullRequest"] is not None:
            return {"action": "wait"}
    if missing:
        fields = data["fields"]
        if not isinstance(fields, dict):
            raise ValueError("Expected field mappings")
        field = fields.get("attachments")
        if not field or field not in data["attachmentFieldIds"]:
            raise ValueError("No verified attachment field")
        return {"action": "upload", "field": field, "files": missing}
    if kind not in reports:
        return {"action": "comment", "kind": kind, "record": record, "version": version}
    return {"action": "transition", "state": "awaiting_acceptance" if kind == "acceptance" else "done"}


if __name__ == "__main__":
    try:
        print(json.dumps(plan(json.load(sys.stdin))))
    except (KeyError, TypeError, ValueError) as error:
        sys.exit(f"Delivery check failed: {error}")
