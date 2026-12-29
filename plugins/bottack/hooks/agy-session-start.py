#!/usr/bin/env python3
"""Emit Antigravity SessionStart JSON with Bottack routing instructions."""

import json
import os
from pathlib import Path
import sys


def main():
    if os.environ.get("BOTTACK_SESSION_HOOK", "on") == "off":
        print("{}")
        return 0

    root = Path(__file__).resolve().parents[1]
    context_path = root / "hooks/session-start-context.md"
    workflow_path = root / "skills/bot-mode/SKILL.md"
    worker_path = root / "skills/bot-mode/worker.md"

    for path in (context_path, workflow_path, worker_path):
        if not path.is_file() or not os.access(path, os.R_OK):
            print(f"Missing or unreadable Bottack file: {path}", file=sys.stderr)
            return 1

    try:
        context = context_path.read_text(encoding="utf-8")
    except OSError:
        print(f"Missing or unreadable Bottack file: {context_path}", file=sys.stderr)
        return 1

    message = f"{context}\n{workflow_path}\n{worker_path}\n"
    payload = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": message,
                }
            }
        ]
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
