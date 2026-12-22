#!/bin/sh
set -eu

if [ "${BOTTACK_SESSION_HOOK:-on}" = off ]; then
    exit 0
fi

root=$(CDPATH='' cd -P "$(dirname -- "$0")/.." && pwd)
context="$root/hooks/session-start-context.md"
workflow="$root/skills/bot-mode/SKILL.md"
worker="$root/skills/bot-mode/worker.md"

for file in "$context" "$workflow" "$worker"; do
    if [ ! -f "$file" ] || [ ! -r "$file" ]; then
        printf 'Missing or unreadable Bottack file: %s\n' "$file" >&2
        exit 1
    fi
done

cat "$context"
printf '\n%s\n%s\n' "$workflow" "$worker"
