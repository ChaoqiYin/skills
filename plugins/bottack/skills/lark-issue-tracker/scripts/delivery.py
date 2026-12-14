#!/usr/bin/env python3
"""Plan the next delivery operation from verified evidence. Never write to Lark."""

import json
import sys


def plan(data):
    state = data["state"]
    if state not in {"in_review", "awaiting_acceptance"}:
        raise ValueError("Unexpected delivery state")
    record, version = data["record"], data["version"]
    if not all(isinstance(item, str) and item.strip() for item in (record, version)):
        raise ValueError("Missing record or version")
    if not isinstance(data["implementers"], list) or not data["implementers"]:
        raise ValueError("Identify the sessions that produced the deliverable")
    sessions = set(data["implementers"])
    reviews = data["reviews"]
    if not reviews:
        raise ValueError("Missing review")
    for check in [*reviews, data["verification"]]:
        session = check["session"]
        if (not session or session in sessions or check["version"] != version
                or check["status"] != "PASS" or not check["evidence"]):
            raise ValueError("Missing, stale or non-independent evidence")
        sessions.add(session)

    kind = "acceptance" if state == "in_review" else "completion"
    files = data["files"]
    if not isinstance(files, list) or len(files) != len(set(files)) or not all(files):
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
    items = [item for item in data["confirmed"]
             if item["record"] == record and item["version"] == version and item["id"]]
    uploaded = {item["file"] for item in items if item["kind"] == "attachment"}
    missing = [name for name in files if name not in uploaded]
    reports = {item["kind"] for item in items}
    if state == "awaiting_acceptance":
        if missing or "acceptance" not in reports:
            raise ValueError("Missing acceptance materials")
        if data.get("acceptedVersion") != version:
            return {"action": "wait"}
    if missing:
        fields = data["fields"]
        field = fields.get("attachments") or fields.get("recordings")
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
